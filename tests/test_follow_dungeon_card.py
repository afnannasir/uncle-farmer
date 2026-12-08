# pyright: reportPrivateUsage=false
# White-box tests: they check follow's internal helper (a leading-underscore name) directly.
"""Following a player into a dungeon: the game runs a paused experience card again by itself as we
go in, and following never touches the card otherwise - so once the game has put us out, the card
is paused again (xp_card_pause), as a farming run does (engine/follow.py, _out_of_dungeon)."""

from __future__ import annotations

from typing import Any

import pytest

from unclefarmer.engine import follow, xpcard

NETHER = 1831          # a dungeon
NETHER_2 = 1048        # another dungeon (the next part of one, for the test)
TULIP = 1081


def test_leaving_a_dungeon_while_following_pauses_the_card(monkeypatch: pytest.MonkeyPatch) -> None:
    out: list[str] = []

    def left(_bot: Any, why: str) -> None:
        out.append(why)
    monkeypatch.setattr(xpcard, "left_dungeon", left)
    bot: Any = object()
    was = follow._out_of_dungeon(bot, None, TULIP)          # outside: nothing
    assert was is None and out == []
    was = follow._out_of_dungeon(bot, was, NETHER)          # in
    assert was == NETHER and out == []
    was = follow._out_of_dungeon(bot, was, NETHER)          # still in
    was = follow._out_of_dungeon(bot, was, NETHER_2)        # on to another dungeon map: still inside
    assert was == NETHER_2 and out == []
    was = follow._out_of_dungeon(bot, was, TULIP)           # out
    assert was is None and len(out) == 1 and out[0].startswith("out of ")
    follow._out_of_dungeon(bot, was, TULIP)
    assert len(out) == 1                                    # once
