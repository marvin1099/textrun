"""Global shortcut support for capture and reader controls.

Two backends behind one Qt-friendly interface:
- Wayland: global-shortcut-portal (org.freedesktop.portal.GlobalShortcuts)
- Windows / X11 / macOS: pynput GlobalHotKeys

Runs each backend on its own thread and marshals activation events into
the Qt main thread via signals.
"""

from __future__ import annotations

import asyncio
import logging
import sys
import threading

from PySide6.QtCore import QObject, Signal

logger = logging.getLogger(__name__)

try:
    from global_shortcut_portal import (
        GlobalShortcutsSession,
        Portal,
        SessionCallback,
        Shortcut,
    )

    HAS_PORTAL = True
except ImportError:
    HAS_PORTAL = False

try:
    from pynput import keyboard as _pk

    HAS_PYNPUT = True
except ImportError:
    HAS_PYNPUT = False


def _to_pynput_combo(trigger: str) -> str | None:
    """Convert 'CTRL+ALT+X' portal-style trigger to pynput '<ctrl>+<alt>+x'."""
    if not trigger:
        return None
    meta_name = "cmd" if sys.platform == "darwin" else "super"
    aliases = {
        "ctrl": "ctrl",
        "control": "ctrl",
        "alt": "alt",
        "shift": "shift",
        "meta": meta_name,
        "super": "super",
        "win": "super",
        "cmd": "cmd",
    }
    parts = []
    for token in trigger.split("+"):
        token = token.strip().lower()
        if not token:
            continue
        if token in aliases:
            parts.append(f"<{aliases[token]}>")
        elif len(token) == 1:
            parts.append(token)
        else:
            parts.append(f"<{token}>")
    return "+".join(parts) or None


def _to_portal_trigger(trigger: str) -> str:
    """Translate common Qt key names to the portal's case-sensitive XKB names."""
    modifiers, separator, key = trigger.strip().rpartition("+")
    aliases = {
        "ESC": "Escape",
        "ESCAPE": "Escape",
        "DEL": "Delete",
        "DELETE": "Delete",
        "INS": "Insert",
        "INSERT": "Insert",
        "ENTER": "KP_Enter",
        "PGUP": "Page_Up",
        "PGDOWN": "Page_Down",
        "SPACE": "space",
        "BACKSPACE": "BackSpace",
    }
    if key.upper() in {"UP", "DOWN", "LEFT", "RIGHT", "HOME", "END", "RETURN", "TAB"}:
        key = key.title()
    elif len(key) == 1 and key.isalpha():
        key = key.lower()
    else:
        key = aliases.get(key.upper(), key)
    if not separator:
        return key
    modifiers = "+".join(
        "LOGO" if part in {"META", "SUPER", "WIN", "CMD"} else part
        for part in modifiers.upper().split("+")
    )
    return f"{modifiers}+{key}"


if HAS_PORTAL:

    class _PortalCallback(SessionCallback):
        def __init__(self, bridge: "GlobalShortcutBridge"):
            self._bridge = bridge

        def on_activated(self, event):
            if (
                not self._bridge._stopped.is_set()
                and event.shortcut_id in self._bridge._shortcut_ids
            ):
                self._bridge.activated.emit(event.shortcut_id)

        def on_deactivated(self, event):
            pass

        def on_shortcuts_changed(self, session, shortcuts):
            if not self._bridge._portal_bound or self._bridge._stopped.is_set():
                return
            self._bridge.shortcuts_changed.emit(
                [
                    (shortcut.id, getattr(shortcut, "trigger_description", ""))
                    for shortcut in shortcuts
                    if shortcut.id in self._bridge._shortcut_ids
                ]
            )


class GlobalShortcutBridge(QObject):
    """Register shortcuts and emit activated(id) on the Qt thread."""

    activated = Signal(str)
    registered = Signal(list)  # list of (id, human-readable trigger)
    shortcuts_changed = Signal(list)
    failed = Signal(str)

    def __init__(
        self, app_id: str, shortcuts: list[dict], parent: QObject | None = None
    ):
        super().__init__(parent)
        self._app_id = app_id
        self._shortcuts = shortcuts
        self._shortcut_ids = {shortcut["id"] for shortcut in shortcuts}
        self._loop: asyncio.AbstractEventLoop | None = None
        self._session = None
        self._listener = None
        self._thread: threading.Thread | None = None
        self._stopped = threading.Event()
        self._portal_backend = False
        self._portal_bound = False
        self._configure_requested = False

    def start(self) -> None:
        use_wayland = bool(sys.platform.startswith("linux") and _wayland_session())
        if use_wayland and HAS_PORTAL:
            self._portal_backend = True
            self._start_portal()
        elif HAS_PYNPUT:
            self._start_pynput()
        elif HAS_PORTAL:
            self._portal_backend = True
            self._start_portal()
        else:
            self.failed.emit(
                "no shortcut backend (install textrun[shortcuts]: "
                "global-shortcut-portal or pynput)"
            )

    def stop(self) -> None:
        if self._stopped.is_set():
            return
        self._stopped.set()
        if self._loop is not None and self._loop.is_running():
            try:
                self._loop.call_soon_threadsafe(self._shutdown_loop)
            except RuntimeError:
                pass
        if self._listener is not None:
            try:
                self._listener.stop()
            except Exception:
                pass

    def configure(self) -> None:
        """Ask the portal to open its native shortcut editor."""
        if not self._portal_backend:
            logger.debug("Native shortcut configuration is only available via portal")
            return
        self._configure_requested = True
        loop = self._loop
        if loop is not None and loop.is_running():
            loop.call_soon_threadsafe(self._schedule_configure)

    # ── Portal backend ────────────────────────────────────────

    def _start_portal(self) -> None:
        self._thread = threading.Thread(target=self._run_portal, daemon=True)
        self._thread.start()

    def _run_portal(self) -> None:
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._setup_portal())
        except Exception as exc:
            logger.warning("Global shortcut portal setup failed: %s", exc)
            if not self._stopped.is_set():
                self.failed.emit(f"portal: {exc}")
            return
        self._loop.run_forever()
        self._loop.close()

    async def _setup_portal(self) -> None:
        portal = Portal()
        await portal.connect()
        self._session = GlobalShortcutsSession(
            portal, app_id=self._app_id, callback=_PortalCallback(self)
        )
        await self._session.connect()
        previous = await self._list_portal_shortcuts()
        if previous is not None:
            logger.debug(
                "Wayland shortcuts from previous session: %s",
                sorted(shortcut.id for shortcut in previous),
            )
        if self._stopped.is_set():
            return

        shorts = [
            Shortcut(
                id=s["id"],
                description=s["description"],
                preferred_trigger=_to_portal_trigger(s.get("trigger") or ""),
            )
            for s in self._shortcuts
        ]
        # ListShortcuts reports historical bindings until this session binds.
        bound = await self._session.bind(shorts)
        active = await self._list_portal_shortcuts()
        if self._stopped.is_set():
            return
        self._portal_bound = True
        info = [
            (s.id, s.trigger_description)
            for s in (bound if active is None else active)
            if s.id in self._shortcut_ids and getattr(s, "trigger_description", "")
        ]
        self.registered.emit(info)
        missing = self._shortcut_ids.difference(shortcut_id for shortcut_id, _ in info)
        if missing:
            descriptions = [
                s["description"] for s in self._shortcuts if s["id"] in missing
            ]
            self.failed.emit("could not restore: " + ", ".join(descriptions))
        if self._configure_requested:
            await self._configure_portal()

    async def _list_portal_shortcuts(self) -> list | None:
        try:
            return await self._session.list_shortcuts()
        except Exception as exc:
            # Some portal backends cannot list shortcuts. Still attempt to bind
            # them and use the bind response when verification is unavailable.
            logger.debug("Could not list Wayland shortcuts: %s", exc)
            return None

    def _schedule_configure(self) -> None:
        if (
            self._configure_requested
            and self._session is not None
            and self._session.connected
            and self._portal_bound
        ):
            self._loop.create_task(self._configure_portal())

    async def _configure_portal(self) -> None:
        if (
            not self._configure_requested
            or self._session is None
            or not self._session.connected
            or not self._portal_bound
        ):
            return
        self._configure_requested = False
        try:
            await self._session.configure()
        except Exception as exc:
            logger.warning("Global shortcut configuration failed: %s", exc)
            if not self._stopped.is_set():
                self.failed.emit(f"portal configuration: {exc}")

    def _shutdown_loop(self) -> None:
        async def _close():
            try:
                if self._session is not None:
                    await self._session.close()
            except Exception:
                pass
            self._loop.stop()

        self._loop.create_task(_close())

    # ── pynput backend ────────────────────────────────────────

    def _start_pynput(self) -> None:
        hotkeys = {}
        for s in self._shortcuts:
            combo = _to_pynput_combo(s.get("trigger") or "")
            if not combo:
                continue
            sid = s["id"]
            hotkeys[combo] = lambda sid=sid: self.activated.emit(sid)
        if not hotkeys:
            self.failed.emit("no valid triggers configured")
            return
        try:
            listener = _pk.GlobalHotKeys(hotkeys)
        except Exception as exc:
            logger.warning("pynput GlobalHotKeys failed: %s", exc)
            self.failed.emit(f"pynput: {exc}")
            return
        listener.daemon = True
        listener.start()
        self._listener = listener
        self.registered.emit(
            [(s["id"], s.get("trigger") or "") for s in self._shortcuts]
        )


def _wayland_session() -> str | None:
    import os

    return os.environ.get("WAYLAND_DISPLAY")
