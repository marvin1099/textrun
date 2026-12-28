"""Behavioral tests for the global-shortcut bridge."""

from __future__ import annotations

import asyncio
import threading
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt

import textrun.gui.shortcuts as shortcuts_module


def test_portal_configuration_opens_after_bind_and_forwards_changes(monkeypatch):
    if not shortcuts_module.HAS_PORTAL:
        pytest.skip("global-shortcut-portal is not installed")

    calls = []
    configured = threading.Event()
    registered = threading.Event()
    changed = threading.Event()
    registered_info = []
    changed_info = []

    class FakePortal:
        async def connect(self):
            calls.append("portal-connect")

    class FakeSession:
        def __init__(self, _portal, app_id=None, callback=None):
            self.connected = False
            self.callback = callback

        async def connect(self):
            calls.append("session-connect")
            self.connected = True

        async def bind(self, shortcuts):
            calls.append("bind-start")
            await asyncio.sleep(0)
            calls.append("bind-finished")
            return [
                SimpleNamespace(id=item.id, trigger_description="Ctrl+Alt+N")
                for item in shortcuts
            ]

        async def list_shortcuts(self):
            return (
                [SimpleNamespace(id="next-line", trigger_description="Ctrl+Alt+N")]
                if "bind-finished" in calls
                else []
            )

        async def configure(self):
            calls.append("configure")
            self.callback.on_shortcuts_changed(
                self,
                [SimpleNamespace(id="next-line", trigger_description="Ctrl+Alt+M")],
            )
            configured.set()

        async def close(self):
            calls.append("close")
            self.connected = False

    monkeypatch.setattr(shortcuts_module, "Portal", FakePortal)
    monkeypatch.setattr(shortcuts_module, "GlobalShortcutsSession", FakeSession)
    monkeypatch.setattr(shortcuts_module, "_wayland_session", lambda: "wayland-1")
    monkeypatch.setattr(shortcuts_module.sys, "platform", "linux")

    bridge = shortcuts_module.GlobalShortcutBridge(
        "org.textrun.Textrun",
        [
            {
                "id": "next-line",
                "description": "Read the next line",
                "trigger": "CTRL+ALT+N",
            }
        ],
    )
    bridge.registered.connect(
        lambda info: (registered_info.append(info), registered.set()),
        Qt.ConnectionType.DirectConnection,
    )
    bridge.shortcuts_changed.connect(
        lambda info: (changed_info.append(info), changed.set()),
        Qt.ConnectionType.DirectConnection,
    )
    bridge.start()
    bridge.configure()

    try:
        assert configured.wait(timeout=2)
        assert registered.wait(timeout=2)
        assert changed.wait(timeout=2)
        assert calls.index("bind-finished") < calls.index("configure")
        assert registered_info == [[("next-line", "Ctrl+Alt+N")]]
        assert changed_info == [[("next-line", "Ctrl+Alt+M")]]
    finally:
        bridge.stop()


@pytest.mark.parametrize("can_list", [True, False])
def test_portal_reapplies_saved_shortcuts_in_new_session(monkeypatch, can_list):
    if not shortcuts_module.HAS_PORTAL:
        pytest.skip("global-shortcut-portal is not installed")

    calls = []

    async def connect():
        return None

    class FakeSession:
        bound = False

        def __init__(self, _portal, app_id=None, callback=None):
            self.connect = connect
            self.callback = callback

        async def list_shortcuts(self):
            calls.append("list")
            if not can_list:
                raise RuntimeError("list unavailable")
            if not self.bound:
                return [
                    SimpleNamespace(id="next-line", trigger_description="Ctrl+Alt+O"),
                    SimpleNamespace(id="stop-all", trigger_description="Ctrl+Alt+S"),
                ]
            return [SimpleNamespace(id="next-line", trigger_description="Ctrl+Alt+N")]

        async def bind(self, shortcuts):
            calls.append([(s.id, s.preferred_trigger) for s in shortcuts])
            self.callback.on_shortcuts_changed(
                self, [SimpleNamespace(id="previous-line", trigger_description="")]
            )
            self.bound = True
            return [
                SimpleNamespace(id="next-line", trigger_description="Ctrl+Alt+N"),
                SimpleNamespace(id="previous-line", trigger_description="Meta+Left"),
            ]

    monkeypatch.setattr(
        shortcuts_module, "Portal", lambda: SimpleNamespace(connect=connect)
    )
    monkeypatch.setattr(shortcuts_module, "GlobalShortcutsSession", FakeSession)
    bridge = shortcuts_module.GlobalShortcutBridge(
        "org.textrun.Textrun",
        [
            {"id": "next-line", "description": "Next line", "trigger": "CTRL+ALT+N"},
            {"id": "previous-line", "description": "Previous line", "trigger": "META+LEFT"},
        ],
    )
    registered, failures, changed = [], [], []
    bridge.registered.connect(registered.append)
    bridge.failed.connect(failures.append)
    bridge.shortcuts_changed.connect(changed.append)

    asyncio.run(bridge._setup_portal())

    assert calls == [
        "list",
        [("next-line", "CTRL+ALT+n"), ("previous-line", "LOGO+Left")],
        "list",
    ]
    assert changed == []
    if can_list:
        assert registered == [[("next-line", "Ctrl+Alt+N")]]
        assert failures == ["could not restore: Previous line"]
    else:
        assert registered == [[("next-line", "Ctrl+Alt+N"), ("previous-line", "Meta+Left")]]
        assert failures == []
