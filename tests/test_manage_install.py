"""Tests for scripts/manage_install.py desktop integration (app list + desktop shortcut).

Uses the same importlib loader convention as test_doctor_vulkan.py so the
script's functions are tested without executing its __main__ path.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
MANAGE_INSTALL_PATH = SCRIPTS_DIR / "manage_install.py"


def _load_manage_install():
    spec = importlib.util.spec_from_file_location("rhetoric_manage_install", MANAGE_INSTALL_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def manage(tmp_path: Path, monkeypatch):
    module = _load_manage_install()
    # Force Linux behavior and a fake home so nothing touches the real user.
    # Redirect $HOME too: desktop_dir() resolves "$HOME/..." via expandvars,
    # which reads the environment rather than Path.home().
    monkeypatch.setattr(module, "is_linux", lambda: True)
    monkeypatch.setattr(module, "is_windows", lambda: False)
    # managed_launcher_path() lives in rhetoric.platform_support and reads
    # is_windows() in ITS OWN namespace, so forcing the platform only on the
    # manage_install module left the launcher following the real platform —
    # on Windows this "Linux" fixture still produced rhetoric.cmd (hosted
    # windows suite, 2026-11-09). Patch the predicates where the launcher
    # decision is made as well (the test_platform_support.py pattern).
    from rhetoric import platform_support

    monkeypatch.setattr(platform_support, "is_linux", lambda: True)
    monkeypatch.setattr(platform_support, "is_windows", lambda: False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path))
    monkeypatch.setattr(module.shutil, "which", lambda _name: None)  # no update-desktop-database
    return module


def test_managed_engine_install_respects_doctor_cloudpickle_pin(manage, monkeypatch):
    commands = []
    monkeypatch.setattr(manage, "run_command", lambda args, **kwargs: commands.append(args))
    manage.install_dependencies(Path(sys.executable), pytorch_runtime="cpu")
    engine = next(args for args in commands if "librosa==0.11.0" in args)
    assert "cloudpickle==3.1.2" in engine


def test_desktop_file_path_uses_xdg_data_home(manage, tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    assert manage.desktop_file_path() == tmp_path / "xdg" / "applications" / "rhetoric.desktop"


def test_installed_product_entrypoint_uses_rhetoric_names(manage, tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    assert manage.managed_launcher_path().name == "rhetoric"
    assert manage.desktop_file_path().name == "rhetoric.desktop"
    assert "Name=Rhetoric" in manage.desktop_entry_contents()


def test_desktop_dir_honors_user_dirs(manage, tmp_path, monkeypatch) -> None:
    config = tmp_path / ".config"
    config.mkdir()
    (config / "user-dirs.dirs").write_text('XDG_DESKTOP_DIR="$HOME/My Desktop"\n', encoding="utf-8")
    assert manage.desktop_dir() == tmp_path / "My Desktop"


def test_desktop_dir_falls_back_to_home_desktop(manage, tmp_path) -> None:
    assert manage.desktop_dir() == tmp_path / "Desktop"


def test_desktop_shortcut_path_sits_on_desktop(manage, tmp_path) -> None:
    assert manage.desktop_shortcut_path() == tmp_path / "Desktop" / "rhetoric.desktop"


def test_desktop_entry_contents_uses_absolute_launcher(manage) -> None:
    contents = manage.desktop_entry_contents()
    launcher = str(manage.managed_launcher_path())
    # The freedesktop Exec key requires double-quote quoting for arguments.
    assert f'Exec="{launcher}" gui' in contents
    assert manage.LINUX_DESKTOP_MARKER in contents
    assert "Trusted=true" not in contents  # applications-menu copy is not trusted


def test_desktop_entry_contents_trusted_variant_for_shortcut(manage) -> None:
    contents = manage.desktop_entry_contents(trusted=True)
    assert "Trusted=true" in contents
    assert manage.LINUX_DESKTOP_MARKER in contents


def test_install_desktop_launcher_writes_entry_and_shortcut(manage, tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path))

    manage.install_desktop_launcher()

    entry = tmp_path / "xdg" / "applications" / "rhetoric.desktop"
    shortcut = tmp_path / "Desktop" / "rhetoric.desktop"
    assert entry.exists()
    assert shortcut.exists()
    assert manage.LINUX_DESKTOP_MARKER in entry.read_text(encoding="utf-8")
    assert (tmp_path / "xdg" / "applications" / "rhetoric.desktop").is_file()
    assert (tmp_path / "Desktop" / "rhetoric.desktop").is_file()
    shortcut_text = shortcut.read_text(encoding="utf-8")
    assert "Trusted=true" in shortcut_text
    assert manage.LINUX_DESKTOP_MARKER in shortcut_text
    # Shortcut must be executable for GNOME to launch it. POSIX-only check:
    # Windows st_mode carries no exec bits even after chmod(0o755).
    if sys.platform != "win32":
        assert shortcut.stat().st_mode & 0o111


def test_mark_desktop_shortcut_trusted_runs_gio_when_available(manage, tmp_path, monkeypatch) -> None:
    """GNOME trust is granted via gio metadata::trusted when gio exists; a
    missing gio is a silent no-op, never a failure."""
    shortcut = tmp_path / "Desktop" / "rhetoric.desktop"
    shortcut.parent.mkdir(parents=True, exist_ok=True)
    shortcut.write_text(manage.desktop_entry_contents(trusted=True), encoding="utf-8")
    calls: list[list[str]] = []

    monkeypatch.setattr(manage.shutil, "which", lambda _name: "/usr/bin/gio")
    monkeypatch.setattr(manage.subprocess, "run", lambda args, **kwargs: calls.append(list(args)))

    manage.mark_desktop_shortcut_trusted(shortcut)

    assert calls == [["gio", "set", str(shortcut), "metadata::trusted", "true"]]

    # gio absent: no attempt, no error.
    calls.clear()
    monkeypatch.setattr(manage.shutil, "which", lambda _name: None)
    manage.mark_desktop_shortcut_trusted(shortcut)
    assert calls == []


def test_install_desktop_launcher_is_windows_only_start_menu(manage, tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(manage, "is_linux", lambda: False)
    monkeypatch.setattr(manage, "is_windows", lambda: True)
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path))
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))

    manage.install_desktop_launcher()

    launcher = tmp_path / "appdata" / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Rhetoric.cmd"
    assert launcher.exists()
    assert (launcher.parent / "Rhetoric.cmd").is_file()
    assert "rhetoric" in launcher.read_text(encoding="utf-8")
    assert not (tmp_path / "Desktop").exists()  # no desktop shortcut on Windows


def test_pytorch_runtime_policy_selects_cpu_or_cuda(manage, monkeypatch) -> None:
    monkeypatch.setattr(manage, "_suitable_nvidia_hardware_present", lambda: False)
    assert manage.resolve_pytorch_runtime("cpu") == ("CPU", manage.PYTORCH_CPU_INDEX_URL)
    assert manage.resolve_pytorch_runtime("auto") == ("CPU", manage.PYTORCH_CPU_INDEX_URL)

    monkeypatch.setattr(manage, "_suitable_nvidia_hardware_present", lambda: True)
    assert manage.resolve_pytorch_runtime("auto") == (manage.CUDA_WHEEL_PYTHON, manage.PYTORCH_CUDA_INDEX_URL)
    assert manage.resolve_pytorch_runtime("cuda") == (manage.CUDA_WHEEL_PYTHON, manage.PYTORCH_CUDA_INDEX_URL)


def test_pytorch_runtime_policy_rejects_unknown_value(manage) -> None:
    with pytest.raises(ValueError, match="auto, cpu, cuda"):
        manage.resolve_pytorch_runtime("rocm")


def test_uninstall_removes_managed_desktop_files(manage, tmp_path, monkeypatch) -> None:
    """Uninstall removes both the app-list entry and the desktop shortcut
    (and only files carrying Rhetoric's marker)."""
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path))
    monkeypatch.setattr(manage.shutil, "rmtree", lambda _path: None)  # never delete the real venv

    # Create the managed files plus an unrelated desktop file that must stay.
    entry = tmp_path / "xdg" / "applications" / "rhetoric.desktop"
    shortcut = tmp_path / "Desktop" / "rhetoric.desktop"
    entry.parent.mkdir(parents=True, exist_ok=True)
    shortcut.parent.mkdir(parents=True, exist_ok=True)
    entry.write_text(manage.desktop_entry_contents(), encoding="utf-8")
    shortcut.write_text(manage.desktop_entry_contents(trusted=True), encoding="utf-8")
    unrelated = tmp_path / "Desktop" / "user-notes.txt"
    unrelated.write_text("not a launcher", encoding="utf-8")

    manage.uninstall()

    assert not entry.exists()
    assert not shortcut.exists()
    assert not (tmp_path / "xdg" / "applications" / "rhetoric.desktop").exists()
    assert not (tmp_path / "Desktop" / "rhetoric.desktop").exists()
    assert unrelated.exists()  # unmanaged files are left alone


def test_update_rebuilds_desktop_launchers(manage, tmp_path, monkeypatch) -> None:
    """Update must refresh the desktop/start-menu entries, not just the CLI
    wrappers: an install made under the old product name otherwise keeps its
    stale desktop entries forever, because update was the documented refresh
    path and it never called install_desktop_launcher()."""
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    repo = tmp_path / "repo"
    (repo / ".venv").mkdir(parents=True)
    monkeypatch.setattr(manage, "REPO_ROOT", repo)
    monkeypatch.setattr(manage, "ensure_venv", lambda: repo / ".venv" / "bin" / "python")
    monkeypatch.setattr(manage, "install_dependencies", lambda *a, **k: None)
    monkeypatch.setattr(manage, "install_managed_wrapper", lambda: repo / ".venv" / "bin" / "rhetoric")

    assert manage.update(skip_doctor=True) == 0

    entry = tmp_path / "xdg" / "applications" / "rhetoric.desktop"
    assert entry.is_file()
    assert "Name=Rhetoric" in entry.read_text(encoding="utf-8")
    assert (tmp_path / "xdg" / "applications" / "rhetoric.desktop").is_file()
    assert (tmp_path / "Desktop" / "rhetoric.desktop").is_file()
    assert (tmp_path / "Desktop" / "rhetoric.desktop").is_file()


def test_update_forwards_offline_bundle_to_full_install(manage, tmp_path, monkeypatch) -> None:
    """A no-venv `update --offline-bundle X` must fall back to a full install
    that still uses the bundle.

    Without this, an offline machine running `update --offline-bundle` (no venv
    yet) would silently fall back to a networked install instead of failing or
    using the local wheels/models it was handed.
    """
    monkeypatch.setattr(manage, "REPO_ROOT", tmp_path)  # no .venv in here
    recorded: dict = {}

    def _fake_install(**kwargs):
        recorded.update(kwargs)
        return 0

    monkeypatch.setattr(manage, "install", _fake_install)
    bundle = tmp_path / "bundle"
    assert manage.update(offline_bundle=bundle) == 0
    assert recorded.get("offline_bundle") == bundle
