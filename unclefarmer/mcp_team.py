"""Direct game and team actions through the wx and bot threads."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Annotated, Any, Literal

from mcp.server.fastmcp.exceptions import ToolError
from pydantic import Field

from . import nearby, settings, stats
from .engine import follow, logout, team
from .engine.botparts.base import Stopped
from .engine.runner import Run
from .gui.mainparts.runs import chain_owns
from .mcp_actions import require_game, run_errand

if TYPE_CHECKING:
    from mcp.server.fastmcp import FastMCP

    from .engine.bot import Bot
    from .gui.main import MainFrame
    from .mcp_server import Call

type Job = Callable[[Bot], None]


class _JobRun(Run):
    """An idle game's bot job uses the normal run lifecycle and owns its connection."""

    job: Job

    def _reconnect_saved_character(self, bot: Bot, agent: int) -> bool:
        return False

    def _play(self, bot: Bot) -> str | None:
        bot.check()
        self.job(bot)
        return None


def _available(frame: MainFrame, pid: int) -> None:
    require_game(frame, pid)
    if frame.waiting_bot(pid) is not None:
        raise ToolError(f"Game PID {pid} is waiting to log back in.")
    if chain_owns(frame, pid):
        raise ToolError(f"Game PID {pid} is reserved by a character chain or transfer.")


def _queue(frame: MainFrame, pid: int, title: str, job: Job) -> str:
    _available(frame, pid)
    run = frame.run_for(pid)
    if run is not None:
        bot = run.bot
        if bot is None or run.stop_event.is_set():
            raise ToolError(f"Game PID {pid} has a run that is starting or stopping.")
        bot.requests.put(job)
        return f"{title} queued for the running bot. Check the app log for the outcome."
    connected, profile = frame.game_character(pid)
    if not connected or not profile:
        raise ToolError(f"Log in to a character in game PID {pid} first.")
    errand = _JobRun("", title, pid, frame.on_log, frame.on_done, walk=True, clock=frame.clock)
    errand.job = job
    errand.expected_profile = profile
    errand.kind = "errand"
    # Leave Run.profile unset until its live identity check, so a sign-out cannot trigger startup login.
    errand.character = settings.profile_name(profile)
    errand.locate = frame.locate
    errand.last_seen = frame.last_seen
    frame.runs[pid] = errand
    frame.last_line[pid] = "Starting"
    frame.label_games()
    frame.update_buttons()
    errand.start()
    return f"{title} started. Check the app log for the outcome."


def _name(player: str) -> str:
    name = player.strip()
    if not name or any(c in name for c in '"\\') or not name.isprintable():
        raise ToolError("Supply a single player name.")
    return name


def _follower(frame: MainFrame, pid: int) -> Bot:
    _available(frame, pid)
    run = frame.run_for(pid)
    bot = run.bot if run is not None and not run.stop_event.is_set() else None
    if bot is None or not (getattr(run, "follows", None) or getattr(bot, "following", None)):
        raise ToolError(f"Game PID {pid} has no active follower.")
    return bot


def _result(bot: Bot, result: tuple[bool, str]) -> None:
    success, message = result
    bot.log(message, speak=not success)


def _snapshot(frame: MainFrame, pid: int) -> dict[str, Any]:
    require_game(frame, pid)
    snap = frame.snapshot(pid)
    if not snap or not snap.get("self"):
        raise ToolError(f"No logged-in character is readable in game PID {pid}.")
    return snap


def _register_following(server: FastMCP, call: Call) -> None:
    @server.tool()
    async def follow_player(pid: int, player: str) -> str:
        """Follow a named player. Stop an existing run in this game before following."""
        name = _name(player)

        def begin(frame: MainFrame) -> str:
            _available(frame, pid)
            if frame.run_for(pid) is not None:
                raise ToolError("Stop the current run before starting to follow.")
            connected, profile = frame.game_character(pid)
            if not connected or not profile or not settings.is_profile_of(profile, require_game(frame, pid)[1]):
                raise ToolError("Log in to a character before following.")
            return frame.follow_for(pid, name, lambda line: frame.log(line, speak=True, who=profile)) or "Following."

        return await call(begin)

    @server.tool()
    async def unfollow_player(pid: int) -> str:
        """Stop following a player in the specified game."""
        def stop(frame: MainFrame) -> str:
            _follower(frame, pid)
            run = frame.runs[pid]
            if getattr(run, "follows", None):
                return frame.unfollow(pid) or "Stopped following."
            frame.stop(pid)
            return "Stop requested for the follower."

        return await call(stop)

    @server.tool()
    async def set_follow_buffs(pid: int, enabled: bool) -> bool:
        """Enable or disable buffing during a follow."""
        def change(frame: MainFrame) -> bool:
            _follower(frame, pid).follow_buffs = enabled
            return enabled

        return await call(change)

    @server.tool()
    async def set_follow_respawn(pid: int, method: Literal["crystal", "map", "city", "ask"]) -> str:
        """Choose the follower's respawn method or clear it with ask. Answers a pending respawn when present."""
        def change(frame: MainFrame) -> str:
            bot = _follower(frame, pid)
            if method != "ask" and getattr(bot, "respawn_asked", False):
                bot.respawn_answer = method
                return f"Pending respawn answered with {method}."
            bot.follow_respawn = None if method == "ask" else method
            return f"Follower respawn preference set to {method}."

        return await call(change)


def _register_team(server: FastMCP, call: Call) -> None:
    @server.tool()
    async def accept_team_application(pid: int, player: str) -> str:
        """Accept the named player's existing application to join the character's team."""
        name = _name(player)
        return await call(lambda frame: _queue(frame, pid, "Accept team application",
                                               lambda bot: _result(bot, team.accept_application(bot, name))))

    @server.tool()
    async def transfer_team_leadership(pid: int, player: str, member_id: int | None = None) -> str:
        """Transfer team leadership to a named current member, optionally by exact member ID."""
        name = _name(player)
        return await call(lambda frame: _queue(frame, pid, "Transfer team leadership",
                     lambda bot: _result(bot, team.make_leader(bot, name, member_id=member_id))))

    @server.tool()
    async def leave_team(pid: int) -> str:
        """Leave the specified character's current team."""
        return await call(lambda frame: _queue(frame, pid, "Leave team", lambda bot: _result(bot, team.leave(bot))))


def _register_travel(server: FastMCP, call: Call) -> None:
    @server.tool()
    async def return_home(pid: int) -> str:
        """Return to the farm's start, or use the hearthstone if no starting point is known."""
        def dispatch(frame: MainFrame) -> str:
            _available(frame, pid)
            run = frame.run_for(pid)
            idle_start = frame.farm_start_for(pid) if run is None else None
            if idle_start:
                text = "go %d at %d,%d" % idle_start
                run_errand(frame, pid, text, "Return to farm start", walk=True)
                return "The walking assistant started toward the farm's starting point."

            def home(bot: Bot) -> None:
                point = getattr(bot, "start_place", None) if run is not None and not run.walk else None
                if point:
                    bot.end_place = ("place", point[0], [point[1], point[2]])
                    stopped = Stopped("Returning to where farming started.")
                    stopped.asked = True
                    raise stopped
                if bot.go_home(tries=2):
                    if run is not None:
                        stopped = Stopped("Returned home.")
                        stopped.asked = True
                        raise stopped
                else:
                    bot.log("The hearthstone didn't work.", speak=True)

            return _queue(frame, pid, "Return home", home)

        return await call(dispatch)

    @server.tool()
    async def wait_logged_out(pid: int, minutes: Annotated[int, Field(ge=1, le=logout.MOST_MINUTES)]) -> str:
        """Log out temporarily, wait, and log back in using the character's saved account."""
        return await call(lambda frame: _queue(frame, pid, "Temporary logout",
                                               lambda bot: logout.wait_out(bot, minutes, "MCP", bot.log)))

    @server.tool()
    async def come_to_player(pid: int, player: str, location: str = "") -> str:
        """Approach a named player, optionally using a map name or the game's copied location text."""
        name = _name(player)
        mid, cell = follow.parse_location(location)
        if location.strip() and mid is None:
            raise ToolError("Could not identify the location. Give a map or the game's copied location text.")

        def dispatch(frame: MainFrame) -> str:
            run = frame.run_for(pid)

            def come(bot: Bot) -> None:
                bot.log(follow.come_to(bot, name, mid, cell))
                if run is not None and getattr(run, "follows", None) != name.lower():
                    stopped = Stopped(f"Approached {name}.")
                    stopped.stay = True
                    raise stopped

            return _queue(frame, pid, "Come to player", come)

        return await call(dispatch)


def _register_status(server: FastMCP, call: Call) -> None:
    @server.tool()
    async def get_pet_status(pid: int) -> str:
        """Read the active pet's state in a logged-in game."""
        return await call(lambda frame: nearby.pet_text(_snapshot(frame, pid)))

    @server.tool()
    async def get_drop_time(pid: int) -> int | None:
        """Read the seconds of drop time remaining, if the sheet has reported it."""
        return await call(lambda frame: stats.drop_left(_snapshot(frame, pid)["self"].get("sheet")))

    @server.tool()
    async def list_nearby_players(pid: int) -> str:
        """Read the nearby players detected in the specified game."""
        return await call(lambda frame: nearby.players_text(_snapshot(frame, pid)))

    @server.tool()
    async def get_character_vitals(pid: int) -> dict[str, object]:
        """Read the character's map, coordinates, health and mana."""
        def read(frame: MainFrame) -> dict[str, object]:
            snap = _snapshot(frame, pid)
            me: dict[str, Any] = snap["self"]
            sheet: dict[str, Any] = me.get("sheet") or {}
            vitals: dict[str, Any] = me.get("vitals") or {}
            return {
                "map": snap["map"]["name"], "x": me["x"], "y": me["y"],
                "hp": me.get("hp"), "max_hp": me.get("maxhp"),
                "mp": vitals.get("mp", sheet.get("mp")), "max_mp": sheet.get("maxmp"),
            }

        return await call(read)

    @server.tool()
    async def advance_character_chain(pid: int) -> str:
        """End the current character's chain step so the next character can begin."""
        def advance(frame: MainFrame) -> str:
            require_game(frame, pid)
            result = frame.chain_next(pid)
            if result is None:
                raise ToolError("No running character chain could be advanced for this game.")
            return result

        return await call(advance)


def register(server: FastMCP, call: Call) -> None:
    _register_following(server, call)
    _register_team(server, call)
    _register_travel(server, call)
    _register_status(server, call)
