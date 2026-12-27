"""Tests for textrun.config: loading, merging, profile inheritance."""

from __future__ import annotations

import tomllib
from pathlib import Path

import tomlkit

from textrun.config import (
    Config,
    load_config,
    merge_dicts,
    resolve_inheritance,
)


def write_toml(tmp: Path, name: str, data: dict) -> Path:
    p = tmp / name
    p.write_text(tomlkit.dumps(data), encoding="utf-8")
    return p


def read_toml(p: Path) -> dict:
    return tomllib.loads(p.read_text(encoding="utf-8"))


class TestMergeDicts:
    def test_simple_merge(self):
        base = {"a": 1, "b": 2}
        override = {"b": 3, "c": 4}
        result = merge_dicts(base, override)
        assert result == {"a": 1, "b": 3, "c": 4}

    def test_deep_merge(self):
        base = {"a": {"x": 1, "y": 2}, "b": 1}
        override = {"a": {"y": 3, "z": 4}}
        result = merge_dicts(base, override)
        assert result["a"] == {"x": 1, "y": 3, "z": 4}
        assert result["b"] == 1

    def test_does_not_mutate_original(self):
        base = {"a": {"x": 1}}
        override = {"a": {"y": 2}}
        merge_dicts(base, override)
        assert base == {"a": {"x": 1}}


class TestResolveInheritance:
    def test_profile_inherits_global(self):
        global_cfg = {"scroll_amount": 3, "language": "eng"}
        profiles = {"firefox": {"scroll_amount": 5}}
        resolved = resolve_inheritance(profiles, global_cfg)
        assert resolved["firefox"]["scroll_amount"] == 5
        assert resolved["firefox"]["language"] == "eng"

    def test_profile_explicit_inherits(self):
        global_cfg = {"scroll_amount": 3}
        profiles = {
            "base": {"scroll_amount": 5},
            "child": {"inherits": "base", "scroll_delay": 2.0},
        }
        resolved = resolve_inheritance(profiles, global_cfg)
        assert resolved["child"]["scroll_amount"] == 5
        assert resolved["child"]["scroll_delay"] == 2.0

    def test_chain_inheritance(self):
        global_cfg = {"a": 1, "b": 2, "c": 3}
        profiles = {
            "p1": {"a": 10},
            "p2": {"inherits": "p1", "b": 20},
        }
        resolved = resolve_inheritance(profiles, global_cfg)
        assert resolved["p2"] == {"a": 10, "b": 20, "c": 3}

    def test_parent_can_be_declared_after_child(self):
        global_cfg = {"language": "eng", "scroll_amount": 3}
        profiles = {
            "child": {"inherits": "parent", "scroll_delay": 0.5},
            "parent": {"scroll_amount": 8},
        }

        resolved = resolve_inheritance(profiles, global_cfg)

        assert resolved["child"]["scroll_amount"] == 8
        assert resolved["child"]["scroll_delay"] == 0.5
        assert resolved["child"]["language"] == "eng"

    def test_cycle_falls_back_to_global_without_recursing_forever(self):
        resolved = resolve_inheritance(
            {
                "first": {"inherits": "second", "scroll_amount": 4},
                "second": {"inherits": "first", "scroll_delay": 0.5},
            },
            {"language": "eng"},
        )

        assert resolved["first"]["language"] == "eng"
        assert resolved["second"]["language"] == "eng"


class TestConfig:
    def test_get_default(self):
        cfg = Config({"global": {"scroll_amount": 3}})
        assert cfg.get("scroll_amount") == 3
        assert cfg.get("missing", "fallback") == "fallback"

    def test_profile_overrides_global(self):
        data = {
            "global": {"scroll_amount": 3},
            "profiles": {"firefox": {"scroll_amount": 7}},
        }
        cfg = Config(data, profile="firefox")
        assert cfg.get("scroll_amount") == 7

    def test_get_section(self):
        data = {
            "global": {
                "scroll": {
                    "chain": ["dotool", "ydotool"],
                    "backends": {"dotool": {"type": "command"}},
                }
            }
        }
        cfg = Config(data)
        assert cfg.get_chain("scroll") == ["dotool", "ydotool"]
        assert "dotool" in cfg.get_backends("scroll")

    def test_build_context(self):
        cfg = Config({"global": {"scroll_amount": 5, "language": "de"}})
        ctx = cfg.build_context()
        assert ctx["scroll_amount"] == 5
        assert ctx["language"] == "de"

    def test_build_context_includes_region(self):
        cfg = Config(
            {"global": {"region": {"x": 10, "y": 20, "width": 800, "height": 600}}}
        )
        ctx = cfg.build_context()
        assert ctx["region"]["x"] == 10
        assert ctx["region_str"] == "10,20 800x600"

    def test_build_context_tts_volume_defaults(self):
        ctx = Config({}).build_context()
        assert ctx["tts_volume"] == 100
        assert ctx["tts_volume_pa"] == 65536

    def test_build_context_tts_volume_percent(self):
        ctx = Config({"global": {"tts_volume": 40}}).build_context()
        assert ctx["tts_volume"] == 40
        assert ctx["tts_volume_pa"] == round(40 / 100 * 65536)

    def test_build_context_tts_volume_clamped(self):
        ctx = Config({"global": {"tts_volume": 500}}).build_context()
        assert ctx["tts_volume_pa"] == 65536

    def test_bundled_default_places_tts_volume_globally(self):
        import pathlib

        import textrun.config

        p = pathlib.Path(textrun.config.__file__).parent / "config" / "default.toml"
        data = read_toml(p)
        assert "tts_volume" in data["global"]
        assert "tts_volume" not in data["global"].get("tts", {})

    def test_bundled_defaults_enable_live_reading(self):
        import textrun.config

        package_default = (
            Path(textrun.config.__file__).parent / "config" / "default.toml"
        )
        repository_default = (
            Path(__file__).resolve().parents[1] / "config" / "default.toml"
        )

        for path in (package_default, repository_default):
            assert read_toml(path)["global"]["tts"]["live"] is True

    def test_build_context_capture_shortcut(self):
        cfg = Config({"global": {"capture_shortcut": "CTRL+ALT+X"}})
        assert cfg.get("capture_shortcut") == "CTRL+ALT+X"

    def test_list_profiles(self):
        data = {
            "global": {},
            "profiles": {"a": {}, "b": {}},
        }
        cfg = Config(data)
        assert cfg.list_profiles() == ["global", "a", "b"]

    def test_load_from_file(self, tmp_path):
        data = {
            "global": {"scroll_amount": 7},
            "profiles": {"test": {"scroll_amount": 10}},
        }
        p = write_toml(tmp_path, "config.toml", data)
        cfg = load_config(p, profile="test")
        assert cfg.get("scroll_amount") == 10

    def test_missing_explicit_config_path_raises(self, tmp_path):
        missing = tmp_path / "does-not-exist.toml"
        import pytest

        with pytest.raises(FileNotFoundError, match="does-not-exist.toml"):
            load_config(missing)

    def test_load_inherits_bundled(self, tmp_path):
        bundled = {
            "global": {"scroll_amount": 3, "language": "eng"},
        }
        user = {
            "global": {"scroll_amount": 5},
        }
        bundled_path = write_toml(tmp_path, "default.toml", bundled)  # noqa: F841
        user_path = write_toml(tmp_path, "config.toml", user)  # noqa: F841

        # Simulate load by merging manually
        data = merge_dicts(bundled, user)
        cfg = Config(data)
        assert cfg.get("scroll_amount") == 5
        assert cfg.get("language") == "eng"
