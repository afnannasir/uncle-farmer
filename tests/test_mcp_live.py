"""Live MCP tools use the requested game and return only their documented fields."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any, cast

import pytest
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError

from unclefarmer import chat, mcp_live
from unclefarmer.engine import market


@pytest.fixture
def tools() -> tuple[Any, Callable[..., Any]]:
    frame = SimpleNamespace(games=[(42, "Hero", "Prairie")], chats={}, runs={}, silenced=set[int]())
    server = FastMCP("Test live tools")

    async def dispatch(action: Callable[[Any], Any]) -> Any:
        return action(frame)

    mcp_live.register(server, dispatch)

    def invoke(tool: str, **arguments: Any) -> Any:
        _, structured = cast(tuple[object, dict[str, Any]], asyncio.run(server.call_tool(tool, arguments)))
        return structured

    return frame, invoke


def test_live_queries_return_selected_game_fields(tools: tuple[Any, Callable[..., Any]],
                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    _, invoke = tools

    def read(pid: int, command: str) -> object:
        assert pid == 42
        if command == "mem bag":
            return [{"name": "Potion", "count": 5, "uid": 10}]
        assert command == "mem state"
        return {"ok": True, "_account": "secret", "map": {"id": 123, "name": "Prairie"},
                "self": {"id": 1, "name": "Hero", "x": 2, "y": 2, "sheet": {"level": 7, "password": "secret"}},
                "entities": [{"id": 1, "name": "Hero", "x": 2, "y": 2},
                             {"id": -2, "name": "Wolf", "x": 7, "y": 8},
                             {"id": -3, "name": "Rabbit", "x": 3, "y": 4, "rawx": 192}]}

    monkeypatch.setattr(mcp_live, "_agent_json", read)
    assert invoke("get_character_state", pid=42) == {
        "pid": 42, "map": {"id": 123, "name": "Prairie"}, "character": {"name": "Hero", "x": 2, "y": 2},
        "last_seen_sheet": {"level": 7},
    }
    assert invoke("nearby_entities", pid=42, limit=1) == {"result": [{"name": "Rabbit", "x": 3, "y": 4}]}
    assert invoke("bag_inventory", pid=42) == {"result": [{"name": "Potion", "count": 5}]}
    with pytest.raises(ToolError, match="PID 99 is unavailable"):
        invoke("bag_inventory", pid=99)
    with pytest.raises(ToolError, match="less than or equal to 100"):
        invoke("nearby_entities", pid=42, limit=101)


def test_chat_keeps_only_public_text(tools: tuple[Any, Callable[..., Any]]) -> None:
    frame, invoke = tools

    def buffer(key: str) -> list[dict[str, Any]]:
        assert key == "1"
        return [{"channel": "1", "name": "Player", "text": "On the map", "peer_id": 123},
                {"channel": "private", "name": "Friend", "text": "Secret"},
                {"channel": "1", "name": "Player", "voice": "clip"}]

    frame.chats[42] = SimpleNamespace(unsupported=False, buffer=buffer)
    assert invoke("read_public_chat", pid=42, channel="map") == {"result": [{"name": "Player", "text": "On the map"}]}
    with pytest.raises(ToolError):
        invoke("read_public_chat", pid=42, channel="private")


@pytest.fixture
def outgoing_chat(tools: tuple[Any, Callable[..., Any]], monkeypatch: pytest.MonkeyPatch
                  ) -> tuple[list[str], Callable[..., Any]]:
    frame, invoke = tools
    feed = chat.Feed(42)
    frame.chats[42] = feed
    frame.runs[42] = object()
    commands: list[str] = []

    def ask(command: str) -> str:
        commands.append(command)
        return {"idof Player Name": "1205", "idof Missing": "0", "say 3 refused": "not in a gang",
                "pm 1205 refused": "not available"}.get(command, "sent")

    def character(pid: int) -> tuple[bool, str]:
        return pid == 42, "Hero"

    monkeypatch.setattr(feed, "_ask", ask)
    monkeypatch.setattr(mcp_live, "character_in", character)
    return commands, invoke


@pytest.mark.parametrize(("channel", "room_id", "command"), [
    ("global", None, "say 0 hello world"),
    ("map", None, "say 1 hello world"),
    ("nearby", None, "say 2 hello world"),
    ("gang", None, "say 3 hello world"),
    ("team", None, "say 4 hello world"),
    ("international", 99, "sayin 5 99 hello world"),
    ("private_channel", 99, "sayin 6 99 hello world"),
])
def test_send_chat_on_a_running_game(outgoing_chat: tuple[list[str], Callable[..., Any]],
                                    channel: str, room_id: int | None, command: str) -> None:
    commands, invoke = outgoing_chat
    assert invoke("send_chat_message", pid=42, channel=channel, room_id=room_id, text=" hello\nworld ") == {
        "pid": 42, "channel": channel, "room_id": room_id, "queued": True,
    }
    assert commands == [command]


def test_send_private_message_by_name_or_id(outgoing_chat: tuple[list[str], Callable[..., Any]]) -> None:
    commands, invoke = outgoing_chat
    for recipient in (" Player Name ", "1205"):
        assert invoke("send_private_message", pid=42, recipient=recipient, text="Hello") == {
            "pid": 42, "recipient_id": 1205, "queued": True,
        }
    assert commands == ["idof Player Name", "pm 1205 Hello", "pm 1205 Hello"]


def test_chat_reports_game_refusals(outgoing_chat: tuple[list[str], Callable[..., Any]]) -> None:
    commands, invoke = outgoing_chat
    with pytest.raises(ToolError, match="not in a gang"):
        invoke("send_chat_message", pid=42, channel="gang", text="refused")
    with pytest.raises(ToolError, match="not available"):
        invoke("send_private_message", pid=42, recipient="1205", text="refused")
    with pytest.raises(ToolError, match="Unknown player"):
        invoke("send_private_message", pid=42, recipient="Missing", text="Hello")
    assert commands == ["say 3 refused", "pm 1205 refused", "idof Missing"]


def test_chat_rejects_invalid_input_without_sending(outgoing_chat: tuple[list[str], Callable[..., Any]]) -> None:
    commands, invoke = outgoing_chat
    for text in ("  ", "invalid\x00text", "a" * 301):
        with pytest.raises(ToolError, match="1 to 300"):
            invoke("send_chat_message", pid=42, channel="team", text=text)
    with pytest.raises(ToolError, match="Room IDs apply only"):
        invoke("send_chat_message", pid=42, channel="team", room_id=1, text="Hello")
    with pytest.raises(ToolError):
        invoke("send_chat_message", pid=42, channel="private", text="Hello")
    with pytest.raises(ToolError):
        invoke("send_chat_message", pid=42, channel="international", room_id=0, text="Hello")
    with pytest.raises(ToolError, match="Unknown player"):
        invoke("send_private_message", pid=42, recipient="2147483648", text="Hello")
    assert commands == []


def test_chat_blocks_a_stale_sender(outgoing_chat: tuple[list[str], Callable[..., Any]],
                                    monkeypatch: pytest.MonkeyPatch) -> None:
    commands, invoke = outgoing_chat
    def character(pid: int) -> tuple[bool, str]:
        return pid == 42, "DifferentCharacter"

    monkeypatch.setattr(mcp_live, "character_in", character)
    with pytest.raises(ToolError, match="character or server changed"):
        invoke("send_chat_message", pid=42, channel="team", text="Hello")
    with pytest.raises(ToolError, match="character or server changed"):
        invoke("send_private_message", pid=42, recipient="1205", text="Hello")
    assert commands == []


def test_results_and_speech_use_the_requested_game(tools: tuple[Any, Callable[..., Any]],
                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    frame, invoke = tools

    def runs(profile: str, kind: str | None) -> list[dict[str, Any]]:
        assert profile == "Hero" and kind is None
        return [{"run": "First"}, {"run": "Last", "profile": "internal key"}]

    def speech(pid: int, want: str) -> None:
        assert (pid, want) == (42, "off")

    frame.runs[42] = SimpleNamespace(tally=SimpleNamespace(result=lambda: {"kills": 12}), speech_choice=None)
    monkeypatch.setattr(mcp_live.stats, "runs", runs)
    monkeypatch.setattr(mcp_live, "_set_speech", speech)
    assert invoke("game_results", pid=42, limit=1) == {"live": {"kills": 12}, "history": [{"run": "Last"}]}
    assert invoke("set_game_speech", pid=42, enabled=False) == {"pid": 42, "enabled": False}
    assert frame.runs[42].speech_choice == "off" and frame.silenced == {42}


def test_market_pages_are_scoped_and_expire(tools: tuple[Any, Callable[..., Any]],
                                            monkeypatch: pytest.MonkeyPatch) -> None:
    _, invoke = tools
    rows = [market.ListRow(1, name) for name in ("A", "B")]
    data = {"started": time.time(), "lots": [market.Lot(1, 1, "A", 3, 25).to_json()], "private": "hidden"}

    def load(server: str) -> tuple[list[market.ListRow], dict[str, Any]]:
        return rows, {"shipped": True}

    def read(path: str) -> dict[str, Any]:
        assert path == market.job_file(market.STATUS_FILE, 42)
        return data

    monkeypatch.setattr(market, "load_list", load)
    monkeypatch.setattr(market, "read_file", read)
    assert invoke("market_catalog", pid=42, offset=1, limit=1)["items"] == [rows[1].to_json()]
    result = invoke("market_results", pid=42)
    assert result["lots"] == data["lots"] and "private" not in result
    data["started"] = 0
    with pytest.raises(ToolError, match="No recent"):
        invoke("market_results", pid=42)
