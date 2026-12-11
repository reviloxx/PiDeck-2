# -*- coding: utf-8 -*-
"""Temporary HDMI stereo for YouTube/trailers via PiDeck audio modes."""

from __future__ import annotations

import json
import os
import subprocess
import time

import xbmc

HDMI_MODE_BIN = os.path.expanduser("~/.local/bin/pideck-hdmi-mode")
# Match plugin URLs and resolved CDN/stream URLs (GetItem often flips to googlevideo).
YOUTUBE_MARKERS = (
    "plugin.video.youtube",
    "plugin://plugin.video.youtube",
    "googlevideo.com",
    "youtube.com/",
    "youtu.be/",
    "youtube-nocookie.com/",
)
# Library "Play trailer" keeps Player.GetItem.file on the movie path; titles still say trailer.
_TRAILER_TITLE_MARKERS = (
    "trailer",
    "teaser",
    "trailers",
    "offizieller trailer",
    "offizieller teaser",
    "kinothailer",
    "kinotrailer",
)
_TITLE_LABELS = (
    "Player.Title",
    "Player.DisplayTitle",
    "VideoPlayer.Title",
    "ListItem.Title",
    "ListItem.Label",
)
_INFO_LABELS = (
    "Player.Filenameandpath",
    "Player.File",
    "ListItem.FileNameAndPath",
    "ListItem.FilenameAndPath",
    "ListItem.Path",
    "ListItem.FolderPath",
    "Container.FolderPath",
    "Container.PluginName",
) + _TITLE_LABELS
# ~10s of post-OnPlay polling; trailers often resolve the real path after AV start.
_PENDING_CHECKS = 200
_SERVICE_VERSION = "1.5.3"
# Ignore early buffering; then abort if playback time stops advancing.
_STALL_GRACE_S = 20.0
_STALL_ABORT_S = 5.0
# Keep HDMI stereo after a trailer so the next trailer does not open Fixed 5.1
# on surround and wedge Pulse (race with profile switch).
_RESTORE_HOLD_MS = 120000
_RESTORE_QUICK_MS = 400


def _log(msg: str, level=xbmc.LOGINFO) -> None:
    xbmc.log(f"[trailer-audio] {msg}", level)


def _env() -> dict:
    env = os.environ.copy()
    env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
    env.setdefault("HOME", os.path.expanduser("~"))
    env["LC_ALL"] = "C"
    pythonpath = "/usr/lib/pideck/current/python"
    if os.path.isdir(pythonpath):
        existing = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = pythonpath if not existing else f"{pythonpath}:{existing}"
    return env


def _set_hdmi_mode(mode: str) -> str:
    try:
        out = subprocess.check_output(
            [HDMI_MODE_BIN, mode],
            env=_env(),
            stderr=subprocess.STDOUT,
            text=True,
            timeout=20,
        )
        sink = (out or "").strip().splitlines()[-1] if out.strip() else ""
        _log(f"hdmi mode {mode} → sink={sink}")
        return sink
    except subprocess.CalledProcessError as exc:
        out = (exc.output or "").strip()
        sink = out.splitlines()[-1] if out else ""
        _log(f"hdmi mode {mode} failed rc={exc.returncode} out={out!r}", xbmc.LOGERROR)
        return sink
    except Exception as exc:  # noqa: BLE001
        _log(f"hdmi mode {mode} failed: {exc}", xbmc.LOGERROR)
        return ""


def _is_youtube_path(path) -> bool:
    if path is None:
        return False
    if not isinstance(path, str):
        path = str(path)
    path = path.lower()
    return any(marker in path for marker in YOUTUBE_MARKERS)


def _is_trailer_title(text) -> bool:
    if text is None:
        return False
    if not isinstance(text, str):
        text = str(text)
    lowered = text.lower()
    return any(marker in lowered for marker in _TRAILER_TITLE_MARKERS)


def _jsonrpc(method: str, params=None):
    payload = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params is not None:
        payload["params"] = params
    try:
        return json.loads(xbmc.executeJSONRPC(json.dumps(payload)))
    except Exception as exc:  # noqa: BLE001
        _log(f"JSON-RPC {method} failed: {exc}", xbmc.LOGERROR)
        return {}


def _playing_file() -> str:
    players = _jsonrpc("Player.GetActivePlayers").get("result") or []
    for player in players:
        pid = player.get("playerid")
        if pid is None:
            continue
        item = (
            (
                _jsonrpc(
                    "Player.GetItem",
                    {"playerid": pid, "properties": ["file"]},
                ).get("result")
                or {}
            ).get("item")
            or {}
        )
        path = item.get("file")
        if isinstance(path, str) and path:
            return path
    label = xbmc.getInfoLabel("Player.Filenameandpath") or xbmc.getInfoLabel("Player.File") or ""
    return label if isinstance(label, str) else str(label)


def _candidate_paths(hint_path: str = "") -> list[str]:
    """Collect every path/label that might identify a YouTube trailer play."""
    found: list[str] = []
    seen: set[str] = set()

    def add(value) -> None:
        if not isinstance(value, str):
            if value is None:
                return
            value = str(value)
        text = value.strip()
        if not text:
            return
        key = text.lower()
        if key in seen:
            return
        seen.add(key)
        found.append(text)

    add(hint_path)
    add(_playing_file())
    for label in _INFO_LABELS:
        try:
            add(xbmc.getInfoLabel(label))
        except Exception:  # noqa: BLE001
            continue
    return found


def _path_from_notify_data(data) -> str:
    if data is None or isinstance(data, (int, float)):
        return ""
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except Exception:  # noqa: BLE001
            return data if _is_youtube_path(data) else ""
    if not isinstance(data, dict):
        return ""
    item = data.get("item") or {}
    if not isinstance(item, dict):
        return ""
    for key in ("file", "path", "id"):
        value = item.get(key)
        if isinstance(value, str) and value:
            return value
    return ""


def _is_preferred_sink(sink: str) -> bool:
    """True when restore landed on surround remap, surround HDMI, or stereo HDMI."""
    name = (sink or "").lower()
    if not name or name == "auto_null" or name.endswith(".monitor"):
        return False
    if name == "pideck.surround51":
        return True
    if "hdmi-surround" in name and "stereo" not in name:
        return True
    return "hdmi-stereo" in name and "surround" not in name


def _is_stereo_sink(sink: str) -> bool:
    name = (sink or "").lower()
    return "hdmi-stereo" in name and "surround" not in name


def _current_default_sink() -> str:
    try:
        out = subprocess.check_output(
            ["pactl", "get-default-sink"],
            env=_env(),
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=3,
        )
        return (out or "").strip()
    except Exception:  # noqa: BLE001
        return ""


class TrailerAudioService(xbmc.Monitor):
    def __init__(self):
        super().__init__()
        self._trailer_active = False
        self._pending_checks = 0
        self._restore_after = 0.0  # monotonic deadline; 0 = none
        self._play_poll = 0
        self._play_started_at = 0.0
        self._last_player_time = -1.0
        self._stall_since = 0.0
        self._needs_ae_reopen = False
        self._restore_mode = self._detect_restore_mode()

    @staticmethod
    def _detect_restore_mode() -> str:
        """Use restore when the helper advertises it; otherwise surround."""
        try:
            completed = subprocess.run(
                [HDMI_MODE_BIN],
                env=_env(),
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
        except Exception:  # noqa: BLE001
            return "surround"
        blob = f"{completed.stdout or ''}{completed.stderr or ''}".lower()
        return "restore" if "restore" in blob else "surround"

    def _reopen_audio(self) -> None:
        """Force Kodi ActiveAE off the old surround sink after a Pulse profile switch."""
        suspend = getattr(xbmc, "audioSuspend", None)
        resume = getattr(xbmc, "audioResume", None)
        if callable(suspend) and callable(resume):
            try:
                suspend()
                xbmc.sleep(250)
                resume()
                _log("reopened audio via audioSuspend/Resume")
                return
            except Exception as exc:  # noqa: BLE001
                _log(f"audioSuspend/Resume failed: {exc}", xbmc.LOGWARNING)
        players = _jsonrpc("Player.GetActivePlayers").get("result") or []
        for player in players:
            pid = player.get("playerid")
            if pid is None:
                continue
            _jsonrpc("Player.PlayPause", {"playerid": pid, "play": False})
            xbmc.sleep(250)
            _jsonrpc("Player.PlayPause", {"playerid": pid, "play": True})
            _log(f"reopened audio via PlayPause on player {pid}")
            return
        _log("no active player to reopen audio on", xbmc.LOGWARNING)

    def _enter_stereo(self, path: str) -> None:
        # Cancel any deferred surround restore — next trailer must stay on stereo.
        self._restore_after = 0.0
        if self._trailer_active and _is_stereo_sink(_current_default_sink()):
            _log(f"stay on trailer stereo ({path})")
            self._play_started_at = time.monotonic()
            self._last_player_time = -1.0
            self._stall_since = 0.0
            self._needs_ae_reopen = False
            return
        if self._trailer_active:
            _log(f"trailer flag set but sink not stereo; re-applying ({path})", xbmc.LOGWARNING)

        already_stereo = _is_stereo_sink(_current_default_sink())
        _log(f"YouTube/trailer start ({path}) → stereo")
        sink = _set_hdmi_mode("stereo")
        if not _is_stereo_sink(sink):
            _log(f"stereo switch incomplete ({sink!r}); retrying", xbmc.LOGWARNING)
            xbmc.sleep(400)
            sink = _set_hdmi_mode("stereo")
        self._trailer_active = True
        self._pending_checks = 0
        self._play_started_at = time.monotonic()
        self._last_player_time = -1.0
        self._stall_since = 0.0
        switched = _is_stereo_sink(sink) and not already_stereo
        self._needs_ae_reopen = switched
        # If Kodi already opened Fixed 5.1 on surround, reopen AE on the new sink.
        if switched and xbmc.Player().isPlaying():
            self._reopen_audio()
            self._needs_ae_reopen = False

    def _abort_broken_playback(self, reason: str) -> None:
        _log(f"abort broken trailer ({reason})", xbmc.LOGWARNING)
        try:
            xbmc.Player().stop()
        except Exception as exc:  # noqa: BLE001
            _log(f"Player.stop failed: {exc}", xbmc.LOGERROR)
        try:
            xbmc.executebuiltin(
                "Notification(PiDeck,Trailer playback failed — stream blocked,5000)"
            )
        except Exception:  # noqa: BLE001
            pass
        self._schedule_restore(reason, delay_ms=_RESTORE_QUICK_MS)

    def _check_stall(self) -> None:
        if not self._trailer_active or self._restore_after > 0:
            return
        player = xbmc.Player()
        if not player.isPlaying():
            self._stall_since = 0.0
            return
        if time.monotonic() - self._play_started_at < _STALL_GRACE_S:
            return
        try:
            current = float(player.getTime())
        except Exception:  # noqa: BLE001
            return
        if current > self._last_player_time + 0.05:
            self._last_player_time = current
            self._stall_since = 0.0
            return
        if self._stall_since <= 0:
            self._stall_since = time.monotonic()
            return
        if time.monotonic() - self._stall_since >= _STALL_ABORT_S:
            self._abort_broken_playback("stalled")

    def _schedule_restore(self, reason: str, delay_ms: int | None = None) -> None:
        if not self._trailer_active and self._restore_after <= 0:
            return
        if delay_ms is None:
            delay_ms = (
                _RESTORE_QUICK_MS
                if reason in {"non-youtube", "stalled", "shutdown"}
                else _RESTORE_HOLD_MS
            )
        # Keep trailer_active true until restore succeeds so we don't miss it.
        self._trailer_active = True
        self._restore_after = time.monotonic() + (delay_ms / 1000.0)
        self._pending_checks = 0
        _log(f"schedule restore after {reason} in {delay_ms}ms")

    def _restore_now(self, reason: str) -> None:
        _log(f"restore now ({reason}) → preferred mode ({self._restore_mode})")
        for _ in range(10):
            if not xbmc.Player().isPlaying():
                break
            xbmc.sleep(100)
        xbmc.sleep(300)
        sink = _set_hdmi_mode(self._restore_mode)
        if not _is_preferred_sink(sink):
            _log(f"restore incomplete ({sink!r}); retrying", xbmc.LOGWARNING)
            for attempt in range(1, 6):
                xbmc.sleep(300 * attempt)
                sink = _set_hdmi_mode(self._restore_mode)
                if _is_preferred_sink(sink):
                    break
            if not _is_preferred_sink(sink):
                _log(f"restore FAILED sink={sink!r}", xbmc.LOGERROR)
                self._restore_after = time.monotonic() + 1.0
                return
        self._trailer_active = False
        self._restore_after = 0.0
        self._pending_checks = 0
        _log(f"restore ok → {sink}")

    def _evaluate_playing(self, hint_path: str = "") -> None:
        paths = _candidate_paths(hint_path)
        youtube_path = next((path for path in paths if _is_youtube_path(path)), "")
        title = xbmc.getInfoLabel("Player.Title") or xbmc.getInfoLabel("VideoPlayer.Title") or ""
        trailer_label = next((path for path in paths if _is_trailer_title(path)), "")
        if not trailer_label and _is_trailer_title(title):
            trailer_label = title
        if youtube_path:
            self._enter_stereo(youtube_path)
            return
        # Library "Play trailer": GetItem.file stays on the movie; the title still says trailer.
        if trailer_label:
            self._enter_stereo(trailer_label)
            return
        if not self._trailer_active:
            return
        # Feature playback (or any non-YouTube file) must leave stereo immediately.
        concrete = next((path for path in paths if path), "")
        if concrete and not _is_youtube_path(concrete):
            self._schedule_restore("non-youtube", delay_ms=_RESTORE_QUICK_MS)

    def onNotification(self, sender, method, data):  # noqa: N802
        method = method or ""
        try:
            if method.endswith("Player.OnPlay") or method == "Player.OnPlay":
                # Cancel deferred restore immediately so back-to-back trailers
                # never flip HDMI to surround between plays.
                self._restore_after = 0.0
                hint = _path_from_notify_data(data)
                self._pending_checks = _PENDING_CHECKS
                _log(f"OnPlay sender={sender!r} hint={hint!r}")
                self._evaluate_playing(hint)
            elif method.endswith("Player.OnAVStart") or method == "Player.OnAVStart":
                hint = _path_from_notify_data(data)
                if self._pending_checks < 40:
                    self._pending_checks = 40
                _log(f"OnAVStart hint={hint!r}")
                self._evaluate_playing(hint)
                # AV start is when ActiveAE locks the sink — reopen if we just switched.
                if self._trailer_active and xbmc.Player().isPlaying():
                    if not _is_stereo_sink(_current_default_sink()):
                        sink = _set_hdmi_mode("stereo")
                        if _is_stereo_sink(sink):
                            self._reopen_audio()
                            self._needs_ae_reopen = False
                    elif self._needs_ae_reopen:
                        self._reopen_audio()
                        self._needs_ae_reopen = False
            elif (
                method.endswith("Player.OnStop")
                or method == "Player.OnStop"
                or method.endswith("Player.OnQuit")
                or method == "Player.OnQuit"
            ):
                if self._trailer_active:
                    self._schedule_restore("stop")
        except Exception as exc:  # noqa: BLE001
            _log(f"onNotification error: {exc}", xbmc.LOGERROR)

    def run(self) -> None:
        _log(f"service started v{_SERVICE_VERSION} restore_mode={self._restore_mode}")
        sink = _set_hdmi_mode(self._restore_mode)
        if not _is_preferred_sink(sink):
            _log(f"startup restore incomplete ({sink!r})", xbmc.LOGWARNING)
        while not self.abortRequested():
            try:
                if self._pending_checks > 0:
                    self._evaluate_playing()
                    self._pending_checks -= 1
                # Safety net: some YouTube entry points skip usable OnPlay paths.
                self._play_poll += 1
                if (
                    not self._trailer_active
                    and self._pending_checks <= 0
                    and self._play_poll % 10 == 0
                    and xbmc.Player().isPlaying()
                ):
                    self._evaluate_playing()
                if self._trailer_active and self._play_poll % 10 == 0:
                    self._check_stall()
                if self._restore_after > 0 and time.monotonic() >= self._restore_after:
                    self._restore_now("scheduled")
                elif self._trailer_active and self._restore_after <= 0 and not xbmc.Player().isPlaying():
                    self._schedule_restore("idle")
            except Exception as exc:  # noqa: BLE001
                _log(f"loop error: {exc}", xbmc.LOGERROR)
            if self.waitForAbort(0.05):
                break
        # Never block Kodi's shutdown path on Pulse retries — DRM/GBM quit already
        # races LanguageInvokers; a long restore here leaves the VT frozen.
        if self._trailer_active or self._restore_after > 0:
            _log("shutdown restore (best-effort, no retries)")
            try:
                _set_hdmi_mode(self._restore_mode)
            except Exception as exc:  # noqa: BLE001
                _log(f"shutdown restore failed: {exc}", xbmc.LOGWARNING)
            self._trailer_active = False
            self._restore_after = 0.0
        _log("service stopped")


if __name__ == "__main__":
    TrailerAudioService().run()
