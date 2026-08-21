"""Adapter functions for stateful libraries that need initialization.

These are referenced from config as type="adapter" backends.
Each adapter is a simple function that takes a context dict
and returns a result string (or raises on failure).
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


def speechd_say(context: dict[str, Any]) -> str:
    """Speak text using speech-dispatcher."""
    text = context.get("text", "")
    if not text:
        return ""

    import speechd

    client = speechd.Client()
    try:
        client.set_output_module(context.get("speechd_module", "pico"))
        client.set_language(context.get("language", "eng"))
        client.speak(text)
        client.close()
    except Exception as exc:
        client.close()
        raise RuntimeError(f"speech-dispatcher failed: {exc}") from exc

    return text


def pyttsx3_say(context: dict[str, Any]) -> str:
    """Speak text using pyttsx3 (wraps system TTS engine)."""
    text = context.get("text", "")
    if not text:
        return ""

    import pyttsx3

    engine = pyttsx3.init()
    rate = context.get("pyttsx3_rate")
    if rate is not None:
        engine.setProperty("rate", rate)
    volume = context.get("pyttsx3_volume")
    if volume is not None:
        engine.setProperty("volume", volume)
    engine.say(text)
    engine.runAndWait()

    return text


def playsound3_play(context: dict[str, Any]) -> str:
    """Play an audio file using playsound3."""
    path = context.get("audio_path", "")
    if not path:
        raise RuntimeError("No audio_path provided")

    from playsound3 import playsound

    playsound(path)
    return path


def pyscreenshot_capture(context: dict[str, Any]) -> str:
    """Capture a screenshot using pyscreenshot. Supports region if set in context."""
    output_path = context.get("output_path", "/tmp/textrun/screenshot.png")
    region = context.get("region")

    import pyscreenshot as ImageGrab

    # Grab the full screen, then crop with PIL. Using bbox directly can be
    # unreliable on Wayland (positioning ignored, cutout centered).
    img = ImageGrab.grab()
    if region:
        # Region is stored in logical coords (GUI). Compute the scale from
        # the captured image vs. the saved logical screen size; without
        # screen_size info (e.g. CLI --region) coords are taken as-is.
        screen_size = context.get("screen_size") or {}
        logical_width = screen_size.get("logical_width")
        scale = img.width / logical_width if logical_width else 1.0
        x = int(region["x"] * scale)
        y = int(region["y"] * scale)
        w = int(region["width"] * scale)
        h = int(region["height"] * scale)
        img = img.crop((x, y, x + w, y + h))
    img.save(output_path)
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
