"""Adapter functions for stateful libraries that need initialization.

These are referenced from config as type="adapter" backends.
Each adapter is a simple function that takes a context dict
and returns a result string (or raises on failure).
"""

from __future__ import annotations

import logging
import threading
from typing import Any

logger = logging.getLogger(__name__)

# Cached library instances, keyed by thread (COM objects on Windows are
# apartment-threaded and must not be shared across threads). Reusing the
# instance avoids per-chunk init cost during live chunked playback.
_speechd_clients: dict[int, Any] = {}
_pyttsx3_engines: dict[int, Any] = {}


def _drop_cached(cache: dict, key: int) -> None:
    cache.pop(key, None)


def speechd_say(context: dict[str, Any]) -> str:
    """Speak text using speech-dispatcher."""
    text = context.get("text", "")
    if not text:
        return ""

    import speechd

    key = threading.get_ident()
    client = _speechd_clients.get(key)
    if client is None:
        client = speechd.Client()
        _speechd_clients[key] = client

    try:
        client.set_output_module(context.get("speechd_module", "pico"))
        client.set_language(context.get("language", "eng"))
        client.speak(text)
    except Exception as exc:
        _drop_cached(_speechd_clients, key)
        try:
            client.close()
        except Exception:
            pass
        raise RuntimeError(f"speech-dispatcher failed: {exc}") from exc

    return text


def pyttsx3_say(context: dict[str, Any]) -> str:
    """Speak text using pyttsx3 (wraps system TTS engine)."""
    text = context.get("text", "")
    if not text:
        return ""

    import pyttsx3

    key = threading.get_ident()
    engine = _pyttsx3_engines.get(key)
    if engine is None:
        engine = pyttsx3.init()
        _pyttsx3_engines[key] = engine
        rate = context.get("pyttsx3_rate")
        if rate is not None:
            engine.setProperty("rate", rate)
        volume = context.get("pyttsx3_volume")
        if volume is not None:
            engine.setProperty("volume", volume)

    try:
        engine.say(text)
        engine.runAndWait()
    except Exception as exc:
        _drop_cached(_pyttsx3_engines, key)
        raise RuntimeError(f"pyttsx3 failed: {exc}") from exc

    return text


def playsound3_play(context: dict[str, Any]) -> str:
    """Play an audio file using playsound3."""
    path = context.get("audio_path", "")
    if not path:
        raise RuntimeError("No audio_path provided")

    from playsound3 import playsound

    playsound(path)
    return path


def crop_to_region(
    path: str, region: dict[str, Any], screen_size: dict[str, Any] | None = None
) -> str:
    """Crop the image at *path* to *region* in place.

    Region coords are logical and global (GUI); scale is derived from the
    captured image vs. the saved virtual desktop size, with the desktop
    origin applied for multi-monitor layouts. Without screen_size info
    (e.g. CLI --region) coords are taken as-is. Skips cropping when the
    image already matches the target size (backend cropped natively).
    """
    from PIL import Image

    img = Image.open(path)
    info = screen_size or {}
    logical_width = info.get("logical_width")
    scale = img.width / logical_width if logical_width else 1.0
    ox = int(info.get("logical_x", 0) * scale)
    oy = int(info.get("logical_y", 0) * scale)
    x = int(region["x"] * scale) - ox
    y = int(region["y"] * scale) - oy
    w = int(region["width"] * scale)
    h = int(region["height"] * scale)

    if abs(img.width - w) <= 2 and abs(img.height - h) <= 2:
        return path  # already region-sized

    img.crop((x, y, x + w, y + h)).save(path)
    return path


def pyscreenshot_capture(context: dict[str, Any]) -> str:
    """Capture a screenshot using pyscreenshot. Supports region if set in context."""
    output_path = context.get("output_path", "/tmp/textrun/screenshot.png")
    region = context.get("region")

    import pyscreenshot as ImageGrab

    # Grab the full screen, then crop with PIL. Using bbox directly can be
    # unreliable on Wayland (positioning ignored, cutout centered).
    img = ImageGrab.grab()
    img.save(output_path)
    if region:
        crop_to_region(output_path, region, context.get("screen_size"))
    return output_path


def pyautogui_scroll(context: dict[str, Any]) -> str:
    """Scroll using pyautogui."""
    amount = int(context.get("scroll_amount", 3))

    import pyautogui

    pyautogui.scroll(amount)
    return f"scrolled {amount}"


def pyautogui_screenshot(context: dict[str, Any]) -> str:
    """Take a screenshot using pyautogui."""
    output_path = context.get("output_path", "/tmp/textrun/screenshot.png")

    import pyautogui

    img = pyautogui.screenshot()
    img.save(output_path)
    return output_path
