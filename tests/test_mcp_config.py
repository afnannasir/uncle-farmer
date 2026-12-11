"""Config tool validation and persistence through the MCP SDK."""

from __future__ import annotations

import asyncio
import datetime as dt
from collections.abc import Callable, Generator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError

from unclefarmer import mcp_config, paths, schedule, settings
from unclefarmer.gui.mainparts.scheduling import SchedulingMixin

CHARACTER = settings.character_profile("Alice", 123, "S1")


@pytest.fixture
def tools(tmp_path: Path) -> tuple[Any, Callable[..., Any]]:
    def fill_runs(*_args: object) -> None:
        pass

    frame = SimpleNamespace(
        games=[(42, CHARACTER, None)],
        scheduler=schedule.Scheduler(str(tmp_path / "schedule.json")),
        scheduled_items=lambda: [("plan", "Farm")],
        now=lambda: dt.datetime(2026, 10, 20, 12),
        fill_runs=fill_runs,
        s=settings.load_app(),
    )
    server = FastMCP("test")

    async def dispatch(action: Callable[[Any], Any]) -> Any:
        return action(frame)

    mcp_config.register(server, dispatch)

    def invoke(tool: str, **arguments: Any) -> Any:
        _content, result = cast(tuple[object, dict[str, Any]], asyncio.run(server.call_tool(tool, arguments)))
        return result

    return frame, invoke


def test_plan_and_script_writes_validate_then_persist(tools: tuple[Any, Callable[..., Any]]) -> None:
    _, invoke = tools
    result = invoke("save_plan", name="Farm", config={"spots": [{"map": 5302}]})
    assert result == {"name": "Farm"}
    assert invoke("get_plan", name="Farm")["spots"][0]["map"] == 5302
    with pytest.raises(ToolError, match="already exists"):
        invoke("save_plan", name="Farm", config={"spots": [{"map": 5302}]})
    with pytest.raises(ToolError, match="Unknown patrol"):
        invoke("save_plan", name="Farm", config={"spots": [{"patrol": "bad"}]}, overwrite=True)
    assert invoke("get_plan", name="Farm")["spots"][0]["map"] == 5302

    assert invoke("save_script", name="Rest", text="wait 1\n") == {"name": "Rest"}
    assert invoke("get_script", name="Rest")["text"] == "wait 1\n"
    with pytest.raises(ToolError, match="line 1"):
        invoke("save_script", name="Rest", text="import os", overwrite=True)
    assert invoke("get_script", name="Rest")["text"] == "wait 1\n"
    assert invoke("delete_script", name="Rest") == {"deleted": "Rest"}
    assert invoke("delete_plan", name="Farm") == {"deleted": "Farm"}
    assert invoke("list_scripts") == {"result": []}
    assert invoke("list_plans") == {"result": []}


def test_only_exposed_settings_are_writable(tools: tuple[Any, Callable[..., Any]]) -> None:
    _, invoke = tools
    settings.update_app({"mcp_server_enabled": True, "game_folder": "local-client", "api_token": "private"})
    settings.save_profile(CHARACTER, {"login_email": "local@example.test"})
    for field in ("mcp_server_enabled", "game_folder", "api_token"):
        assert field not in invoke("get_app_settings")
        with pytest.raises(ToolError, match="protected"):
            invoke("update_app_settings", changes={field: "remote"})
    assert invoke("update_app_settings", changes={"speak": False})["speak"] is False
    assert settings.load_app()["mcp_server_enabled"] is True
    assert "login_email" not in invoke("get_profile", character=CHARACTER)
    with pytest.raises(ToolError, match="protected"):
        invoke("update_profile", character=CHARACTER, changes={"login_email": "remote"})
    assert invoke("update_profile", character=CHARACTER, changes={"attack_gap": 0.7})["attack_gap"] == 0.7
    assert settings.load_profile(CHARACTER)["login_email"] == "local@example.test"


def test_schedule_enable_and_edit_keep_history(tools: tuple[Any, Callable[..., Any]]) -> None:
    frame, invoke = tools
    fields = {"kind": "plan", "name": "Farm", "character": CHARACTER, "repeat": "weekly",
              "time": "6:30", "days": [1, 4, 1]}
    row = invoke("add_schedule", fields=fields)
    assert row["time"] == "06:30"
    assert row["days"] == [1, 4]
    sid = row["id"]
    frame.scheduler.get(sid)["history"] = [{"detail": "Previous run"}]
    assert invoke("set_schedule_enabled", id=sid, enabled=False)["enabled"] is False
    assert invoke("update_schedule", id=sid, fields={**fields, "time": "7:30"})["history"] == [
        {"detail": "Previous run"}]
    with pytest.raises(ToolError, match="weekday"):
        invoke("add_schedule", fields={**fields, "days": []})
    assert invoke("delete_schedule", id=sid) == {"deleted": sid}


@pytest.mark.parametrize(("who", "other", "started"), [
    (CHARACTER, True, True),
    ("Alice", False, True),
    ("Alice", True, False),
])
def test_schedule_matches_logged_in_profile_without_saved_account(
    who: str, other: bool, started: bool, monkeypatch: pytest.MonkeyPatch,
) -> None:
    def no_accounts() -> list[tuple[str, str]]:
        return []

    monkeypatch.setattr(settings, "automatic_login_profiles", no_accounts)
    games = [(42, CHARACTER, None)]
    if other:
        games.insert(0, (30, settings.character_profile("Alice", 456, "S2"), None))
    runs: dict[int, Any] = {}

    def start(pid: int, item: tuple[str, str], **kwargs: Any) -> None:
        assert pid == 42
        assert kwargs["profile"] == CHARACTER
        runs[pid] = SimpleNamespace(title=item[1])

    frame = cast(SchedulingMixin, SimpleNamespace(
        games=games, scheduled_items=lambda: [("plan", "Farm")], runs=runs, start=start,
    ))
    outcome, _ = SchedulingMixin.start_scheduled(
        frame, {"id": "abc", "item": "plan:Farm", "character": who}, dt.datetime(2026, 10, 20, 12))
    assert outcome == (schedule.STARTED if started else schedule.WAIT)


def test_invalid_trigger_keeps_previous_sequence(tools: tuple[Any, Callable[..., Any]]) -> None:
    _, invoke = tools
    invoke("save_script", name="Rest", text="wait 1\n")
    selected = [{"action": "script:Rest", "enabled": False}]
    before = invoke("set_trigger_sequence", character=CHARACTER, stage="before", steps=selected)
    assert before["steps"] == [dict(selected[0], delay=0, deterministic=False)]
    with pytest.raises(ToolError, match="does not exist"):
        invoke("set_trigger_sequence", character=CHARACTER, stage="before", steps=[{"action": "script:Missing"}])
    assert invoke("get_trigger_sequence", character=CHARACTER, stage="before") == before
    assert Path(paths.SCRIPTS, "Rest.mwf").exists()


def test_deleting_a_script_requires_its_listed_key(tools: tuple[Any, Callable[..., Any]]) -> None:
    _, invoke = tools
    invoke("save_script", name="A_B", text="wait 1\n")
    with pytest.raises(ToolError, match="listed key"):
        invoke("delete_script", name="A/B")
    for alias in ("A/B", "a_b", " A_B"):
        with pytest.raises(ToolError, match="exact listed key"):
            invoke("save_script", name=alias, text="wait 2\n", overwrite=True)
    assert invoke("get_script", name="A_B")["text"] == "wait 1\n"


def test_listed_keyboard_action_is_usable_in_triggers(tools: tuple[Any, Callable[..., Any]]) -> None:
    _, invoke = tools
    invoke("save_keyboard_layout", character=CHARACTER, scope="character", name="Combat keys", layout={})
    assert "keyboard:Combat keys" in invoke("list_trigger_actions", character=CHARACTER)["result"]
    result = invoke("set_trigger_sequence", character=CHARACTER, stage="before",
                    steps=[{"action": "keyboard:Combat keys"}])
    assert result["steps"][0]["action"] == "keyboard:Combat keys"


def test_new_trusted_players_require_an_explicit_server(tools: tuple[Any, Callable[..., Any]]) -> None:
    _, invoke = tools
    settings.update_app({"pm_trusted": ["Legacy"]})
    with pytest.raises(ToolError, match="@server"):
        invoke("update_private_message_settings", changes={"pm_trusted": ["Legacy", "Unqualified"]})
    result = invoke("update_private_message_settings", changes={"pm_trusted": ["Legacy", "New@S2"]})
    assert result["pm_trusted"] == ["Legacy", "New@S2"]


@pytest.mark.parametrize(("config", "reason"), [
    ({"extra": 1}, "Unknown plan field"),
    ({"spots": None}, "must be a list"),
    ({"spots": [{"unknown": True}]}, "invalid plan spot"),
    ({"end": {"unknown": True}}, "invalid plan end"),
    ({"spots": [{"map": "not a map"}]}, "Invalid fields"),
    ({"spots": []}, "at least one"),
    ({"rotation": "other"}, "Unknown plan rotation"),
    ({"end": {"how": "place"}}, "Choose a map"),
    ({"end": {"cell": [1]}}, "two coordinates"),
    ({"stop_at_clock": "25:00"}, "HH:MM"),
    ({"spots": [{"nogo": [[1, 2]]}]}, "no-go circles"),
    ({"spots": [{"map": 1}]}, "unknown map"),
])
def test_plan_rejects_bad_configuration(
    config: dict[str, Any], reason: str, tools: tuple[Any, Callable[..., Any]],
) -> None:
    _, invoke = tools
    with pytest.raises(ToolError, match=reason):
        invoke("save_plan", name="Invalid", config={"spots": [{"map": 5302}], **config})
    assert invoke("list_plans") == {"result": []}


def test_script_inspection_and_profile_listing(tools: tuple[Any, Callable[..., Any]]) -> None:
    _, invoke = tools
    assert "wait" in invoke("get_script_commands")["result"]
    assert invoke("validate_script", text="wait 1") == {"valid": True, "problem": None}
    assert invoke("validate_script", text="import os")["valid"] is False
    assert invoke("list_profiles")[CHARACTER] == settings.profile_display(CHARACTER)
    with pytest.raises(ToolError, match="recognized character"):
        invoke("get_profile", character="Missing")


def test_one_time_schedule_and_actions(tools: tuple[Any, Callable[..., Any]]) -> None:
    _, invoke = tools
    assert invoke("list_schedule_actions") == {"result": [{"kind": "plan", "name": "Farm"}]}
    fields = {"kind": "plan", "name": "Farm", "character": CHARACTER, "repeat": "once",
              "time": "6:30", "date": "2026-10-21"}
    row = invoke("add_schedule", fields=fields)
    assert row["date"] == "2026-10-21"
    assert invoke("list_schedules") == {"result": [row]}
    with pytest.raises(ToolError, match="future"):
        invoke("add_schedule", fields={**fields, "date": "2026-10-20"})
    with pytest.raises(ToolError, match="available action"):
        invoke("add_schedule", fields={**fields, "name": "Missing"})
    with pytest.raises(ToolError, match="recognized character"):
        invoke("add_schedule", fields={**fields, "character": "Missing"})
    for tool in ("delete_schedule", "set_schedule_enabled"):
        args = {"enabled": False} if tool == "set_schedule_enabled" else {}
        with pytest.raises(ToolError, match="does not exist"):
            invoke(tool, id="gone", **args)


def test_shortcut_is_saved_applied_and_conflicts_rejected(tools: tuple[Any, Callable[..., Any]]) -> None:
    from unclefarmer import shortcuts

    frame, invoke = tools
    frame.shortcut_table = shortcuts.defaults()

    def apply(table: shortcuts.Table) -> None:
        frame.shortcut_table = table

    frame.apply_shortcuts = apply
    with pytest.raises(ToolError, match="known action"):
        invoke("set_shortcut", action="missing", keys="F24", where="inapp")
    with pytest.raises(ToolError, match="conflicts"):
        invoke("set_shortcut", action="run_start", keys="F6", where="inapp")
    current = invoke("set_shortcut", action="run_start", keys="f24", where="inapp")
    assert current == {"keys": "F24", "where": "inapp"}
    assert invoke("get_shortcuts")["run_start"] == current
    assert shortcuts.load()[0]["run_start"].keys == "F24"


def test_chain_persistence_checks_profiles_and_plan(tools: tuple[Any, Callable[..., Any]],
                                                  tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from unclefarmer.engine import chain

    _, invoke = tools
    monkeypatch.setattr(chain, "CHAIN_FILE", str(tmp_path / "chain.json"))
    invoke("save_plan", name="Farm", config={"spots": [{"map": 5302}]})
    row = {"profile": CHARACTER, "do": "plan", "plan": "Farm"}
    assert invoke("set_daily_chain", rows=[row], end="close") == {"rows": [row], "end": "close"}
    with pytest.raises(ToolError, match="at most once"):
        invoke("set_daily_chain", rows=[row, row], end="stay")
    with pytest.raises(ToolError, match="known characters and saved plans"):
        invoke("set_daily_chain", rows=[{**row, "plan": "gone"}], end="stay")
    assert invoke("get_daily_chain") == {"rows": [row], "end": "close"}


def test_keyboard_layout_round_trip(tools: tuple[Any, Callable[..., Any]]) -> None:
    _, invoke = tools
    target = {"character": CHARACTER, "name": "Quick keys"}
    layout = {"phrases": {"1": "Hi"}, "prepare": [1]}
    invoke("save_keyboard_layout", **target, scope="all", layout=layout)
    assert invoke("list_keyboard_layouts", character=CHARACTER) == {
        "result": [{"name": "Quick keys", "scope": "all"}]}
    assert invoke("get_keyboard_layout", **target)["layout"]["phrases"] == {"1": "Hi"}
    with pytest.raises(ToolError, match="Invalid fields"):
        invoke("save_keyboard_layout", **target, scope="all", layout={"phrases": {"13": "Hi"}})
    assert invoke("delete_keyboard_layout", **target, scope="all") == {"deleted": "Quick keys"}
    for tool, arguments in (("get_keyboard_layout", {}), ("delete_keyboard_layout", {"scope": "all"})):
        with pytest.raises(ToolError, match="does not exist"):
            invoke(tool, **target, **arguments)


def test_autopilot_generates_a_saved_schedulable_script(tools: tuple[Any, Callable[..., Any]]) -> None:
    frame, invoke = tools
    invoke("save_script", name="Rest", text="wait 1")
    invoke("set_trigger_sequence", character=CHARACTER, stage="before", steps=[{"action": "script:Rest"}])
    choices = {"character": CHARACTER, "farm": "best", "how": "script", "start": "daily", "time": "6:30"}
    result = invoke("set_autopilot", **choices)
    assert result == invoke("get_autopilot", character=CHARACTER)
    assert result["time"] == "06:30"
    row = frame.scheduler.items[0]
    assert row["character"] == CHARACTER
    kind, name = schedule.item_of(row)
    assert kind == "script"
    assert name in invoke("list_scripts")["result"]
    assert "wait 1" in invoke("get_script", name=name)["text"]
    invoke("set_autopilot", **{**choices, "start": "manual"})
    assert frame.scheduler.items == []

    with pytest.raises(ToolError, match="valid autopilot"):
        invoke("set_autopilot", **{**choices, "farm": "invalid"})
    with pytest.raises(ToolError, match="saved plan"):
        invoke("set_autopilot", **{**choices, "farm": "plan"})


def test_chat_filters_refresh_open_chat(tools: tuple[Any, Callable[..., Any]]) -> None:
    frame, invoke = tools
    refresh: list[str] = []
    window = SimpleNamespace(show_channel=lambda: refresh.append("channel"),
                             show_conversation=lambda: refresh.append("conversation"))
    frame.chat_windows = {42: window}
    rule = invoke("save_chat_filter", mode="exact", text="Hide this")
    assert invoke("list_chat_filters") == {"result": [rule]}
    assert window.filters[0].enabled
    assert not invoke("save_chat_filter", mode="exact", text="Hide this", id=rule["id"], enabled=False)["enabled"]
    assert not window.filters[0].enabled
    for tool in ("delete_chat_filter", "save_chat_filter"):
        fields = {"mode": "exact", "text": "anything"} if tool == "save_chat_filter" else {}
        with pytest.raises(ToolError, match="does not exist"):
            invoke(tool, id="gone", **fields)
    assert invoke("delete_chat_filter", id=rule["id"]) == {"deleted": rule["id"]}
    assert not window.filters
    assert refresh == ["channel", "conversation"] * 3


def test_private_message_lines_and_preferences(tools: tuple[Any, Callable[..., Any]]) -> None:
    _, invoke = tools
    invoke("set_private_message_lines", kind="replies", lines=["Hello {name} ", " "])
    invoke("set_private_message_lines", kind="goodbyes", lines=["Bye"])
    assert invoke("get_private_message_lines") == {"replies": ["Hello {name}"], "goodbyes": ["Bye"]}
    with pytest.raises(ToolError, match="one line"):
        invoke("set_private_message_lines", kind="replies", lines=["first\nsecond"])
    with pytest.raises(ToolError, match="ordered delay"):
        invoke("update_private_message_settings", changes={"pm_delay": [8, 2]})
    with pytest.raises(ToolError, match="between 1 and 20"):
        invoke("update_private_message_settings", changes={"pm_max_replies": 21})
    saved = invoke("update_private_message_settings", changes={"pm_delay": [2, 8], "pm_wait_minutes": 15})
    assert saved["pm_delay"] == [2, 8]
    assert invoke("get_private_message_settings")["pm_wait_minutes"] == 15


def test_sound_silencer_uses_requested_pid_and_persists(tools: tuple[Any, Callable[..., Any]],
                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    frame, invoke = tools
    frame.games.append((43, "Bob", None))
    commands: list[tuple[int, str]] = []

    @contextmanager
    def fake_link(*, pid: int, timeout: int) -> Generator[SimpleNamespace, None, None]:
        assert timeout == 3

        def send(line: str) -> dict[str, Any]:
            commands.append((pid, line))
            return {"hooked": True, "watch": "", "mute": "17", "reason": "",
                    "observed": 0, "dropped": 0, "live_muted": 0, "unsupported": 0}

        yield SimpleNamespace(json=send)

    monkeypatch.setattr(mcp_config, "AgentLink", fake_link)
    rows = [{"id": 17, "name": " Click ", "muted": True}]
    with pytest.raises(ToolError, match="available game"):
        invoke("set_sound_silencer", pid=999, rows=rows)
    assert not commands
    assert invoke("get_sound_silencer") == {"result": []}
    result = invoke("set_sound_silencer", pid=43, rows=rows)
    assert result == invoke("get_sound_silencer") == {"result": [{"id": 17, "name": "Click", "muted": True}]}
    assert commands == [(43, "soundmute 17")]


def test_app_setting_validation_preserves_saved_values(tools: tuple[Any, Callable[..., Any]]) -> None:
    _, invoke = tools
    with pytest.raises(ToolError, match="Invalid game_speech"):
        invoke("update_app_settings", changes={"game_speech": "bad"})
    with pytest.raises(ToolError, match="between 10 and 600"):
        invoke("update_app_settings", changes={"shutdown_delay": 5})
    with pytest.raises(ToolError, match="installed language"):
        invoke("update_app_settings", changes={"language": "unknown"})
    saved = invoke("update_app_settings", changes={"language": "en", "daily_stop_at": "7:30"})
    assert saved["language"] == "en"
    assert saved["daily_stop_at"] == "7:30"
