"""Trusted-player capabilities exposed directly to MCP without a messenger."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from queue import Queue
from threading import Event
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError

from unclefarmer import mcp_team
from unclefarmer.clock import CLOCK
from unclefarmer.engine.botparts.base import Stopped
from unclefarmer.engine.runner import Run


@pytest.fixture
def tools() -> tuple[Any, Callable[..., Any]]:
    def log(_text: str, **_kwargs: object) -> None:
        pass

    bot = SimpleNamespace(requests=Queue[Callable[[Any], None]](), following="Leader", follow_buffs=False,
                          respawn_asked=True, respawn_answer=None, log=log)
    run = SimpleNamespace(bot=bot, follows="leader", stop_event=Event())

    def run_for(pid: int) -> SimpleNamespace | None:
        return run if pid == 98 else None

    def waiting_bot(_pid: int) -> None:
        return None

    def follow_for(pid: int, name: str, _tell: Callable[[str], None]) -> str:
        return f"{pid} following {name}"

    def game_character(_pid: int) -> tuple[bool, str]:
        return True, "Scout"

    frame = SimpleNamespace(
        games=[(98, "Farmer", "Town"), (10, "Scout", "Forest")],
        run_for=run_for,
        waiting_bot=waiting_bot,
        follow_for=follow_for,
        game_character=game_character,
    )
    server = FastMCP("Team tools test")

    async def call(callback: Callable[[Any], Any]) -> Any:
        return callback(frame)

    mcp_team.register(server, call)

    def invoke(tool: str, **arguments: Any) -> Any:
        result = asyncio.run(server.call_tool(tool, arguments))
        return result[1] if isinstance(result, tuple) else result

    return frame, invoke


def test_team_action_runs_from_the_bot_queue(tools: tuple[Any, Callable[..., Any]],
                                             monkeypatch: pytest.MonkeyPatch) -> None:
    frame, invoke = tools
    calls: list[tuple[Any, str]] = []

    def accept(bot: Any, name: str) -> tuple[bool, str]:
        calls.append((bot, name))
        return True, "Accepted."

    monkeypatch.setattr(mcp_team.team, "accept_application", accept)
    invoke("accept_team_application", pid=98, player="Leader")
    assert calls == []
    bot = frame.run_for(98).bot
    bot.requests.get_nowait()(bot)
    assert calls == [(bot, "Leader")]


def test_follow_controls_require_a_valid_target(tools: tuple[Any, Callable[..., Any]]) -> None:
    frame, invoke = tools
    with pytest.raises(ToolError, match="unavailable"):
        invoke("follow_player", pid=100, player="Leader")
    with pytest.raises(ToolError, match="Stop the current run"):
        invoke("follow_player", pid=98, player="Leader")
    with pytest.raises(ToolError, match="single player name"):
        invoke("follow_player", pid=10, player="Leader\nhearthstone")

    invoke("set_follow_buffs", pid=98, enabled=True)
    invoke("set_follow_respawn", pid=98, method="map")
    bot = frame.run_for(98).bot
    assert bot.follow_buffs
    assert bot.respawn_answer == "map"


def test_wait_bounds_reject_invalid_minutes(tools: tuple[Any, Callable[..., Any]]) -> None:
    frame, invoke = tools
    with pytest.raises(ToolError, match="minutes"):
        invoke("wait_logged_out", pid=98, minutes=0)
    assert frame.run_for(98).bot.requests.empty()


def test_follower_commands_select_live_target_and_distinguish_script_follows(
    tools: tuple[Any, Callable[..., Any]],
) -> None:
    frame, invoke = tools
    assert invoke("follow_player", pid=10, player=" Leader ")["result"] == "10 following Leader"
    with pytest.raises(ToolError, match="no active follower"):
        invoke("set_follow_buffs", pid=10, enabled=False)
    run = frame.run_for(98)
    run.bot.respawn_asked = False
    invoke("set_follow_respawn", pid=98, method="city")
    assert run.bot.follow_respawn == "city"
    invoke("set_follow_respawn", pid=98, method="ask")
    assert run.bot.follow_respawn is None
    frame.runs = {98: run}
    frame.unfollow = Mock(return_value="Stopped.")
    frame.stop = Mock()
    invoke("unfollow_player", pid=98)
    frame.unfollow.assert_called_once_with(98)
    run.follows = None
    invoke("unfollow_player", pid=98)
    frame.stop.assert_called_once_with(98)


def test_team_jobs_report_engine_outcomes_and_pass_exact_member_id(
    tools: tuple[Any, Callable[..., Any]], monkeypatch: pytest.MonkeyPatch,
) -> None:
    frame, invoke = tools
    bot = frame.run_for(98).bot
    bot.log = Mock()
    transfer = Mock(return_value=(False, "Member missing"))
    leave = Mock(return_value=(True, "Left"))
    monkeypatch.setattr(mcp_team.team, "make_leader", transfer)
    monkeypatch.setattr(mcp_team.team, "leave", leave)
    invoke("transfer_team_leadership", pid=98, player="Leader", member_id=71)
    invoke("leave_team", pid=98)
    bot.requests.get_nowait()(bot)
    bot.requests.get_nowait()(bot)
    transfer.assert_called_once_with(bot, "Leader", member_id=71)
    leave.assert_called_once_with(bot)
    assert bot.log.call_args_list == [
        (("Member missing",), {"speak": True}), (("Left",), {"speak": False}),
    ]


def test_blocked_game_never_queues_team_actions(tools: tuple[Any, Callable[..., Any]]) -> None:
    frame, invoke = tools
    run = frame.run_for(98)
    frame.waiting_bot = Mock(return_value=object())
    with pytest.raises(ToolError, match="waiting to log back in"):
        invoke("leave_team", pid=98)
    frame.waiting_bot.return_value = None
    frame.chain_owns = Mock(return_value=True)
    with pytest.raises(ToolError, match="reserved by a character chain"):
        invoke("leave_team", pid=98)
    frame.chain_owns.return_value = False
    run.stop_event.set()
    with pytest.raises(ToolError, match="starting or stopping"):
        invoke("leave_team", pid=98)
    assert run.bot.requests.empty()
    frame.game_character = Mock(return_value=(True, None))
    with pytest.raises(ToolError, match="Log in to a character"):
        invoke("leave_team", pid=10)
    with pytest.raises(ToolError, match="Log in to a character"):
        invoke("follow_player", pid=10, player="Leader")


def test_idle_logout_uses_stoppable_run_and_no_automatic_login(
    tools: tuple[Any, Callable[..., Any]], monkeypatch: pytest.MonkeyPatch,
) -> None:
    frame, invoke = tools
    frame.on_log = frame.on_done = frame.locate = frame.last_seen = Mock()
    frame.label_games = frame.update_buttons = Mock()
    frame.clock = CLOCK
    runs: dict[int, Run] = {}
    frame.runs = runs
    frame.last_line = {}
    queued: list[Run] = []

    def capture(run: Run) -> None:
        queued.append(run)

    monkeypatch.setattr(Run, "start", capture)
    wait = Mock()
    monkeypatch.setattr(mcp_team.logout, "wait_out", wait)

    invoke("wait_logged_out", pid=10, minutes=30)
    errand = queued[0]
    assert runs[10] is errand
    assert errand.expected_profile == "Scout"
    assert errand.profile is None
    bot: Any = SimpleNamespace(check=Mock(), log=Mock())
    errand._play(bot)  # pyright: ignore[reportPrivateUsage]
    bot.check.assert_called_once_with()
    wait.assert_called_once_with(bot, 30, "MCP", bot.log)
    assert not errand._reconnect_saved_character(bot, 100)  # pyright: ignore[reportPrivateUsage]


def test_home_and_come_use_bot_request_lifecycle(
    tools: tuple[Any, Callable[..., Any]], monkeypatch: pytest.MonkeyPatch,
) -> None:
    frame, invoke = tools
    run = frame.run_for(98)
    run.walk = False
    bot = run.bot
    bot.start_place = (53, 12, 8)
    invoke("return_home", pid=98)
    with pytest.raises(Stopped, match="Returning to where farming started") as stopped:
        bot.requests.get_nowait()(bot)
    assert stopped.value.asked
    assert bot.end_place == ("place", 53, [12, 8])
    bot.start_place = None
    bot.go_home = Mock(return_value=True)
    invoke("return_home", pid=98)
    with pytest.raises(Stopped, match="Returned home") as stopped:
        bot.requests.get_nowait()(bot)
    assert stopped.value.asked
    bot.go_home.assert_called_once_with(tries=2)
    bot.go_home.return_value = False
    bot.log = Mock()
    invoke("return_home", pid=98)
    bot.requests.get_nowait()(bot)
    bot.log.assert_called_once_with("The hearthstone didn't work.", speak=True)

    frame.farm_start_for = Mock(return_value=(53, 12, 8))
    frame.run_errand = Mock(return_value=True)
    invoke("return_home", pid=10)
    frame.farm_start_for.assert_called_once_with(10)
    frame.run_errand.assert_called_once_with("go 53 at 12,8", "Return to farm start",
                                            walk=True, pid=10, expect="Scout")

    monkeypatch.setattr(mcp_team.follow, "parse_location", Mock(return_value=(None, None)))
    with pytest.raises(ToolError, match="identify the location"):
        invoke("come_to_player", pid=98, player="Leader", location="Unknown")
    come = Mock(return_value="Arrived")
    monkeypatch.setattr(mcp_team.follow, "come_to", come)
    invoke("come_to_player", pid=98, player="Leader")
    bot.requests.get_nowait()(bot)
    come.assert_called_once_with(bot, "Leader", None, None)
    invoke("come_to_player", pid=98, player="Someone Else")
    with pytest.raises(Stopped, match="Approached Someone Else") as stopped:
        bot.requests.get_nowait()(bot)
    assert stopped.value.stay


def test_live_status_and_chain_advance_use_game_pid(
    tools: tuple[Any, Callable[..., Any]], monkeypatch: pytest.MonkeyPatch,
) -> None:
    frame, invoke = tools
    snap = {
        "map": {"name": "Forest"},
        "self": {"x": 8, "y": 4, "hp": 12, "maxhp": 15, "vitals": {"mp": 5},
                 "sheet": {"maxmp": 20, "drop_seconds": 120, "age": 8}},
    }
    frame.snapshot = Mock(return_value=snap)
    pet = Mock(return_value="Active pet")
    players = Mock(return_value="Players detected")
    monkeypatch.setattr(mcp_team.nearby, "pet_text", pet)
    monkeypatch.setattr(mcp_team.nearby, "players_text", players)
    assert invoke("get_pet_status", pid=10)["result"] == "Active pet"
    assert invoke("list_nearby_players", pid=10)["result"] == "Players detected"
    assert invoke("get_drop_time", pid=10)["result"] == 112
    assert invoke("get_character_vitals", pid=10) == {
        "map": "Forest", "x": 8, "y": 4, "hp": 12, "max_hp": 15, "mp": 5, "max_mp": 20,
    }
    frame.snapshot.assert_called_with(10)
    frame.snapshot.return_value = None
    with pytest.raises(ToolError, match="No logged-in character"):
        invoke("get_pet_status", pid=10)
    frame.chain_next = Mock(return_value="Advancing")
    assert invoke("advance_character_chain", pid=98)["result"] == "Advancing"
    frame.chain_next.assert_called_once_with(98)
    frame.chain_next.return_value = None
    with pytest.raises(ToolError, match="No running character chain"):
        invoke("advance_character_chain", pid=10)
