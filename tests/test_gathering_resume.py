# pyright: reportPrivateUsage=false
"""Gathering without lost seconds (engine/gathering.py): the use key stops a skill that is going,
any action of ours stops it too and it starts again at once, a run that starts inside a gang's
area gathers there, and the collection can go to the storehouse instead of the buyer."""

from __future__ import annotations

from typing import Any

import pytest

from unclefarmer import link
from unclefarmer.engine import gathering, town
from conftest import as_bot, stand_in
from test_gathering import ME, Game, own


# ---------------------------------------------------------------- the use key is a switch
def _going(g: Game) -> None:
    """The game gathering for us, a cast a moment ago."""
    g.gathering = True
    g.next_cast = g.clock.now + 0.5
    g._tick(1.0)


def test_the_key_that_stopped_a_skill_still_going_is_pressed_again_for_the_question() -> None:
    g = Game(vitality=12)
    _going(g)                            # going: the key stops it and nothing is asked
    assert gathering.start(as_bot(g), "Fishing") is True
    assert g.stopped == 1 and g.starts == 1 and g.gathering
    assert g.pressed == ["rctrl", "rctrl"]
    assert any("still going" in line for line in g.lines)


def test_no_question_even_after_the_second_press_is_no_start() -> None:
    g = Game(vitality=12)
    _going(g)
    g.key = lambda k, ms=60: g.pressed.append(k)      # type: ignore[method-assign]  # nothing ever opens
    assert gathering.start(as_bot(g), "Fishing") is False
    assert g.pressed == ["rctrl", "rctrl"] and g.starts == 0


def test_a_menu_slow_to_come_is_waited_for_not_pressed_again() -> None:
    """Nothing was gathering: no menu yet is a slow game, and a second press would land on it."""
    g = Game(vitality=12)
    real_wait = g.wait_dialog
    waits = {"n": 0}

    def wait_dialog(seconds: float = 3.0, want_open: bool = True) -> dict[str, Any] | None:
        waits["n"] += 1
        return None if waits["n"] == 1 else real_wait(seconds, want_open)
    g.wait_dialog = wait_dialog          # type: ignore[method-assign]
    assert gathering.start(as_bot(g), "Fishing") is True
    assert g.pressed == ["rctrl"] and g.starts == 1


def test_another_players_cast_nearby_is_no_proof_ours_is_going() -> None:
    g = Game(vitality=12)
    g.casts.append({"t": g.ms(), "caster": ME + 1, "seq": 0, "skill": "Fishing"})
    g.key = lambda k, ms=60: g.pressed.append(k)      # type: ignore[method-assign]
    assert gathering.start(as_bot(g), "Fishing") is False
    assert g.pressed == ["rctrl"]


def test_a_skill_still_going_when_gathering_begins_is_left_alone() -> None:
    g = Game(vitality=6)
    g.gathering = True                   # taken up again: the game was gathering a moment ago
    g.next_cast = g.clock.now + 0.5
    g._tick(3.0)                         # a cast 2.5 s ago
    why = gathering.gather_here(as_bot(g), dict(gathering.DEFAULTS), "Fishing", None, None)
    assert why == "vitality" and g.starts == 0 and g.pressed == []


# ---------------------------------------------------------------- our own actions stop it
def _hurt_after(g: Game, casts: int) -> None:
    real_tick = g._tick
    hurt = {"done": False}

    def tick(seconds: float) -> None:
        real_tick(seconds)
        if len(g.casts) >= casts and not hurt["done"]:
            hurt["done"] = True
            g.hp = 50
    g._tick = tick                       # type: ignore[method-assign]


def test_after_a_potion_it_starts_again_at_once_not_after_the_quiet_wait() -> None:
    g = Game(vitality=30)
    p = dict(own(), source="mine", label="north bank")
    g.x, g.y = 186.0, 205.0
    _hurt_after(g, 3)
    gathering.gather_here(as_bot(g), dict(gathering.DEFAULTS), "Fishing", p, None)
    assert g.drank == 1 and g.starts == 2
    assert g.started_at[1] - g.drank_at[0] < 2 * gathering.LOOK      # was QUIET (9 s) and more
    assert any("what the bot just did" in line for line in g.lines)


def test_actions_before_the_first_cast_never_make_the_place_refused() -> None:
    """Hit again and again right after each start (a potion each time): the starts cut short
    aren't counted as the place not taking us."""
    g = Game(vitality=30)
    p = dict(own(), source="mine", label="north bank")
    g.x, g.y = 186.0, 205.0
    real_start = g._start
    cut = {"n": 0}

    def start(gg: Game) -> None:
        real_start(gg)
        if cut["n"] < gathering.STARTS + 2:
            cut["n"] += 1
            g.hp = 50                     # hurt before the first cast: the potion stops it
    g._start = start                      # type: ignore[method-assign]
    why = gathering.gather_here(as_bot(g), dict(gathering.DEFAULTS), "Fishing", p, None)
    assert why == "vitality" and g.starts == gathering.STARTS + 3


def test_a_restart_that_finds_it_still_going_costs_one_more_press_only() -> None:
    """An action of ours that didn't stop the skill: the restart's key stops it, the second press
    brings the question, and it goes on."""
    g = Game(vitality=12)
    p = dict(own(), source="mine", label="north bank")
    g.x, g.y = 186.0, 205.0
    real_tick = g._tick
    done = {"once": False}

    def tick(seconds: float) -> None:
        real_tick(seconds)
        if len(g.casts) >= 3 and not done["once"]:
            done["once"] = True
            g.a.actions += 1             # something of ours that left the skill going
    g._tick = tick                       # type: ignore[method-assign]
    why = gathering.gather_here(as_bot(g), dict(gathering.DEFAULTS), "Fishing", p, None)
    assert why == "vitality" and g.starts == 2 and g.stopped == 1


def test_the_link_counts_only_requests_that_act_in_the_game() -> None:
    assert {"key", "use", "cast", "slot", "pick", "keydown", "gearwear"} <= link.ACTION_VERBS
    assert not {"mem", "casts", "said", "dialog", "ask", "select", "chat"} & link.ACTION_VERBS


def test_a_link_that_counts_nothing_reads_as_no_action() -> None:
    g = Game(vitality=6)
    del g.a.actions
    assert gathering.actions(as_bot(g)) == 0
    g.a.actions = "many"                 # type: ignore[assignment]
    assert gathering.actions(as_bot(g)) == 0


# ---------------------------------------------------------------- a run that starts in a gang's area
@pytest.fixture
def quiet_run(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """run() without the rest of the world: no gangs planned, no buyer, nothing outside."""
    sold: list[str] = []
    monkeypatch.setattr(gathering, "read_skill", stand_in(gathering.read_skill, lambda b: ("Fishing", 3)))
    monkeypatch.setattr(gathering.chores, "char_level", stand_in(gathering.chores.char_level, lambda b: 85))
    monkeypatch.setattr(town, "note_bag_start", stand_in(town.note_bag_start, lambda b: None))
    monkeypatch.setattr(gathering, "_sell", stand_in(gathering._sell, lambda b, cfg, skill: sold.append(skill) or 0))
    return sold


def test_a_run_started_in_a_gangs_area_gathers_there_before_anything_else(quiet_run: list[str]) -> None:
    g = Game(map_id=4222, vitality=8)
    cfg = dict(gathering.DEFAULTS, gang=False, outside=False)
    notes = gathering.run(as_bot(g), cfg)
    assert g.starts == 1 and g.bag["Milkfish"] == 16        # gathered where it stood
    assert g.mid == 4222 and g.travelled == []               # Vitality used up: the half hour ends it
    assert any("already in a gang's area" in line for line in g.lines)
    assert "Vitality is used up for today" in notes


def test_after_the_area_it_goes_on_to_the_plan_once_out(quiet_run: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    g = Game(map_id=4222, vitality=50)
    g.load = 10000                       # the bag full inside: out, as a normal visit does
    rounds: list[str] = []
    monkeypatch.setattr(gathering, "_gang_round", stand_in(
        gathering._gang_round, lambda b, cfg, skill, end_at, notes, gang="": rounds.append(gang) or ""))
    gathering.run(as_bot(g), dict(gathering.DEFAULTS, outside=False))
    assert g.mid == 1041                 # left the area, as a visit with a full bag does
    assert rounds == [""]                # then the plan as ever: its round makes room first


def test_a_run_started_outside_any_gang_area_is_as_before(quiet_run: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    g = Game(map_id=1561, vitality=8)
    rounds: list[str] = []
    monkeypatch.setattr(gathering, "_gang_round", stand_in(
        gathering._gang_round, lambda b, cfg, skill, end_at, notes, gang="": rounds.append(gang) or ""))
    monkeypatch.setattr(gathering.crafting, "is_gangless", stand_in(gathering.crafting.is_gangless, lambda b: False))
    monkeypatch.setattr(gathering, "gang_done_today", stand_in(gathering.gang_done_today, lambda b, gang="": None))
    gathering.run(as_bot(g), dict(gathering.DEFAULTS, outside=False))
    assert rounds == [""] and not any("already in a gang's area" in line for line in g.lines)


# ---------------------------------------------------------------- the storehouse instead of the buyer
def _storehouse(monkeypatch: pytest.MonkeyPatch, take: set[str] | None = None) -> list[tuple[str, int]]:
    went: list[tuple[str, int]] = []

    def deposit(b: Any, item: str, n: int | None = None) -> int:
        have = b.bag.get(item, 0)
        if take is not None and item not in take:
            return 0                         # the storehouse turned it away
        went.append((item, have))
        b.bag.pop(item, None)
        return have
    monkeypatch.setattr(town, "deposit", stand_in(town.deposit, deposit))
    def never_sell(b: Any, kinds: tuple[str, ...] | None = None, *, require_empty: bool = False) -> int:
        raise AssertionError("nothing is sold when it goes to the storehouse")
    monkeypatch.setattr(town, "sell_collection", stand_in(town.sell_collection, never_sell))
    return went


def _fish(monkeypatch: pytest.MonkeyPatch) -> None:
    from unclefarmer import knowledge
    monkeypatch.setattr(knowledge, "category", stand_in(knowledge.category,
                                                        lambda name: "fish" if name in ("Milkfish", "Ice Crab") else None))


def test_store_puts_the_collection_in_the_storehouse_and_sells_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    _fish(monkeypatch)
    went = _storehouse(monkeypatch)
    g = Game()
    g.bag.update({"Milkfish": 12, "Ice Crab": 3, "Lesser Blood": 5})
    n = gathering._sell(as_bot(g), dict(gathering.DEFAULTS, store=True), "Fishing")
    assert n == 15 and sorted(went) == [("Ice Crab", 3), ("Milkfish", 12)]
    assert g.bag["Lesser Blood"] == 5 and g.bag["Arnebia"] == 50000


def test_what_the_storehouse_wont_take_stays_in_the_bag(monkeypatch: pytest.MonkeyPatch) -> None:
    _fish(monkeypatch)
    went = _storehouse(monkeypatch, take={"Milkfish"})
    g = Game()
    g.bag.update({"Milkfish": 12, "Ice Crab": 3})
    assert gathering._sell(as_bot(g), dict(gathering.DEFAULTS, store=True), "Fishing") == 12
    assert went == [("Milkfish", 12)] and g.bag["Ice Crab"] == 3


def test_nothing_gathered_means_no_walk_to_the_storehouse(monkeypatch: pytest.MonkeyPatch) -> None:
    _fish(monkeypatch)
    went = _storehouse(monkeypatch)
    g = Game()
    assert gathering._sell(as_bot(g), dict(gathering.DEFAULTS, store=True), "Fishing") == 0 and went == []


def test_a_storehouse_that_doesnt_answer_is_said_and_the_run_goes_on(monkeypatch: pytest.MonkeyPatch) -> None:
    _fish(monkeypatch)

    def deposit(b: Any, item: str, n: int | None = None) -> int:
        raise gathering.Stopped("the Storehouse Keeper didn't answer")
    monkeypatch.setattr(town, "deposit", stand_in(town.deposit, deposit))
    g = Game()
    g.bag.update({"Milkfish": 4})
    assert gathering._sell(as_bot(g), dict(gathering.DEFAULTS, store=True), "Fishing") == 0
    assert g.bag["Milkfish"] == 4 and any("couldn't put Milkfish" in line for line in g.lines)


def test_store_and_always_sell_before_going_outside_stores(monkeypatch: pytest.MonkeyPatch) -> None:
    _fish(monkeypatch)
    went = _storehouse(monkeypatch)
    g = Game()
    g.bag.update({"Milkfish": 7})
    notes: list[str] = []
    assert gathering._ready(as_bot(g), dict(gathering.DEFAULTS, store=True, sell_before_outside=True),
                            "Fishing", notes, None) == ""
    assert went == [("Milkfish", 7)]


def test_a_storehouse_that_fails_is_tried_once_not_once_per_item(monkeypatch: pytest.MonkeyPatch) -> None:
    _fish(monkeypatch)
    tried: list[str] = []

    def deposit(b: Any, item: str, n: int | None = None) -> int:
        tried.append(item)
        raise gathering.Stopped("no storehouse known near here")
    monkeypatch.setattr(town, "deposit", stand_in(town.deposit, deposit))
    g = Game()
    g.bag.update({"Milkfish": 4, "Ice Crab": 2})
    assert gathering._sell(as_bot(g), dict(gathering.DEFAULTS, store=True), "Fishing") == 0
    assert len(tried) == 1


def test_store_without_sell_still_makes_room_before_a_gangs_area() -> None:
    assert gathering.disposes(dict(gathering.DEFAULTS, sell=False, store=True))
    assert not gathering.disposes(dict(gathering.DEFAULTS, sell=False, store=False))
    assert gathering.config({"gathering": {"sell": True}})["store"] is False     # an older profile


def test_the_check_says_where_the_collection_goes(monkeypatch: pytest.MonkeyPatch) -> None:
    g = Game()
    notes = gathering.check(as_bot(g), dict(gathering.DEFAULTS, gang=False, outside=False, store=True),
                            "Fishing", 3, 85)
    assert "putting what is gathered in the nearest storehouse" in notes
    assert not any(n.startswith("selling to") for n in notes)


def test_me_is_the_caster_id_the_fake_game_uses() -> None:
    assert ME == Game().me()["id"]
