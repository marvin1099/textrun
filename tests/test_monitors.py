"""Tests for textrun.monitors: mixed-DPI geometry math."""

from __future__ import annotations

from textrun.monitors import (
    find_tile_for_screen,
    image_bounds,
    make_monitor,
    normalize_config_monitors,
    region_crop_rect,
    resolve_origins,
    single_from_screen_size,
)


def _pair_mixed_dpi():
    """4K @ 1.5 right of a 1080p @ 1 monitor (logical coords)."""
    left = make_monitor("DP-1", lx=0, ly=0, lw=1920, lh=1080)
    right = make_monitor("DP-2", lx=1920, ly=0, lw=2560, lh=1440, rw=3840, rh=2160)
    return [left, right]


class TestResolveOrigins:
    def test_single_monitor(self):
        mons = [make_monitor(lx=0, ly=0, lw=1920, lh=1080, rw=3840, rh=2160)]
        assert resolve_origins(mons) == [(0, 0)]

    def test_horizontal_pair_anchored_left(self):
        origins = resolve_origins(_pair_mixed_dpi())
        assert origins == [(0, 0), (1920, 0)]

    def test_right_monitor_anchor_is_zero(self):
        # Only the right monitor exists logically offset; no left neighbor
        mons = [make_monitor(lx=1920, ly=0, lw=1920, lh=1080, rw=3840, rh=2160)]
        assert resolve_origins(mons) == [(0, 0)]

    def test_stacked_pair(self):
        top = make_monitor(lx=0, ly=0, lw=2560, lh=1440, rw=3840, rh=2160)
        bottom = make_monitor(lx=0, ly=1440, lw=1920, lh=1080)
        assert resolve_origins([top, bottom]) == [(0, 0), (0, 2160)]

    def test_l_shape_aligned_edges(self):
        # Two on top, one below-left only
        tl = make_monitor(lx=0, ly=0, lw=1920, lh=1080)
        tr = make_monitor(lx=1920, ly=0, lw=2560, lh=1440, rw=3840, rh=2160)
        bl = make_monitor(lx=0, ly=1080, lw=1920, lh=1080)
        assert resolve_origins([tl, tr, bl]) == [(0, 0), (1920, 0), (0, 1080)]

    def test_partial_edge_overlap_resolves_y_only(self):
        # Bottom monitor shares part of the top's bottom edge: y resolves
        # exactly via propagation; x anchors at 0 (leftmost in its band)
        top = make_monitor(lx=0, ly=0, lw=1920, lh=1080, rw=3840, rh=2160)
        bottom = make_monitor(lx=960, ly=1080, lw=1920, lh=1080, rw=3840, rh=2160)
        assert resolve_origins([top, bottom]) == [(0, 0), (0, 2160)]

    def test_negative_origins_monitor_left_of_primary(self):
        left = make_monitor("A", lx=-1920, ly=0, lw=1920, lh=1080)
        right = make_monitor("B", lx=0, ly=0, lw=1920, lh=1080)
        assert resolve_origins([left, right]) == [(0, 0), (1920, 0)]


class TestImageBounds:
    def test_mixed_pair_bounds(self):
        bx, by, w, h = image_bounds(_pair_mixed_dpi())
        assert (bx, by) == (0, 0)
        assert (w, h) == (5760, 2160)


class TestRegionCropRect:
    def test_region_on_left_monitor_identity_scale(self):
        region = {"x": 100, "y": 50, "width": 800, "height": 600}
        rect = region_crop_rect(region, _pair_mixed_dpi())
        assert rect == (100, 50, 800, 600)

    def test_region_on_right_monitor_scaled(self):
        # Logical x is relative to the right monitor's logical origin
        region = {"x": 2020, "y": 100, "width": 1280, "height": 720}
        rect = region_crop_rect(region, _pair_mixed_dpi())
        # real origin 1920 + (2020-1920)*1.5 = 2070
        assert rect == (2070, 150, 1920, 1080)

    def test_region_on_right_monitor_across_desktop_gap(self):
        left, right = _pair_mixed_dpi()
        right["logical_x"] += 100
        region = {"x": 2120, "y": 100, "width": 1280, "height": 720}
        assert region_crop_rect(region, [right, left]) == (2170, 150, 1920, 1080)

    def test_region_spanning_picks_largest_overlap(self):
        # Mostly on the left monitor but touching both
        region = {"x": 1520, "y": 0, "width": 800, "height": 1080}
        rect = region_crop_rect(region, _pair_mixed_dpi())
        assert rect[2] == 800  # unscaled width (left monitor scale 1)

    def test_clamped_to_image(self):
        region = {"x": -500, "y": -500, "width": 400, "height": 400}
        rect = region_crop_rect(region, _pair_mixed_dpi())
        assert rect[:2] == (0, 0)


class TestSingleFromScreenSize:
    def test_full_dict(self):
        info = {
            "logical_x": -1080,
            "logical_y": 0,
            "logical_width": 3000,
            "logical_height": 1080,
            "real_width": 3840,
            "real_height": 1200,
        }
        mons = single_from_screen_size(info)
        assert mons[0]["logical_x"] == -1080
        assert mons[0]["real_width"] == 3840

    def test_missing_logical_height_derived(self):
        info = {
            "logical_x": 0,
            "logical_y": 0,
            "logical_width": 1920,
            "real_width": 3840,
            "real_height": 2160,
        }
        mons = single_from_screen_size(info)
        assert mons[0]["logical_height"] == 1080


class TestNormalizeConfigMonitors:
    def test_valid_entries_pass(self):
        entries = [
            {
                "name": "DP-1",
                "logical_x": 0,
                "logical_y": 0,
                "logical_width": 1920,
                "logical_height": 1080,
                "real_width": 3840,
                "real_height": 2160,
            }
        ]
        mons = normalize_config_monitors(entries)
        assert mons and mons[0]["name"] == "DP-1"

    def test_garbage_rejected(self):
        assert normalize_config_monitors(None) is None
        assert normalize_config_monitors([]) is None
        assert normalize_config_monitors([{"foo": 1}, 42]) is None


class TestFindTileForScreen:
    def test_match_by_name(self):
        tile = find_tile_for_screen(_pair_mixed_dpi(), name="DP-2")
        assert tile == (1920, 0, 3840, 2160)

    def test_match_by_geometry(self):
        tile = find_tile_for_screen(
            _pair_mixed_dpi(), logical_geo=(1920, 0, 2560, 1440)
        )
        assert tile == (1920, 0, 3840, 2160)

    def test_no_match_returns_none(self):
        mons = [make_monitor(lx=0, ly=0, lw=1920, lh=1080)]
        assert (
            find_tile_for_screen(mons, name="nope", logical_geo=(9999, 9999, 10, 10))
            is None
        )
