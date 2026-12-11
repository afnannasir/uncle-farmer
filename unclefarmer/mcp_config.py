"""MCP tools for saved Uncle Farmer configuration."""

from __future__ import annotations

import asyncio
import copy
import datetime as dt
import ntpath
from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, cast

from pydantic import BaseModel, ConfigDict, ValidationError

from . import applog, filelock, i18n, jsonio, paths, schedule, settings, shortcuts, stats
from . import chat_filters, messages, silencer, trust
from .link import AgentLink
from .engine import autopilot, chain, keyboard, script, triggers
from .engine import plan as plans

if TYPE_CHECKING:
    from mcp.server.fastmcp import FastMCP

    from .mcp_server import Call


# Explicit app settings keep account hints, the game executable location, and service controls local.
APP_KEYS = frozenset((
    "language", "speak", "game_speech", "fix_voice", "other_keys", "results_speak", "results_every",
    "daily_stop", "daily_stop_at", "after_stop", "restart_lost_games", "shutdown_delay",
    "construction_lines", "construction_taken", "construction_publish", "construction_long",
    "check_updates", "update_channel", "skip_version", "log_level", "log_max_mb", "log_backups",
))
PROFILE_KEYS = (settings.Profile.model_fields.keys() - settings.CHARACTER_SPECIFIC_PROFILE_KEYS
                - {"trigger_sequences", "keyboard_profiles", "autopilot_schedule", "autopilot_start",
                   "autopilot_time", "autopilot_plan", "autopilot_farm", "autopilot_how"})
ItemKind = Literal["plan", "script", "tool", "trigger"]
Stage = Literal["before", "after"]


class TriggerStep(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: str
    delay: float = 0
    enabled: bool = True
    deterministic: bool = False


class ScheduleFields(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    kind: ItemKind
    name: str
    character: str
    repeat: Literal["once", "daily", "weekly"]
    time: str
    date: str = ""
    days: list[int] = []
    enabled: bool = True


class ChainRow(BaseModel):
    model_config = ConfigDict(extra="forbid")
    profile: str
    do: Literal["plan", "autopilot"]
    plan: str = ""


def _model_data(model: type[BaseModel], data: dict[str, Any], *, strict: bool = True) -> dict[str, Any]:
    try:
        return model.model_validate(data, strict=strict).model_dump()
    except ValidationError as exc:
        fields = sorted({str(err["loc"][0]) for err in exc.errors() if err["loc"]})
        raise ValueError("Invalid fields: " + ", ".join(fields)) from None


def _patch(model: type[BaseModel], allowed: set[str] | frozenset[str],
           changes: dict[str, Any]) -> dict[str, Any]:
    if changes.keys() - allowed:
        raise ValueError("Unknown or protected settings field.")
    checked = _model_data(model, changes)
    return {key: checked[key] for key in changes}


def _view(data: dict[str, Any], keys: set[str] | frozenset[str]) -> dict[str, Any]:
    return {key: data[key] for key in sorted(keys) if key in data}


def _inside(filename: str, folder: str) -> Path:
    path = Path(filename)
    if path.is_symlink() or path.resolve().parent != Path(folder).resolve():
        raise ValueError("Choose a file in Uncle Farmer's configuration folder.")
    return path


def _saved_name(name: str, available: list[str]) -> str:
    if name not in available:
        raise ValueError("The saved item does not exist. Use its listed key.")
    return name


def _target(name: str, available: list[str], overwrite: bool) -> str:
    stem = paths.safe_name(name)
    if not name.strip() or len(stem) > 120 or ntpath.isreserved(stem + ".json"):
        raise ValueError("Give the item a valid name.")
    match = next((n for n in available if n.casefold() == stem.casefold()), None)
    if match is not None:
        if name != match:
            raise ValueError("This item already exists. Use its exact listed key to replace it.")
        if not overwrite:
            raise ValueError("This item already exists. Set overwrite to replace it.")
    return match or stem


def _characters(frame: Any) -> dict[str, str]:
    keys = set(settings.profiles()) | {g[1] for g in frame.games if g[1]} | set(stats.characters())
    return {key: settings.profile_display(key) for key in sorted(keys, key=settings.profile_display)}


def _profile(frame: Any, character: str) -> dict[str, Any]:
    if character not in _characters(frame):
        raise ValueError("Choose a recognized character key.")
    _inside(settings.profile_path(character), paths.PROFILES)
    name, entity_id = settings.profile_name(character), settings.profile_id(character)
    if name and entity_id:
        _inside(settings.profile_path(name), paths.PROFILES)
        _inside(settings.profile_path(settings.character_profile(name, entity_id)), paths.PROFILES)
    return settings.load_profile(character)


def _plan_data(name: str, config: dict[str, Any]) -> dict[str, Any]:
    if config.keys() - plans.Plan.model_fields.keys() - {"name"}:
        raise ValueError("Unknown plan field.")
    spots = config.get("spots", [])
    if not isinstance(spots, list):
        raise ValueError("Plan spots must be a list.")
    for spot in cast(list[Any], spots):
        if not isinstance(spot, dict) or spot.keys() - plans.Spot.model_fields.keys():
            raise ValueError("Unknown or invalid plan spot field.")
    end = config.get("end", {})
    if not isinstance(end, dict) or end.keys() - plans.End.model_fields.keys():
        raise ValueError("Unknown or invalid plan end field.")
    checked = _model_data(plans.Plan, {**config, "name": name})
    if not checked["spots"]:
        raise ValueError("Add at least one farming spot.")
    _check_plan_options(checked)
    if plans.endless_spot(checked) is not None:
        raise ValueError("A farming spot that never ends precedes a drop-time spot.")
    if problem := script.check(plans.to_script(checked)):
        raise ValueError(problem)
    return checked


def _check_plan_options(checked: dict[str, Any]) -> None:
    if checked["rotation"] not in ("round", "once") or checked["end"]["how"] not in plans.END_HOWS:
        raise ValueError("Unknown plan rotation or end behavior.")
    if checked["end"]["how"] == "place" and not checked["end"]["map"]:
        raise ValueError("Choose a map for the end place.")
    if checked["end"]["cell"] is not None and len(checked["end"]["cell"]) != 2:
        raise ValueError("An end cell needs two coordinates.")
    if checked["stop_at_clock"] and not plans.CLOCK.fullmatch(checked["stop_at_clock"]):
        raise ValueError("Write the plan's stop time as HH:MM.")
    for spot in checked["spots"]:
        if spot["patrol"] not in plans.PATROLS or spot["elites"] not in ("fight", "avoid"):
            raise ValueError("Unknown patrol or elite handling.")
        if any(len(row) != 2 for row in spot["points"]) or any(len(row) != 3 for row in spot["nogo"]):
            raise ValueError("Patrol points need two coordinates and no-go circles also need a radius.")


def _schedule_data(frame: Any, fields: ScheduleFields, now: dt.datetime) -> schedule.Schedule:
    if (fields.kind, fields.name) not in frame.scheduled_items():
        raise ValueError("Choose an available action from list_schedule_actions.")
    if fields.character not in _characters(frame):
        raise ValueError("Choose a recognized character key.")
    hour, minute = schedule.parse_time(fields.time)
    data = fields.model_dump(exclude={"kind", "name", "date", "days"})
    data.update(item=f"{fields.kind}:{fields.name}", time=f"{hour:02d}:{minute:02d}", date="", days=[])
    if fields.repeat == schedule.ONCE:
        day = schedule.parse_date(fields.date)
        if dt.datetime.combine(day, dt.time(hour, minute)) <= now:
            raise ValueError("Choose a future time.")
        data["date"] = day.isoformat()
    elif fields.repeat == schedule.WEEKLY:
        if not fields.days or any(day not in range(7) for day in fields.days):
            raise ValueError("Choose at least one weekday (0 for Monday to 6 for Sunday).")
        data["days"] = sorted(set(fields.days))
    return data


def register(server: FastMCP, call: Call) -> None:
    _register_plans(server, call)
    _register_scripts(server, call)
    _register_profiles(server, call)
    _register_app_settings(server, call)
    _register_triggers(server, call)
    _register_schedules(server, call)
    _register_shortcuts(server, call)
    _register_chain(server, call)
    _register_keyboard(server, call)
    _register_autopilot(server, call)
    _register_chat_filters(server, call)
    _register_private_messages(server, call)
    _register_silencer(server, call)


def _register_plans(server: FastMCP, call: Call) -> None:
    @server.tool()
    async def list_plans() -> list[str]:
        """List saved farming plan keys."""
        return await call(lambda _frame: plans.names())

    @server.tool()
    async def get_plan(name: str) -> dict[str, Any]:
        """Read a saved farming plan by key."""
        def read(_frame: Any) -> dict[str, Any]:
            key = _saved_name(name, plans.names())
            _inside(plans.path(key), paths.PLANS)
            return plans.load(key)
        return await call(read)

    @server.tool()
    async def save_plan(name: str, config: dict[str, Any], overwrite: bool = False) -> dict[str, str]:
        """Save validated farming plan data. Use get_plan to see its fields. Set overwrite to replace an existing plan."""
        def save(frame: Any) -> dict[str, str]:
            key = _target(name, plans.names(), overwrite)
            _inside(plans.path(key), paths.PLANS)
            plans.save(_plan_data(key, config))
            frame.fill_runs(("plan", key))
            return {"name": key}
        return await call(save)

    @server.tool()
    async def delete_plan(name: str) -> dict[str, str]:
        """Permanently delete one saved farming plan."""
        def delete(frame: Any) -> dict[str, str]:
            key = _saved_name(name, plans.names())
            _inside(plans.path(key), paths.PLANS)
            plans.delete(key)
            frame.fill_runs()
            return {"deleted": key}
        return await call(delete)


def _register_scripts(server: FastMCP, call: Call) -> None:
    @server.tool()
    async def list_scripts() -> list[str]:
        """List saved Uncle Farmer script keys."""
        return await call(lambda _frame: plans.script_names())

    @server.tool()
    async def get_script(name: str) -> dict[str, str]:
        """Read a saved Uncle Farmer script by key."""
        def read(_frame: Any) -> dict[str, str]:
            key = _saved_name(name, plans.script_names())
            path = _inside(plans.script_path(key), paths.SCRIPTS)
            return {"name": key, "text": path.read_text(encoding="utf-8-sig")}
        return await call(read)

    @server.tool()
    async def get_script_commands() -> str:
        """Read the supported Uncle Farmer script language and commands."""
        return script.__doc__ or ""

    @server.tool()
    async def validate_script(text: str) -> dict[str, Any]:
        """Check Uncle Farmer script source without saving or running it."""
        problem = script.check(text)
        return {"valid": problem is None, "problem": problem}

    @server.tool()
    async def save_script(name: str, text: str, overwrite: bool = False) -> dict[str, str]:
        """Validate and save Uncle Farmer script source. Set overwrite to replace an existing script."""
        def save(frame: Any) -> dict[str, str]:
            if problem := script.check(text):
                raise ValueError(problem)
            key = _target(name, plans.script_names(), overwrite)
            path = _inside(plans.script_path(key), paths.SCRIPTS)
            jsonio.save_text(str(path), text)
            frame.fill_runs(("script", key))
            return {"name": key}
        return await call(save)

    @server.tool()
    async def delete_script(name: str) -> dict[str, str]:
        """Permanently delete one saved Uncle Farmer script."""
        def delete(frame: Any) -> dict[str, str]:
            key = _saved_name(name, plans.script_names())
            path = _inside(plans.script_path(key), paths.SCRIPTS)
            filelock.delete(str(path))
            frame.fill_runs()
            return {"deleted": key}
        return await call(delete)


def _register_profiles(server: FastMCP, call: Call) -> None:
    @server.tool()
    async def list_profiles() -> dict[str, str]:
        """List known character profile keys and their display names."""
        return await call(_characters)

    @server.tool()
    async def get_profile(character: str) -> dict[str, Any]:
        """Read a character's editable gameplay settings. Get triggers, layouts, and autopilot separately."""
        return await call(lambda frame: _view(_profile(frame, character), PROFILE_KEYS))

    @server.tool()
    async def update_profile(character: str, changes: dict[str, Any]) -> dict[str, Any]:
        """Update the supplied gameplay settings on one known character profile."""
        def update(frame: Any) -> dict[str, Any]:
            checked = _patch(settings.Profile, PROFILE_KEYS, changes)
            profile = _profile(frame, character)
            profile.update(checked)
            settings.save_profile(character, profile)
            return _view(profile, PROFILE_KEYS)
        return await call(update)


def _register_app_settings(server: FastMCP, call: Call) -> None:
    @server.tool()
    async def get_app_settings() -> dict[str, Any]:
        """Read editable application preferences."""
        return await call(lambda _frame: _view(settings.load_app(), APP_KEYS))

    @server.tool()
    async def update_app_settings(changes: dict[str, Any]) -> dict[str, Any]:
        """Update the supplied application preferences and apply live logging and speech settings."""
        def update(frame: Any) -> dict[str, Any]:
            checked = _patch(settings.AppSettings, APP_KEYS, changes)
            for key, options in (
                ("after_stop", ("nothing", "close_game", "shutdown")),
                ("game_speech", settings.GAME_SPEECH_MODES),
                ("results_speak", ("end", "never")),
                ("log_level", applog.LEVELS),
            ):
                if key in checked and checked[key] not in options:
                    raise ValueError(f"Invalid {key}. Choose from {', '.join(options)}.")
            for key, minimum, maximum in (
                ("results_every", 0, 600), ("shutdown_delay", 10, 600),
                ("log_max_mb", 0, 1000), ("log_backups", 1, 50),
            ):
                if key in checked and not minimum <= checked[key] <= maximum:
                    raise ValueError(f"{key} must be between {minimum} and {maximum}.")
            if checked.get("daily_stop_at"):
                schedule.parse_time(checked["daily_stop_at"])
            if "language" in checked and checked["language"] not in dict(i18n.languages()):
                raise ValueError("Choose an installed language.")
            saved = settings.update_app(checked)
            for key, value in checked.items():
                settings.set_not_saved(frame.s, key, value)
            applog.configure(saved)
            if "language" in checked:
                i18n.load(checked["language"])
            return _view(saved, APP_KEYS)
        return await call(update)


def _register_triggers(server: FastMCP, call: Call) -> None:
    @server.tool()
    async def list_trigger_actions(character: str) -> list[str]:
        """List Tools jobs and saved scripts and keyboard layouts available in the character's triggers."""
        def read(frame: Any) -> list[str]:
            profile = _profile(frame, character)
            return [job for job, _ in triggers.TOOLS] + [
                "script:" + name for name in plans.script_names()] + [
                keyboard.ACTION_PREFIX + name for name in keyboard.names(profile)]
        return await call(read)

    @server.tool()
    async def get_trigger_sequence(character: str, stage: Stage) -> dict[str, Any]:
        """Read the ordered before- or after-farming trigger sequence."""
        return await call(lambda frame: triggers.sequence(_profile(frame, character), stage))

    @server.tool()
    async def set_trigger_sequence(character: str, stage: Stage, steps: list[TriggerStep]) -> dict[str, Any]:
        """Replace one stage's ordered trigger steps. Supply an empty list to clear it."""
        def save(frame: Any) -> dict[str, Any]:
            profile = _profile(frame, character)
            for row in steps:
                if row.action.startswith("script:"):
                    key = _saved_name(row.action[7:], plans.script_names())
                    _inside(plans.script_path(key), paths.SCRIPTS)
                if row.action.startswith(keyboard.ACTION_PREFIX) and not keyboard.find(
                    profile, row.action.removeprefix(keyboard.ACTION_PREFIX)
                ):
                    raise ValueError("Choose an existing keyboard layout.")
            cfg = {"steps": [triggers.step(**row.model_dump()) for row in steps]}
            profile["trigger_sequences"] = {**profile.get("trigger_sequences", {}), stage: cfg}
            settings.save_profile(character, profile)
            return cfg
        return await call(save)


def _register_schedules(server: FastMCP, call: Call) -> None:
    @server.tool()
    async def list_schedule_actions() -> list[dict[str, str]]:
        """List the kind and key of each action available to the scheduler."""
        return await call(lambda frame: [{"kind": kind, "name": name} for kind, name in frame.scheduled_items()])

    @server.tool()
    async def list_schedules() -> list[schedule.Schedule]:
        """List scheduled runs and their saved history."""
        return await call(lambda frame: copy.deepcopy(frame.scheduler.items))

    @server.tool()
    async def add_schedule(fields: ScheduleFields) -> schedule.Schedule:
        """Schedule one available action for a known character."""
        def add(frame: Any) -> schedule.Schedule:
            now = frame.now()
            return copy.deepcopy(frame.scheduler.add(_schedule_data(frame, fields, now), now))
        return await call(add)

    @server.tool()
    async def update_schedule(id: str, fields: ScheduleFields) -> schedule.Schedule:
        """Change a scheduled run while keeping its history."""
        def update(frame: Any) -> schedule.Schedule:
            now = frame.now()
            return copy.deepcopy(frame.scheduler.update(id, _schedule_data(frame, fields, now), now))
        return await call(update)

    @server.tool()
    async def set_schedule_enabled(id: str, enabled: bool) -> schedule.Schedule:
        """Enable or disable a scheduled run."""
        def update(frame: Any) -> schedule.Schedule:
            row = frame.scheduler.get(id)
            if row is None:
                raise ValueError("The schedule does not exist.")
            frame.scheduler.set_enabled(id, enabled, frame.now())
            return copy.deepcopy(row)
        return await call(update)

    @server.tool()
    async def delete_schedule(id: str) -> dict[str, str]:
        """Permanently delete a scheduled run."""
        def delete(frame: Any) -> dict[str, str]:
            if frame.scheduler.get(id) is None:
                raise ValueError("The schedule does not exist.")
            frame.scheduler.remove(id)
            return {"deleted": id}
        return await call(delete)


def _register_shortcuts(server: FastMCP, call: Call) -> None:
    @server.tool()
    async def get_shortcuts() -> dict[str, dict[str, str]]:
        """Read current shortcut bindings, keyed by action."""
        return await call(lambda frame: {key: asdict(value) for key, value in frame.shortcut_table.items()})

    @server.tool()
    async def set_shortcut(action: str, keys: str, where: Literal["global", "games", "inapp"]) -> dict[str, str]:
        """Set one shortcut. Use an empty keys string to clear the binding."""
        def update(frame: Any) -> dict[str, str]:
            if action not in shortcuts.BY_ID or where not in shortcuts.WHERE:
                raise ValueError("Choose a known action and scope.")
            binding = shortcuts.Shortcut(shortcuts.canonical(keys), where)
            table = {**frame.shortcut_table, action: binding}
            if shortcuts.clashes(table):
                raise ValueError("The shortcut conflicts with another binding.")
            shortcuts.save(table)
            frame.apply_shortcuts(table)
            return asdict(binding)
        return await call(update)


def _register_chain(server: FastMCP, call: Call) -> None:
    @server.tool()
    async def get_daily_chain() -> dict[str, Any]:
        """Read the saved daily character chain."""
        def read(_frame: Any) -> dict[str, Any]:
            rows, end = chain.load()
            return {"rows": [asdict(row) for row in rows], "end": end}
        return await call(read)

    @server.tool()
    async def set_daily_chain(rows: list[ChainRow], end: Literal["stay", "close"]) -> dict[str, Any]:
        """Replace the daily chain's ordered characters, actions, and end behavior."""
        def save(frame: Any) -> dict[str, Any]:
            characters = _characters(frame)
            available = plans.names()
            if len({settings.stable_key(row.profile) for row in rows}) != len(rows):
                raise ValueError("List each character at most once.")
            if any(row.profile not in characters or (row.do == "plan" and row.plan not in available) for row in rows):
                raise ValueError("Choose known characters and saved plans.")
            chain.save([chain.Row(**row.model_dump()) for row in rows], end)
            return {"rows": [row.model_dump() for row in rows], "end": end}
        return await call(save)


def _register_keyboard(server: FastMCP, call: Call) -> None:
    @server.tool()
    async def list_keyboard_layouts(character: str) -> list[dict[str, str]]:
        """List personal and shared keyboard layouts available to a character."""
        def read(frame: Any) -> list[dict[str, str]]:
            return [{"name": name, "scope": scope} for scope, name in keyboard.layouts(_profile(frame, character))]
        return await call(read)

    @server.tool()
    async def get_keyboard_layout(character: str, name: str) -> dict[str, Any]:
        """Read one personal or shared keyboard layout."""
        def read(frame: Any) -> dict[str, Any]:
            found = keyboard.find(_profile(frame, character), name)
            if found is None:
                raise ValueError("The keyboard layout does not exist.")
            return {"scope": found[0], "layout": found[1]}
        return await call(read)

    @server.tool()
    async def save_keyboard_layout(character: str, scope: Literal["character", "class", "all"], name: str, layout: dict[str, Any]) -> dict[str, str]:
        """Save a validated personal or shared keyboard layout."""
        def save(frame: Any) -> dict[str, str]:
            profile = _profile(frame, character)
            key = keyboard.profile_name(name)
            validated = _model_data(keyboard.Profile, layout, strict=False)
            keyboard.store(character, scope, key, validated, keyboard.class_of(profile))
            return {"name": key, "scope": scope}
        return await call(save)

    @server.tool()
    async def delete_keyboard_layout(character: str, scope: Literal["character", "class", "all"], name: str) -> dict[str, str]:
        """Permanently delete a personal or shared keyboard layout."""
        def delete(frame: Any) -> dict[str, str]:
            profile = _profile(frame, character)
            cls = keyboard.class_of(profile)
            if not keyboard.saved_in(profile, scope, name, cls):
                raise ValueError("The keyboard layout does not exist.")
            keyboard.store(character, scope, name, None, cls)
            return {"deleted": name}
        return await call(delete)


def _register_autopilot(server: FastMCP, call: Call) -> None:
    @server.tool()
    async def get_autopilot(character: str) -> dict[str, Any]:
        """Read the character's autopilot options."""
        return await call(lambda frame: autopilot.choices(_profile(frame, character)))

    @server.tool()
    async def set_autopilot(character: str, farm: str, how: str, start: str, time: str = "06:00",
                            plan: str = "") -> dict[str, Any]:
        """Save the character's autopilot options and synchronize its daily schedule."""
        def save(frame: Any) -> dict[str, Any]:
            from .gui.autopilot import plan_text, sync_schedule

            profile = _profile(frame, character)
            if farm not in autopilot.FARMS or how not in autopilot.HOWS or start not in autopilot.STARTS:
                raise ValueError("Choose a valid autopilot farm, end and start option.")
            item = ("plan", plan) if plan else None
            if (farm == "plan" and not item) or (item and item not in frame.scheduled_items()):
                raise ValueError("Choose a saved plan.")
            hour, minute = schedule.parse_time(time)
            profile.update(autopilot_farm=farm, autopilot_how=how, autopilot_start=start,
                           autopilot_time=f"{hour:02d}:{minute:02d}", autopilot_plan=f"plan:{plan}" if item else "")
            display = settings.profile_display(character)
            if item:
                _inside(plans.path(plan), paths.PLANS)
            if how == "script" or farm == "best":
                generated = (autopilot.DAY_SCRIPT if how == "script" else autopilot.FARM_SCRIPT) % display
                _inside(plans.script_path(generated), paths.SCRIPTS)
            if how == "script":
                for stage in triggers.STAGES:
                    for step in triggers.steps(profile, stage):
                        if step["action"].startswith("script:"):
                            _inside(plans.script_path(step["action"][7:]), paths.SCRIPTS)
            run_item = autopilot.item_for(profile, display, plan_text(item))
            if run_item and run_item[0] == "script":
                run_item = ("script", Path(plans.script_path(run_item[1])).stem)
            profile["autopilot_schedule"] = sync_schedule(frame.scheduler, profile, character, run_item, frame.now())
            settings.save_profile(character, profile)
            frame.fill_runs()
            return autopilot.choices(profile)
        return await call(save)


class PrivateMessageSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    pm_replies: Literal["running", "always", "never"] = "running"
    pm_trusted: list[str] = []
    pm_commands: bool = False
    pm_commands_in_front: bool = False
    pm_accept_invites: bool = False
    pm_away_note: bool = False
    pm_wait: bool = False
    pm_wait_minutes: int = 1
    pm_call_by_name: bool = True
    pm_max_replies: int = 1
    pm_quiet_minutes: int = 1
    pm_delay: list[int] = []
    pm_speak: Literal["trusted", "everyone", "never"] = "trusted"


def _register_chat_filters(server: FastMCP, call: Call) -> None:
    def save_filters(frame: Any, rules: list[chat_filters.Filter]) -> None:
        rows = chat_filters.dump(rules)
        settings.update_app({"chat_filters": rows})
        settings.set_not_saved(frame.s, "chat_filters", rows)
        for window in frame.chat_windows.values():
            window.filters = list(rules)
            window.show_channel()
            window.show_conversation()

    @server.tool()
    async def list_chat_filters() -> list[dict[str, Any]]:
        """List saved visibility filters for game chat."""
        return await call(lambda _frame: chat_filters.dump(chat_filters.load(settings.load_app())))

    @server.tool()
    async def save_chat_filter(mode: Literal["exact", "contains", "wildcard"], text: str,
                               enabled: bool = True, case_sensitive: bool = True, id: str = "") -> dict[str, Any]:
        """Add a chat filter or update an existing one by its ID."""
        def save(frame: Any) -> dict[str, Any]:
            rules = chat_filters.load(settings.load_app())
            if id and not any(rule.id == id for rule in rules):
                raise ValueError("The chat filter does not exist.")
            rule = chat_filters.make_filter(mode, text, enabled, case_sensitive, id or None)
            save_filters(frame, chat_filters.add(rules, rule))
            return asdict(rule)
        return await call(save)

    @server.tool()
    async def delete_chat_filter(id: str) -> dict[str, str]:
        """Delete one saved game chat filter."""
        def delete(frame: Any) -> dict[str, str]:
            rules = chat_filters.load(settings.load_app())
            if not any(rule.id == id for rule in rules):
                raise ValueError("The chat filter does not exist.")
            save_filters(frame, [rule for rule in rules if rule.id != id])
            return {"deleted": id}
        return await call(delete)



def _register_private_messages(server: FastMCP, call: Call) -> None:
    @server.tool()
    async def get_private_message_settings() -> dict[str, Any]:
        """Read automatic replies, trusted players, accepted commands, and message speech settings."""
        return await call(lambda _frame: messages.config())

    @server.tool()
    async def update_private_message_settings(changes: dict[str, Any]) -> dict[str, Any]:
        """Update selected private-message preferences. Qualify new trusted names with @server."""
        def save(frame: Any) -> dict[str, Any]:
            checked = _patch(PrivateMessageSettings, set(PrivateMessageSettings.model_fields), changes)
            for key, low, high in (("pm_wait_minutes", 1, 999), ("pm_max_replies", 1, 20),
                                   ("pm_quiet_minutes", 1, 1440)):
                if key in checked and not low <= checked[key] <= high:
                    raise ValueError(f"{key} must be between {low} and {high}.")
            if "pm_delay" in checked:
                delay = checked["pm_delay"]
                if len(delay) != 2 or not (0 <= delay[0] <= delay[1] <= 300 and delay[0] <= 120):
                    raise ValueError("Specify an ordered delay range from 0–120 to 0–300 seconds.")
            if "pm_trusted" in checked:
                before = {str(entry).strip().casefold() for entry in messages.config()["pm_trusted"]}
                entries = [entry.strip() for entry in checked["pm_trusted"] if entry.strip()]
                if any(entry.casefold() not in before and not trust.split(entry)[1] for entry in entries):
                    raise ValueError("Qualify each new trusted player with @server.")
                checked["pm_trusted"] = entries
            settings.update_app(checked)
            for key, value in checked.items():
                settings.set_not_saved(frame.s, key, value)
            return messages.config()
        return await call(save)

    @server.tool()
    async def get_private_message_lines() -> dict[str, list[str]]:
        """Read the automatic reply lines and goodbyes."""
        return await call(lambda _frame: {"replies": messages.replies(), "goodbyes": messages.goodbyes()})

    @server.tool()
    async def set_private_message_lines(kind: Literal["replies", "goodbyes"], lines: list[str]) -> dict[str, int]:
        """Replace either the reply lines or goodbyes."""
        def save(_frame: Any) -> dict[str, int]:
            filename = messages.REPLIES_FILE if kind == "replies" else messages.GOODBYES_FILE
            if any("\r" in line or "\n" in line for line in lines):
                raise ValueError("Each entry must contain one line.")
            clean = [line.strip() for line in lines if line.strip()]
            messages.save_lines(filename, clean)
            return {"saved": len(clean)}
        return await call(save)


def _register_silencer(server: FastMCP, call: Call) -> None:
    @server.tool()
    async def get_sound_silencer() -> list[dict[str, Any]]:
        """Read saved sound labels and mute settings."""
        return await call(lambda _frame: [dict(row) for row in silencer.load()])

    @server.tool()
    async def set_sound_silencer(rows: list[dict[str, Any]], pid: int) -> list[dict[str, Any]]:
        """Replace the saved sound list and apply it to the specified game."""
        sound_rows = silencer.validate(rows)

        def target(frame: Any) -> int:
            if not any(game[0] == pid for game in frame.games):
                raise ValueError("Choose an available game window.")
            return pid

        chosen = await call(target)

        class GameLink:
            def json(self, line: str) -> Any:
                with AgentLink(pid=chosen, timeout=3) as link:
                    return link.json(line)

        await asyncio.to_thread(silencer.save, sound_rows, GameLink())
        return [dict(row) for row in sound_rows]
