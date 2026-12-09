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
    def after_death(bot: Any, map_id: int) -> bool:
        asked.append(map_id)
        return False
    monkeypatch.setattr(farming.bosses, "after_death", after_death)
    f = dead_farmer(20.0)
    f.travel = lambda dst: f.trips.append(dst)            # type: ignore[method-assign]
    assert farming.FarmingMixin._respawned(f, 5121) is False   # type: ignore[arg-type]
    assert asked == [5121] and f.trips == [5121]
