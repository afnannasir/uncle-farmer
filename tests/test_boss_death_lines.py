# pyright: reportPrivateUsage=false
# White-box tests: they reset this module's caches (leading-underscore names) to read another file.
"""Each field boss's death line (data/bosses.json "deaths", from the game's language files) ends the
wait away from it: whoever speaks it, in any case and spacing, whatever the killer's name - and only
that boss's line, never another boss's, a player's, a loot line or the boss's other words. A boss
without a line keeps the first rule ("<boss>: Damn ..."), and a broken table never stops the bot."""

from __future__ import annotations

import json
import os
from typing import Any

import pytest
from conftest import as_bot
from test_boss_death_news import News
from test_bosses import Walker, mob

from unclefarmer.engine import bosses

# What the game shows over the boss: the monster's own name, as data/bosses.json holds it (any case).
SEEN = {
    "pig-face bat king": "Pig-Face Bat King", "millennium dryad king": "Millennium Dryad King",
    "death worm": "Death Worm", "man-wolf caesar": "Man-wolf Caesar", "shapeshifting slime": "Shapeshifting Slime",
    "ice queen los": "Ice Queen Los", "cat king carter": "Cat King Carter", "depravedpinocchio": "DepravedPinocchio",
    "elven king erth": "Elven King Erth", "pharaoh tar": "Pharaoh Tar", "fire lord": "Fire Lord",
    "doctor's super robot": "Doctor's Super Robot", "whale monster bigger": "Whale Monster Bigger",
    "monkey king wukong": "Monkey King Wukong", "barbarian tyrant": "Barbarian Tyrant",
    "thunder lord": "Thunder Lord", "lich king": "Lich King", "evil spirit": "Evil Spirit",
    "meteor queen elsa": "Meteor Queen Elsa", "mermaid princess": "Mermaid Princess", "dark priest": "Dark Priest",
    "vampire lord dracula": "Vampire Lord Dracula",
}


def table() -> dict[str, str]:
    with open(bosses.FILE, encoding="utf-8") as f:
        return json.load(f)["deaths"]


def said(name: str, killer: str = "Hero", rest: str = "?") -> str:
    """The boss's death line as the news gives it: the killer's name in, the game's {s} too."""
    return table()[name].replace("{c}", killer).replace("{s}", rest)


def test_every_field_boss_has_its_death_line_and_every_line_a_boss() -> None:
    plain = sorted(n for n in bosses.names() if not n.startswith("demonized "))
    assert sorted(table()) == plain == sorted(SEEN)
    assert bosses.death_check() == "22 field bosses, 0 without a death line"


@pytest.mark.parametrize("name", sorted(SEEN))
def test_each_boss_s_own_line_says_it_died_and_no_other_boss_s_does(name: str) -> None:
    mine = bosses.death_said(SEEN[name])
    assert mine is not None
    for killer in ("Hero", "Bob the 2nd", "x"):
        assert mine.search(said(name, killer)), killer
    for other in SEEN:
        if other != name:
            assert not mine.search(said(other)), other


def test_the_one_who_speaks_is_not_always_the_boss_seen() -> None:
    def dies(seen: str, line: str) -> bool:
        p = bosses.death_said(seen)
        return p is not None and bool(p.search(line))
    assert dies("Vampire Lord Dracula", "Blood Lord Dracula: Hero, I remember the taste of your blood.")
    assert dies("DepravedPinocchio", "Fallen Pinocchio: I hate humans, especially Hero!")
    assert dies("Doctor's Super Robot", "Doctor Meow Meow: Damn Hero, do you think this is the only robot I have?")
    assert dies("Doctor's Super Robot", "Doctor Meow Meow: Damn Hero, do you think this is the only robot I have")
    assert dies("Shapeshifting Slime", "Shape-shifting Slime: Damn Hero, how could you do this to a cute thing like me...")
    assert dies("Death Worm", "A loud noise has echoed from the undergrounds of Takama Desert. It turns out that "
                              "Hero has destroyed the terrible Death Worm.")
    assert dies("Barbarian Tyrant", "An unwilling cry came from turkey mountain. It turned out that it was Hero who "
                                    "once again ended the rule of the barbarian tyrant!")
    # the old rule alone would have missed all but the "Damn" ones
    assert not dies("Vampire Lord Dracula", "Vampire Lord Dracula: Damn Hero")


def test_case_and_spacing_don_t_matter_but_the_words_do() -> None:
    p = bosses.death_said("pig-face  BAT king")
    assert p is not None
    assert p.search("  PIG-FACE  bat king:   hero,  SOONER or later your blood will be my luscious drink! ")
    assert not p.search("Pig-Face Bat King: I am back, and hungry!")          # its other words
    assert not p.search("Bob got 1 Pig-Face Bat King card")                    # a loot line naming it
    assert not p.search("Pig-Face Bat King: , sooner or later your blood will be my luscious drink!")  # no killer


def test_spacing_round_the_signs_and_any_apostrophe_don_t_matter() -> None:
    caesar = bosses.death_said("Man-wolf Caesar")
    assert caesar is not None
    assert caesar.search("Man-wolf Caesar: Owooo... next time, I’ll rip out Bob's heart!")     # a space more, ’
    assert caesar.search("Man-wolf Caesar : Owooo...next time , I'll rip out Bob’s heart !")  # spaces before signs
    assert not caesar.search("Man-wolf Caesar: Owooo...next time, I will rip out Bob's heart!")  # other words


def test_the_killer_is_never_only_spaces() -> None:
    p = bosses.death_said("Pig-Face Bat King")
    assert p is not None
    assert not p.search("Pig-Face Bat King:  , sooner or later your blood will be my luscious drink!")
    assert p.search("Pig-Face Bat King: H, sooner or later your blood will be my luscious drink!")


def test_a_line_with_too_few_words_of_its_own_is_never_one() -> None:
    assert bosses.death_line("{c}") is None
    assert bosses.death_line("{s}: {c}!") is None
    assert bosses.death_line("Ha ha {c}") is None
    assert bosses.death_line("Ha ha ha {c}") is not None


def test_a_boss_without_a_line_keeps_the_first_rule() -> None:
    p = bosses.death_said("Demonized Fire Lord")       # the Demon World's: no line of its own
    assert p is not None
    assert p.search("Demonized Fire Lord: Damn... Hero")
    assert not p.search("Hero eliminate Demonized Fire Lord")
    q = bosses.death_said("Some  New Boss")
    assert q is not None and q.search("some new boss : damn Hero")
    assert bosses.death_said("  ") is None


@pytest.mark.parametrize("content", [
    None,                                                           # no file
    "not json",
    "[1, 2]",                                                       # not an object
    '{"bosses": {"fire lord": 65}, "deaths": ["Fire Lord: {c}"]}',  # deaths not a table
    '{"bosses": {"fire lord": 65}, "deaths": {"fire lord": 7, "lich king": "  "}}',   # lines that aren't text
])
def test_a_broken_table_never_stops_the_bot(content: str | None, tmp_path: Any,
                                           monkeypatch: pytest.MonkeyPatch) -> None:
    path = os.path.join(str(tmp_path), "bosses.json")
    if content is not None:
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)
    monkeypatch.setattr(bosses, "FILE", path)
    monkeypatch.setattr(bosses, "_names", None)
    monkeypatch.setattr(bosses, "_deaths", None)
    assert bosses.deaths() == {}
    p = bosses.death_said("Fire Lord")
    assert p is not None and p.search("Fire Lord: Damn... I want to vaporize the person named Hero!")
    bosses.death_check()


def test_a_line_left_out_of_a_partial_table_keeps_the_first_rule(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    path = os.path.join(str(tmp_path), "bosses.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"bosses": {"fire lord": 65, "lich king": 100, "demonized lich king": 85},
                   "deaths": {"lich king": "Lich King: Ah, {c}!", "old boss": "Old Boss says: {c}"}}, f)
    monkeypatch.setattr(bosses, "FILE", path)
    monkeypatch.setattr(bosses, "_names", None)
    monkeypatch.setattr(bosses, "_deaths", None)
    assert bosses.death_check() == ("2 field bosses, 1 without a death line: fire lord; "
                                    "death lines for no boss: old boss")


def test_names_written_by_hand_and_faulty_lines_are_told(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """A name typed with capitals or two spaces is still the boss; a line that can't be one, or a
    boss given two, is said by the check - the first line is kept."""
    path = os.path.join(str(tmp_path), "bosses.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"bosses": {"Lich  King": 100, "Fire Lord": 65, "evil spirit": 102},
                   "deaths": {"lich king": "Lich King: Ah, {c}! This small victory",
                              "LICH KING": "Lich King: something else said {c}",
                              "fire lord": "{c}", "": "Nobody at all: {c}", "evil spirit": 5}}, f)
    monkeypatch.setattr(bosses, "FILE", path)
    monkeypatch.setattr(bosses, "_names", None)
    monkeypatch.setattr(bosses, "_deaths", None)
    assert bosses.is_boss({"kind": "monster", "name": "LICH king"})
    assert sorted(bosses.deaths()) == ["lich king"]
    p = bosses.death_said("Lich King")
    assert p is not None and p.search("Lich King: Ah, Hero! This small victory")
    assert bosses.death_check() == ("3 field bosses, 2 without a death line: fire lord, evil spirit; "
                                    "given twice: lich king; not a death line: fire lord; "
                                    "not a death line: (no name); not a death line: evil spirit")


# ------------------------------------------------------------------ in the wait away
def wait_for(name: str, lines: list[tuple[float, int, str, str]]) -> tuple[Walker, float]:
    snap = {"self": {"id": 1, "x": 100.0, "y": 100.0}, "entities": [mob(-1, name, 105.0, hp=900000)]}
    w = Walker(snap, [])
    w.p.update(boss_walk_offs=0, boss_away_first=300, boss_away_most=300)
    w.random_cell = lambda *a, **k: (40, 100)   # type: ignore[method-assign]
    w.a = News(w, lines)  # type: ignore[attr-defined]
    start = w.clock.time()
    assert bosses.keep_away(as_bot(w), snap, 5121, None)
    return w, w.clock.time() - start


@pytest.mark.parametrize("name", ["vampire lord dracula", "death worm", "pig-face bat king", "lich king"])
def test_a_boss_whose_line_isn_t_damn_now_brings_the_wait_to_an_end(name: str) -> None:
    w, took = wait_for(SEEN[name], [(1030.0, 34, "", said(name, "Bob the 2nd"))])
    assert took < 40
    assert ("the game says %s is dead: back to the farm without waiting any longer" % SEEN[name]) in w.lines


def test_another_boss_s_line_or_a_player_s_leaves_the_wait_as_it_was() -> None:
    w, took = wait_for("Lich King", [
        (1010.0, 34, "", said("dark priest")),               # another boss dead
        (1012.0, 0, "Bob", said("lich king")),               # a player saying it
        (1014.0, 33, "", said("lich king")),                 # not the news channel
    ])
    assert took >= 300 and not any("is dead" in line for line in w.lines)
