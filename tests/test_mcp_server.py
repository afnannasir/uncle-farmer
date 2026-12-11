"""Exercise the real SDK, loopback transport, tool registry and wx dispatch boundary."""

from __future__ import annotations

import asyncio
import socket
import time
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
import wx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.server.fastmcp.exceptions import ToolError

from unclefarmer import mcp_commands, shortcuts
from unclefarmer.engine import activities, script
from unclefarmer.mcp_server import HOST, BotServer, create_server


def frame() -> Any:
    return SimpleNamespace(destroyed=False, IsEnabled=lambda: True, games=[], runs={})


def wait_for(done: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 15
    while not done():
        assert time.monotonic() < deadline
        time.sleep(0.02)


def test_tool_coverage_and_execution() -> None:
    window = frame()
    window.games = [(7, "Elf", "Town")]
    def waiting(_pid: int) -> None:
        return None

    def inactive(_pid: int) -> bool:
        return False

    window.waiting_bot = waiting
    window.chain_active = window.transfer_active = inactive
    dispatched: list[str] = []

    def errand(text: str, title: str, **kw: Any) -> bool:
        assert kw["pid"] == 7
        dispatched.append(text)
        return True

    window.run_errand = errand

    async def call(fn: Callable[[Any], Any]) -> Any:
        return fn(window)

    async def exercise() -> None:
        sdk = create_server(call)
        tools = await sdk.list_tools()
        names = {tool.name for tool in tools}
        assert len(names) == len(tools)
        assert all(t.description and t.inputSchema["type"] == "object" for t in tools)
        assert {"bot_" + a.key for a in activities.ACTIVITIES} <= names
        assert {"bot_" + w for w in script.COMMANDS if w not in mcp_commands.DIRECTIVES} <= names
        assert {"ui_" + a.id for a in shortcuts.ACTIONS if a.id not in mcp_commands.DIRECT} <= names
        assert set(mcp_commands.DIRECT.values()) <= names
        await sdk.call_tool("bot_gem_maker", {"pid": 7, "check": True})
        await sdk.call_tool("bot_walk", {"pid": 7, "arguments": "3 5"})
        await sdk.call_tool("bot_restock", {"pid": 7})
        assert [s.strip() for s in dispatched] == ["gem_maker check", "walk 3 5", "restock"]
        with pytest.raises(ValueError):
            await sdk.call_tool("bot_gem_maker", {"pid": 7, "chek": True})
        with pytest.raises(ValueError):
            await sdk.call_tool("bot_gem_maker", {"pid": True})
        with pytest.raises(ToolError, match="arguments only"):
            await sdk.call_tool("bot_walk", {"pid": 7, "arguments": "3 5\nclean_bag"})
        assert len(dispatched) == 3

    asyncio.run(exercise())


def test_desktop_targets_and_confirmations() -> None:
    window = frame()
    window.games = [(12, "First", "Town"), (24, "Second", "Cave")]
    window.pid = 12
    events: list[tuple[str, int]] = []

    def select(pid: int) -> None:
        window.pid = pid

    def close(pid: int, profile: str, *, confirm: bool) -> bool:
        assert profile == "Second"
        events.append(("confirm" if confirm else "force", pid))
        return not confirm

    def invoke(action: str) -> None:
        events.append((action, window.pid))

    window.select_game = select
    window.selected_pid = lambda: window.pid
    window.kill_game = close
    window.action_handlers = {"tools_gem": invoke}
    window.action_items = {"tools_gem": SimpleNamespace(IsEnabled=lambda: True)}
    window.sync_action_menus = lambda: None
    window.do_action = invoke
    window.items = [("plan", "Farm")]
    window.nb = SimpleNamespace(GetSelection=lambda: 1)
    window.plan_list = SimpleNamespace(SetSelection=select)
    window.export_plan = lambda: invoke("export")
    window.import_plan = lambda: invoke("import")
    window.copy_log_selection = lambda: invoke("copy")

    async def call(fn: Callable[[Any], Any]) -> Any:
        return fn(window)

    async def exercise() -> None:
        sdk = create_server(call)
        await sdk.call_tool("ui_tools_gem", {"pid": 24})
        with pytest.raises(ToolError, match="unavailable"):
            await sdk.call_tool("ui_tools_gem", {"pid": 13})
        window.action_items["tools_gem"].IsEnabled = lambda: False
        with pytest.raises(ToolError, match="unavailable"):
            await sdk.call_tool("ui_tools_gem", {"pid": 12})
        await sdk.call_tool("close_game", {"pid": 24})
        await sdk.call_tool("close_game", {"pid": 24, "force": True})
        assert events == [("tools_gem", 24), ("confirm", 24), ("force", 24)]
        with pytest.raises(ToolError, match="existing plan"):
            await sdk.call_tool("ui_export_plan", {"name": "missing"})
        await sdk.call_tool("ui_export_plan", {"name": "Farm"})
        await sdk.call_tool("ui_import_plan", {})
        await sdk.call_tool("ui_copy_log_selection", {})
        assert events[-3:] == [("export", 0), ("import", 0), ("copy", 0)]

    asyncio.run(exercise())


async def connect(url: str, token: str) -> None:
    async with httpx.AsyncClient(trust_env=False, timeout=10) as client:
        assert (await client.post(url)).status_code == 401
        client.headers["Authorization"] = "Bearer bad"
        assert (await client.post(url)).status_code == 401
        client.headers["Authorization"] = "Bearer " + token
        assert (await client.post(url, headers={"Origin": "https://example.org"})).status_code == 403
        assert (await client.post(url, headers={"Host": "invalid.example", "Content-Type": "application/json"})).status_code == 421
        async with streamable_http_client(url, http_client=client) as (reader, writer, _):
            async with ClientSession(reader, writer) as session:
                result = await session.initialize()
                assert result.serverInfo.name == "Uncle Farmer"
                assert any(t.name == "list_games" for t in (await session.list_tools()).tools)
                good, bad, unknown = await asyncio.gather(
                    session.call_tool("list_games", {}), session.call_tool("stop_run", {}),
                    session.call_tool("game_status", {"pid": 123}))
                assert not good.isError and bad.isError and unknown.isError


def test_transport_lifecycle(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def immediate(fn: Callable[..., Any], *args: Any) -> None:
        fn(*args)

    monkeypatch.setattr(wx, "CallAfter", immediate)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    errors: list[str] = []
    with socket.socket() as sock:
        sock.bind((HOST, 0))
        port = sock.getsockname()[1]
        bot = BotServer(frame(), errors.append, port=port)
        assert not bot.token and bot.worker is None
        bot.start()
        wait_for(lambda: bool(errors))
        wait_for(lambda: bot.worker is None)
        assert not bot.token
    errors.clear()

    def ready() -> bool:
        assert not errors, errors
        with socket.socket() as client:
            client.settimeout(0.1)
            return client.connect_ex((HOST, port)) == 0

    try:
        bot.start()
        first = bot.token
        bot.start()
        assert bot.token == first
        wait_for(ready)
        url = f"http://{HOST}:{port}/mcp"
        asyncio.run(connect(url, first))
        bot.stop()
        wait_for(lambda: bot.worker is None)

        # A new application instance can authenticate with the client's existing token.
        bot = BotServer(frame(), errors.append, port=port)
        bot.start()
        assert bot.token == first
        wait_for(ready)
        asyncio.run(connect(url, first))

        bot.stop(revoke=True)
        bot.start()
        assert first != bot.token

        def restarted() -> bool:
            try:
                with httpx.Client(trust_env=False, timeout=1) as client:
                    return client.post(url, headers={"Authorization": "Bearer " + first}).status_code == 401
            except httpx.TransportError:
                return False

        wait_for(restarted)
        asyncio.run(connect(url, bot.token))
    finally:
        bot.stop()
        bot.stop()
        wait_for(lambda: bot.worker is None)
    assert not errors
    assert not ready()


def test_disabled_server_invalidates_pending_dispatch(monkeypatch: pytest.MonkeyPatch) -> None:
    pending: list[Callable[[], None]] = []
    monkeypatch.setattr(wx, "CallAfter", pending.append)
    server = BotServer(frame(), pytest.fail)
    server.token = "old"
    ran: list[Any] = []

    async def exercise() -> None:
        cancelled = asyncio.create_task(server._call("old", ran.append))  # pyright: ignore[reportPrivateUsage]
        await asyncio.sleep(0)
        cancelled.cancel()
        with pytest.raises(asyncio.CancelledError):
            await cancelled
        pending.pop()()
        task = asyncio.create_task(server._call("old", ran.append))  # pyright: ignore[reportPrivateUsage]
        await asyncio.sleep(0)
        server.stop()
        pending.pop()()
        with pytest.raises(ValueError, match="disabled"):
            await task

    asyncio.run(exercise())
    assert not ran


def test_token_store_failure_leaves_the_listener_off(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    invalid_directory = tmp_path / "not-a-folder"
    invalid_directory.touch()
    monkeypatch.setenv("LOCALAPPDATA", str(invalid_directory))
    errors: list[str] = []
    server = BotServer(frame(), errors.append)

    server.start()

    assert server.token == "" and server.worker is None
    assert len(errors) == 1 and "load or save" in errors[0]
