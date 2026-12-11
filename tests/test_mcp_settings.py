# pyright: reportPrivateUsage=false
"""The MCP listener follows the saved opt-in across settings changes and app shutdown."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from unclefarmer import paths, settings


@pytest.mark.parametrize("saved_json", ["{}", '{"mcp_server_enabled": "true"}', '{"mcp_server_enabled": 1}'])
def test_mcp_requires_an_explicit_boolean_opt_in(saved_json: str) -> None:
    Path(paths.SETTINGS).write_text(saved_json, encoding="utf-8")
    config = settings.load_app()
    assert config["mcp_server_enabled"] is False
    config["mcp_server_enabled"] = True
    settings.save_app(config)
    assert settings.load_app()["mcp_server_enabled"] is True
    config["mcp_server_enabled"] = False
    settings.save_app(config)
    assert settings.load_app()["mcp_server_enabled"] is False


class Server:
    def __init__(self, _frame: Any, on_error: Callable[[str], None]) -> None:
        self.on_error = on_error
        self.token = ""
        self.stops = 0

    def start(self) -> None:
        self.token = "access-token"

    def stop(self, *, revoke: bool = False) -> None:
        self.stops += 1
        self.revoked = revoke
        self.token = ""


def test_mcp_listener_tracks_opt_in_and_stops_on_close(monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("wx")
    from test_lifecycle_logs import Closing, Event

    from unclefarmer.gui import main

    errors: list[str] = []

    def show_error(_parent: Any, message: str, _title: str) -> None:
        errors.append(message)

    monkeypatch.setattr(main, "BotServer", Server)
    monkeypatch.setattr(main, "error", show_error)
    frame = Closing()
    frame._mcp_server = None  # pyright: ignore[reportAttributeAccessIssue]
    frame.sync_mcp_server()
    assert frame.mcp_access_token() == ""
    assert frame._mcp_server is None

    frame.s["mcp_server_enabled"] = True
    frame.sync_mcp_server()
    server = frame._mcp_server
    assert isinstance(server, Server)
    assert frame.mcp_access_token() == "access-token"
    server.on_error("Couldn't start MCP server")
    assert errors == ["Couldn't start MCP server"]

    frame.s["mcp_server_enabled"] = False
    frame.sync_mcp_server()
    assert server.stops == 1
    assert server.revoked
    assert frame.mcp_access_token() == ""
    server.on_error("stale error")
    assert errors == ["Couldn't start MCP server"]

    frame.s["mcp_server_enabled"] = True
    frame.sync_mcp_server()
    assert frame._mcp_server is server
    frame.on_close(Event())
    assert frame.destroyed
    assert server.stops == 2
    assert not server.revoked
    assert frame.s["mcp_server_enabled"] is True


def test_settings_checkbox_applies_only_when_saved() -> None:
    wx = pytest.importorskip("wx")
    from unclefarmer.gui.setup import SetupDialog

    app = wx.App.Get() or wx.App(False)
    try:
        frame = wx.Frame(None)
    except Exception as exc:
        pytest.skip(f"no windows here: {exc}")
    config = settings.load_app()
    try:
        with SetupDialog(frame, config) as dialog:
            assert dialog.mcp_enabled.GetLabel() == "Enable MCP Server"
            assert not dialog.mcp_enabled.GetValue()
            dialog.mcp_enabled.SetValue(True)
            assert config["mcp_server_enabled"] is False
            dialog.apply()
        assert config["mcp_server_enabled"] is True
        with SetupDialog(frame, config) as dialog:
            assert dialog.mcp_enabled.GetValue()
    finally:
        frame.Destroy()
        del app
