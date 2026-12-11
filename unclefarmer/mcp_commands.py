"""Expose individual commands from Uncle Farmer’s script language."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .engine import activities, script
from .mcp_actions import run_script_text
from .mcp_server import Call

if TYPE_CHECKING:
    from mcp.server.fastmcp import FastMCP

# These only make sense inside a program, or as a saved script's login directive.
DIRECTIVES = frozenset((*script.BLOCKS, "login", "end_at", "keep_drop", "keep_level", "triggers",
                        "set", "stop_when", "stop", "break", "call", "elif", "else", "end"))
NO_ARGS = {"heal", "hearthstone", "manage_team", "restock", "clean_bag", "sell_shards",
           "update_shard_prices", "store_items"}
OPTIONAL = {"farm", "survey", "sell_collection", "construction_scan", "chores", "dungeon"}
EXTRA_HELP = {
    "market": "market scan [sellers] | search [options] | seller <ids> | buy [options]",
    "chat": "chat <room> <text> — send to " + ", ".join(script.CHAT_ROOMS),
    "wait_until": "wait_until <condition> [timeout=N] — wait for a game condition",
    "use": "use <item name> — use an item from the bag",
    "manage_team": "manage_team — set up and manage the configured team until stopped",
}


def _command(server: FastMCP, call: Call, word: str) -> None:
    async def run(pid: int, tail: str) -> Any:
        if len(tail.splitlines()) > 1 or any(c in tail for c in "\r\n\0"):
            raise ValueError("Supply one command's arguments only.")
        return await call(lambda frame: run_script_text(frame, pid, (word + " " + tail).rstrip()))

    async def simple(pid: int) -> Any:
        return await run(pid, "")

    async def checkable(pid: int, check: bool = False) -> Any:
        return await run(pid, "check" if check else "")

    async def optional(pid: int, arguments: str = "") -> Any:
        return await run(pid, arguments)

    async def required(pid: int, arguments: str) -> Any:
        if not arguments.strip():
            raise ValueError(f"{word} needs arguments.")
        return await run(pid, arguments)

    help_line = next((line.strip() for line in (script.__doc__ or "").splitlines()
                      if line.startswith("    " + word + " ")), word)
    usage = EXTRA_HELP.get(word, help_line)
    description = f"Start on an idle game PID. {usage}."
    if word in NO_ARGS:
        handler = simple
    elif word in OPTIONAL:
        handler = optional
    elif word in activities.BY_KEY and activities.get(word).checks:
        handler = checkable
        description += " Set check=true for the bot's check mode."
    else:
        handler = required
    if handler in (optional, required):
        description += " Supply arguments in script syntax without the first word. See get_script_commands."
    server.add_tool(handler, name="bot_" + word, description=description, structured_output=False)


def register(server: FastMCP, call: Call) -> None:
    for word in script.COMMANDS:
        if word not in DIRECTIVES:
            _command(server, call, word)
