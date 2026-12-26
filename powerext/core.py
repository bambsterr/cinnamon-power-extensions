"""Core logic: extension discovery, rule application and power-profile watching."""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

import gi

gi.require_version("GLib", "2.0")
gi.require_version("Gio", "2.0")

from gi.repository import Gio, GLib  # noqa: E402

from .config import PROFILES, order_profiles  # noqa: E402

log = logging.getLogger("powerext.core")

CINNAMON_SCHEMA = "org.cinnamon"
ENABLED_EXTENSIONS_KEY = "enabled-extensions"

POWER_BUS_NAME = "org.freedesktop.UPower.PowerProfiles"
POWER_OBJECT_PATH = "/org/freedesktop/UPower/PowerProfiles"
POWER_INTERFACE = "org.freedesktop.UPower.PowerProfiles"
PROPERTIES_INTERFACE = "org.freedesktop.DBus.Properties"
DBUS_BUS_NAME = "org.freedesktop.DBus"
DBUS_INTERFACE = "org.freedesktop.DBus"
DBUS_OBJECT_PATH = "/org/freedesktop/DBus"
DBUS_TIMEOUT_MS = 4000


# --------------------------------------------------------------------------
# Extensions on disk
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class Extension:
    uuid: str
    name: str
    description: str
    path: Path


def default_extension_dirs() -> list[Path]:
    """Cinnamon extension directories in precedence order (user first)."""
    data_home = os.environ.get("XDG_DATA_HOME")
    base_home = Path(data_home).expanduser() if data_home else Path.home() / ".local" / "share"
    dirs = [base_home / "cinnamon" / "extensions"]

    data_dirs = os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
    for entry in data_dirs.split(":"):
        if entry:
            dirs.append(Path(entry) / "cinnamon" / "extensions")

    unique: list[Path] = []
    seen: set[Path] = set()
    for directory in dirs:
        if directory not in seen:
            seen.add(directory)
            unique.append(directory)
    return unique


def discover_extensions(search_dirs: Iterable[Path] | None = None) -> list[Extension]:
    """Scan extension directories and return installed extensions by display name.

    When the same UUID exists in several directories, the earlier directory
    wins (so a user-installed copy overrides the system copy).
    """
    directories = list(search_dirs) if search_dirs is not None else default_extension_dirs()
    found: dict[str, Extension] = {}

    for directory in directories:
        try:
            entries = sorted(Path(directory).iterdir(), key=lambda p: p.name)
        except OSError:
            continue

        for entry in entries:
            if not entry.is_dir():
                continue
            metadata_path = entry / "metadata.json"
            try:
                metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                continue
            if not isinstance(metadata, dict):
                continue

            uuid = metadata.get("uuid")
            if not isinstance(uuid, str) or not uuid:
                uuid = entry.name
            if uuid in found:
                continue

            name = metadata.get("name")
            description = metadata.get("description")
            found[uuid] = Extension(
                uuid=uuid,
                name=name if isinstance(name, str) and name else uuid,
                description=description if isinstance(description, str) else "",
                path=entry,
            )

    return sorted(found.values(), key=lambda ext: (ext.name.casefold(), ext.uuid))


# --------------------------------------------------------------------------
# Cinnamon gsettings
# --------------------------------------------------------------------------
def open_cinnamon_settings() -> Gio.Settings:
    """Return the org.cinnamon GSettings object or raise RuntimeError."""
    source = Gio.SettingsSchemaSource.get_default()
    schema = source.lookup(CINNAMON_SCHEMA, True) if source is not None else None
    if (
        schema is None
        or not schema.has_key(ENABLED_EXTENSIONS_KEY)
    ):
        raise RuntimeError(
            f"GSettings schema '{CINNAMON_SCHEMA}' with key "
            f"'{ENABLED_EXTENSIONS_KEY}' is not installed"
        )
    return Gio.Settings.new(CINNAMON_SCHEMA)


def get_enabled_extensions(settings: Gio.Settings) -> list[str]:
    return list(settings.get_strv(ENABLED_EXTENSIONS_KEY))


def compute_enabled_extensions(
    current: Iterable[str],
    selected: Iterable[str],
    installed: Iterable[str],
) -> list[str]:
    """Compute the enabled-extensions list that implements a rule.

    * Installed extensions that are not selected are disabled.
    * Selected extensions that are installed are enabled.
    * Entries in ``current`` that do not belong to any installed extension
      (stale UUIDs, another desktop's entries) are preserved untouched.
    * Existing order is kept where possible so Cinnamon reloads as little
      as possible.
    """
    selected_set = set(selected)
    installed_set = set(installed)

    result: list[str] = []
    seen: set[str] = set()
    for uuid in current:
        if uuid in seen:
            continue
        if uuid in installed_set and uuid not in selected_set:
            continue
        seen.add(uuid)
        result.append(uuid)

    for uuid in selected:
        if uuid in installed_set and uuid not in seen:
            seen.add(uuid)
            result.append(uuid)

    return result


@dataclass
class ApplyResult:
    before: list[str]
    after: list[str]
    enabled: list[str] = field(default_factory=list)
    disabled: list[str] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return self.before != self.after


def apply_selection(
    settings: Gio.Settings,
    selected: Iterable[str],
    installed: Iterable[str],
) -> ApplyResult:
    """Apply a selection to Cinnamon's enabled-extensions setting.

    Writes at most once and only when something actually changes. Raises
    RuntimeError if the write fails.
    """
    before = get_enabled_extensions(settings)
    after = compute_enabled_extensions(before, selected, installed)
    result = ApplyResult(before=before, after=after)

    if before == after:
        return result

    before_set = set(before)
    after_set = set(after)
    result.enabled = [uuid for uuid in after if uuid not in before_set]
    result.disabled = [uuid for uuid in before if uuid not in after_set]

    if not settings.set_strv(ENABLED_EXTENSIONS_KEY, after):
        raise RuntimeError(
            f"Failed to write '{ENABLED_EXTENSIONS_KEY}' in schema '{CINNAMON_SCHEMA}'"
        )
    # Flush pending GSettings/dconf writes so Cinnamon reacts immediately.
    settings.sync()
    return result


# --------------------------------------------------------------------------
# Power profiles via power-profiles-daemon (D-Bus)
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class PowerState:
    profile: str | None
    profiles: tuple[str, ...] = ()


def parse_power_properties(props: dict) -> PowerState:
    """Turn the result of Properties.GetAll into a PowerState."""
    profile = props.get("ActiveProfile")
    if not isinstance(profile, str) or not profile:
        profile = None

    available: list[str] = []
    raw_profiles = props.get("Profiles")
    if isinstance(raw_profiles, (list, tuple)):
        for item in raw_profiles:
            if isinstance(item, dict):
                name = item.get("profile")
                if isinstance(name, str) and name:
                    available.append(name)

    return PowerState(profile=profile, profiles=tuple(order_profiles(available)))


def state_from_props_with_fallback(props: dict) -> PowerState:
    """Like parse_power_properties but always exposes the three standard profiles."""
    state = parse_power_properties(props)
    profiles = state.profiles or tuple(PROFILES)
    return PowerState(profile=state.profile, profiles=profiles)


def is_profile_change(previous: str | None, current: str | None) -> bool:
    """True only for a real transition between two known power profiles.

    The first known profile (for example when the app starts, or when the
    service comes back after being unavailable) is a baseline, not a change.
    """
    return previous is not None and current is not None and current != previous


def read_power_state(bus: Gio.DBusConnection) -> PowerState:
    """Query power-profiles-daemon for the active profile and available profiles."""
    reply = bus.call_sync(
        POWER_BUS_NAME,
        POWER_OBJECT_PATH,
        PROPERTIES_INTERFACE,
        "GetAll",
        GLib.Variant("(s)", (POWER_INTERFACE,)),
        GLib.VariantType.new("(a{sv})"),
        Gio.DBusCallFlags.NONE,
        DBUS_TIMEOUT_MS,
        None,
    )
    props = reply.unpack()[0]
    if not isinstance(props, dict):
        raise RuntimeError("Unexpected reply from power-profiles-daemon")
    return state_from_props_with_fallback(props)


class PowerProfileWatcher:
    """Watches power-profiles-daemon and reports state changes.

    ``on_change`` is called once with the initial state (possibly with
    ``profile=None`` if the service is unavailable) and afterwards whenever
    the active profile, the available profiles, or service availability
    changes. A periodic poll backs up the D-Bus signals.
    """

    def __init__(self, bus: Gio.DBusConnection | None, on_change, poll_interval: int = 5):
        self._bus = bus
        self._on_change = on_change
        self._poll_interval = poll_interval
        self._subscriptions: list[int] = []
        self._poll_source: int | None = None
        self._state: PowerState | None = None
        self._stopped = False

    @property
    def state(self) -> PowerState | None:
        return self._state

    def start(self) -> None:
        if self._bus is None:
            self._update(PowerState(profile=None, profiles=tuple(PROFILES)))
            return

        try:
            self._subscriptions.append(
                self._bus.signal_subscribe(
                    POWER_BUS_NAME,
                    PROPERTIES_INTERFACE,
                    "PropertiesChanged",
                    POWER_OBJECT_PATH,
                    None,
                    Gio.DBusSignalFlags.NONE,
                    self._on_dbus_signal,
                )
            )
            self._subscriptions.append(
                self._bus.signal_subscribe(
                    DBUS_BUS_NAME,
                    DBUS_INTERFACE,
                    "NameOwnerChanged",
                    DBUS_OBJECT_PATH,
                    POWER_BUS_NAME,
                    Gio.DBusSignalFlags.NONE,
                    self._on_dbus_signal,
                )
            )
        except GLib.Error:
            log.exception("Could not subscribe to D-Bus signals; falling back to polling")

        self._update(self._read_safe())
        self._poll_source = GLib.timeout_add_seconds(self._poll_interval, self._on_poll)

    def stop(self) -> None:
        self._stopped = True
        if self._poll_source is not None:
            GLib.source_remove(self._poll_source)
            self._poll_source = None
        if self._bus is not None:
            for subscription in self._subscriptions:
                try:
                    self._bus.signal_unsubscribe(subscription)
                except GLib.Error:
                    pass
        self._subscriptions.clear()

    def _read_safe(self) -> PowerState:
        if self._bus is None:
            return PowerState(profile=None, profiles=tuple(PROFILES))
        try:
            return read_power_state(self._bus)
        except (GLib.Error, RuntimeError) as exc:
            log.debug("Power-profiles-daemon unavailable: %s", exc)
            return PowerState(profile=None, profiles=tuple(PROFILES))

    def _update(self, new_state: PowerState) -> None:
        if self._stopped or new_state == self._state:
            return
        self._state = new_state
        try:
            self._on_change(new_state)
        except Exception:
            # Never let an exception escape into the GLib main loop.
            log.exception("Error while handling power-profile change")

    def _on_poll(self) -> bool:
        self._update(self._read_safe())
        return True

    def _on_dbus_signal(self, *_args) -> None:
        # Any relevant signal just triggers a fresh read of the state; this
        # keeps signal parsing trivial and robust.
        self._update(self._read_safe())
