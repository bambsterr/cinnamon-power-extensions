"""Persistent configuration for Power Profile Extensions.

The configuration lives in ``config.json`` inside the project directory
(unless the ``POWER_EXT_CONFIG`` environment variable points elsewhere).
A profile that has no rule is "unmanaged": the app leaves Cinnamon's
enabled-extension list untouched whenever that profile is active.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Iterable

# Canonical order in which power profiles are shown.
PROFILES = ("power-saver", "balanced", "performance")

PROFILE_LABELS = {
    "power-saver": "Power Saver",
    "balanced": "Balanced",
    "performance": "Performance",
}

PROFILE_ICONS = {
    "power-saver": "power-profile-power-saver-symbolic",
    "balanced": "power-profile-balanced-symbolic",
    "performance": "power-profile-performance-symbolic",
}

FALLBACK_PROFILE_ICON = "preferences-system-symbolic"

CONFIG_VERSION = 1


class ConfigError(Exception):
    """Raised when an existing configuration file cannot be understood."""


def profile_label(profile: str) -> str:
    """Human-readable name for a power-profile identifier."""
    if profile in PROFILE_LABELS:
        return PROFILE_LABELS[profile]
    return profile.replace("-", " ").replace("_", " ").title()


def profile_icon(profile: str | None) -> str:
    """Icon name for a power profile (with a safe fallback)."""
    return PROFILE_ICONS.get(profile or "", FALLBACK_PROFILE_ICON)


def order_profiles(profiles: Iterable[str]) -> list[str]:
    """Return available profiles in canonical order, extras last."""
    available = list(dict.fromkeys(p for p in profiles if p))
    ordered = [p for p in PROFILES if p in available]
    ordered.extend(sorted(p for p in available if p not in PROFILES))
    return ordered


def default_config_path() -> Path:
    """Path of the project-local configuration file."""
    override = os.environ.get("POWER_EXT_CONFIG")
    if override:
        return Path(override).expanduser()
    return Path(__file__).resolve().parent.parent / "config.json"


def _normalise_uuids(uuids: Iterable[str]) -> list[str]:
    """Deduplicate UUIDs while preserving order, dropping non-strings."""
    result: list[str] = []
    seen: set[str] = set()
    for uuid in uuids:
        if not isinstance(uuid, str) or not uuid or uuid in seen:
            continue
        seen.add(uuid)
        result.append(uuid)
    return result


class Config:
    """In-memory configuration with atomic JSON persistence.

    ``rules`` maps a power-profile name to the explicit list of extension
    UUIDs that should be enabled for that profile. A missing key means the
    profile is unmanaged (extensions are left alone for that profile).
    """

    def __init__(
        self,
        path: Path | str,
        rules: dict[str, list[str]] | None = None,
        hide_tray_icon: bool = False,
    ):
        self.path = Path(path)
        self.hide_tray_icon = bool(hide_tray_icon)
        self._rules: dict[str, list[str]] = {}
        if rules:
            for profile, uuids in rules.items():
                self._rules[str(profile)] = _normalise_uuids(uuids)

    @classmethod
    def load(cls, path: Path | str | None = None) -> "Config":
        """Load configuration from disk; a missing file yields an empty config."""
        config_path = Path(path) if path is not None else default_config_path()
        try:
            text = config_path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return cls(config_path)

        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ConfigError(
                f"{config_path} is not valid JSON: {exc.msg} (line {exc.lineno})"
            ) from exc

        if not isinstance(data, dict):
            raise ConfigError(f"{config_path}: top-level value must be an object")

        raw_rules = data.get("profiles", {})
        if raw_rules is None:
            raw_rules = {}
        if not isinstance(raw_rules, dict):
            raise ConfigError(f"{config_path}: 'profiles' must be an object")

        hide_raw = data.get("hide_tray_icon", False)
        if not isinstance(hide_raw, bool):
            raise ConfigError(
                f"{config_path}: 'hide_tray_icon' must be true or false"
            )

        rules: dict[str, list[str]] = {}
        for profile, uuids in raw_rules.items():
            if not isinstance(uuids, list) or not all(
                isinstance(u, str) for u in uuids
            ):
                raise ConfigError(
                    f"{config_path}: rule for '{profile}' must be a list of UUIDs"
                )
            rules[str(profile)] = uuids

        return cls(config_path, rules, hide_tray_icon=hide_raw)

    # ------------------------------------------------------------------ rules
    @property
    def rules(self) -> dict[str, list[str]]:
        return {profile: list(uuids) for profile, uuids in self._rules.items()}

    def rule_for(self, profile: str) -> list[str] | None:
        """Return a copy of the rule for ``profile``, or None if unmanaged."""
        rule = self._rules.get(profile)
        return list(rule) if rule is not None else None

    def is_managed(self, profile: str) -> bool:
        return profile in self._rules

    def set_rule(self, profile: str, uuids: Iterable[str]) -> None:
        self._rules[profile] = _normalise_uuids(uuids)

    def clear_rule(self, profile: str) -> bool:
        """Remove a profile's rule; returns True if one existed."""
        return self._rules.pop(profile, None) is not None

    # --------------------------------------------------------------- disk I/O
    def to_json(self) -> str:
        data = {
            "version": CONFIG_VERSION,
            "profiles": {profile: list(uuids) for profile, uuids in self._rules.items()},
            "hide_tray_icon": self.hide_tray_icon,
        }
        return json.dumps(data, indent=2) + "\n"

    def save(self) -> None:
        """Atomically write the configuration, creating parent directories."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{self.path.name}.", suffix=".tmp", dir=str(self.path.parent)
        )
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(self.to_json())
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, self.path)
        except BaseException:
            try:
                tmp_path.unlink()
            except OSError:
                pass
            raise
