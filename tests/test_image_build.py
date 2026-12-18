"""Tests for the Raspberry Pi image build inputs and session scripts."""

import hashlib
import json
import lzma
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest
import yaml

from image import build as image_build
from image.flash import imager_command
from image.imager_repo import write_repository
from pideck.infrastructure.config.catalog import load_catalog
from pideck.infrastructure.config.parser import YamlConfigurationParser
from pideck.infrastructure.theme.loader import FileThemeRepository

ROOT = Path(__file__).resolve().parents[1]
STAGE = ROOT / "image" / "stage-pideck"
FILES = STAGE / "00-pideck" / "files"


def test_github_image_workflow_has_valid_shell_and_artifact_inputs() -> None:
    """Keep the manual ARM64 build and downloadable image bundle wired together."""
    workflow = yaml.load(
        (ROOT / ".github" / "workflows" / "raspberry-pi-image.yml").read_text(),
        Loader=yaml.BaseLoader,
    )
    assert "workflow_dispatch" in workflow["on"]
    assert workflow["on"]["push"]["tags"] == ["image-v*"]
    job = workflow["jobs"]["build"]
    assert job["runs-on"] == "ubuntu-24.04-arm"
    steps = {step["name"]: step for step in job["steps"]}
    assert 'image/build.py --work-dir "$RUNNER_TEMP/pideck-build"' in steps["Build image"]["run"]
    assert '${GITHUB_REF_NAME#image-}' in steps["Build image"]["run"]
    assert "source-manifest.json" in steps["Prepare downloadable files"]["run"]
    assert "image/imager_repo.py" in steps["Prepare downloadable files"]["run"]
    assert "image/flash.py" in steps["Prepare downloadable files"]["run"]
    upload = steps["Upload image and manifests"]["with"]
    assert upload["path"] == "${{ runner.temp }}/pideck-build/pi-gen/deploy/"
    assert upload["if-no-files-found"] == "error"
    for step in job["steps"]:
        if "run" in step:
            subprocess.run(["bash", "-n"], input=step["run"], text=True, check=True)


@pytest.mark.parametrize(("ref_type", "ref_name", "release_tag"), [
    ("tag", "image-v0.3.0", "v0.3.0"),
    ("tag", "v0.3.0", "v0.3.0"),
    ("branch", "main", None),
])
def test_image_workflow_selects_correct_release_tag(
    tmp_path: Path, ref_type: str, ref_name: str, release_tag: str | None,
) -> None:
    """Image tags build the matching release; branch builds remain development images."""
    workflow = yaml.load(
        (ROOT / ".github/workflows/raspberry-pi-image.yml").read_text(),
        Loader=yaml.BaseLoader,
    )
    script = next(step["run"] for step in workflow["jobs"]["build"]["steps"] if step["name"] == "Build image")
    commands = tmp_path / "commands"
    commands.mkdir()
    sudo = commands / "sudo"
    sudo.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$RUNNER_TEMP/arguments"\n')
    sudo.chmod(0o755)
    subprocess.run(
        ["bash", "-c", script], check=True,
        env={**os.environ, "PATH": f"{commands}:{os.environ['PATH']}", "RUNNER_TEMP": str(tmp_path),
             "GITHUB_REF_TYPE": ref_type, "GITHUB_REF_NAME": ref_name},
    )
    arguments = (tmp_path / "arguments").read_text().splitlines()
    if release_tag is None:
        assert "--release-tag" not in arguments
    else:
        assert arguments[-2:] == ["--release-tag", release_tag]


def test_github_artifact_preparation_keeps_image_usable(tmp_path: Path) -> None:
    """The workflow bundles the checksum and a generator usable after relocation."""
    workflow = yaml.load(
        (ROOT / ".github" / "workflows" / "raspberry-pi-image.yml").read_text(),
        Loader=yaml.BaseLoader,
    )
    steps = workflow["jobs"]["build"]["steps"]
    prepare = next(step["run"] for step in steps if step["name"] == "Prepare downloadable files")
    work = tmp_path / "pideck-build"
    deploy = work / "pi-gen" / "deploy"
    deploy.mkdir(parents=True)
    image = deploy / "pideck.img.xz"
    image.write_bytes(lzma.compress(b"disk image"))
    (deploy / "SHA256SUMS").write_text(f"{hashlib.sha256(image.read_bytes()).hexdigest()}  {image.name}\n")
    (work / "source-manifest.json").write_text("{}\n")
    commands = tmp_path / "bin"
    commands.mkdir()
    sudo = commands / "sudo"
    sudo.write_text('#!/bin/sh\nexec "$@"\n')
    sudo.chmod(0o755)
    subprocess.run(
        ["bash", "-e", "-c", prepare],
        cwd=ROOT,
        env={**os.environ, "RUNNER_TEMP": str(tmp_path), "PATH": f"{commands}:{os.environ['PATH']}"},
        check=True,
        capture_output=True,
    )

    extracted = tmp_path / "downloaded"
    shutil.copytree(deploy, extracted)
    subprocess.run(["sha256sum", "-c", "SHA256SUMS"], cwd=extracted, check=True)
    subprocess.run(
        [sys.executable, str(extracted / "imager_repo.py"), str(extracted / image.name)],
        check=True,
    )
    entry = json.loads((extracted / "pideck-imager-repository.json").read_text())["os_list"][0]
    assert entry["url"] == (extracted / image.name).as_uri()
    assert (extracted / "source-manifest.json").is_file()


def make_fake_pi_gen(path: Path) -> None:
    """Create the pinned stage paths needed by image preparation."""
    package_dir = path / "stage2" / "01-sys-tweaks"
    package_dir.mkdir(parents=True)
    (package_dir / "00-packages").write_text(
        " ".join(sorted(image_build.EXCLUDED_LITE_PACKAGES)) + " sudo\n"
    )
    (path / "stage2" / "03-accept-mathematica-eula").mkdir()
    (path / "stage2" / "04-cloud-init").mkdir()
    (path / "export-image" / "01-user-rename").mkdir(parents=True)


def test_image_configuration_and_assets(tmp_path: Path) -> None:
    """Image tiles, commands, package names, and asset paths agree."""
    config = YamlConfigurationParser().load(FILES / "pideck.yaml")
    applications = {app.identifier: app for app in config.applications}
    assert list(applications) == ["kodi", "youtube"]
    youtube_args = applications["youtube"].arguments
    assert youtube_args == ("run", "com.ktechpit.red", "--tv")
    assert not config.home.visible_applications or set(config.home.visible_applications) == set(applications)
    assert config.settings.language == "de"
    packages = (STAGE / "00-pideck" / "00-packages-nr").read_text().split()
    assert {"kodi", "kodi-inputstream-adaptive", "libwebm1", "flatpak"} <= set(packages)
    catalog = load_catalog(ROOT / "assets/catalog/applications.yaml")
    youtube = next(item for item in catalog if item.identifier == "youtube")
    assert youtube.application.arguments == ("run", "com.ktechpit.red", "--tv")
    assert "--env=LIBVA_DRIVER_NAME=nvidia" not in youtube.definition_for("arm64").arguments
    assert "--env=LIBVA_DRIVER_NAME=nvidia" in youtube.definition_for("amd64").arguments
    assert not (ROOT / "src/pideck/infrastructure/cec_support").exists()
    assert (FILES / "71-pideck-cec-attach.rules").is_file()
    assert (FILES / "pideck-cec-attach@.service").is_file()
    pi_files = {path.name for path in (STAGE / "00-pideck" / "files").iterdir()}
    assert "pideck-video-profile.sh" not in pi_files
    assert "chromium-pideck" not in pi_files
    assert "nvidia-pideck.conf" not in pi_files
    optional = {
        package for entry in catalog if entry.identifier not in applications
        for package in entry.spec_for("arm64").packages
    }
    assert not optional & set(packages)
    assert {"bluez", "python3-pyside6.qtdbus", "pulseaudio-utils", "cec-utils", "inputattach"} <= set(packages)
    assert {"udisks2", "polkitd", "samba", "wsdd2", "kbd", "sudo", "x11-xkb-utils"} <= set(packages)
    assert (STAGE / "00-pideck" / "files" / "smb.conf").is_file()
    assert (STAGE / "00-pideck" / "files" / "pideck-kodi-drm").is_file()
    assert (STAGE / "00-pideck" / "files" / "pideck-vt-run").is_file()
    assert (STAGE / "00-pideck" / "files" / "pideck-vt-run.sudoers").is_file()
    run_script = (STAGE / "00-pideck" / "01-run.sh").read_text()
    assert "smbd.service" in run_script and "wsdd2.service" in run_script
    assert "pideck-kodi-drm" in run_script and "pideck-vt-run" in run_script
    assert "pideck-vt-focus" not in run_script
    assert "var/lib/pideck/samba" in run_script
    assert "cec" in config.input.enabled_sources

    shutil.copytree(ROOT / "assets", tmp_path / "assets")
    asset_root = tmp_path / "config"
    asset_root.mkdir()
    repository = FileThemeRepository(config.themes, asset_root, config.themes[0])
    theme = repository.get("default")
    assert theme.wallpaper is not None and theme.wallpaper.is_file()
    assert all(icon.is_file() for icon in theme.icons.values())
    assert all((asset_root / app.icon).is_file() for app in applications.values() if app.icon)


def test_prepare_stage_copies_snapshot_and_enables_only_custom_export(tmp_path: Path) -> None:
    """Prepare a separate pi-gen stage without mutating the project checkout."""
    pi_gen = tmp_path / "pi-gen"
    make_fake_pi_gen(pi_gen)

    stage = image_build.prepare_stage(ROOT, pi_gen)
    config = image_build.write_build_config(pi_gen)
    manifest = tmp_path / "source-manifest.json"
    image_build.write_source_manifest(stage, manifest)

    assert (pi_gen / "stage2" / "SKIP_IMAGES").is_file()
    assert (pi_gen / "stage2" / "03-accept-mathematica-eula" / "SKIP").is_file()
    assert (pi_gen / "stage2" / "04-cloud-init" / "SKIP").is_file()
    export_script = pi_gen / "export-image" / "01-user-rename" / "02-run-chroot.sh"
    assert "systemctl enable getty@tty1.service" in export_script.read_text()
    assert "dpkg-query" in export_script.read_text()
    assert (pi_gen / "stage2" / "01-sys-tweaks" / "00-packages").read_text() == "sudo\n"
    assert "KEYBOARD_KEYMAP='de'\n" in config.read_text()
    assert "LOCALE_DEFAULT='de_DE.UTF-8'\n" in config.read_text()
    assert "TIMEZONE_DEFAULT='Europe/Berlin'\n" in config.read_text()
    run_script = (stage / "00-pideck" / "01-run.sh").read_text()
    assert "flatpak install --system --noninteractive --assumeyes flathub com.ktechpit.red" in run_script
    assert (
        "flatpak override --system --nodevice=all --device=dri --device=shm com.ktechpit.red"
        in run_script
    )
    assert 'flatpak config --system --set languages "de;en"' in run_script
    assert "systemctl mask nxserver.service" not in run_script
    assert 'sha256sum -c -' in run_script and "usr/share/kodi/addons" in run_script
    assert "kodi-youtube-addons.env" in run_script
    assert (FILES / "kodi-youtube-addons.env").is_file()
    assert "usr/lib/udev/rules.d/56-steamlink.rules" in run_script
    assert "etc/bluetooth/input.conf" in run_script
    assert "etc/bluetooth/main.conf" in run_script
    for name in (
        "google-chrome.sources", "brave-browser.sources", "moonlight-qt.sources",
        "keyrings/brave-browser.gpg", "keyrings/moonlight-qt.gpg",
    ):
        assert (stage / "00-pideck" / "files" / name).is_file()
    assert "etc/polkit-1/rules.d/50-pideck-udisks.rules" in run_script
    assert "etc/polkit-1/rules.d/51-pideck-timezone.rules" in run_script
    assert "etc/polkit-1/rules.d/53-pideck-ssh.rules" in run_script
    assert "etc/X11/xorg.conf.d/00-pideck-keyboard.conf" in run_script
    assert "etc/X11/xorg.conf.d/99-pideck-vc4.conf" in run_script
    assert os.access(stage / "prerun.sh", os.X_OK)
    assert os.access(stage / "00-pideck" / "01-run.sh", os.X_OK)
    assert (stage / "00-pideck" / "files" / "project" / "src" / "pideck" / "bootstrap.py").is_file()
    metadata = stage / "00-pideck" / "files" / "project" / "src" / "pideck" / "_build_info.json"
    assert json.loads(metadata.read_text())["built_at"]
    assert not list(stage.rglob("__pycache__"))
    assert "stage0 stage1 stage2 stage-pideck" in config.read_text()
    assert "ENABLE_CLOUD_INIT=0" in config.read_text()
    source_manifest = json.loads(manifest.read_text())
    assert source_manifest["pi_gen_commit"] == image_build.PI_GEN_COMMIT
    assert len(source_manifest["imager_repository_generator_sha256"]) == 64
    assert "00-pideck/files/project/src/pideck/bootstrap.py" in source_manifest["files"]


def test_build_rejects_non_native_host_before_creating_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fail safely rather than silently using unsupported cross-architecture emulation."""
    monkeypatch.setattr(image_build.platform, "machine", lambda: "x86_64")
    work = tmp_path / "work"

    with pytest.raises(RuntimeError, match="native ARM64"):
        image_build.build(work)
    assert not work.exists()


def test_build_rejects_spaces_before_creating_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reject paths pi-gen cannot handle without touching them."""
    monkeypatch.setattr(image_build.platform, "machine", lambda: "aarch64")
    monkeypatch.setattr(image_build.platform, "system", lambda: "Linux")
    monkeypatch.setattr(image_build.os, "geteuid", lambda: 0)
    work = tmp_path / "space in path"

    with pytest.raises(ValueError, match="whitespace"):
        image_build.build(work)
    assert not work.exists()


def test_build_stages_inputs_and_checksums_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exercise build orchestration with a fake pi-gen, without running a build."""
    monkeypatch.setattr(image_build.platform, "machine", lambda: "aarch64")
    monkeypatch.setattr(image_build.platform, "system", lambda: "Linux")
    monkeypatch.setattr(image_build.os, "geteuid", lambda: 0)
    commands: list[list[str]] = []

    def run(
        command: list[str],
        *,
        check: bool,
        env: dict[str, str],
        cwd: Path | None = None,
    ) -> subprocess.CompletedProcess[str]:
        commands.append(command)
        assert check
        assert env["HOME"] == str(tmp_path / "build")
        assert env["TMPDIR"] == "/tmp"
        assert "WORK_DIR" not in env
        assert "DEPLOY_DIR" not in env
        if command[:2] == ["git", "clone"]:
            make_fake_pi_gen(Path(command[-1]))
        elif command[0] == "./build.sh":
            assert cwd is not None
            deploy = cwd / "deploy"
            deploy.mkdir()
            (deploy / "test-pideck.img.xz").write_bytes(lzma.compress(b"test image"))
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(image_build.subprocess, "run", run)
    image = image_build.build(tmp_path / "build")

    assert image.name == "test-pideck.img.xz"
    digest = hashlib.sha256(image.read_bytes()).hexdigest()
    assert (image.parent / "SHA256SUMS").read_text() == f"{digest}  {image.name}\n"
    repo = json.loads((image.parent / "pideck-imager-repository.json").read_text())
    assert repo["os_list"][0]["extract_sha256"] == hashlib.sha256(b"test image").hexdigest()
    assert repo["os_list"][0]["init_format"] == "systemd"
    assert (tmp_path / "build" / "source-manifest.json").is_file()
    assert image_build.PI_GEN_COMMIT in commands[1]


def test_imager_repository_tracks_relocated_image(tmp_path: Path) -> None:
    """Generate accurate customization metadata, including a safe local URL."""
    image = tmp_path / "image with spaces.img.xz"
    image.write_bytes(lzma.compress(b"disk contents"))

    entry = json.loads(write_repository(image).read_text())["os_list"][0]

    assert entry["url"] == image.as_uri()
    assert entry["extract_size"] == len(b"disk contents")
    assert entry["extract_sha256"] == hashlib.sha256(b"disk contents").hexdigest()
    assert entry["image_download_size"] == image.stat().st_size
    assert entry["devices"] == ["pi5"]
    assert entry["init_format"] == "systemd"
    assert entry["architecture"] == "armv8"


def test_imager_repository_rejects_empty_image(tmp_path: Path) -> None:
    """Do not generate success-shaped metadata for an empty disk image."""
    image = tmp_path / "empty.img.xz"
    image.write_bytes(lzma.compress(b""))

    with pytest.raises(ValueError, match="empty"):
        write_repository(image)
    assert not (tmp_path / "pideck-imager-repository.json").exists()


def test_flash_cli_skips_verify_unless_requested(tmp_path: Path) -> None:
    """CLI flashing disables post-write verify by default."""
    image = tmp_path / "pideck.img.xz"
    image.write_bytes(b"xz")
    assert imager_command(image, "/dev/sdX", verify=False) == [
        "rpi-imager", "--cli", "--disable-verify", str(image), "/dev/sdX",
    ]
    assert imager_command(image, "/dev/sdX", verify=True) == [
        "rpi-imager", "--cli", str(image), "/dev/sdX",
    ]


def stub_downloads(commands: Path) -> None:
    """Skip the pinned Kodi add-on downloads; a slow mirror must not fail the tests."""
    for name in ("curl", "sha256sum", "bsdtar"):
        stub = commands / name
        stub.write_text("#!/bin/sh\nexit 0\n")
        stub.chmod(0o755)


def test_stage_installs_files_into_rootfs(tmp_path: Path) -> None:
    """The host-side stage installs the source, assets and session files."""
    pi_gen = tmp_path / "pi-gen"
    make_fake_pi_gen(pi_gen)
    stage = image_build.prepare_stage(ROOT, pi_gen) / "00-pideck"
    rootfs = tmp_path / "rootfs"
    rootfs.mkdir()
    (rootfs / "boot/firmware").mkdir(parents=True)
    (rootfs / "boot/firmware/cmdline.txt").write_text("console=tty1 root=PARTUUID=example\n")
    (rootfs / "boot/firmware/config.txt").write_text("# PiDeck test config\n")
    commands = tmp_path / "bin"
    commands.mkdir()
    stub = commands / "on_chroot"
    stub.write_text("#!/bin/sh\ncat > \"$CHROOT_COMMANDS\"\n")
    stub.chmod(0o755)
    stub_downloads(commands)
    env = {
        **os.environ,
        "ROOTFS_DIR": str(rootfs),
        "CHROOT_COMMANDS": str(tmp_path / "chroot-commands"),
        "PATH": f"{commands}:{os.environ['PATH']}",
    }

    subprocess.run(["bash", "01-run.sh"], cwd=stage, env=env, check=True)

    assert (rootfs / "usr/lib/pideck/python/pideck/bootstrap.py").is_file()
    assert (rootfs / "usr/share/pideck/assets/icons/kodi.svg").is_file()
    assert (rootfs / "usr/share/pideck/config/pideck.yaml").is_file()
    assert (rootfs / "etc/udev/rules.d/70-pideck-cec.rules").read_text() == (
        FILES / "70-pideck-cec.rules"
    ).read_text()
    assert (rootfs / "etc/udev/rules.d/71-pideck-cec-attach.rules").read_text() == (
        FILES / "71-pideck-cec-attach.rules"
    ).read_text()
    assert (rootfs / "etc/systemd/system/pideck-cec-attach@.service").read_text() == (
        FILES / "pideck-cec-attach@.service"
    ).read_text()
    assert (rootfs / "usr/share/pideck/cec_support/71-pideck-cec-attach.rules").is_file()
    assert (rootfs / "usr/share/pideck/cec_support/pideck-cec-attach@.service").is_file()
    assert not (ROOT / "src/pideck/infrastructure/cec_support").exists()
    assert not (rootfs / "usr/lib/pideck/python/pideck/infrastructure/cec_support").exists()
    assert (rootfs / "usr/share/pideck/config/window-modes.yaml").read_text() == (
        FILES / "window-modes.yaml"
    ).read_text()
    assert (rootfs / "usr/share/pideck/openbox/rc.xml").read_text() == (
        FILES / "openbox/rc.xml"
    ).read_text()
    assert os.access(rootfs / "usr/lib/pideck/pideck-session", os.X_OK)
    picom = (rootfs / "usr/lib/pideck/picom.conf").read_text()
    assert 'backend = "xrender"' in picom
    assert "vsync = false" in picom
    assert "unredir-if-possible = false" in picom
    xsession = (rootfs / "usr/lib/pideck/pideck-xsession").read_text()
    assert "select_picom_config" in xsession
    assert "picom-nvidia.conf" not in xsession
    assert "/usr/lib/pideck/picom.conf" in xsession
    assert "MESA_GLSL_VERSION_OVERRIDE=330" in xsession
    assert "openbox-rc.xml" in xsession
    assert 'name="Frame"' not in (rootfs / "usr/share/pideck/openbox/rc.xml").read_text()
    assert (rootfs / "etc/systemd/system/getty@tty1.service.d/pideck.conf").is_file()
    assert (rootfs / "etc/systemd/system/userconfig.service.d/pideck.conf").is_file()
    getty = (FILES / "getty-override.conf").read_text()
    assert "After=userconfig.service" in getty
    assert "Type=simple" in getty
    assert "After=pideck-updater.service" not in getty
    chroot_commands = (tmp_path / "chroot-commands").read_text()
    assert "systemctl enable NetworkManager" in chroot_commands
    assert "systemctl mask NetworkManager-wait-online.service" in chroot_commands
    assert "systemctl mask plymouth-start.service" in chroot_commands
    assert "plymouth-set-default-theme" not in chroot_commands
    assert (rootfs / "boot/firmware/cmdline.txt").read_text() == (
        "console=tty1 root=PARTUUID=example quiet loglevel=3 systemd.show_status=false\n"
    )
    config_txt = (rootfs / "boot/firmware/config.txt").read_text()
    assert "dtoverlay=dwc2,dr_mode=host" in config_txt
    assert "usb_max_current_enable=1" in config_txt
    assert "disable_splash=1" in config_txt
    assert (rootfs / "etc/X11/xorg.conf.d/99-pideck-vc4.conf").read_text() == (
        FILES / "99-pideck-vc4.conf"
    ).read_text()
    assert not (rootfs / "usr/share/plymouth/themes/pideck").exists()
    assert not (FILES / "pideck.plymouth").exists()
    assert not (FILES / "pideck.script").exists()
    assert (rootfs / "usr/lib/pideck-updater/python/pideck/infrastructure/image_update_daemon.py").is_file()
    assert (rootfs / "etc/systemd/system/pideck-updater.service").is_file()
    assert (rootfs / "etc/systemd/system/pideck-activate.service").is_file()


def test_release_image_installs_versioned_tree_without_a_key(tmp_path: Path) -> None:
    """Release image inputs install an update-enabled tree without a public key."""
    import tomllib

    with (ROOT / "pyproject.toml").open("rb") as stream:
        version = tomllib.load(stream)["project"]["version"]
    pi_gen = tmp_path / "pi-gen"
    make_fake_pi_gen(pi_gen)
    stage = image_build.prepare_stage(ROOT, pi_gen, f"v{version}") / "00-pideck"
    rootfs = tmp_path / "rootfs"
    rootfs.mkdir()
    (rootfs / "boot/firmware").mkdir(parents=True)
    (rootfs / "boot/firmware/cmdline.txt").write_text("console=tty1 root=PARTUUID=example\n")
    (rootfs / "boot/firmware/config.txt").write_text("# PiDeck test config\n")
    commands = tmp_path / "bin"
    commands.mkdir()
    stub = commands / "on_chroot"
    stub.write_text("#!/bin/sh\ncat > /dev/null\n")
    stub.chmod(0o755)
    stub_downloads(commands)
    subprocess.run(
        ["bash", "01-run.sh"], cwd=stage, check=True,
        env={**os.environ, "ROOTFS_DIR": str(rootfs), "PATH": f"{commands}:{os.environ['PATH']}"},
    )
    root = rootfs / "usr/lib/pideck"
    assert os.readlink(root / "current") == f"releases/{version}"
    assert (root / "current/python/pideck/bootstrap.py").is_file()
    assert (root / "current/assets/icons/settings.svg").is_file()
    assert (root / "current/config").is_dir()
    assert not (rootfs / "usr/share/pideck/update-public.pem").exists()


def test_release_image_rejects_mismatched_tag(tmp_path: Path) -> None:
    """A release image cannot claim a different application version."""
    pi_gen = tmp_path / "pi-gen"
    make_fake_pi_gen(pi_gen)
    with pytest.raises(ValueError, match="do not match"):
        image_build.prepare_stage(ROOT, pi_gen, release_tag="v999.0.0")


def test_release_image_requires_clean_matching_tag(tmp_path: Path) -> None:
    """Release image sources must exactly match their tagged checkout."""
    project = tmp_path / "project"
    (project / "src/pideck").mkdir(parents=True)
    (project / "pyproject.toml").write_text('[project]\nversion = "1.0.0"\n')
    (project / "src/pideck/__init__.py").write_text('__version__ = "1.0.0"\n')

    def git(*args: str) -> None:
        subprocess.run(["git", "-C", str(project), *args], check=True, capture_output=True)

    git("init", "-q")
    git("add", "pyproject.toml", "src")
    git("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-q",
        "-m", "Test release\n\nCo-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>")
    git("tag", "v1.0.0")
    image_build._validate_release_checkout(project, "v1.0.0")
    (project / "src/pideck/__init__.py").write_text('__version__ = "1.0.0"\n# modified\n')
    with pytest.raises(ValueError, match="clean tagged checkout"):
        image_build._validate_release_checkout(project, "v1.0.0")


@pytest.mark.parametrize(
    ("script", "shell"),
    [
        (STAGE / "prerun.sh", "bash"),
        (STAGE / "00-pideck" / "01-run.sh", "bash"),
        (ROOT / "image" / "export" / "02-run-chroot.sh", "bash"),
        (FILES / "pideck-getty", "sh"),
        (FILES / "pideck-profile.sh", "sh"),
        (FILES / "pideck-session", "sh"),
        (FILES / "pideck-xsession", "sh"),
    ],
)
def test_session_scripts_have_valid_syntax(script: Path, shell: str) -> None:
    """All image shell scripts parse using their intended shell."""
    subprocess.run([shell, "-n", str(script)], check=True)


def test_session_preserves_configuration_and_stops_after_x_failure(tmp_path: Path) -> None:
    """Initialize configuration once and avoid restarting a failed X session."""
    commands = tmp_path / "bin"
    commands.mkdir()
    for name, body in {
        "dbus-run-session": 'echo "x session failed" >&2; exit 1',
        "sleep": 'printf "sleep %s\\n" "$1"',
    }.items():
        path = commands / name
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)
    template = tmp_path / "template.yaml"
    template.write_text("default\n")
    script = tmp_path / "session"
    script.write_text(
        (FILES / "pideck-session").read_text().replace(
            "/usr/share/pideck/config/pideck.yaml", str(template)
        )
    )
    env = {
        **os.environ,
        "HOME": str(tmp_path),
        "XDG_CONFIG_HOME": str(tmp_path / "config"),
        "PATH": f"{commands}:{os.environ['PATH']}",
    }

    result = subprocess.run(["sh", str(script)], env=env, text=True, capture_output=True, check=True)
    configuration = tmp_path / "config" / "pideck" / "pideck.yaml"
    assert configuration.read_text() == "default\n"
    assert "session failed" in result.stderr
    assert result.stdout.strip() == "sleep infinity"

    configuration.write_text("user changes\n")
    subprocess.run(["sh", str(script)], env=env, capture_output=True, check=True)
    assert configuration.read_text() == "user changes\n"


def test_xsession_reports_window_manager_failure(tmp_path: Path) -> None:
    """Do not start PiDeck without its required X11 window manager."""
    for name, body in {"xset": "exit 0", "wmctrl": "exit 1", "openbox": "exit 1"}.items():
        path = tmp_path / name
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)
    result = subprocess.run(
        ["sh", str(FILES / "pideck-xsession")],
        env={**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}"},
        text=True,
        capture_output=True,
        timeout=5,
    )

    assert result.returncode != 0
    assert "Openbox failed to start" in result.stderr


@pytest.mark.parametrize(
    ("account", "status", "expected"),
    [
        ("alice:x:1000:1000::/home/alice:/bin/bash", "alice P 01/01/2026 0 99999 7 -1", True),
        ("pi:x:1000:1000::/home/pi:/bin/bash", "pi L 01/01/2026 0 99999 7 -1", False),
        ("", "", False),
    ],
)
def test_getty_requires_provisioned_unlocked_user(
    tmp_path: Path, account: str, status: str, expected: bool
) -> None:
    """Autologin follows UID 1000 after rename and refuses a locked account."""
    commands = tmp_path / "bin"
    commands.mkdir()
    for name, body in {
        "getent": 'printf "%s\\n" "$TEST_ACCOUNT"',
        "passwd": 'printf "%s\\n" "$TEST_STATUS"',
        "agetty": 'printf "%s\\n" "$@"',
    }.items():
        path = commands / name
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)
    script = tmp_path / "getty"
    script.write_text((FILES / "pideck-getty").read_text().replace("/sbin/agetty", str(commands / "agetty")))
    result = subprocess.run(
        ["sh", str(script), "tty1"],
        env={
            **os.environ,
            "PATH": f"{commands}:{os.environ['PATH']}",
            "TEST_ACCOUNT": account,
            "TEST_STATUS": status,
            "TERM": "linux",
        },
        text=True,
        capture_output=True,
        check=True,
    )
    arguments = result.stdout.splitlines()
    assert ("--autologin" in arguments) is expected
    if expected:
        assert arguments == [
            "--autologin", "alice", "--skip-login", "--noissue", "--noclear", "tty1", "linux",
        ]
    else:
        assert "requires a user" in result.stderr


def test_untagged_image_is_also_update_enabled(tmp_path: Path) -> None:
    """Development images install the project version as an updatable release."""
    from image.update_bundle import project_version

    pi_gen = tmp_path / "pi-gen"
    make_fake_pi_gen(pi_gen)
    stage = image_build.prepare_stage(ROOT, pi_gen)
    release_file = stage / "00-pideck/files/project/release-version"
    assert release_file.read_text() == project_version(ROOT) + "\n"
