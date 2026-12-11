"""MCP tools for the running bot and its game clients."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

from mcp.server.fastmcp.exceptions import ToolError

from . import atlas, dungeons, settings, travel
from .engine import activities, dungeon, keyboard, logout, plan, script
from .gui.mainparts.runs import run_text_and_profile, stoppable
from .i18n import _

if TYPE_CHECKING:
    from mcp.server.fastmcp import FastMCP

    from .gui.main import MainFrame
    from .gui.mainparts.base import Game, Item
    from .mcp_server import Call


def require_game(frame: MainFrame, pid: int) -> Game:
    for game in frame.games:
        if game[0] == pid:
            return game
    raise ToolError(f"Game PID {pid} is unavailable. Call list_games for current PIDs.")


def _status(frame: MainFrame, game: Game) -> dict[str, object]:
    pid, profile, location = game
    run = frame.runs.get(pid)
    waiting_until = logout.waiting(frame.waiting_bot(pid))
    if run is not None and run.stop_event.is_set():
        state = "stopping"
    elif waiting_until is not None:
        state = "login_wait"
    elif run is not None:
        state = "starting" if run.bot is None else "paused" if frame.is_paused(pid) else "running"
    elif frame.chain_active(pid):
        state = "character_chain"
    elif frame.transfer_active(pid):
        state = "arnebia_transfer"
    else:
        state = "idle"
    return {
        "pid": pid,
        "character": settings.profile_display(profile) if profile else None,
        "map": location,
        "state": state,
        "run": run.title if run is not None else None,
        "run_kind": run.kind if run is not None else None,
        "login_wait_until": waiting_until,
    }


def _start(frame: MainFrame, pid: int, item: Item) -> dict[str, object]:
    require_game(frame, pid)
    if pid in frame.runs:
        raise ToolError(f"Game PID {pid} already has a run.")
    if frame.waiting_bot(pid) is not None:
        raise ToolError(f"Game PID {pid} is waiting to log back in.")
    connected, profile = frame.game_character(pid)
    if not connected:
        raise ToolError(f"Game PID {pid} is unavailable.")
    if not profile:
        if item[0] != "script":
            raise ToolError("Log in first or start a saved script with a named login directive.")
        _, profile, problem = run_text_and_profile(item, None)
        if problem or not profile:
            raise ToolError(problem or "The saved script must name a login character.")
    message = frame.start(pid=pid, item=item, remote=True, profile=profile)
    if pid not in frame.runs:
        raise ToolError(message or "The run could not start.")
    return {"pid": pid, "message": message}


def run_errand(frame: MainFrame, pid: int, text: str, title: str, *, walk: bool = False) -> dict[str, object]:
    _, profile, _ = require_game(frame, pid)
    if not profile:
        raise ToolError("Wait for the game list to identify the logged-in character first.")
    if stoppable(frame, pid):
        raise ToolError(f"Game PID {pid} is busy. Stop the current run first.")
    if frame.waiting_bot(pid) is not None:
        raise ToolError(f"Game PID {pid} is waiting to log back in.")
    if not frame.run_errand(text, title, walk=walk, pid=pid, expect=profile):
        raise ToolError(f"Could not start {title} in game PID {pid}. Check that its character is logged in.")
    return {"pid": pid, "run": title, "state": "starting"}


def run_script_text(frame: MainFrame, pid: int, text: str) -> dict[str, object]:
    """Validate and dispatch an unsaved script through the app's errand runner."""
    try:
        main, _, _ = script.parse(text)
    except script.ScriptError as exc:
        raise ToolError(str(exc)) from exc
    if not main:
        raise ToolError("The script contains no commands.")
    if main[0].kind == "login":
        raise ToolError("Run a saved script for automatic login, or log in before using run_script.")
    return run_errand(frame, pid, text, "MCP script")


def register(server: FastMCP, call: Call) -> None:
    _register_queries(server, call)
    _register_runs(server, call)
    _register_walking(server, call)
    _register_controls(server, call)
    _register_close(server, call)
    _register_chain_and_transfer(server, call)


def _register_queries(server: FastMCP, call: Call) -> None:
    @server.tool()
    async def list_games() -> list[dict[str, object]]:
        """List the game's client PIDs, characters, locations and bot states as seen by Uncle Farmer."""
        return await call(lambda frame: [_status(frame, game) for game in frame.games])

    @server.tool()
    async def game_status(pid: int) -> dict[str, object]:
        """Read the current bot state for a game PID from list_games."""
        return await call(lambda frame: _status(frame, require_game(frame, pid)))

    @server.tool()
    async def list_run_items() -> dict[str, list[str]]:
        """List the exact names of saved plans and scripts available to start_run."""
        return await call(lambda _frame: {"plans": plan.names(), "scripts": plan.script_names()})

    @server.tool()
    async def list_activities() -> list[dict[str, object]]:
        """List the individual bot jobs and whether each supports check mode."""
        return [
            {"id": activity.key, "label": _(activity.label), "supports_check": activity.checks}
            for activity in activities.ACTIVITIES
        ]


def _register_runs(server: FastMCP, call: Call) -> None:
    @server.tool()
    async def start_run(pid: int, kind: Literal["plan", "script"], name: str) -> dict[str, object]:
        """Start a saved plan or script by its exact name in the specified game."""
        def start(frame: MainFrame) -> dict[str, object]:
            names = plan.names() if kind == "plan" else plan.script_names()
            if name not in names:
                raise ToolError(f"No saved {kind} is named {name!r}. Call list_run_items for available names.")
            return _start(frame, pid, (kind, name))

        return await call(start)

    @server.tool()
    async def run_script(pid: int, text: str) -> dict[str, object]:
        """Validate and run Uncle Farmer script text once as an errand in a logged-in game."""
        return await call(lambda frame: run_script_text(frame, pid, text))

    @server.tool()
    async def run_activity(pid: int, activity: str, check: bool = False) -> dict[str, object]:
        """Run a job from list_activities using the character's saved settings, or run its check mode."""
        entry = activities.BY_KEY.get(activity)
        if entry is None:
            raise ToolError(f"Unknown activity {activity!r}. Call list_activities for available IDs.")
        if check and not entry.checks:
            raise ToolError(f"Activity {activity!r} does not support check mode.")

        def start(frame: MainFrame) -> dict[str, object]:
            profile = require_game(frame, pid)[1]
            text = activity + (" check\n" if check else "\n")
            if activity == "dungeon" and not check and profile:
                text = dungeon.script(dungeon.config(settings.load_profile(profile)))
            return run_errand(frame, pid, text, _(entry.label))

        return await call(start)

    @server.tool()
    async def apply_keyboard_profile(pid: int, name: str) -> dict[str, object]:
        """Apply a saved keyboard profile to the character in the specified game."""
        return await call(lambda frame: run_errand(frame, pid, keyboard.command(name), _("Keyboard Manager")))

    @server.tool()
    async def run_trigger_stage(pid: int, stage: Literal["before", "after"]) -> dict[str, object]:
        """Run the character's saved Before farming or After farming sequence on its own."""
        return await call(lambda frame: _start(frame, pid, ("trigger", stage)))


def _register_walking(server: FastMCP, call: Call) -> None:
    @server.tool()
    async def walk_to_map(pid: int, map_id: int, cell: tuple[int, int] | None = None) -> dict[str, object]:
        """Use the walking assistant to go to an open-world map and optionally to its [x, y] coordinates."""
        def walk(frame: MainFrame) -> dict[str, object]:
            if map_id not in travel.open_maps():
                raise ToolError(f"Map ID {map_id} is unavailable to the walking assistant.")
            at = f" at {cell[0]},{cell[1]}" if cell else ""
            title = _("Walk to {where}", where=atlas.label(map_id))
            return run_errand(frame, pid, f"go {map_id}{at}\n", title, walk=True)

        return await call(walk)

    @server.tool()
    async def walk_to_dungeon(pid: int, name: str, talk: bool = False) -> dict[str, object]:
        """Use the walking assistant to go to a known dungeon entrance and optionally talk to its NPC."""
        def walk(frame: MainFrame) -> dict[str, object]:
            entrance = dungeons.find(name)
            if entrance is None:
                raise ToolError(f"No unique entrance matches {name!r}.")
            name_found = entrance["name"]
            words = name_found.replace('"', "").replace("\r", " ").replace("\n", " ")
            text = f'go dungeon "{words}"' + (" talk\n" if talk else "\n")
            return run_errand(frame, pid, text, _("Walk to {where}", where=name_found), walk=True)

        return await call(walk)


def _register_close(server: FastMCP, call: Call) -> None:
    @server.tool()
    async def close_game(pid: int, force: Literal[True]) -> dict[str, bool]:
        """Terminate the specified game. Set force=true to authorize immediate termination."""
        def close(frame: MainFrame) -> dict[str, bool]:
            _, profile, _ = require_game(frame, pid)
            return {"close_requested": frame.kill_game(pid, profile, confirm=False, remote=True)}

        return await call(close)

def _register_controls(server: FastMCP, call: Call) -> None:
    @server.tool()
    async def stop_run(pid: int) -> dict[str, object]:
        """Request a stop for this game's bot, character chain, or arnebia transfer."""
        def stop(frame: MainFrame) -> dict[str, object]:
            require_game(frame, pid)
            active = stoppable(frame, pid)
            if active:
                frame.stop(pid)
            return {"pid": pid, "stop_requested": active}

        return await call(stop)

    @server.tool()
    async def stop_all_runs() -> dict[str, bool]:
        """Stop every bot and cancel automatic carry-on, character chains and arnebia transfers."""
        def stop(frame: MainFrame) -> dict[str, bool]:
            frame.stop_all()
            return {"stop_requested": True}

        return await call(stop)

    @server.tool()
    async def set_run_paused(pid: int, paused: bool) -> dict[str, object]:
        """Pause or resume a running bot. Repeating the same request keeps the existing state."""
        def set_paused(frame: MainFrame) -> dict[str, object]:
            require_game(frame, pid)
            run = frame.runs.get(pid)
            if run is None or run.bot is None or run.stop_event.is_set():
                raise ToolError(f"Game PID {pid} has no active bot to pause or resume.")
            if frame.waiting_bot(pid) is not None:
                raise ToolError(f"Game PID {pid} is waiting to log back in. Use resume_login_wait to end the wait.")
            if frame.is_paused(pid) != paused:
                frame.toggle_pause(pid)
            return {"pid": pid, "paused": frame.is_paused(pid)}

        return await call(set_paused)

    @server.tool()
    async def resume_login_wait(pid: int) -> dict[str, object]:
        """End an active temporary logout wait and let its character log back in."""
        def resume(frame: MainFrame) -> dict[str, object]:
            require_game(frame, pid)
            bot = frame.waiting_bot(pid)
            requested = bot is not None and logout.cut_short(bot)
            if requested:
                frame.say(_("Logging back in now."), frame.runs.get(pid))
                frame.sync_pause()
            return {"pid": pid, "login_requested": requested}

        return await call(resume)


def _register_chain_and_transfer(server: FastMCP, call: Call) -> None:
    @server.tool()
    async def start_character_chain(pid: int) -> dict[str, object]:
        """Start the saved character chain in the specified game."""
        def start(frame: MainFrame) -> dict[str, object]:
            require_game(frame, pid)
            previous = frame.chain_state
            message = frame.start_chain(pid)
            if frame.chain_state is previous:
                raise ToolError(message)
            return {"pid": pid, "message": message}

        return await call(start)

    @server.tool()
    async def start_arnebia_transfer(pid: int) -> dict[str, object]:
        """Start the saved arnebia transfer in the specified game."""
        def start(frame: MainFrame) -> dict[str, object]:
            require_game(frame, pid)
            previous = frame.transfer_job
            message = frame.start_transfer(pid)
            if frame.transfer_job is previous:
                raise ToolError(message)
            return {"pid": pid, "message": message}

        return await call(start)
