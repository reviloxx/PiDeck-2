"""Root-owned staging and crash-recoverable activation of image releases."""

from contextlib import contextmanager
import fcntl
import json
import logging
import os
from pathlib import Path
import shutil
import tempfile
from typing import Iterator
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

from pideck.infrastructure.http_retry import call_with_retries
from pideck.infrastructure.pideck_releases import version_key
from pideck.infrastructure.image_update_bundle import InvalidUpdate, unpack_bundle, verify_bundle


_LOGGER = logging.getLogger(__name__)
_ARTIFACT_LIMITS = {
    "pideck-update.json": 16 * 1024,
    "pideck-update.tar": 256 * 1024 * 1024,
}
_DOWNLOAD_BASE = "https://github.com/reviloxx/PiDeck-2/releases/download"
_DOWNLOAD_HOSTS = frozenset({"github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"})


def _sync_directory(path: Path) -> None:
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _sync_tree(root: Path) -> None:
    """Make extracted content durable before publishing its directory."""
    for directory, _, filenames in os.walk(root, topdown=False):
        path = Path(directory)
        for name in filenames:
            with (path / name).open("rb") as stream:
                os.fsync(stream.fileno())
        _sync_directory(path)


def _remove_interrupted_directories(parent: Path, prefix: str) -> None:
    """Remove only updater-created temporary directories under a trusted parent."""
    for path in parent.iterdir():
        if not path.name.startswith(prefix):
            continue
        if path.is_symlink():
            path.unlink()
        elif path.is_dir():
            shutil.rmtree(path)
        else:
            raise InvalidUpdate(f"Unexpected updater temporary file: {path.name}")


class _ReleaseRedirectHandler(HTTPRedirectHandler):
    """Only allow HTTPS redirects to GitHub's release download hosts."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parsed = urlparse(newurl)
        if parsed.scheme != "https" or parsed.hostname not in _DOWNLOAD_HOSTS:
            raise InvalidUpdate("Unexpected release download redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _download_once(version: str, name: str, target: Path) -> None:
    """Download one release asset without retrying transient failures."""
    limit = _ARTIFACT_LIMITS[name]
    request = Request(f"{_DOWNLOAD_BASE}/v{version}/{name}", headers={"User-Agent": "PiDeck"})
    with build_opener(_ReleaseRedirectHandler()).open(request, timeout=30) as response:
        with target.open("xb") as output:
            remaining = limit
            while True:
                data = response.read(min(1024 * 1024, remaining + 1))
                if not data:
                    break
                if len(data) > remaining:
                    raise InvalidUpdate(f"Release asset {name} is too large")
                output.write(data)
                remaining -= len(data)
            output.flush()
            os.fsync(output.fileno())


def _download(version: str, name: str, target: Path) -> None:
    """Download a bounded fixed-name GitHub release asset, retrying transient failures."""

    def once() -> None:
        target.unlink(missing_ok=True)
        _download_once(version, name, target)

    call_with_retries(once, label=f"GitHub release asset {name}")


class ImageUpdateStore:
    """Stage validated releases and activate them atomically at image startup."""

    def __init__(self, root: Path, *, host_root: Path | None = None) -> None:
        """Use an image-owned root directory for unsigned updates."""
        self.root = root
        self._host_root = Path("/") if host_root is None else host_root

    @contextmanager
    def _locked(self) -> Iterator[None]:
        """Serialize staging, activation and readiness across updater processes."""
        self.root.mkdir(parents=True, exist_ok=True)
        with (self.root / ".update-lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)

    def _state(self) -> dict[str, str]:
        path = self.root / "update-state.json"
        if not path.exists():
            return {"phase": "idle"}
        state = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(state, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in state.items()):
            raise InvalidUpdate("Invalid updater state")
        if state.get("phase") not in {"idle", "pending", "activating", "failed"}:
            raise InvalidUpdate("Unknown updater state")
        return state

    def _write_state(self, state: dict[str, str]) -> None:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.root, delete=False) as stream:
            temporary = Path(stream.name)
            try:
                json.dump(state, stream, sort_keys=True)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
                os.replace(temporary, self.root / "update-state.json")
                self._sync_root()
            finally:
                temporary.unlink(missing_ok=True)

    def _sync_root(self) -> None:
        _sync_directory(self.root)

    def _current(self) -> str:
        target = os.readlink(self.root / "current")
        if not target.startswith("releases/") or target.count("/") != 1:
            raise InvalidUpdate("Invalid active release pointer")
        version = target.removeprefix("releases/")
        version_key(version)
        if not (self.root / target).is_dir():
            raise InvalidUpdate("Active release directory is missing")
        return version

    def _versions(self) -> list[str]:
        """Return installed release versions, oldest first."""
        versions = []
        for path in (self.root / "releases").iterdir():
            try:
                version_key(path.name)
            except ValueError:
                continue
            if path.is_dir() and not path.is_symlink():
                versions.append(path.name)
        return sorted(versions, key=version_key)

    def _previous(self, current: str) -> str | None:
        """Return the newest installed release older than ``current``."""
        older = [version for version in self._versions() if version_key(version) < version_key(current)]
        return older[-1] if older else None

    def _switch(self, version: str) -> None:
        version_key(version)
        if not (self.root / "releases" / version).is_dir():
            raise InvalidUpdate("Release directory is missing")
        temporary = self.root / ".current-next"
        temporary.unlink(missing_ok=True)
        temporary.symlink_to(f"releases/{version}")
        os.replace(temporary, self.root / "current")
        self._sync_root()
        self._apply_host_overlay(version)

    def _apply_host_overlay(self, version: str) -> None:
        """Install allowlisted rootfs drop-ins shipped under the release assets/host tree."""
        host_root = self.root / "releases" / version / "assets" / "host"
        if not host_root.is_dir():
            return
        allowed = {
            Path("etc/modprobe.d/pideck-blacklist-hid-nintendo.conf"): 0o644,
            Path("etc/NetworkManager/conf.d/90-pideck-wol.conf"): 0o644,
            Path("etc/NetworkManager/dispatcher.d/90-pideck-wol"): 0o755,
            Path("etc/sudoers.d/pideck-vt-run"): 0o440,
            Path("etc/udev/rules.d/80-pideck-wol.rules"): 0o644,
            Path("etc/udev/rules.d/99-pideck-switch-pro-hidraw.rules"): 0o644,
            Path("usr/lib/pideck/pideck-kodi-drm"): 0o755,
            Path("usr/lib/pideck/pideck-switch-pro-led"): 0o755,
            Path("usr/lib/pideck/pideck-vt-run"): 0o755,
            Path("usr/lib/pideck/pideck-wol"): 0o755,
        }
        for relative, mode in sorted(allowed.items()):
            source = host_root / relative
            if not source.is_file():
                continue
            destination = self._host_root / relative
            try:
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, destination)
                os.chmod(destination, mode)
            except OSError as error:
                _LOGGER.warning("Unable to install host overlay %s: %s", relative, error)

    def status(self) -> dict[str, str]:
        """Return the active version, durable update state and any release to return to."""
        with self._locked():
            current = self._current()
            state = {**self._state(), "current_version": current}
            previous = self._previous(current)
            if previous is not None and state["phase"] in {"idle", "failed"}:
                state["previous_version"] = previous
            return state

    def request_rollback(self, version: str) -> None:
        """Return to the previous release at the next start."""
        version_key(version)
        with self._locked():
            if self._state()["phase"] in {"pending", "activating"}:
                raise InvalidUpdate("A PiDeck update is already pending")
            if version != self._previous(self._current()):
                raise InvalidUpdate("Only the previous release can be restored")
            self._write_state({"phase": "pending", "kind": "rollback", "version": version})

    def prune(self) -> None:
        """Keep only the running release and the one before it."""
        releases = self.root / "releases"
        with self._locked():
            if self._state()["phase"] in {"pending", "activating"}:
                return
            current = self._current()
            keep = {current, self._previous(current)}
            for version in self._versions():
                if version not in keep:
                    # A renamed release can never be mistaken for a complete one.
                    os.rename(releases / version, releases / f".remove-{version}")
            _sync_directory(releases)
        # Deleting many files is slow on an SD card; other requests must not wait for it.
        for path in releases.glob(".remove-*"):
            shutil.rmtree(path, ignore_errors=True)

    def stage(self, version: str) -> None:
        """Download and validate a newer release into root-owned storage."""
        version_key(version)
        with self._locked():
            current = self._current()
            state = self._state()
            if state["phase"] in {"pending", "activating"}:
                raise InvalidUpdate("A PiDeck update is already pending")
            if version_key(version) <= version_key(current):
                raise InvalidUpdate("Update is not newer than the installed release")
            _remove_interrupted_directories(self.root, ".download-")
            staged = self.root / "staged"
            if staged.exists():
                shutil.rmtree(staged)
            with tempfile.TemporaryDirectory(prefix=".download-", dir=self.root) as temporary:
                directory = Path(temporary)
                for name in _ARTIFACT_LIMITS:
                    _download(version, name, directory / name)
                verified = verify_bundle(
                    directory / "pideck-update.json", directory / "pideck-update.tar", current,
                )
                if verified != version:
                    raise InvalidUpdate("Release tag does not match update version")
                _sync_directory(directory)
                os.rename(directory, staged)
                self._sync_root()
                self._write_state({"phase": "pending", "version": version})

    def activate_at_startup(self) -> None:
        """Activate a staged release or roll back an unconfirmed earlier start."""
        with self._locked():
            state = self._state()
            if state["phase"] == "activating":
                previous = state["previous"]
                self._switch(previous)
                message = "Previous update failed to start and was rolled back"
                if state.get("kind") == "rollback":
                    message = f"Version {state['version']} failed to start; version {previous} was restored"
                self._write_state({"phase": "failed", "message": message})
                return
            if state["phase"] != "pending":
                return
            current = self._current()
            version = state["version"]
            if state.get("kind") == "rollback":
                self._activate_rollback(version, current)
                return
            staged = self.root / "staged"
            try:
                verified = verify_bundle(
                    staged / "pideck-update.json", staged / "pideck-update.tar", current,
                )
                if verified != version:
                    raise InvalidUpdate("Pending release does not match update version")
                releases = self.root / "releases"
                releases.mkdir(exist_ok=True)
                _remove_interrupted_directories(releases, ".extract-")
                destination = releases / version
                if destination.exists():
                    shutil.rmtree(destination)
                with tempfile.TemporaryDirectory(prefix=".extract-", dir=releases) as temporary:
                    unpacked = Path(temporary) / "release"
                    unpack_bundle(staged / "pideck-update.tar", unpacked)
                    (unpacked / "config").mkdir()
                    unpacked.chmod(0o755)
                    _sync_tree(unpacked)
                    os.rename(unpacked, destination)
                    _sync_directory(releases)
                self._write_state({"phase": "activating", "version": version, "previous": current})
                self._switch(version)
            except (OSError, ValueError, InvalidUpdate) as error:
                _LOGGER.exception("Unable to activate PiDeck update")
                self._switch(current)
                self._write_state({"phase": "failed", "message": f"Update activation failed: {error}"})

    def _activate_rollback(self, version: str, current: str) -> None:
        """Switch to the previous release; an unconfirmed start restores ``current``."""
        try:
            if version != self._previous(current):
                raise InvalidUpdate("Previous release is no longer available")
            self._write_state({
                "phase": "activating", "kind": "rollback", "version": version, "previous": current,
            })
            self._switch(version)
        except (OSError, ValueError, InvalidUpdate) as error:
            _LOGGER.exception("Unable to return to the previous PiDeck release")
            self._switch(current)
            self._write_state({"phase": "failed", "message": f"Returning to {version} failed: {error}"})

    def mark_ready(self, version: str) -> None:
        """Confirm the newly activated application reached launcher readiness."""
        with self._locked():
            state = self._state()
            if state["phase"] == "activating":
                if state.get("version") != version or self._current() != version:
                    raise InvalidUpdate("Ready signal does not match the active release")
                self._write_state({"phase": "idle"})
                staged = self.root / "staged"
                if staged.exists():
                    shutil.rmtree(staged)
                    self._sync_root()
