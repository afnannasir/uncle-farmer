"""Exercise MCP run actions against a stand-in for the wx main frame."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from threading import Event
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError

from unclefarmer import mcp_actions


class Frame:
    def __init__(self) -> None:
        self.games: list[tuple[int, str | None, str | None]] = [(10, "First", "Town"), (20, "Second", "Forest")]
        self.runs: dict[int, Any] = {}
        self.starts: list[dict[str, Any]] = []
        self.errands: list[tuple[str, str, dict[str, Any]]] = []
        self.toggles: list[int] = []
        self.wait = SimpleNamespace(waiting_until=180, wait_cut=Event())
        self.wait_pid: int | None = None
        self.chain_state: int | None = None
        self.transfer_job: int | None = None
        self.closed: list[tuple[int, str | None, bool]] = []
        self.errand_allowed = True

    def game_character(self, pid: int) -> tuple[bool, str | None]:
        return True, next(profile for known, profile, _ in self.games if known == pid)

    def start(self, **kwargs: Any) -> str:
        self.starts.append(kwargs)
        self.runs[kwargs["pid"]] = SimpleNamespace(
            title=kwargs["item"][1],
            kind=kwargs["item"][0],
            stop_event=Event(),
            bot=SimpleNamespace(paused=Event()),
        )
        return "Starting."

    def run_errand(self, text: str, title: str, **kwargs: Any) -> bool:
        self.errands.append((text, title, kwargs))
        return self.errand_allowed

    def waiting_bot(self, pid: int) -> Any:
        return self.wait if pid == self.wait_pid else None

    def is_paused(self, pid: int) -> bool:
        return self.runs[pid].bot.paused.is_set()

    def toggle_pause(self, pid: int) -> None:
        self.toggles.append(pid)
        paused = self.runs[pid].bot.paused
        if paused.is_set():
            paused.clear()
        else:
            paused.set()

    def stop(self, pid: int) -> None:
        if pid in self.runs:
            self.runs[pid].stop_event.set()
        elif self.chain_active(pid):
            self.chain_state = None
        elif self.transfer_active(pid):
            self.transfer_job = None

    def stop_all(self) -> None:
        for pid in self.runs:
            self.stop(pid)
        self.chain_state = self.transfer_job = None

    def start_chain(self, pid: int) -> str:
        if self.chain_state is not None:
            return "Chain is already running."
        self.chain_state = pid
        return "Starting chain."

    def start_transfer(self, pid: int) -> str:
        if self.transfer_job is not None:
            return "Transfer is already running."
        self.transfer_job = pid
        return "Starting transfer."

    def chain_active(self, pid: int) -> bool:
        return self.chain_state == pid

    def transfer_active(self, pid: int) -> bool:
        return self.transfer_job == pid

    def kill_game(self, pid: int, profile: str | None, *, confirm: bool, remote: bool = False) -> bool:
        assert remote and not confirm
        self.closed.append((pid, profile, confirm))
        return not confirm

    def say(self, _message: str, _run: Any) -> None:
        pass

    def sync_pause(self) -> None:
        pass


@pytest.fixture
def tools() -> tuple[Frame, Callable[..., Any]]:
    frame = Frame()
    server = FastMCP("Uncle Farmer test")

    async def dispatch(action: Callable[[Any], Any]) -> Any:
        return action(frame)

    mcp_actions.register(server, dispatch)

    def invoke(tool: str, **arguments: Any) -> Any:
        result = asyncio.run(server.call_tool(tool, arguments))
        return result[1] if isinstance(result, tuple) else result

    return frame, invoke


def test_login_screen_cannot_inherit_cached_character(tools: tuple[Frame, Callable[..., Any]],
                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    frame, invoke = tools
    def logged_out(pid: int) -> tuple[bool, None]:
        return True, None

    def no_login(*args: Any) -> tuple[str, None, None]:
        return "heal", None, None

    monkeypatch.setattr(frame, "game_character", logged_out)
    monkeypatch.setattr(mcp_actions.plan, "names", lambda: ["Farm"])
    monkeypatch.setattr(mcp_actions.plan, "script_names", lambda: ["Job"])
    monkeypatch.setattr(mcp_actions, "run_text_and_profile", no_login)
    with pytest.raises(ToolError, match="Log in first"):
        invoke("start_run", pid=10, kind="plan", name="Farm")
    with pytest.raises(ToolError, match="login character"):
        invoke("start_run", pid=10, kind="script", name="Job")
    assert not frame.starts


def test_saved_run_requires_exact_name_and_targets_requested_pid(tools: tuple[Frame, Callable[..., Any]],
                                                              monkeypatch: pytest.MonkeyPatch) -> None:
    frame, invoke = tools
    monkeypatch.setattr(mcp_actions.plan, "names", lambda: ["Farming plan"])
    with pytest.raises(ToolError, match="list_run_items"):
        invoke("start_run", pid=20, kind="plan", name="Farming")
    with pytest.raises(ToolError, match="PID 30"):
        invoke("start_run", pid=30, kind="plan", name="Farming plan")
    assert not frame.starts

    invoke("start_run", pid=20, kind="plan", name="Farming plan")
    assert frame.starts == [
        {"pid": 20, "item": ("plan", "Farming plan"), "remote": True, "profile": "Second"}
    ]


def test_pause_is_idempotent_and_wait_resumes_explicitly(tools: tuple[Frame, Callable[..., Any]]) -> None:
    frame, invoke = tools
    frame.start(pid=20, item=("plan", "Farming plan"))
    invoke("set_run_paused", pid=20, paused=True)
    invoke("set_run_paused", pid=20, paused=True)
    assert frame.toggles == [20]
    assert frame.is_paused(20)

    frame.wait_pid = 20
    with pytest.raises(ToolError, match="resume_login_wait"):
        invoke("set_run_paused", pid=20, paused=False)
    assert not frame.wait.wait_cut.is_set()
    invoke("resume_login_wait", pid=20)
    assert frame.wait.wait_cut.is_set()
    assert frame.is_paused(20)

    invoke("stop_run", pid=20)
    assert frame.runs[20].stop_event.is_set()


def test_activity_and_raw_script_inputs_are_validated(tools: tuple[Frame, Callable[..., Any]]) -> None:
    frame, invoke = tools
    with pytest.raises(ToolError, match="Unknown activity"):
        invoke("run_activity", pid=20, activity="gather\nsell_shards")
    with pytest.raises(ToolError, match="does not support check mode"):
        invoke("run_activity", pid=20, activity="sell_shards", check=True)
    with pytest.raises(ToolError, match="unknown command"):
        invoke("run_script", pid=20, text="nonsense")
    with pytest.raises(ToolError, match="automatic login"):
        invoke("run_script", pid=20, text='login "Second"\nwait 1')
    assert not frame.errands

    invoke("run_activity", pid=20, activity="gather", check=True)
    invoke("run_script", pid=20, text="wait 1")
    assert [row[0] for row in frame.errands] == ["gather check\n", "wait 1"]
    assert all(row[2] == {"walk": False, "pid": 20, "expect": "Second"} for row in frame.errands)


def test_game_status_tracks_run_and_login_transitions(tools: tuple[Frame, Callable[..., Any]]) -> None:
    frame, invoke = tools
    assert [row["pid"] for row in invoke("list_games")["result"]] == [10, 20]
    assert invoke("game_status", pid=20)["state"] == "idle"
    assert invoke("stop_run", pid=20)["stop_requested"] is False
    assert invoke("resume_login_wait", pid=20)["login_requested"] is False
    with pytest.raises(ToolError, match="no active bot"):
        invoke("set_run_paused", pid=20, paused=True)
    invoke("run_trigger_stage", pid=20, stage="after")
    run = frame.runs[20]
    assert invoke("game_status", pid=20)["state"] == "running"
    invoke("set_run_paused", pid=20, paused=True)
    assert invoke("game_status", pid=20)["state"] == "paused"
    run.bot = None
    assert invoke("game_status", pid=20)["state"] == "starting"
    frame.wait_pid = 20
    waiting = invoke("game_status", pid=20)
    assert (waiting["state"], waiting["login_wait_until"]) == ("login_wait", 180)
    invoke("stop_all_runs")
    assert invoke("game_status", pid=20)["state"] == "stopping"


def test_chain_transfer_and_close_use_requested_pid(tools: tuple[Frame, Callable[..., Any]]) -> None:
    frame, invoke = tools
    for tool, pid, state in (("start_character_chain", 10, "character_chain"),
                             ("start_arnebia_transfer", 20, "arnebia_transfer")):
        invoke(tool, pid=pid)
        assert invoke("game_status", pid=pid)["state"] == state
        with pytest.raises(ToolError, match="already running"):
            invoke(tool, pid=pid)
        assert invoke("stop_run", pid=pid)["stop_requested"] is True
        assert invoke("game_status", pid=pid)["state"] == "idle"
    with pytest.raises(ToolError):
        invoke("close_game", pid=20)
    with pytest.raises(ToolError):
        invoke("close_game", pid=20, force=False)
    assert invoke("close_game", pid=20, force=True)["close_requested"] is True
    assert frame.closed == [(20, "Second", False)]


def test_saved_items_and_walk_commands(tools: tuple[Frame, Callable[..., Any]],
                                       monkeypatch: pytest.MonkeyPatch) -> None:
    frame, invoke = tools
    monkeypatch.setattr(mcp_actions.plan, "names", lambda: ["Farm"])
    monkeypatch.setattr(mcp_actions.plan, "script_names", lambda: ["Job"])
    monkeypatch.setattr(mcp_actions.travel, "open_maps", lambda: {5})

    def entrance(name: str) -> dict[str, str] | None:
        return {"name": name} if name == "Cave One" else None

    monkeypatch.setattr(mcp_actions.dungeons, "find", entrance)
    assert invoke("list_run_items") == {"plans": ["Farm"], "scripts": ["Job"]}
    activities = {row["id"]: row["supports_check"] for row in invoke("list_activities")["result"]}
    assert activities["gather"] and not activities["sell_shards"]
    with pytest.raises(ToolError, match="unavailable to the walking assistant"):
        invoke("walk_to_map", pid=20, map_id=6)
    with pytest.raises(ToolError, match="No unique entrance"):
        invoke("walk_to_dungeon", pid=20, name="Unknown")
    invoke("walk_to_map", pid=20, map_id=5, cell=[7, 9])
    invoke("walk_to_dungeon", pid=20, name="Cave One", talk=True)
    assert [row[0] for row in frame.errands] == ["go 5 at 7,9\n", 'go dungeon "Cave One" talk\n']
    assert all(row[2] == {"walk": True, "pid": 20, "expect": "Second"} for row in frame.errands)


def test_errand_guards_and_keyboard_action(tools: tuple[Frame, Callable[..., Any]]) -> None:
    frame, invoke = tools
    frame.games.append((30, None, None))
    with pytest.raises(ToolError, match="identify the logged-in character"):
        invoke("run_script", pid=30, text="heal")
    with pytest.raises(ToolError, match="contains no commands"):
        invoke("run_script", pid=10, text="")
    frame.wait_pid = 10
    with pytest.raises(ToolError, match="waiting to log back in"):
        invoke("run_activity", pid=10, activity="restock")
    frame.wait_pid = None
    frame.start(pid=10, item=("plan", "Farm"))
    with pytest.raises(ToolError, match="busy"):
        invoke("run_activity", pid=10, activity="restock")
    frame.errand_allowed = False
    with pytest.raises(ToolError, match="Could not start"):
        invoke("apply_keyboard_profile", pid=20, name="Farm keys")
    assert frame.errands[-1][0] == mcp_actions.keyboard.command("Farm keys")


def test_dungeon_uses_saved_ending_place_except_in_check_mode(
    tools: tuple[Frame, Callable[..., Any]], monkeypatch: pytest.MonkeyPatch,
) -> None:
    frame, invoke = tools
    profile = {"dungeon": {"enabled": True}}
    config = {"end": {"where": "here"}}
    load = Mock(return_value=profile)
    configure = Mock(return_value=config)
    dungeon_script = Mock(return_value="end_at here\ndungeon\n")
    monkeypatch.setattr(mcp_actions.settings, "load_profile", load)
    monkeypatch.setattr(mcp_actions.dungeon, "config", configure)
    monkeypatch.setattr(mcp_actions.dungeon, "script", dungeon_script)
    invoke("run_activity", pid=20, activity="dungeon")
    invoke("run_activity", pid=20, activity="dungeon", check=True)
    load.assert_called_once_with("Second")
    configure.assert_called_once_with(profile)
    dungeon_script.assert_called_once_with(config)
    assert [row[0] for row in frame.errands] == ["end_at here\ndungeon\n", "dungeon check\n"]


def test_start_error_and_explicit_login_script(tools: tuple[Frame, Callable[..., Any]],
                                              monkeypatch: pytest.MonkeyPatch) -> None:
    frame, invoke = tools
    monkeypatch.setattr(mcp_actions.plan, "script_names", lambda: ["Job"])
    frame.start(pid=10, item=("plan", "Farm"))
    frame.wait_pid = 20
    with pytest.raises(ToolError, match="already has a run"):
        invoke("start_run", pid=10, kind="script", name="Job")
    with pytest.raises(ToolError, match="waiting to log back in"):
        invoke("start_run", pid=20, kind="script", name="Job")
    frame.wait_pid = None

    def unreachable(_pid: int) -> tuple[bool, None]:
        return False, None

    with monkeypatch.context() as scoped:
        scoped.setattr(frame, "game_character", unreachable)
        with pytest.raises(ToolError, match="unavailable"):
            invoke("start_run", pid=20, kind="script", name="Job")
    frame.games[1] = (20, None, None)

    def login_script(*_args: object) -> tuple[str, str, None]:
        return "heal", "Second", None

    monkeypatch.setattr(mcp_actions, "run_text_and_profile", login_script)
    invoke("start_run", pid=20, kind="script", name="Job")
    assert frame.starts[-1]["profile"] == "Second"

    def rejected(**_kwargs: Any) -> str:
        return "Reserved game."

    monkeypatch.setattr(frame, "start", rejected)
    del frame.runs[20]
    with pytest.raises(ToolError, match="Reserved game"):
        invoke("start_run", pid=20, kind="script", name="Job")
