"""Live game information and speech control exposed through MCP."""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING, Annotated, Any, Literal

from mcp.server.fastmcp.exceptions import ToolError
from pydantic import Field

from . import jsonio, settings, stats
from .engine import market
from .link import AgentError, AgentLink
from .mcp_actions import require_game

if TYPE_CHECKING:
    from mcp.server.fastmcp import FastMCP

    from .chat import Feed
    from .gui.main import MainFrame
    from .mcp_server import Call


_PUBLIC_CHANNELS = {"global": "0", "map": "1", "nearby": "2"}
_RESULT_FIELDS = (
    "character", "run", "kind", "start", "minutes", "kills", "deaths", "chests", "arnebia", "shards", "items",
    "picked", "used", "contribution", "merit", "experience", "experience_lost", "levels", "level", "xp_needed",
)


def _agent_json(pid: int, command: Literal["mem state", "mem bag"]) -> object:
    try:
        with AgentLink(pid=pid, timeout=3) as agent:
            return agent.json(command)
    except (AgentError, OSError, ValueError) as exc:
        raise ToolError(f"Could not read the game at PID {pid}.") from exc


def _select(row: object, fields: tuple[str, ...]) -> dict[str, Any]:
    if not jsonio.is_object(row):
        return {}
    return {field: row[field] for field in fields if field in row}


async def _state(call: Call, pid: int) -> dict[str, Any]:
    await call(lambda frame: require_game(frame, pid))
    data = await asyncio.to_thread(_agent_json, pid, "mem state")
    if not jsonio.is_object(data) or not data.get("ok") or not jsonio.is_object(data.get("self")):
        raise ToolError(f"Game PID {pid} did not return a logged-in character.")
    return data


def _public_feed(frame: MainFrame, pid: int) -> Feed:
    require_game(frame, pid)
    feed = frame.chats.get(pid)
    if feed is None or feed.unsupported:
        raise ToolError(f"Chat is unavailable for game PID {pid}.")
    return feed


def _set_speech(pid: int, want: str) -> None:
    try:
        with AgentLink(pid=pid, timeout=3) as agent:
            now = agent.send("speech")
            if now not in ("on", "off") or (now != want and agent.send("speech " + want) != want):
                raise ToolError(f"Game PID {pid} did not accept the speech setting.")
    except (AgentError, OSError) as exc:
        raise ToolError(f"Could not change speech for game PID {pid}.") from exc


def register(server: FastMCP, call: Call) -> None:
    _register_market(server, call)

    @server.tool()
    async def get_character_state(pid: int) -> dict[str, Any]:
        """Read character position, HP, map, and the most recently seen character sheet values."""
        data = await _state(call, pid)
        me = data["self"]
        return {"pid": pid, "map": _select(data.get("map"), ("id", "name")),
                "character": _select(me, ("name", "x", "y", "hp", "maxhp", "class")),
                "last_seen_sheet": _select(me.get("sheet"), ("level", "mp", "maxmp", "load", "maxload", "drop_seconds",
                                                             "contribution", "xp_needed", "merit"))}

    @server.tool()
    async def nearby_entities(pid: int, limit: Annotated[int, Field(ge=1, le=100)] = 30) -> list[dict[str, Any]]:
        """List nearby entities in the current map, nearest first, with positions and visible HP."""
        data = await _state(call, pid)
        me = data["self"]
        x, y = me.get("x"), me.get("y")
        if not isinstance(x, (int, float)) or not isinstance(y, (int, float)):
            raise ToolError(f"Game PID {pid} did not return its character position.")
        rows: object = data.get("entities")
        if not jsonio.is_array(rows):
            return []
        entities = [row for row in rows if jsonio.is_object(row) and row.get("id") != me.get("id")
                    and isinstance(row.get("x"), (int, float)) and isinstance(row.get("y"), (int, float))]
        entities.sort(key=lambda row: (row["x"] - x) ** 2 + (row["y"] - y) ** 2)
        return [_select(row, ("name", "kind", "x", "y", "hp", "maxhp")) for row in entities[:limit]]

    @server.tool()
    async def bag_inventory(pid: int) -> list[dict[str, Any]]:
        """List bag item names and stack counts without changing the game UI."""
        await call(lambda frame: require_game(frame, pid))
        rows = await asyncio.to_thread(_agent_json, pid, "mem bag")
        if not jsonio.is_array(rows):
            raise ToolError(f"Game PID {pid} did not return its bag.")
        return [_select(row, ("name", "count")) for row in rows if jsonio.is_object(row)]

    @server.tool()
    async def read_public_chat(pid: int, channel: Literal["global", "map", "nearby"],
                               limit: Annotated[int, Field(ge=1, le=100)] = 30) -> list[dict[str, Any]]:
        """Read recently received public text lines from a specific game and channel."""
        feed: Feed = await call(lambda frame: _public_feed(frame, pid))
        key = _PUBLIC_CHANNELS[channel]
        lines = [line for line in feed.buffer(key) if line.get("channel") == key and not line.get("voice")]
        return [_select(line, ("when", "name", "text", "mine")) for line in lines[-limit:]]

    @server.tool()
    async def game_results(pid: int, limit: Annotated[int, Field(ge=1, le=50)] = 10) -> dict[str, Any]:
        """Read the current run tally and recent saved results for the character in this game."""
        def current(frame: MainFrame) -> tuple[str | None, stats.Record | None]:
            _, profile, _ = require_game(frame, pid)
            run = frame.runs.get(pid)
            return profile, run.tally.result() if run and run.tally else None

        profile, live = await call(current)
        past = await asyncio.to_thread(stats.runs, profile, kind=None) if profile else []
        return {"live": _select(live, _RESULT_FIELDS) if live is not None else None,
                "history": [_select(row, _RESULT_FIELDS) for row in reversed(past[-limit:])]}

    @server.tool()
    async def set_game_speech(pid: int, enabled: bool) -> dict[str, Any]:
        """Mute or unmute game speech for a specific game PID."""
        await call(lambda frame: require_game(frame, pid))
        want = "on" if enabled else "off"
        await asyncio.to_thread(_set_speech, pid, want)

        def remember(frame: MainFrame) -> None:
            require_game(frame, pid)
            run = frame.runs.get(pid)
            if run is not None:
                run.speech_choice = want
            frame.silenced.add(pid)

        await call(remember)
        return {"pid": pid, "enabled": enabled}


def _register_market(server: FastMCP, call: Call) -> None:
    @server.tool()
    async def market_catalog(pid: int, offset: Annotated[int, Field(ge=0)] = 0,
                             limit: Annotated[int, Field(ge=1, le=100)] = 50) -> dict[str, Any]:
        """Read a page of the saved market list for this game's server, with the same fallback as Market."""
        _, profile, _ = await call(lambda frame: require_game(frame, pid))
        rows, header = await asyncio.to_thread(market.load_list, settings.profile_server(profile or ""))
        return {"total": len(rows), "items": [row.to_json() for row in rows[offset:offset + limit]],
                "source": _select(header, ("made", "shipped", "lots", "sellers_counted"))}

    @server.tool()
    async def market_results(pid: int, offset: Annotated[int, Field(ge=0)] = 0,
                             limit: Annotated[int, Field(ge=1, le=100)] = 50) -> dict[str, Any]:
        """Read progress and a page of lots from the latest bot_market job in this game within 24 hours."""
        await call(lambda frame: require_game(frame, pid))
        data = await asyncio.to_thread(market.read_file, market.job_file(market.STATUS_FILE, pid))
        if data.get("started", 0) < time.time() - 86400:
            raise ToolError("No recent market job for this game.")
        result = _select(data, ("job", "query", "state", "started", "updated", "pages", "lots_read", "summary"))
        lots = data.get("lots", [])
        result["total"] = len(lots)
        result["lots"] = [lot.to_json() for row in lots[offset:offset + limit]
                          if jsonio.is_object(row) and (lot := market.Lot.from_json(row))]
        return result
