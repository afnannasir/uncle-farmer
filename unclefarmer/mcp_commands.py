"""Individual script actions and desktop commands. Dialogs still require local interaction."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal

from . import shortcuts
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


# Commands operating on a specific game must never inherit some other user's current selection.
_GAME = {
    "game_status", "game_show", "game_mute", "game_unmute", "character_settings", "character_bag",
    "character_scan", "character_export", "character_import", "messages_chat", "messages_private",
    "run_walk", "run_results", "run_speak_results", "run_autopilot", "run_chain", "run_schedules",
}
# These have non-interactive equivalents with explicit targeting and error reporting.
DIRECT = {"run_start": "start_run", "run_toggle": "start_run", "run_pause": "set_run_paused", "run_stop": "stop_run",
          "run_stop_all": "stop_all_runs", "tools_collection": "bot_sell_collection",
          "tools_shards": "bot_sell_shards", "tools_clean": "bot_clean_bag", "tools_store": "bot_store_items",
          "tools_restock": "bot_restock", "tools_prices": "bot_update_shard_prices"}


def _desktop(server: FastMCP, call: Call, action: shortcuts.Action) -> None:
    key = action.id

    def invoke(frame: Any, pid: int | None = None) -> str:
        if pid is not None:
            if not any(g[0] == pid for g in frame.games):
                raise ValueError("Game unavailable. Refresh list_games.")
            frame.select_game(pid)
            if frame.selected_pid() != pid:
                raise ValueError("Cannot select that game.")
        frame.sync_action_menus()
        item = frame.action_items.get(key)
        if key not in frame.action_handlers or (item is not None and not item.IsEnabled()):
            raise ValueError("This command is currently unavailable.")
        frame.do_action(key)
        return "Desktop command dispatched. Check the bot window for the outcome."

    async def game(pid: int) -> str:
        return await call(lambda frame: invoke(frame, pid))

    async def global_action() -> str:
        return await call(invoke)

    async def plan(kind: Literal["plan", "script"], name: str) -> str:
        def select(frame: Any) -> str:
            target = (kind, name)
            if target not in frame.items or (key == "plans_duplicate" and kind != "plan"):
                raise ValueError("Select an existing compatible plan or script.")
            index = frame.items.index(target)
            (frame.plan_list if frame.nb.GetSelection() == 1 else frame.what).SetSelection(index)
            return invoke(frame)
        return await call(select)

    if key in {"plans_edit", "plans_duplicate"}:
        handler = plan
    elif key in _GAME or key.startswith("tools_"):
        handler = game
    else:
        handler = global_action
    title = f"{action.group} / {action.label}".replace("&", "")
    server.add_tool(handler, name="ui_" + key, description=(
        f"Invoke {title} on the desktop. Dialogs require local interaction and may wait for the user."))


def register(server: FastMCP, call: Call) -> None:
    for word in script.COMMANDS:
        if word not in DIRECTIVES:
            _command(server, call, word)
    for action in shortcuts.ACTIONS:
        if action.id not in DIRECT:
            _desktop(server, call, action)

    @server.tool()
    async def ui_import_plan() -> str:
        """Open the desktop file picker to import a plan. Confirm any replacement locally."""
        await call(lambda frame: frame.import_plan())
        return "Import dialog closed. Check list_plans for the saved plan."

    @server.tool()
    async def ui_export_plan(name: str) -> str:
        """Choose a local export destination for an existing plan on the desktop."""
        def export(frame: Any) -> None:
            if ("plan", name) not in frame.items:
                raise ValueError("Select an existing plan.")
            index = frame.items.index(("plan", name))
            (frame.plan_list if frame.nb.GetSelection() == 1 else frame.what).SetSelection(index)
            frame.export_plan()
        await call(export)
        return "Export dialog closed. Check the chosen destination."

    @server.tool()
    async def ui_copy_log_selection() -> str:
        """Copy the current desktop log selection to the local clipboard."""
        await call(lambda frame: frame.copy_log_selection())
        return "Copy command dispatched."
