"""Optional XDG autostart entry.

The entry is only created or removed from the user's autostart checkbox. If
it is already enabled and the app folder has been moved, ``refresh()`` updates
the entry's path to the app's current location when the app next starts.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

DESKTOP_FILE_NAME = "power-extensions.desktop"

# Characters that are safe to leave unquoted in a .desktop Exec= value.
_SAFE_EXEC_CHARS = set(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_./-+,:=@"
)


def _quote_exec_arg(arg: str) -> str:
    """Quote one Exec argument according to the freedesktop .desktop rules."""
    if arg and all(ch in _SAFE_EXEC_CHARS for ch in arg):
        return arg
    escaped = (
        arg.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("`", "\\`")
        .replace("$", "\\$")
    )
    return f'"{escaped}"'


def launcher_path() -> Path:
    """Absolute path of the project's executable launcher script."""
    return Path(__file__).resolve().parent.parent / "power-extensions.py"


def launcher_command() -> str:
    """Command line used by the autostart entry to start the tray app."""
    return f"{_quote_exec_arg(sys.executable)} {_quote_exec_arg(str(launcher_path()))}"


def autostart_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME")
    config_home = Path(base).expanduser() if base else Path.home() / ".config"
    return config_home / "autostart"


def autostart_path() -> Path:
    return autostart_dir() / DESKTOP_FILE_NAME


def desktop_entry(command: str | None = None) -> str:
    """Contents of the autostart .desktop file."""
    exec_line = command if command is not None else launcher_command()
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=Power Profile Extensions\n"
        "Comment=Choose which Cinnamon extensions stay on per power profile\n"
        f"Exec={exec_line}\n"
        "Icon=power-profile-balanced-symbolic\n"
        "Terminal=false\n"
        "NoDisplay=true\n"
        "X-GNOME-Autostart-enabled=true\n"
        "X-GNOME-Autostart-Delay=5\n"
    )


def _is_enabled_text(text: str) -> bool:
    disabled = False
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if line.startswith("Hidden="):
            disabled = line.split("=", 1)[1].strip().lower() == "true"
        elif line.startswith("X-GNOME-Autostart-enabled="):
            disabled = line.split("=", 1)[1].strip().lower() == "false"
    return not disabled


def _exec_from_text(text: str) -> str | None:
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if line.startswith("Exec="):
            return line.split("=", 1)[1].strip()
    return None


def is_enabled(path: Path | str | None = None) -> bool:
    """Whether the autostart entry exists and is not marked disabled."""
    file_path = Path(path) if path is not None else autostart_path()
    try:
        text = file_path.read_text(encoding="utf-8")
    except OSError:
        return False
    return _is_enabled_text(text)


def entry_command(path: Path | str | None = None) -> str | None:
    """The Exec= command of the existing autostart entry, if readable."""
    file_path = Path(path) if path is not None else autostart_path()
    try:
        text = file_path.read_text(encoding="utf-8")
    except OSError:
        return None
    return _exec_from_text(text)


def is_current(
    path: Path | str | None = None, command: str | None = None
) -> bool:
    """Whether the enabled autostart entry launches this app's current location."""
    file_path = Path(path) if path is not None else autostart_path()
    try:
        text = file_path.read_text(encoding="utf-8")
    except OSError:
        return False
    if not _is_enabled_text(text):
        return False
    wanted = command if command is not None else launcher_command()
    return _exec_from_text(text) == wanted.strip()


def refresh(path: Path | str | None = None, command: str | None = None) -> bool:
    """Point an existing enabled autostart entry at the app's current location.

    If the bundle folder was moved, the entry created earlier still names the
    old path. Starting the app from the new location calls this and rewrites
    the entry so subsequent logins launch the app where it now lives. Missing
    or disabled entries are left untouched. Returns True if the file was
    rewritten.
    """
    file_path = Path(path) if path is not None else autostart_path()
    wanted = command if command is not None else launcher_command()
    try:
        text = file_path.read_text(encoding="utf-8")
    except OSError:
        return False
    if not _is_enabled_text(text):
        return False
    if _exec_from_text(text) == wanted.strip():
        return False

    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_text(desktop_entry(wanted), encoding="utf-8")
    return True


def set_enabled(
    enabled: bool,
    path: Path | str | None = None,
    command: str | None = None,
) -> None:
    """Create or remove the autostart entry.

    This touches ``~/.config/autostart`` and is only ever called from the
    user's "Start automatically at login" checkbox.
    """
    file_path = Path(path) if path is not None else autostart_path()
    if enabled:
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_text(desktop_entry(command), encoding="utf-8")
    else:
        try:
            file_path.unlink()
        except FileNotFoundError:
            pass
