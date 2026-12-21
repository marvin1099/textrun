"""Configuration loading with profile inheritance and placeholder resolution."""

from __future__ import annotations

import logging
import os
import shutil
import sys
from copy import deepcopy
from pathlib import Path
from typing import Any

import tomlkit

logger = logging.getLogger(__name__)

CONFIG_APP_DIR = "textrun"
CONFIG_FILENAME = "config.toml"
BUNDLED_DEFAULTS = "default.toml"


def detect_profile() -> str:
    """Detect the appropriate profile based on the session type and platform."""
    if sys.platform == "darwin" or sys.platform == "win32":
        return "mac-win"
    if os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland":
        return "wayland"
    if os.environ.get("XDG_SESSION_TYPE", "").lower() == "x11":
        return "x11"
    return "global"


def get_config_dir() -> Path:
    """Return the XDG config directory for textrun."""
    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg:
        return Path(xdg) / CONFIG_APP_DIR
    return Path.home() / ".config" / CONFIG_APP_DIR


def get_config_file() -> Path:
    """Return the path to the user config file."""
    return get_config_dir() / CONFIG_FILENAME


def get_bundled_default_path() -> Path:
    """Return path to the bundled default.toml (inside the package)."""
    return Path(__file__).parent / "config" / BUNDLED_DEFAULTS


def load_toml(path: Path) -> dict[str, Any]:
    """Load a TOML file, preserving comments and formatting.

    tomlkit containers are dict/list subclasses, so the rest of the
    codebase can treat the result as plain data.
    """
    logger.debug("Loading config: %s", path)
    return tomlkit.loads(path.read_text(encoding="utf-8"))


def _to_plain(value: Any) -> Any:
    """Convert tomlkit containers to plain Python types (recursively).

    Deepcopy breaks on tomlkit containers, so dicts/lists are rebuilt
    manually; scalar items (str/int subclasses) copy safely.
    """
    if isinstance(value, dict):
        return {key: _to_plain(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_to_plain(item) for item in value]
    return deepcopy(value)


def merge_dicts(base: dict, override: dict) -> dict:
    """Deep merge override into base. Override values win."""
    result = _to_plain(base)
    for key, value in override.items():
        if key in result and isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = merge_dicts(result[key], value)
        else:
            result[key] = _to_plain(value)
    return result


def trim_profile(data: dict[str, Any], profile_name: str) -> dict[str, Any]:
    """Remove sections and settings from a profile that match its parent.

    Only keeps values that actually differ from the inherited parent,
    so the config file stays clean. Also strips empty dicts/lists/strings.
    """
    profiles = data.get("profiles", {})
    global_cfg = data.get("global", {})
    profile = profiles.get(profile_name, {})

    parent_name = profile.get("inherits", "global")
    if parent_name == "global":
        parent = global_cfg
    else:
        resolved = resolve_inheritance(profiles, global_cfg)
        parent = resolved.get(parent_name, global_cfg)

    trimmed: dict[str, Any] = {}
    for key, value in profile.items():
        if key == "inherits":
            trimmed[key] = value
            continue
        parent_value = parent.get(key)
        if isinstance(value, dict) and isinstance(parent_value, dict):
            # For section dicts (backends etc), compare chains
            if "chain" in value and "chain" in parent_value:
                if value["chain"] != parent_value["chain"]:
                    trimmed[key] = value
            elif value != parent_value:
                trimmed[key] = value
        elif value != parent_value:
            trimmed[key] = value

    return _trim_empty(trimmed)


def _trim_empty(obj: Any) -> Any:
    """Recursively remove empty dicts, empty lists, and empty strings."""
    if isinstance(obj, dict):
        result = {}
        for k, v in obj.items():
            cleaned = _trim_empty(v)
            if (
                cleaned is not None
                and cleaned != {}
                and cleaned != []
                and cleaned != ""
            ):
                result[k] = cleaned
        return result if result else None
    if isinstance(obj, list):
        result = [_trim_empty(item) for item in obj]
        result = [
            item for item in result if item is not None and item != {} and item != []
        ]
        return result if result else None
    return obj


def resolve_inheritance(
    profiles: dict[str, dict[str, Any]], global_cfg: dict[str, Any]
) -> dict[str, dict[str, Any]]:
    """Resolve profile inheritance. Each profile inherits from 'global' by default,
    or from the 'inherits' field if specified.

    Parent order in the TOML file is irrelevant. Missing parents and cycles
    are reported and fall back to global defaults.
    """
    resolved: dict[str, dict[str, Any]] = {}
    resolving: set[str] = set()

    def resolve(name: str) -> dict[str, Any]:
        if name in resolved:
            return resolved[name]
        if name in resolving:
            logger.warning(
                "Profile inheritance cycle detected at '%s', falling back to global",
                name,
            )
            return _to_plain(global_cfg)
        profile = profiles.get(name, {})
        resolving.add(name)
        parent_name = profile.get("inherits", "global")
        if parent_name == "global":
            parent = global_cfg
        elif parent_name in profiles:
            parent = resolve(parent_name)
        else:
            parent = global_cfg
            logger.warning(
                "Profile '%s' inherits from missing profile '%s', "
                "falling back to global",
                name,
                parent_name,
            )
        merged = merge_dicts(parent, profile)
        merged.pop("inherits", None)
        resolving.remove(name)
        resolved[name] = merged
        return merged

    for name in profiles:
        resolve(name)
    return resolved


class Config:
    """Main configuration object."""

    def __init__(self, data: dict[str, Any], profile: str = "global"):
        self._data = data
        self._profile = profile
        self._profile_data = self._resolve_profile(profile)

    def _resolve_profile(self, profile_name: str) -> dict[str, Any]:
        """Get the merged config for a specific profile."""
        global_cfg = self._data.get("global", {})
        profiles = self._data.get("profiles", {})
        resolved = resolve_inheritance(profiles, global_cfg)
        if profile_name == "global":
            return global_cfg
        if profile_name in resolved:
            return resolved[profile_name]
        logger.warning("Profile '%s' not found, using global", profile_name)
        return global_cfg

    @property
    def profile(self) -> str:
        return self._profile

    def get(self, key: str, default: Any = None) -> Any:
        """Get a top-level setting from the active profile."""
        return self._profile_data.get(key, default)

    def get_section(self, section: str) -> dict[str, Any]:
        """Get a section (e.g. 'scroll', 'screenshot') from the active profile."""
        return self._profile_data.get(section, {})

    def get_chain(self, section: str) -> list[str]:
        """Get the backend chain for a section."""
        return self.get_section(section).get("chain", [])

    def get_backends(self, section: str) -> dict[str, dict[str, Any]]:
        """Get all backend definitions for a section."""
        section_cfg = self.get_section(section)
        return section_cfg.get("backends", {})

    def build_context(self, **overrides: Any) -> dict[str, Any]:
        """Build a context dict from global settings + overrides."""
        ctx = {
            "scroll_amount": self.get("scroll_amount", 3),
            "scroll_delay": self.get("scroll_delay", 1.0),
            "max_scroll_attempts": self.get("max_scroll_attempts", 50),
            "language": self.get("language", "eng"),
            "tts_enabled": self.get("tts_enabled", True),
            "command_timeout": self.get("command_timeout", 30),
            "diff_threshold": self.get("diff_threshold", 5),
            "output_dir": self.get("output_dir", "/tmp/textrun"),
            "piper_model": self.get(
                "piper_model",
                "/usr/share/piper-voices/en/en_US/amy/medium/en_US-amy-medium.onnx",
            ),
            "piper_rate": self.get("piper_rate", 22050),
        }
        # TTS volume: percent for ffplay/mpv, linear 0-65536 for paplay
        vol = self.get("tts_volume", 100)
        ctx["tts_volume"] = vol
        ctx["tts_volume_pa"] = max(0, min(65536, round(vol / 100 * 65536)))
        # Include region from profile config if set
        region = self.get("region")
        if region:
            ctx["region"] = region
            ctx["region_str"] = (
                f"{region['x']},{region['y']} {region['width']}x{region['height']}"
            )
        screen_size = self.get("screen_size")
        if screen_size:
            ctx["screen_size"] = screen_size
        monitors = self.get("monitors")
        if monitors:
            ctx["config_monitors"] = monitors
        ctx.update(overrides)
        return ctx

    def list_profiles(self) -> list[str]:
        """List all available profile names."""
        return ["global"] + list(self._data.get("profiles", {}).keys())


def load_config(user_config: Path | None = None, profile: str = "global") -> Config:
    """Load configuration.

    If the user config file does not exist at $XDG_CONFIG_HOME/textrun/config.toml,
    it is created from the bundled defaults. The config is then loaded from that file.
    """
    if user_config is not None:
        if not user_config.is_file():
            raise FileNotFoundError(f"Config file not found: {user_config}")
        config_path = user_config
    else:
        config_path = get_config_file()
        if not config_path.is_file():
            # Create config directory and copy bundled defaults
            bundled = get_bundled_default_path()
            if bundled.is_file():
                config_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(bundled, config_path)
                logger.info("Created default config at %s", config_path)
            else:
                logger.warning(
                    "No bundled defaults found at %s, using empty config", bundled
                )
                config_path.parent.mkdir(parents=True, exist_ok=True)
                config_path.write_text("# textrun config\n[global]\n")
                logger.info("Created empty config at %s", config_path)

    data = load_toml(config_path)
    return Config(data, profile=profile)
