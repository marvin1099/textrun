"""Per-monitor display geometry with mixed-DPI support.

Collects monitor data from a provider chain and resolves where each
monitor sits inside a full-desktop screenshot (real-pixel tiles), even
when monitors have different scale factors.

Normalized monitor format (all ints):
    {"name": str|None, "logical_x", "logical_y",
     "logical_width", "logical_height",
     "real_width", "real_height"}

Providers (first that returns usable data wins):
    1. wlpdisplays   - Wayland: exact logical + real pixels (library or CLI)
    2. screeninfo    - Windows / X11 / macOS: pixel-space rects
    3. xrandr        - X11 fallback parsed from --query output
Config-saved monitor lists are used when no live source is available;
callers without any info fall back to legacy uniform scaling.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess

logger = logging.getLogger(__name__)

_EDGE_TOL = 2  # logical px tolerance when matching monitor edges

_cache: list[dict] | None = None
_cached = False


def make_monitor(
    name: str | None = None,
    *,
    lx: int,
    ly: int,
    lw: int,
    lh: int,
    rw: int | None = None,
    rh: int | None = None,
) -> dict:
    """Build a normalized monitor dict; real defaults to logical (scale 1)."""
    return {
        "name": name,
        "logical_x": int(lx),
        "logical_y": int(ly),
        "logical_width": int(lw),
        "logical_height": int(lh),
        "real_width": int(rw if rw is not None else lw),
        "real_height": int(rh if rh is not None else lh),
    }


def _valid(m: dict) -> bool:
    return (
        m["logical_width"] > 0
        and m["logical_height"] > 0
        and m["real_width"] > 0
        and m["real_height"] > 0
    )


def _from_wlpdisplays() -> list[dict] | None:
    """Monitor info via wlpdisplays library, or its CLI as fallback."""
    outs = None
    try:
        import wlpdisplays as wlp

        outs = wlp.get_outputs()
    except ImportError:
        exe = shutil.which("wlpdisplays")
        if not exe:
            return None
        try:
            result = subprocess.run(
                [exe, "-c"],
                capture_output=True,
                text=True,
                timeout=5,
            )
            if result.returncode != 0:
                return None
            outs = json.loads(result.stdout)
        except Exception as exc:
            logger.debug("wlpdisplays CLI failed: %s", exc)
            return None
    except Exception as exc:
        logger.debug("wlpdisplays unavailable: %s", exc)
        return None

    if not isinstance(outs, list):
        return None
    monitors = []
    for e in outs:
        try:
            m = make_monitor(
                e.get("name"),
                lx=e.get("logical_x", e.get("x", 0)),
                ly=e.get("logical_y", e.get("y", 0)),
                lw=e["logical_width"],
                lh=e["logical_height"],
                rw=e.get(
                    "width_px",
                    round(e["logical_width"] * e.get("scale", 1)),
                ),
                rh=e.get(
                    "height_px",
                    round(e["logical_height"] * e.get("scale_y", e.get("scale", 1))),
                ),
            )
        except (KeyError, TypeError, ValueError):
            continue
        if _valid(m):
            monitors.append(m)
    return monitors or None


def _from_screeninfo() -> list[dict] | None:
    """Pixel-space rects on Windows/X11/macOS; treated as scale 1."""
    try:
        from screeninfo import get_monitors
    except Exception:
        return None
    monitors = []
    try:
        for m in get_monitors():
            monitors.append(
                make_monitor(
                    getattr(m, "name", None),
                    lx=m.x,
                    ly=m.y,
                    lw=m.width,
                    lh=m.height,
                    rw=m.width,
                    rh=m.height,
                )
            )
    except Exception as exc:
        logger.debug("screeninfo failed: %s", exc)
        return None
    return monitors or None


_XRANDR_RE = re.compile(
    r"^(\S+) connected (?:primary )?(\d+)x(\d+)\+(-?\d+)\+(-?\d+)", re.MULTILINE
)


def _from_xrandr() -> list[dict] | None:
    """Parse xrandr --query output (X11, pixel space, scale 1)."""
    exe = shutil.which("xrandr")
    if not exe:
        return None
    try:
        result = subprocess.run(
            [exe, "--query"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode != 0:
            return None
    except Exception as exc:
        logger.debug("xrandr failed: %s", exc)
        return None
    monitors = [
        make_monitor(name, lx=int(x), ly=int(y), lw=int(w), lh=int(h))
        for name, w, h, x, y in _XRANDR_RE.findall(result.stdout)
    ]
    return monitors or None


_PROVIDERS = (_from_wlpdisplays, _from_screeninfo, _from_xrandr)


def normalize_config_monitors(entries) -> list[dict] | None:
    """Validate a monitor list saved in config (GUI-written)."""
    if not isinstance(entries, list):
        return None
    monitors = []
    for e in entries:
        if not isinstance(e, dict):
            continue
        try:
            m = make_monitor(
                e.get("name"),
                lx=e["logical_x"],
                ly=e["logical_y"],
                lw=e["logical_width"],
                lh=e["logical_height"],
                rw=e.get("real_width"),
                rh=e.get("real_height"),
            )
        except (KeyError, TypeError, ValueError):
            continue
        if _valid(m):
            monitors.append(m)
    return monitors or None


def get_monitors(config_monitors=None, refresh: bool = False) -> list[dict] | None:
    """Live monitor list, falling back to config-saved data.

    Live results are cached for the process lifetime (monitor layouts do
    not change mid-run); pass refresh=True to re-query.
    """
    global _cache, _cached
    if refresh or not _cached:
        for provider in _PROVIDERS:
            try:
                mons = provider()
            except Exception as exc:
                logger.debug("%s crashed: %s", provider.__name__, exc)
                mons = None
            if mons:
                _cache = mons
                break
        _cached = True
    if _cache:
        return _cache
    return normalize_config_monitors(config_monitors)


def single_from_screen_size(info: dict) -> list[dict]:
    """Legacy screen_size dict -> one virtual monitor covering the desktop."""
    lw = int(info.get("logical_width", 0))
    rw = int(info.get("real_width", lw))
    lh = info.get("logical_height")
    rh = info.get("real_height")
    if not lh:
        lh = round(lw * float(rh) / rw) if rh else lw
    if not rh:
        rh = round(float(lh) * rw / lw)
    return [
        make_monitor(
            lx=int(info.get("logical_x", 0)),
            ly=int(info.get("logical_y", 0)),
            lw=lw,
            lh=lh,
            rw=rw,
            rh=rh,
        )
    ]


def _spans(axis: str, o: dict, m: dict) -> bool:
    """True if o and m overlap along *axis* beyond tolerance."""
    if axis == "y":
        o0, o1 = o["logical_y"], o["logical_y"] + o["logical_height"]
        m0, m1 = m["logical_y"], m["logical_y"] + m["logical_height"]
    else:
        o0, o1 = o["logical_x"], o["logical_x"] + o["logical_width"]
        m0, m1 = m["logical_x"], m["logical_x"] + m["logical_width"]
    return min(o1, m1) - max(o0, m0) > _EDGE_TOL


def _touches(o: dict, m: dict, side: str) -> bool:
    """True if o's edge opposite of *side* aligns with m's *side* edge."""
    if side == "left":
        return abs(o["logical_x"] + o["logical_width"] - m["logical_x"]) <= _EDGE_TOL
    return abs(o["logical_y"] + o["logical_height"] - m["logical_y"]) <= _EDGE_TOL


def resolve_origins(monitors: list[dict]) -> list[tuple[int, int]]:
    """Real-pixel origin of every monitor tile inside a full-desktop shot.

    Edge adjacency propagates exact positions across grid-aligned layouts
    (side-by-side, stacked, L-shape). Monitors whose position cannot be
    derived this way fall back to a uniform aggregate-scale estimate.
    """
    n = len(monitors)
    rx: list[int | None] = [None] * n
    ry: list[int | None] = [None] * n

    for i, m in enumerate(monitors):
        if not any(
            j != i and _touches(o, m, "left") and _spans("y", o, m)
            for j, o in enumerate(monitors)
        ):
            rx[i] = 0
        if not any(
            j != i and _touches(o, m, "top") and _spans("x", o, m)
            for j, o in enumerate(monitors)
        ):
            ry[i] = 0

    for _ in range(n):
        changed = False
        for i, m in enumerate(monitors):
            for j, o in enumerate(monitors):
                if i == j:
                    continue
                if rx[i] is None and _touches(o, m, "left") and _spans("y", o, m):
                    cand = rx[j]
                    if cand is not None:
                        rx[i] = cand + o["real_width"]
                        changed = True
                if ry[i] is None and _touches(o, m, "top") and _spans("x", o, m):
                    cand = ry[j]
                    if cand is not None:
                        ry[i] = cand + o["real_height"]
                        changed = True
        if not changed:
            break

    def fill(vals: list[int | None], lkey: str) -> None:
        unresolved = [i for i, v in enumerate(vals) if v is None]
        if not unresolved:
            return
        sum_l = sum(m[lkey] for m in monitors)
        sum_r = sum(
            m["real_width" if lkey == "logical_width" else "real_height"]
            for m in monitors
        )
        scale = sum_r / sum_l if sum_l else 1.0
        base = min(m[lkey] for m in monitors)
        for i in unresolved:
            vals[i] = round((monitors[i][lkey] - base) * scale)

    fill(rx, "logical_x")
    fill(ry, "logical_y")
    return [(int(a), int(b)) for a, b in zip(rx, ry)]


def image_bounds(monitors: list[dict]) -> tuple[int, int, int, int]:
    """Real-pixel bounding box (min_x, min_y, width, height) of all tiles."""
    origins = resolve_origins(monitors)
    x0 = min(o[0] for o in origins)
    y0 = min(o[1] for o in origins)
    x1 = max(o[0] + m["real_width"] for o, m in zip(origins, monitors))
    y1 = max(o[1] + m["real_height"] for o, m in zip(origins, monitors))
    return x0, y0, x1 - x0, y1 - y0


def _overlap_area(
    ax: int, ay: int, aw: int, ah: int, bx: int, by: int, bw: int, bh: int
) -> int:
    w = min(ax + aw, bx + bw) - max(ax, bx)
    h = min(ay + ah, by + bh) - max(ay, by)
    return w * h if w > 0 and h > 0 else 0


def _pick_monitor(region: dict, monitors: list[dict]) -> int:
    rx, ry = int(region["x"]), int(region["y"])
    rw, rh = int(region["width"]), int(region["height"])
    areas = [
        _overlap_area(
            rx,
            ry,
            rw,
            rh,
            m["logical_x"],
            m["logical_y"],
            m["logical_width"],
            m["logical_height"],
        )
        for m in monitors
    ]
    best = max(range(len(monitors)), key=lambda i: areas[i])
    if areas[best] > 0:
        return best
    # No overlap anywhere: pick monitor containing the region center
    cx, cy = rx + rw // 2, ry + rh // 2
    for i, m in enumerate(monitors):
        if (
            m["logical_x"] <= cx < m["logical_x"] + m["logical_width"]
            and m["logical_y"] <= cy < m["logical_y"] + m["logical_height"]
        ):
            return i
    return best


def region_crop_rect(region: dict, monitors: list[dict]) -> tuple[int, int, int, int]:
    """Crop rect (image pixels) for a logical global *region* dict."""
    origins = resolve_origins(monitors)
    i = _pick_monitor(region, monitors)
    m = monitors[i]
    ox, oy = origins[i]
    sx = m["real_width"] / m["logical_width"]
    sy = m["real_height"] / m["logical_height"]
    x = round(ox + (int(region["x"]) - m["logical_x"]) * sx)
    y = round(oy + (int(region["y"]) - m["logical_y"]) * sy)
    w = round(int(region["width"]) * sx)
    h = round(int(region["height"]) * sy)

    bx, by, bw, bh = image_bounds(monitors)
    cx = max(bx, min(x, bx + bw - 1))
    cy = max(by, min(y, by + bh - 1))
    cw = max(1, min(w, bx + bw - cx))
    ch = max(1, min(h, by + bh - cy))
    return cx, cy, cw, ch


def find_tile_for_screen(
    monitors: list[dict],
    name: str | None = None,
    logical_geo: tuple[int, int, int, int] | None = None,
) -> tuple[int, int, int, int] | None:
    """Tile rect of the monitor matching a QScreen by name or geometry."""
    for m in monitors:
        if name and m.get("name") == name:
            origins = resolve_origins(monitors)
            i = monitors.index(m)
            ox, oy = origins[i]
            return ox, oy, m["real_width"], m["real_height"]
    if logical_geo:
        gx, gy, gw, gh = logical_geo
        best_i, best_a = 0, 0
        for i, m in enumerate(monitors):
            a = _overlap_area(
                gx,
                gy,
                gw,
                gh,
                m["logical_x"],
                m["logical_y"],
                m["logical_width"],
                m["logical_height"],
            )
            if a > best_a:
                best_i, best_a = i, a
        if best_a > 0:
            origins = resolve_origins(monitors)
            ox, oy = origins[best_i]
            m = monitors[best_i]
            return ox, oy, m["real_width"], m["real_height"]
    return None
