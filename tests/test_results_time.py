# pyright: reportPrivateUsage=false
"""The results' times as a player reads them: the farming time is the time on the maps farmed (not
the trips, the town or the waits), the day's drop time used comes from the character sheet, Time
remaining stops at the drop time too, a run that never farmed is no farming, and the XP loser is
a job of its own with its deaths and the experience it took away."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from conftest import Clock, as_parts
from test_farming import Farm
from test_stats import FakeBot, sheet
from unclefarmer import stats
from unclefarmer.engine import runner as R

MAP = 5361


def farming(clock: Clock, bot: FakeBot | None = None) -> stats.Tally:
    """A farming run on MAP, from now."""
    t = stats.Tally("Hero", "Wolves", clock=clock)
    if bot is not None:
        bot.mid = MAP
        t.update(as_parts(bot), force=True)
    t.on_map(MAP)
    return t


def lines_of(r: dict[str, Any]) -> list[str]:
    return stats.report(r, "Wolves").splitlines()


# ---------------------------------------------------------------- the map's time, counted once
class PausingBot(FakeBot):
    """A reading that takes a minute, with the player pausing and going on in the middle of it (a
    game read for minutes, a reconnection: the pause key is looked at while waiting)."""

    def __init__(self, clock: Clock) -> None:
        super().__init__(mid=MAP)
        self.clock = clock
        self.tally: stats.Tally | None = None

    def bag_rows(self) -> list[dict[str, Any]]:
        self.clock.advance(60)
        if self.tally is not None:
            self.tally.pause(None)
            self.clock.advance(30)
            self.tally.resume(None)
        return []


def test_a_pause_inside_a_reading_never_counts_the_map_twice(clock: Clock) -> None:
    b = PausingBot(clock)
    t = farming(clock)
    b.tally = t
    for _ in range(20):
        t.update(as_parts(b), force=True)
        clock.advance(5)
    r = t.result()
    on_map = r["by_map"][str(MAP)]["minutes"]
    # 20 rounds of 65 s farming (the reading's minute and the gap) and 30 s paused
    assert r["minutes"] == pytest.approx(21.7, abs=0.1) and r["paused_minutes"] == pytest.approx(10.0, abs=0.1)
    assert on_map == pytest.approx(21.7, abs=0.1) and r["farm_minutes"] == on_map


def test_an_old_record_with_more_map_time_than_run_time_is_brought_down() -> None:
    # (a run of 7 minutes once said 246 minutes on its map)
    old: dict[str, Any] = {"kind": "farming", "minutes": 7.1, "kills": 0,
                          "by_map": {"5241": {"minutes": 246.4, "kills": 0}, "5281": {"minutes": 0.0, "kills": 0}}}
    r = stats.upgrade(dict(old))
    assert r["farm_minutes"] == 7.1 and r["by_map"]["5241"]["minutes"] == 7.1
    assert old["by_map"]["5241"]["minutes"] == 246.4          # the caller's record is left as it was
    assert stats.add_up([old, old])["farm_minutes"] == 14.2


def test_the_farming_time_leaves_out_the_trips(clock: Clock) -> None:
    t = stats.Tally("Hero", "Wolves", clock=clock)
    clock.advance(600)                                       # the way to the farm
    t.on_map(MAP)
    clock.advance(3600)
    t.on_map(None)
    clock.advance(300)                                       # the way to the end place
    text = lines_of(t.result())
    assert text[1] == "Farming time: 01:00, 0 kills, 0 deaths"
    assert text[2] == "Time apart from jobs and pauses: 01:15, of which 00:15 trips and waits"
    assert stats.short(t.result()).startswith("farmed 1 h 0 min")


def test_the_trips_are_what_the_two_times_read_leave() -> None:
    r = {"kind": "farming", "minutes": 409.3, "farm_minutes": 401.8, "kills": 1}
    assert "Time apart from jobs and pauses: 06:49, of which 00:07 trips and waits" in lines_of(r)
    assert "Time apart from jobs and pauses: 01:00" in lines_of({"kind": "farming", "minutes": 60.2,
                                                                 "farm_minutes": 59.9, "kills": 1})


def test_a_rate_an_hour_is_worked_out_from_the_farming_time() -> None:
    r = {"kind": "farming", "minutes": 120, "farm_minutes": 60, "kills": 600, "experience": 6000}
    assert "Experience: +6,000 (6,000 an hour)" in lines_of(r)


def test_older_records_keep_their_maps_time_or_their_whole_time() -> None:
    with_maps = {"kind": "farming", "minutes": 100, "kills": 5, "by_map": {"5361": {"minutes": 90, "kills": 5}}}
    assert stats.upgrade(dict(with_maps))["farm_minutes"] == 90
    before_maps = {"kind": "farming", "minutes": 100, "kills": 5}
    assert stats.upgrade(dict(before_maps))["farm_minutes"] == 100
    assert "Time apart from jobs and pauses: 01:40" in lines_of(before_maps)   # no trips where none are known
    follow: dict[str, Any] = {"kind": "farming", "minutes": 100, "kills": 5, "by_map": {}}   # fights, no farm of its own
    assert stats.upgrade(dict(follow))["farm_minutes"] == 100


# ---------------------------------------------------------------- the day's drop time used
def drop_sheet(left: int) -> dict[str, int]:
    return dict(sheet(), drop_seconds=left, age=0)


def test_the_drop_time_used_counts_its_falls_only(clock: Clock) -> None:
    t = farming(clock)
    for left in (25200, 24000, 24030, 23000):                # 24030: a reading's rounding, no use
        t.note_sheet(drop_sheet(left))
    assert t.drop_used == 2200
    t.pause(None)
    t.note_sheet(drop_sheet(20000))                          # the player's own farming: not the run's
    t.resume(None)
    t.note_sheet(drop_sheet(19000))
    assert t.drop_used == 3200
    t.note_sheet(drop_sheet(25200))                          # the game day began again
    t.note_sheet(drop_sheet(25000))
    assert t.drop_used == 3400
    t.note_sheet(drop_sheet(24900))
    clock.advance(86400)                                     # the next game day, nearly full again:
    t.note_sheet(drop_sheet(25100))                          # (a rise too small to tell it by)
    t.note_sheet(drop_sheet(24800))
    assert t.drop_used == 3800
    r = t.result()
    assert r["drop_minutes"] == pytest.approx(63.3, abs=0.1)
    assert "Drop time used: 01:03 (the game gives 07:00 a day)" in lines_of(r)


def test_a_job_on_the_way_is_the_drop_times_tail(clock: Clock) -> None:
    t = farming(clock)
    t.note_sheet(drop_sheet(3000))
    with t.activity(as_parts(None), "sell_shards"):
        t.note_sheet(drop_sheet(2880))                      # it runs on a few minutes after the monsters
    assert t.drop_used == 120


def test_the_same_sheet_read_again_later_uses_no_drop_time(clock: Clock) -> None:
    t = farming(clock)
    t.note_sheet(dict(sheet(), drop_seconds=3600, age=0))
    t.note_sheet(dict(sheet(), drop_seconds=3600, age=900))   # in town: the old sheet, older
    assert t.drop_used == 0 and t.drop_left == 2700           # (Time remaining still counts it down)
    t.note_sheet(dict(sheet(), drop_seconds=3500, age=0))     # a new sheet: 100 s farmed
    assert t.drop_used == 100


def test_no_sheet_no_drop_line_and_a_period_needs_every_run(clock: Clock) -> None:
    t = farming(clock)
    r = t.result()
    assert r["drop_minutes"] is None and not any(line.startswith("Drop time") for line in lines_of(r))
    known = {"kind": "farming", "minutes": 60, "kills": 1, "drop_minutes": 50.0}
    older = {"kind": "farming", "minutes": 60, "kills": 1}
    assert stats.add_up([known, known])["drop_minutes"] == 100.0
    assert "Drop time used: 01:40" in stats.report(stats.add_up([known, known]), "Week").splitlines()
    both = stats.add_up([known, older])
    assert both["drop_minutes"] == 50.0 and both["drop_unknown"] == 1
    assert "Drop time used: 00:50 (1 of the runs don't say)" in stats.report(both, "Week").splitlines()
    assert stats.add_up([older])["drop_minutes"] is None
    across = {"kind": "farming", "minutes": 500, "kills": 1, "drop_minutes": 440.0}   # across 00:00 GMT
    assert "Drop time used: 07:20" in lines_of(across)


# ---------------------------------------------------------------- Time remaining and the drop time
def test_time_remaining_stops_at_the_drop_time(clock: Clock) -> None:
    t = farming(clock)
    t.deadline(clock.time() + 20 * 3600)                     # the daily stop, hours away
    t.note_sheet(drop_sheet(3 * 3600))
    t.drop_stop(600)                                         # kept and the tail: 10 minutes
    assert t.result()["remaining_minutes"] == 170.0
    clock.advance(600)                                       # farming: it goes down between sheets
    assert t.result()["remaining_minutes"] == 160.0
    t.note_sheet(drop_sheet(3 * 3600 - 300))                 # the next sheet: what the game says
    assert t.result()["remaining_minutes"] == 165.0
    t.pause(None)
    clock.advance(600)                                       # paused: the drop time doesn't run
    assert t.result()["remaining_minutes"] == 165.0
    t.resume(None)
    t.leave_map(MAP)
    clock.advance(600)                                       # nor on a trip
    assert t.result()["remaining_minutes"] == 165.0
    t.drop_stop(None)                                        # the stop turned off: the daily stop only
    assert t.result()["remaining_minutes"] > 1000


def test_an_earlier_stop_time_still_wins(clock: Clock) -> None:
    t = farming(clock)
    t.deadline(clock.time() + 1800)
    t.note_sheet(drop_sheet(5 * 3600))
    t.drop_stop(600)
    assert t.result()["remaining_minutes"] == 30.0


def test_a_job_on_its_own_never_ends_with_the_drop_time(clock: Clock) -> None:
    t = stats.Tally("Hero", "Gem Maker", clock=clock, tool="gem_maker")
    t.note_sheet(drop_sheet(600))
    t.drop_stop(600)
    assert t.result()["remaining_minutes"] is None
    assert not any(line.startswith(("Drop time", "Farming time")) for line in stats.report(t.result(), "Gem Maker").splitlines())


@pytest.mark.parametrize("profile, keep, want", [
    ({"stop_on_drop_time": True, "drop_keep_minutes": 10, "drop_tail_seconds": 300}, None, 900),
    ({"stop_on_drop_time": False, "drop_keep_minutes": 10, "drop_tail_seconds": 300}, 30, 2100),
    ({"stop_on_drop_time": False}, None, None),
])
def test_the_farm_tells_the_results_when_the_drop_time_ends_it(profile: dict[str, object], keep: int | None,
                                                              want: int | None, clock: Clock) -> None:
    b = Farm(profile=profile)
    b.tally = stats.Tally("Hero", "Wolves", clock=clock)
    b.tally.drop_margin = 1.0                                # (something old, to be replaced)
    b.drop_keep = keep
    b.drop_to_farm({"drop_seconds": 7200, "age": 0})
    assert b.tally.drop_margin == want


# ---------------------------------------------------------------- a run that never farmed
def save_and_read(t: stats.Tally) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    t.finish()
    t.save()
    return stats.runs("Hero"), stats.runs("Hero", kind=stats.TOOL)


@pytest.fixture
def results_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(stats, "RESULTS", str(tmp_path))
    return tmp_path


@pytest.mark.usefixtures("results_dir")
def test_a_script_that_never_farms_is_kept_with_the_other_jobs(clock: Clock) -> None:
    t = stats.Tally("Hero", "NPC survey", clock=clock)
    clock.advance(90 * 60)                                   # an hour and a half of walking and talking
    farm, others = save_and_read(t)
    assert farm == []
    (r,) = others
    assert r["tool"] == stats.SCRIPT and r["run"] == "NPC survey" and r["minutes"] == 90.0
    text = stats.report_tools(others, "Hero, today")
    assert "NPC survey (never farmed)\nTime: 1 h 30 min" in text
    assert stats.short(r).startswith("NPC survey")


@pytest.mark.usefixtures("results_dir")
def test_a_run_that_killed_or_farmed_stays_farming(clock: Clock) -> None:
    killed = FakeBot(mid=MAP)
    t = stats.Tally("Hero", "Follow", clock=clock)           # following a player: kills, no farm of its own
    t.update(as_parts(killed), force=True)
    killed.kills = 3
    clock.advance(600)
    t.update(as_parts(killed), force=True)
    farm, others = save_and_read(t)
    assert len(farm) == 1 and others == []
    assert farm[0]["farm_minutes"] == 10.0                   # its fights' time is its farming time
    assert stats.report(farm[0], "Follow").splitlines()[1] == "Farming time: 00:10, 3 kills, 0 deaths"


@pytest.mark.usefixtures("results_dir")
def test_a_farm_with_no_kill_is_still_farming(clock: Clock) -> None:
    t = farming(clock)
    clock.advance(600)                                       # (nothing to kill there)
    farm, _others = save_and_read(t)
    assert len(farm) == 1 and farm[0]["farm_minutes"] == 10.0


def test_old_saved_runs_that_never_farmed_move_too(results_dir: Path) -> None:
    rows: list[dict[str, Any]] = [
            {"kind": "farming", "run": "NPC survey", "start": "2026-12-06 20:32:58", "minutes": 91.1, "kills": 0,
             "by_map": {}},
            {"kind": "farming", "run": "Wolves", "start": "2026-12-06 22:00:00", "minutes": 60, "kills": 300,
             "by_map": {"5361": {"minutes": 58, "kills": 300}}},
            {"kind": "farming", "run": "Before the maps", "start": "2026-11-10 22:00:00", "minutes": 60, "kills": 0}]
    (results_dir / "Hero.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    assert [r["run"] for r in stats.runs("Hero")] == ["Wolves", "Before the maps"]   # (its time is all it knows)
    assert [r["run"] for r in stats.runs("Hero", kind=stats.TOOL)] == ["NPC survey"]
    assert stats.days("Hero") == ["2026-12-06", "2026-11-10"]


def test_a_run_carried_on_keeps_its_part_that_never_reached_the_farm(results_dir: Path) -> None:
    rows: list[dict[str, Any]] = [
        {"kind": "farming", "character": "Hero", "run": "Wolves", "start": "2026-12-06 20:00:00", "minutes": 12,
         "kills": 0, "by_map": {}},
        {"kind": "farming", "character": "Hero", "run": "Wolves", "start": "2026-12-06 20:15:00", "minutes": 60,
         "kills": 300, "by_map": {"5361": {"minutes": 58, "kills": 300}}, "chain": "2026-12-06 20:00:00"}]
    (results_dir / "Hero.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    assert len(stats.runs("Hero")) == 2 and stats.runs("Hero", kind=stats.TOOL) == []
    whole, parts = stats.whole_run(stats.runs("Hero")[-1])
    assert parts == 2 and whole["minutes"] == 72


def test_the_trip_back_after_a_death_is_no_farming_time(clock: Clock) -> None:
    b = FakeBot(mid=MAP)
    t = farming(clock, b)
    clock.advance(600)
    t.update(as_parts(b), force=True)                        # farming: 10 minutes
    clock.advance(30)                                        # (killed; no reading)
    t.leave_map(1001)                                        # the way back sets out from town
    clock.advance(900)
    t.update(as_parts(b), force=True)                        # back on the map: the trip isn't counted
    clock.advance(300)
    assert t.result()["farm_minutes"] == 15.0


def test_a_trip_to_another_map_tells_the_results(monkeypatch: pytest.MonkeyPatch) -> None:
    from test_travel_part import Bot as Traveller

    left: list[int | None] = []

    class Seen:
        def leave_map(self, mid: int | None) -> None:
            left.append(mid)

    def no_legs(*_a: object) -> None:                        # (the legs themselves: not under test)
        return None

    b = Traveller()
    b._map = MAP
    monkeypatch.setattr(b, "tally", Seen(), raising=False)
    monkeypatch.setattr(b, "_travel", no_legs)
    b.travel(MAP, (10, 10))                                   # a walk on the farmed map: still farming
    assert left == []
    b.travel(1001)
    assert left == [MAP]


def test_the_live_farming_time_never_goes_back(clock: Clock) -> None:
    b = FakeBot(mid=MAP)
    t = farming(clock, b)
    clock.advance(300)
    t.update(as_parts(b), force=True)
    b.mid = 1001                                             # in town, read once
    clock.advance(60)
    t.update(as_parts(b), force=True)
    seen = [t.result()["farm_minutes"]]
    for _ in range(5):
        clock.advance(120)
        seen.append(t.result()["farm_minutes"])
    b.mid = MAP
    t.update(as_parts(b), force=True)
    seen.append(t.result()["farm_minutes"])
    assert seen == sorted(seen) and seen[-1] == 5.0


def test_the_end_of_a_run_that_never_farmed_says_so() -> None:
    r = {"kind": "farming", "run": "NPC survey", "minutes": 90, "kills": 0, "farm_minutes": 0.0}
    assert stats.settle_kind(r)["kind"] == stats.TOOL
    assert stats.whole_run(r) == (r, 1)
    assert stats.report(r, "Results of NPC survey").splitlines()[1] == "Time: 1 h 30 min"


def test_a_running_farm_still_on_its_way_shows_as_farming(clock: Clock) -> None:
    t = stats.Tally("Hero", "Wolves", clock=clock)
    clock.advance(300)                                       # not there yet: no kill, no map
    r = t.result()
    assert r["kind"] == stats.FARMING and lines_of(r)[1] == "Farming time: 00:00, 0 kills, 0 deaths"


# ---------------------------------------------------------------- the XP loser
def test_the_xp_loser_has_its_name_its_deaths_and_the_experience_it_took(clock: Clock) -> None:
    b = FakeBot(me={"sheet": sheet(xp_needed=1000)})
    t = stats.Tally("Hero", stats.tool_name("lose_xp"), clock=clock, tool="lose_xp")
    t.update(as_parts(b), force=True)
    b.mine = {"sheet": sheet(xp_needed=1600)}
    b.deaths = 2
    clock.advance(120)
    t.update(as_parts(b), force=True)
    r = t.result()
    assert r["kind"] == stats.TOOL and r["experience_lost"] == 600 and r["deaths"] == 2 and r["experience"] == 0
    text = stats.report_tools([r], "Hero, today")
    assert "XP loser\nTime: 0 h 2 min" in text and "Experience lost: -600" in text and "Deaths: 2" in text
    assert stats.short(r) == "XP loser, 2 deaths, 600 experience lost"


def test_old_xp_loser_runs_read_by_name() -> None:
    old = {"kind": "tool", "tool": "lose_xp", "run": "lose_xp", "minutes": 14.7}
    assert stats.short(old) == "XP loser"
    assert stats.report_tools([old], "Hero").splitlines()[2] == "XP loser"


def test_the_xp_loser_from_the_tools_menu_is_its_own_job() -> None:
    run = R.Run("lose_xp\n", "XP loser", 1, lambda line, speak, run: None, lambda reason, run: None)
    run.kind = "errand"
    assert run._tool() == "lose_xp"


def test_a_death_while_farming_says_the_experience_it_cost(clock: Clock) -> None:
    b = FakeBot(me={"sheet": sheet(xp_needed=1000)}, mid=MAP)
    t = farming(clock, b)
    b.mine = {"sheet": sheet(xp_needed=900)}                 # experience from kills
    t.update(as_parts(b), force=True)
    b.mine = {"sheet": sheet(xp_needed=950)}                 # a death took some back
    t.update(as_parts(b), force=True)
    text = lines_of(t.result())
    assert "Experience: +100" in text and "Experience lost (deaths): -50" in text
