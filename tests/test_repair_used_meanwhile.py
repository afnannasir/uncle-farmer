"""A toolbox request that didn't end in a confirmed repair, answered all the same: one night the
toolbox's question didn't come within 3 s ("didn't open its question - not repaired"), a toolbox
was used meanwhile (a late answer, or the player repairing by hand: 14 left, then 13), and ten
minutes later the bot spent a second one on the same warning. Now the toolbox is counted before any
retry (and every BROKEN_EVERY while waiting): one fewer is the repair (engine/repair.py)."""

from __future__ import annotations

from typing import Any

import pytest
from conftest import Clock, as_bot
from test_repair import Bot, Link

from unclefarmer.clock import CLOCK
from unclefarmer.engine import repair

ALLOY = "Alloy Toolbox"


def worn_bot(monkeypatch: pytest.MonkeyPatch, left: int = 14) -> tuple[Bot, Clock]:
    """Alloy Toolboxes on key 3, a worn (not broken) helm the game warned about, and a game whose
    question doesn't open in time."""
    clock = Clock()
    monkeypatch.setattr(CLOCK, "time", clock)
    b = Bot(Link([{"uid": 1, "name": "Helm", "equipped": 1}], wear=[]))
    b.bag = [{"name": ALLOY, "count": left}]
    b.hotkeys = {ALLOY.lower(): "3"}
    b.gear.warned = {1: "low"}
    b.wait_dialog_out = None               # no question within the 3 s
    return b, clock


def failed_once(b: Bot, clock: Clock) -> None:
    assert repair.check(as_bot(b)) is False
    assert b.keys == ["3"]
    assert any("didn't open its question" in line for line in b.lines)
    clock.advance(repair.QUESTION_GRACE + 1)       # the late question's grace is over


def bag_count(b: Bot) -> int:
    return int(b.bag[0]["count"])


def test_a_toolbox_used_meanwhile_counts_as_the_repair(monkeypatch: pytest.MonkeyPatch) -> None:
    b, clock = worn_bot(monkeypatch)
    failed_once(b, clock)
    b.bag[0]["count"] = 13                          # used by a late answer or by hand
    assert repair.check(as_bot(b)) is False
    assert b.gear.warned == {} and b.gear.tried is None
    assert b.gear.repaired_at == clock.now and b.gear.failed_at == 0.0
    assert any("was used after all (13 left" in line for line in b.lines)
    for _i in range(10):                            # ten minutes on: no second toolbox
        clock.advance(70)
        repair.check(as_bot(b))
    assert b.keys == ["3"] and bag_count(b) == 13


def test_it_is_seen_even_when_it_comes_just_before_the_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    b, clock = worn_bot(monkeypatch)
    failed_once(b, clock)
    repair.check(as_bot(b))                         # counted now: 14, no proof
    clock.advance(600)                              # the wait is over, the count is due again at once
    b.bag[0]["count"] = 13
    assert repair.check(as_bot(b)) is False
    assert b.keys == ["3"] and b.gear.warned == {}


def test_a_count_that_didnt_drop_is_no_proof_and_the_repair_is_tried_again(monkeypatch: pytest.MonkeyPatch) -> None:
    b, clock = worn_bot(monkeypatch)
    failed_once(b, clock)
    clock.advance(600)
    b.wait_dialog_out = {"open": True, "top": {"rows": [["Do you want to repair all the equipment that is "
                                                          "already equipped?"], ["Confirm"]]}}
    assert repair.check(as_bot(b)) is True          # the question comes this time
    assert b.keys == ["3", "3"] and bag_count(b) == 13
    assert b.gear.tried is None                     # a confirmed repair forgets the request


@pytest.mark.parametrize("change", ["bought", "unreadable"])
def test_a_count_that_went_up_or_cant_be_read_is_no_proof(monkeypatch: pytest.MonkeyPatch, change: str) -> None:
    b, clock = worn_bot(monkeypatch)
    failed_once(b, clock)
    if change == "bought":
        b.bag[0]["count"] = 20
    else:
        def unreadable() -> Any:
            return {"error": "busy"}
        b.a.bag_reader = unreadable
    clock.advance(600)
    repair.check(as_bot(b))
    assert b.keys == ["3", "3"]                     # tried again
    assert b.gear.warned == {1: "low"}


def test_something_broken_is_never_taken_for_repaired_by_a_count(monkeypatch: pytest.MonkeyPatch) -> None:
    b, clock = worn_bot(monkeypatch)
    failed_once(b, clock)
    b.bag[0]["count"] = 13
    b.a.equipment[0]["equipped"] = -1               # broken now
    repair.check(as_bot(b))
    assert b.gear.warned != {} and b.gear.tried is not None


def test_while_waiting_the_bag_is_counted_only_now_and_then(monkeypatch: pytest.MonkeyPatch) -> None:
    b, clock = worn_bot(monkeypatch)
    failed_once(b, clock)
    reads: list[int] = []
    real = b.a.bag_reader

    def counted() -> list[dict[str, Any]]:
        reads.append(1)
        return real()
    b.a.bag_reader = counted
    for _i in range(30):                            # a minute of checks every 2 s
        clock.advance(repair.CHECK_EVERY)
        repair.check(as_bot(b))
    assert 1 <= len(reads) <= 3


def test_a_request_forgotten_once_its_warnings_are_gone_never_swallows_a_new_one(
        monkeypatch: pytest.MonkeyPatch) -> None:
    b, clock = worn_bot(monkeypatch)
    failed_once(b, clock)
    b.gear.warned = {}                              # the warnings it was for were let go
    clock.advance(repair.CHECK_EVERY)
    repair.check(as_bot(b))
    assert b.gear.tried is None
    clock.advance(3600)
    b.bag[0]["count"] = 13                          # lower than at that request, hours later
    b.gear.warned = {1: "low"}                      # a new warning
    b.wait_dialog_out = {"open": True, "top": {"rows": [["Do you want to repair all the equipment that is "
                                                          "already equipped?"], ["Confirm"]]}}
    assert repair.check(as_bot(b)) is True          # repaired, not taken for done
    assert b.keys == ["3", "3"]


def test_another_kind_of_toolbox_used_by_hand_counts_too(monkeypatch: pytest.MonkeyPatch) -> None:
    b, clock = worn_bot(monkeypatch)
    b.bag.append({"name": "Large Toolbox", "count": 2})
    failed_once(b, clock)
    b.bag[1]["count"] = 1                           # the player mended it with a Large Toolbox
    assert repair.check(as_bot(b)) is False
    assert b.gear.warned == {} and bag_count(b) == 14
    clock.advance(700)
    repair.check(as_bot(b))
    assert b.keys == ["3"]


def test_a_bag_toolbox_the_game_wouldnt_use_leaves_nothing_to_count(monkeypatch: pytest.MonkeyPatch) -> None:
    b, _clock = worn_bot(monkeypatch)
    b.hotkeys = {}                                  # only in the bag
    b.use_item = lambda name: False                 # type: ignore[method-assign]
    assert repair.check(as_bot(b)) is False
    assert b.gear.tried is None and b.gear.pending is None


def test_after_the_wait_the_bag_is_still_counted_only_now_and_then(monkeypatch: pytest.MonkeyPatch) -> None:
    b, clock = worn_bot(monkeypatch)
    failed_once(b, clock)
    clock.advance(600)                              # the wait is over
    b.in_fight = True
    b.hotkeys = {}                                  # a bag-only toolbox waits out the fight
    reads: list[int] = []
    real = b.a.bag_reader

    def counted() -> list[dict[str, Any]]:
        reads.append(1)
        return real()
    b.a.bag_reader = counted
    for _i in range(10):                            # 20 s of checks every 2 s
        clock.advance(repair.CHECK_EVERY)
        repair.check(as_bot(b))
    assert len(reads) <= 3
