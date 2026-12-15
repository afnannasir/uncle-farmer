# pyright: reportPrivateUsage=false
"""A boss watched all the time while farming, not only between fights (study reponses 2026-12-09-etude-
hunter: a Hunter died to vampire lord dracula ten times in a week, six of them on one night, the bot
looking for the boss only between two fights and going straight back after each death):
- a fight or a patrol walk under way stops when a boss comes within boss_distance (bosses.coming);
- the patrol leaves the boss behind when no cell is clear of it, rather than walking anywhere;
- after a death a boss had a hand in, a wait in town before going back (bosses.after_death);
- the field log says where the boss stood (kind "boss", and "boss" in a search record)."""

from __future__ import annotations

from typing import Any

import pytest
from conftest import ME, as_bot
from test_bosses import Walker, mob

from unclefarmer.engine import bosses, fieldnotes
from unclefarmer.engine.botparts import farming, fighting

WORM = "Death Worm"


def worm_snap(x: float = 105.0) -> dict[str, Any]:
    me: dict[str, Any] = {"id": ME, "x": 100.0, "y": 100.0}
    ents: list[dict[str, Any]] = [mob(-1, WORM, x, hp=900000)]
    return {"map": {"id": 5121}, "self": me, "entities": ents}


class Farmer(Walker):
    """test_bosses' Walker, farming a public map, with the notes of what struck us."""

    BOSS_SAID_EVERY = fighting.FightingMixin.BOSS_SAID_EVERY

    def __init__(self, snap: dict[str, Any], cells: list[tuple[int, int]] | None = None, map_id: int = 5121) -> None:
        super().__init__(snap, cells or [], map_id)
        self.farming_on: int | None = map_id
        self.character = "Hero"
        self.struck_notes = fieldnotes.Struck()
        self.ended_why: list[str] = []
        self.field_record: dict[str, Any] | None = {}      # (a fight the farm loop picked)
        self.traveling = False
        self.spot_no_go: list[tuple[float, float, float]] = []
        self.a: Any = None

    def ended(self, why: str) -> None:
        self.ended_why.append(why)


@pytest.fixture
def field(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    written: list[dict[str, Any]] = []
    monkeypatch.setattr(bosses.applog, "field", written.append)
    return written


# ------------------------------------------------------------------ bosses.coming
def test_a_boss_within_its_steps_is_coming_while_farming() -> None:
    f = Farmer(worm_snap())
    got = bosses.coming(as_bot(f), f.s)
    assert got is not None and got[0]["name"] == WORM and got[1] == pytest.approx(5.0)


@pytest.mark.parametrize("case", ["far", "off", "not farming", "dungeon", "stuck", "no boss"])
def test_nothing_is_coming(case: str) -> None:
    f = Farmer(worm_snap(150.0 if case == "far" else 105.0))
    if case == "off":
        f.p["boss_distance"] = 0
    elif case == "not farming":
        f.farming_on = None
    elif case == "dungeon":
        f.in_instance = True
    elif case == "stuck":
        f.__dict__["boss_stuck_until"] = f.clock.time() + 10
    elif case == "no boss":
        f.s["entities"] = [mob(-1, "Wolf", 105.0)]
    assert bosses.coming(as_bot(f), f.s) is None


# ------------------------------------------------------------------ keep_away that can do nothing
def test_keep_away_that_can_do_nothing_stops_breaking_fights_for_a_while(field: list[dict[str, Any]]) -> None:
    f = Farmer(worm_snap())
    f.p["boss_leave"] = False                           # never left: farmed on, away from it
    assert not bosses.keep_away(as_bot(f), f.s, 5121, None)     # no cell further off
    assert bosses.coming(as_bot(f), f.s) is None                # no fight broken off for it now...
    f.clock.advance(bosses.STUCK_FOR + 1)
    assert bosses.coming(as_bot(f), f.s) is not None            # ... until STUCK_FOR is over
    assert [r["act"] for r in field] == ["stuck"] and field[0]["name"] == WORM


def test_a_walk_off_and_a_leave_go_to_the_field_log(field: list[dict[str, Any]]) -> None:
    f = Farmer(worm_snap(), cells=[(40, 100)])
    f.p["boss_walk_offs"] = 1
    assert bosses.keep_away(as_bot(f), f.s, 5121, None)
    f.clock.advance(30)
    assert bosses.keep_away(as_bot(f), f.s, 5121, None)
    assert [r["act"] for r in field] == ["walk-off", "leave"]
    assert field[0]["dist"] == 5.0 and field[0]["map"] == 5121 and field[0]["who"] == "Hero"


# ------------------------------------------------------------------ a fight broken off
class FightStub:
    def __init__(self, snap: dict[str, Any]) -> None:
        self.snap = snap
        self.mob = {"name": "Wolf"}


def test_a_fight_stops_when_a_boss_comes(field: list[dict[str, Any]]) -> None:
    f = Farmer(worm_snap())
    assert fighting.FightingMixin._boss_coming(f, FightStub(f.s))           # type: ignore[arg-type]
    assert f.ended_why == ["boss"] and field[-1]["act"] == "fight"
    assert f.lines == ["Death Worm (a boss) is 5 steps away - leaving the fight with Wolf"]
    assert fighting.FightingMixin._boss_coming(f, FightStub(f.s))           # type: ignore[arg-type]
    assert len(f.lines) == 1                                                 # said once a minute


def test_no_fight_stops_without_a_boss_coming() -> None:
    f = Farmer(worm_snap(150.0))
    assert not fighting.FightingMixin._boss_coming(f, FightStub(f.s))       # type: ignore[arg-type]
    assert f.ended_why == [] and f.lines == []


def test_the_fight_loop_checks_for_the_boss_at_each_look() -> None:
    import inspect
    src = inspect.getsource(fighting.FightingMixin._hit_until_down)
    assert "self._boss_coming(f)" in src and src.index("_pet_needs_us(f)") < src.index("_boss_coming(f)")


# ------------------------------------------------------------------ a patrol walk stopped
def test_a_patrol_walk_stops_for_a_boss_coming(field: list[dict[str, Any]]) -> None:
    f = Farmer(worm_snap())
    assert farming.FarmingMixin._boss_stops_walk(f, f.s)                    # type: ignore[arg-type]
    assert field[-1]["act"] == "walk"
    f.s = worm_snap(150.0)
    assert not farming.FarmingMixin._boss_stops_walk(f, f.s)                # type: ignore[arg-type]


# ------------------------------------------------------------------ the patrol boxed in
def boxed_farmer(monkeypatch: pytest.MonkeyPatch, snap: dict[str, Any], cell: tuple[int, int] | None
                 ) -> tuple[Farmer, list[str]]:
    f = Farmer(snap, cells=[cell] if cell else [])
    f.spot_no_go = []
    left: list[str] = []

    def boxed_in(bot: Any, s: dict[str, Any], map_id: int, done: Any = None) -> bool:
        left.append("left")
        return True
    monkeypatch.setattr(farming.bosses, "boxed_in", boxed_in)
    return f, left


def test_no_cell_clear_of_the_boss_leaves_it_instead_of_walking_at_random(monkeypatch: pytest.MonkeyPatch) -> None:
    f, left = boxed_farmer(monkeypatch, worm_snap(), None)
    got = farming.FarmingMixin._patrol_cell(f, f.s, 5121, None, [], None, None, lambda: False)   # type: ignore[arg-type]
    assert got == (None, None, True) and left == ["left"]


def test_a_cell_clear_of_the_boss_is_walked_to_as_before(monkeypatch: pytest.MonkeyPatch) -> None:
    f, left = boxed_farmer(monkeypatch, worm_snap(), (40, 100))
    got = farming.FarmingMixin._patrol_cell(f, f.s, 5121, None, [], None, None, lambda: False)   # type: ignore[arg-type]
    assert got == ((40, 100), None, False) and left == []


def test_with_no_boss_about_no_cell_is_no_leave(monkeypatch: pytest.MonkeyPatch) -> None:
    f, left = boxed_farmer(monkeypatch, {"self": {"id": ME, "x": 100.0, "y": 100.0}, "entities": []}, None)
    got = farming.FarmingMixin._patrol_cell(f, f.s, 5121, None, [], None, None, lambda: False)   # type: ignore[arg-type]
    assert got == (None, None, False) and left == []


def test_a_patrol_loop_wholly_inside_the_boss_circle_leaves_it(monkeypatch: pytest.MonkeyPatch) -> None:
    f, left = boxed_farmer(monkeypatch, worm_snap(), None)
    loop = [(101, 100), (110, 100), (120, 100)]
    got = farming.FarmingMixin._patrol_cell(f, f.s, 5121, None, [], loop, None, lambda: False)   # type: ignore[arg-type]
    assert got[2] is True and left == ["left"]
    f2, left2 = boxed_farmer(monkeypatch, worm_snap(), None)
    loop2 = [(101, 100), (300, 100)]                     # one point far off: walked to, as before
    got2 = farming.FarmingMixin._patrol_cell(f2, f2.s, 5121, None, [], loop2, 0, lambda: False)  # type: ignore[arg-type]
    assert got2 == ((300, 100), 0, False) and left2 == []


def test_boxed_in_leaves_the_nearest_boss_and_respects_the_players_choice(field: list[dict[str, Any]]) -> None:
    f = Farmer(worm_snap())
    assert bosses.boxed_in(as_bot(f), f.s, 5121)
    assert f.trips == [1041, 5121] and field[0]["act"] == "boxed in"
    f = Farmer(worm_snap())
    f.p["boss_leave"] = False
    assert not bosses.boxed_in(as_bot(f), f.s, 5121) and f.trips == []
    f = Farmer(worm_snap())
    f.in_instance = True
    assert not bosses.boxed_in(as_bot(f), f.s, 5121)


def test_boxed_in_by_a_boss_just_out_of_sight(field: list[dict[str, Any]]) -> None:
    f = Farmer(worm_snap())
    bosses.no_go(as_bot(f), f.s)                         # seen once...
    gone: dict[str, Any] = {"map": f.s["map"], "self": f.s["self"], "entities": []}
    f.s = gone                                           # ... then out of sight, within SEEN_FOR
    assert bosses.boxed_in(as_bot(f), f.s, 5121)
    assert field[0]["name"] == WORM


def test_boxed_in_by_an_elite_only_is_no_leave() -> None:
    f = Farmer({"self": {"id": ME, "x": 100.0, "y": 100.0}, "entities": []})
    f.__dict__["dangers_seen"] = {-3: (5121, 105.0, 100.0, 40.0, f.clock.time(), "demonized Boar", False)}
    assert not bosses.boxed_in(as_bot(f), f.s, 5121)


# ------------------------------------------------------------------ the last hit of a boss
def worm_hit(t_ms: int, dodged: bool = False) -> dict[str, Any]:
    return {"caster": -1, "t": t_ms, "skill": "Bite", "hits": [[ME, 2 if dodged else 3, 0 if dodged else 50000]],
            "targets": [[ME, 1000]]}


def test_a_bosss_hit_is_kept_across_the_map_change_of_a_death() -> None:
    notes = fieldnotes.Struck()
    s = worm_snap()
    notes.note([worm_hit(500_000)], s["self"], set(), s["entities"], "Hero", 5121)
    assert notes.last_boss == (500.0, WORM, 5121)
    notes.forget()                                       # the respawn's map change
    assert notes.last_boss == (500.0, WORM, 5121)


def test_a_dodged_swing_or_a_plain_monster_is_no_bosss_hit() -> None:
    notes = fieldnotes.Struck()
    s = worm_snap()
    notes.note([worm_hit(500_000, dodged=True)], s["self"], set(), s["entities"], "Hero", 5121)
    assert notes.last_boss is None
    wolves: list[dict[str, Any]] = [mob(-1, "Wolf", 105.0)]
    notes.note([worm_hit(600_000)], s["self"], set(), wolves, "Hero", 5121)
    assert notes.last_boss is None


# ------------------------------------------------------------------ after a death
def dead_farmer(hit_ago: float, where: int = 5121) -> Farmer:
    f = Farmer({"self": {"id": ME, "x": 10.0, "y": 10.0}, "entities": []}, map_id=1041)
    f.struck_notes.last_boss = (f.clock.time() - hit_ago, WORM, where)
    f.a = None                                           # (no chat: the wait runs its whole time)
    return f


def test_a_death_a_boss_had_a_hand_in_waits_before_going_back(field: list[dict[str, Any]]) -> None:
    f = dead_farmer(20.0)
    start = f.clock.time()
    assert bosses.after_death(as_bot(f), 5121)
    assert f.clock.time() - start == pytest.approx(60.0)              # boss_away_first
    assert f.lines[0] == "Death Worm (a boss) killed us on " + f.lines[0].split(" on ", 1)[1]
    assert field[0]["act"] == "death wait" and f.struck_notes.last_boss is None
    f.struck_notes.last_boss = (f.clock.time() - 5, WORM, 5121)       # dead again soon after: a longer wait
    start = f.clock.time()
    assert bosses.after_death(as_bot(f), 5121)
    assert f.clock.time() - start == pytest.approx(120.0)


@pytest.mark.parametrize("case", ["long ago", "other map", "leave off", "dungeon", "no hit"])
def test_going_straight_back_as_before(case: str) -> None:
    f = dead_farmer(bosses.BOSS_DEATH_WINDOW + 5 if case == "long ago" else 20.0,
                    where=4000 if case == "other map" else 5121)
    if case == "leave off":
        f.p["boss_leave"] = False
    elif case == "dungeon":
        f.in_instance = True
    elif case == "no hit":
        f.struck_notes.last_boss = None
    start = f.clock.time()
    assert not bosses.after_death(as_bot(f), 5121)
    assert f.clock.time() == start and f.lines == []
    assert f.struck_notes.last_boss is None              # (one look per death: never kept for a later one)


def test_the_farm_asks_after_every_death_before_going_back(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[int] = []
    def after_death(bot: Any, map_id: int, done: Any = None) -> bool:
        asked.append(map_id)
        return False
    monkeypatch.setattr(farming.bosses, "after_death", after_death)
    f = dead_farmer(20.0)
    f.travel = lambda dst: f.trips.append(dst)            # type: ignore[method-assign]
    assert farming.FarmingMixin._respawned(f, 5121) is False   # type: ignore[arg-type]
    assert asked == [5121] and f.trips == [5121]


def test_the_way_out_failing_walks_on_as_before(monkeypatch: pytest.MonkeyPatch) -> None:
    f = Farmer(worm_snap())
    f.spot_no_go = []
    def not_boxed(bot: Any, s: dict[str, Any], map_id: int, done: Any = None) -> bool:
        return False
    monkeypatch.setattr(farming.bosses, "boxed_in", not_boxed)

    def random_cell(map_id: int, area: Any, me: dict[str, Any], radius: int = 40, **kw: Any) -> tuple[int, int] | None:
        return None if kw.get("clear_of") else (40, 100)          # no cell clear of the boss; one without
    f.random_cell = random_cell                                    # type: ignore[method-assign]
    got = farming.FarmingMixin._patrol_cell(f, f.s, 5121, None, [], None, None, lambda: False)   # type: ignore[arg-type]
    assert got == ((40, 100), None, False)
    loop = [(101, 100), (110, 100)]                                # every loop cell in the circle
    got = farming.FarmingMixin._patrol_cell(f, f.s, 5121, None, [], loop, 0, lambda: False)      # type: ignore[arg-type]
    assert got == ((101, 100), 1, False)                          # the loop's next one anyway, as before


class News:
    """`chat <n>`: the boss's death said on the news channel once the clock passes `at`."""

    def __init__(self, f: Farmer, at: float) -> None:
        self.f, self.at = f, at

    def json(self, line: str) -> dict[str, Any]:
        said = self.f.clock.time() >= self.at
        line = ("A loud noise has echoed from the undergrounds of Takama Desert. It turns out that Bob has "
                "destroyed the terrible Death Worm.")                  # (its own line in data/bosses.json)
        chat = [{"channel": bosses.DEATH_CHANNEL, "name": "", "text": line}] if said else []
        return {"last": 2 if said else 1, "chat": chat}


def test_the_news_of_its_death_ends_the_wait_after_a_death(field: list[dict[str, Any]]) -> None:
    f = dead_farmer(20.0)
    f.a = News(f, f.clock.time() + 10)
    start = f.clock.time()
    assert bosses.after_death(as_bot(f), 5121)
    assert f.clock.time() - start < 20
    assert f.lines[0].startswith("Death Worm (a boss) killed us on ") and "waiting 60 s" in f.lines[0]
    assert f.lines[-1] == "the game says Death Worm is dead: back to the farm without waiting any longer"


def test_the_boss_is_said_again_a_minute_later(field: list[dict[str, Any]]) -> None:
    f = Farmer(worm_snap())
    fighting.FightingMixin._boss_coming(f, FightStub(f.s))       # type: ignore[arg-type]
    f.clock.advance(fighting.FightingMixin.BOSS_SAID_EVERY)
    fighting.FightingMixin._boss_coming(f, FightStub(f.s))       # type: ignore[arg-type]
    assert len(f.lines) == 2


def test_the_real_fight_loop_stops_at_its_first_look_when_a_boss_comes(monkeypatch: pytest.MonkeyPatch) -> None:
    from test_fighting import Clock as FightClock, monster, profile, until_bot
    from unclefarmer.clock import CLOCK
    clock = FightClock()
    monkeypatch.setattr(CLOCK, "time", clock.time)
    b = until_bot(profile(attack_range=10.0, no_damage_timeout=999, no_damage_casts=999, fight_timeout=5.0))
    b.farming_on = 5121
    b.field_record = {"id": -1}                                  # (a fight the farm loop picked)
    bursts: list[str] = []
    def burst(key: str, me_id: Any, longest: float = 1.0) -> bool:
        bursts.append(key)
        clock.advance(0.5)                                         # (each press takes time: the fight ends)
        return True
    b.burst = burst                                               # type: ignore[method-assign]
    b.ui = lambda: {"target": -1}                                            # type: ignore[method-assign]
    mob_ = monster(-1, x=105.0)
    worm = {"id": -2, "kind": "monster", "side": -2, "name": WORM, "x": 110.0, "y": 100.0, "hp": 900000,
            "maxhp": 900000}
    b.snap = lambda: {"map": {"id": 5121}, "self": dict(b.self_), "entities": [dict(mob_), dict(worm)]}   # type: ignore[method-assign]
    b._hit_until_down(mob_)
    assert bursts == []                                           # not one press: the farm loop walks off first
    assert any("Death Worm (a boss) is" in line and "leaving the fight with" in line for line in b.lines)


# ------------------------------------------------------------------ the reviews' cases
def test_fighting_back_on_a_walk_is_never_broken_off_for_a_boss(field: list[dict[str, Any]]) -> None:
    f = Farmer(worm_snap())
    f.field_record = None                     # fight_back on the walk off, or to a door: no farm record
    assert not fighting.FightingMixin._boss_coming(f, FightStub(f.s))       # type: ignore[arg-type]
    assert f.ended_why == [] and field == []


def test_no_boss_is_coming_while_travelling_or_on_another_map() -> None:
    f = Farmer(worm_snap())
    f.traveling = True
    assert bosses.coming(as_bot(f), f.s) is None
    f.traveling = False
    away = dict(f.s, map={"id": 1041})        # the wait away, a trip to town: farming_on is still the farm's
    assert bosses.coming(as_bot(f), away) is None
    assert bosses.coming(as_bot(f), f.s) is not None


def test_a_boss_still_comes_during_a_chest_hunt_on_the_farm_map() -> None:
    """A chest hunt walks as a trip (the Swift beast) for up to minutes, but on the farm map: a boss coming
    still stops it."""
    f = Farmer(worm_snap())
    f.traveling = True
    f.chest_hunting = True  # type: ignore[attr-defined]
    assert bosses.coming(as_bot(f), f.s) is not None


def test_an_old_boss_hit_before_another_monster_killed_us_is_no_boss_death() -> None:
    f = dead_farmer(100.0)
    f.struck_notes.last_landed = f.clock.time() - 5        # a monster's hit, 95 s after the boss's
    assert not bosses.after_death(as_bot(f), 5121) and f.lines == []
    f = dead_farmer(20.0)
    f.struck_notes.last_landed = f.clock.time() - 10       # the boss's hit, then one 10 s later: still it
    assert bosses.after_death(as_bot(f), 5121)


@pytest.mark.parametrize("case", ["on the map", "distance off"])
def test_no_wait_when_back_on_the_farm_map_or_keeping_no_distance(case: str) -> None:
    f = dead_farmer(20.0)
    if case == "on the map":
        f.where = 5121                                     # a map or crystal respawn: keep_away deals with it
    else:
        f.p["boss_distance"] = 0
    assert not bosses.after_death(as_bot(f), 5121) and f.lines == []


def test_the_farms_end_ends_the_wait_after_a_death() -> None:
    f = dead_farmer(20.0)
    start = f.clock.time()
    assert bosses.after_death(as_bot(f), 5121, done=lambda: f.clock.time() - start >= 5)
    assert f.clock.time() - start < 10


def test_a_setback_during_the_wait_ends_it_and_the_farm_goes_on() -> None:
    from unclefarmer.engine.botparts.base import Respawned
    f = dead_farmer(20.0)
    f.hitting = {-9}

    def fight_back() -> None:
        raise Respawned()
    f.fight_back = fight_back                              # type: ignore[method-assign]
    assert bosses.after_death(as_bot(f), 5121)             # no exception out of the farm's set-back


def test_boxed_in_leaves_only_for_a_boss_near_enough_and_lately_seen(field: list[dict[str, Any]]) -> None:
    f = Farmer(worm_snap(100.0 + 40 + bosses.BOXED_REACH + 5))      # a boss far off: elites alone boxed us in
    assert not bosses.boxed_in(as_bot(f), f.s, 5121) and f.trips == []
    f = Farmer(worm_snap())
    bosses.no_go(as_bot(f), f.s)
    f.clock.advance(bosses.BOXED_SEEN + 1)                            # gone from sight a while: maybe dead
    gone: dict[str, Any] = {"map": f.s["map"], "self": f.s["self"], "entities": []}
    assert not bosses.boxed_in(as_bot(f), gone, 5121) and f.trips == []


def test_boxed_in_with_no_way_out_waits_before_trying_again(field: list[dict[str, Any]],
                                                           monkeypatch: pytest.MonkeyPatch) -> None:
    tries: list[int] = []
    def no_way_out(bot: Any, map_id: int, boss: dict[str, Any], keep: float, done: Any = None) -> bool:
        tries.append(1)
        return False
    monkeypatch.setattr(bosses, "leave_for_a_while", no_way_out)
    f = Farmer(worm_snap())
    assert not bosses.boxed_in(as_bot(f), f.s, 5121)
    assert not bosses.boxed_in(as_bot(f), f.s, 5121)
    assert tries == [1] and len(field) == 1
    f.clock.advance(bosses.STUCK_FOR + 1)
    assert not bosses.boxed_in(as_bot(f), f.s, 5121) and tries == [1, 1]
