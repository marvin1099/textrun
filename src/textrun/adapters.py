"""Adapter functions for stateful libraries that need initialization.

These are referenced from config as type="adapter" backends.
Each adapter is a simple function that takes a context dict
and returns a result string (or raises on failure).
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any

logger = logging.getLogger(__name__)

# Cached library instances, keyed by thread (COM objects on Windows are
# apartment-threaded and must not be shared across threads). Reusing the
# instance avoids per-chunk init cost during live chunked playback.
_speechd_clients: dict[int, Any] = {}
_pyttsx3_engines: dict[int, Any] = {}
_cache_lock = threading.RLock()
_rapidocr_engine: Any = None


def _drop_cached(cache: dict, key: int) -> None:
    cache.pop(key, None)


def speechd_say(context: dict[str, Any]) -> str:
    """Speak text using speech-dispatcher."""
    text = context.get("text", "")
    if not text:
        return ""

    import speechd

    key = threading.get_ident()
    with _cache_lock:
        client = _speechd_clients.get(key)
        if client is None:
            client = speechd.Client()
            _speechd_clients[key] = client

    try:
        client.set_output_module(context.get("speechd_module", "pico"))
        client.set_language(context.get("language", "eng"))
        finished = threading.Event()

        def on_event(event_type, **_kwargs) -> None:
            if event_type in (
                speechd.CallbackType.END,
                speechd.CallbackType.CANCEL,
            ):
                finished.set()

        client.speak(
            text,
            callback=on_event,
            event_types=(speechd.CallbackType.END, speechd.CallbackType.CANCEL),
        )
        cancel_event = context.get("cancel_event")
        deadline = time.monotonic() + float(context.get("speech_timeout", 300))
        while not finished.wait(0.05):
            if cancel_event is not None and cancel_event.is_set():
                client.cancel()
                return ""
            if time.monotonic() >= deadline:
                client.cancel()
                raise TimeoutError("speech-dispatcher utterance timed out")
    except Exception as exc:
        with _cache_lock:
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
    with _cache_lock:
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


def stop_active_speech() -> None:
    """Best-effort immediate cancellation for stateful native TTS engines."""
    with _cache_lock:
        clients = list(_speechd_clients.values())
        engines = list(_pyttsx3_engines.values())
    for client in clients:
        try:
            client.cancel()
        except Exception as exc:
            logger.debug("Could not cancel speech-dispatcher: %s", exc)
    for engine in engines:
        try:
            engine.stop()
        except Exception as exc:
            logger.debug("Could not stop pyttsx3: %s", exc)


def playsound3_play(context: dict[str, Any]) -> str:
    """Play an audio file using playsound3."""
    path = context.get("audio_path", "")
    if not path:
        raise RuntimeError("No audio_path provided")

    from playsound3 import playsound

    sound = playsound(path, block=False)
    cancel_event = context.get("cancel_event")
    while sound.is_alive():
        if cancel_event is not None and cancel_event.is_set():
            sound.stop()
            break
        time.sleep(0.05)
    sound.wait()
    return path


def crop_to_region(
    path: str,
    region: dict[str, Any],
    screen_size: dict[str, Any] | None = None,
    config_monitors: list | None = None,
) -> str:
    """Crop the image at *path* to *region* in place.

    Region coords are logical and global (GUI). Monitor layout comes from
    live providers (wlpdisplays/screeninfo/xrandr), then config-saved
    monitors, then the legacy single-scale screen_size dict; with no info
    at all coords are taken as-is. Skips cropping when the image already
    matches the target size (backend cropped natively).
    """
    from PIL import Image

    from textrun.monitors import get_monitors, region_crop_rect, single_from_screen_size

    with Image.open(path) as source:
        img = source.copy()
    mons = get_monitors(config_monitors=config_monitors)
    if mons is None and screen_size:
        # Legacy aggregate info: missing real dims come from the capture
        info = dict(screen_size)
        if not info.get("real_width"):
            info["real_width"] = img.width
        if not info.get("real_height"):
            info["real_height"] = img.height
        mons = single_from_screen_size(info)

    if mons:
        x, y, w, h = region_crop_rect(region, mons)
    else:
        x = int(region["x"])
        y = int(region["y"])
        w = int(region["width"])
        h = int(region["height"])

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
        crop_to_region(
            output_path,
            region,
            context.get("screen_size"),
            context.get("config_monitors"),
        )
    return output_path


def pyautogui_scroll(context: dict[str, Any]) -> str:
    """Scroll using pyautogui."""
    amount = int(context.get("scroll_amount", 3))

    import pyautogui

    # PyAutoGUI uses positive values for up and negative values for down.
    pyautogui.scroll(-amount)
    return f"scrolled {amount}"


def rapidocr_extract(context: dict[str, Any]) -> str:
    """Extract normalized text using a cached RapidOCR engine."""
    global _rapidocr_engine
    image_path = context.get("image_path", "")
    if not image_path:
        raise RuntimeError("No image_path provided")

    from rapidocr_onnxruntime import RapidOCR

    with _cache_lock:
        if _rapidocr_engine is None:
            _rapidocr_engine = RapidOCR()
        engine = _rapidocr_engine
    result = engine(image_path)
    predictions = result[0] if isinstance(result, tuple) else result
    if not predictions:
        return ""

    layout = context.get("ocr_layout", False)
    lines = []
    boxed_lines = []
    for item in predictions:
        if isinstance(item, dict):
            text = item.get("text", "")
        elif isinstance(item, (list, tuple)) and len(item) > 1:
            text = item[1]
        else:
            text = item
        if text:
            lines.append(str(text))
            if (
                layout
                and isinstance(item, (list, tuple))
                and len(item) >= 3
                and isinstance(item[0], (list, tuple))
                and item[0]
            ):
                boxed_lines.append((str(text), item[0]))

    if layout and len(boxed_lines) == len(lines):
        from textrun.ocr_layout import text_from_boxes

        return text_from_boxes(boxed_lines)
    return "\n".join(lines)


def pyautogui_screenshot(context: dict[str, Any]) -> str:
    """Take a screenshot using pyautogui."""
    output_path = context.get("output_path", "/tmp/textrun/screenshot.png")

    import pyautogui

    img = pyautogui.screenshot()
    img.save(output_path)
    return output_path
