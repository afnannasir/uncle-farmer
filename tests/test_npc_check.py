# pyright: reportPrivateUsage=false
# White-box tests: they replace npccheck.Store._write to make a save fail.
"""npccheck.py: on each talk, whether the NPC would have been found without its name. Nothing else changes."""

from __future__ import annotations

import os
from typing import Any

import pytest

from conftest import JsonOnly, as_bot, stand_in
from test_dialogs import DlgBot, FakeNpcBot, entry
from unclefarmer import gamelang, jsonio, knowledge, paths, report, settings
from unclefarmer.engine import npccheck
from unclefarmer.engine.botparts.base import NPC_HP

MID = 1081
DATA: list[dict[str, Any]] = [
    {"map": MID, "name": "Shard Broker", "x": 364, "y": 171, "role": "shard_market"},
    {"map": MID, "name": "Ansible Storehouse", "x": 344, "y": 160, "role": "storehouse"},
    {"map": MID, "name": "Soul Storehouse", "x": 344, "y": 160, "role": "storehouse"},
    {"map": MID, "name": "Airship Administrator", "x": 345, "y": 219, "role": "airship"},
    {"map": MID, "name": "Airship Administrator", "x": 332, "y": 102, "role": "airship"},
    {"map": MID, "name": "Traveling Merchant", "x": 341, "y": 158, "role": "traveling_merchant"},
    {"map": 9999, "name": "Forger", "x": 1, "y": 1, "role": "forger"}]


@pytest.fixture(autouse=True)
def data(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    monkeypatch.setattr(knowledge, "data", stand_in(knowledge.data, lambda: {"npcs": DATA}))
    monkeypatch.setattr(gamelang, "language", stand_in(gamelang.language, lambda: "english"))
    lines: list[str] = []

    def write(line: str, level: str = "INFO") -> None:
        lines.append(line)
    monkeypatch.setattr(npccheck.applog, "write", write)
    return lines


def being(pid: int, name: str, x: float, y: float, **more: Any) -> dict[str, Any]:
    return {"id": pid, "name": name, "x": x, "y": y, "kind": "npc", "side": -1, "hp": NPC_HP, "maxhp": NPC_HP, "model": 400, **more}


def talk(*beings: dict[str, Any], name: str = "Shard Broker", at: tuple[float, float] | None = (364, 171), npc: int = 0,
         service: int | None = 31, whose: int | None = -5) -> None:
    """The bot talked to beings[npc], found by that name, with all of them in sight."""
    b = DlgBot()
    b.__dict__.update(_snap_map_id=MID, _snap_seen=list(beings), profile_key=settings.character_profile("Hero", 5, "S1"))
    top: dict[str, Any] = {"rows": []}
    if service is not None:
        top.update(service=service, npc=whose)
    npccheck.note(as_bot(b), beings[npc], name, at, {"open": 1, "top": top})


def rows() -> dict[str, Any]:
    npccheck.store.save()
    return jsonio.read(file())["npcs"]


def file() -> str:
    return os.path.join(paths.PROFILES, npccheck.FILE)


BROKER = being(-5, "Shard Broker", 364.0, 171.0, model=312)


# ---------------------------------------------------------------- what is noted
def test_an_npc_alone_at_its_cell_with_its_service_agrees(data: list[str]) -> None:
    talk(BROKER, being(-6, "Forger", 359, 176))
    row = rows()["1081|Shard Broker|364,171"]
    assert row["place"] == {"alone": 1} and row["menu"] == {"its own": 1} and row["fits"] == {"as expected": 1}
    assert row["service"] == {"31": 1} and row["model"] == {"312": 1} and row["cells"] == {"364,171": 1}
    assert row["servers"] == {"S1": 1} and row["packs"] == {} and row["role"] == "shard_market"    # no game folder known
    assert not data                                                     # nothing to say in the log


def test_two_npcs_on_one_cell_are_told_by_the_service() -> None:
    store, soul = being(-7, "Ansible Storehouse", 344, 160), being(-8, "Soul Storehouse", 344, 160)
    talk(store, soul, name="Ansible Storehouse", at=(344, 160), service=21, whose=-7)
    talk(store, soul, name="Soul Storehouse", at=(344, 160), npc=1, service=26, whose=-8)
    got = rows()
    for name, other in (("Ansible Storehouse", "Soul Storehouse"), ("Soul Storehouse", "Ansible Storehouse")):
        row = got["1081|%s|344,160" % name]
        assert row["place"] == {"among others": 1} and row["others"] == [other] and row["fits"] == {"as expected": 1}


def test_an_npc_away_from_its_cell_is_said_once(data: list[str]) -> None:
    for _time in range(3):
        talk(being(-5, "Shard Broker", 368, 171))
    talk(being(-5, "Shard Broker", 368, 171), being(-9, "Guest", 364, 171))
    row = rows()["1081|Shard Broker|364,171"]
    assert row["place"] == {"nobody": 3, "another one": 1} and row["others"] == ["Guest"] and row["cells"] == {"368,171": 4}
    assert len(data) == 2 and "stands at 368,171 on map 1081, not at its cell 364,171" in data[0] and "Guest" in data[1]


def test_players_pets_and_ducks_on_the_cell_are_no_npcs() -> None:
    talk(BROKER, being(77, "Bob", 364, 171, kind="player"), being(78, "Toad belongs to Bob", 364, 171),
         being(-9, "Duck", 364, 171, hp=1000, maxhp=1000), being(-10, "Wolf", 364, 171, kind="monster", hp=500, maxhp=500))
    assert rows()["1081|Shard Broker|364,171"]["place"] == {"alone": 1}


def test_another_s_menu_and_an_unexpected_service_are_said(data: list[str]) -> None:
    talk(BROKER, service=13, whose=-6)
    row = rows()["1081|Shard Broker|364,171"]
    assert row["menu"] == {"another's": 1} and row["fits"] == {"unexpected": 1}
    assert len(data) == 2 and "service 13, not 31" in data[1]


def test_an_older_agent_s_menu_says_nothing(data: list[str]) -> None:
    talk({k: v for k, v in BROKER.items() if k != "model"}, service=None)
    row = rows()["1081|Shard Broker|364,171"]
    assert row["menu"] == {"not said": 1} and row["fits"] == {"not listed": 1} and not row["service"] and not row["model"]
    assert not data


def test_two_of_a_name_are_told_by_the_place_asked_for() -> None:
    north, south = being(-11, "Airship Administrator", 345, 219), being(-12, "Airship Administrator", 332, 102)
    talk(north, south, name="Airship Administrator", at=(332, 103), npc=1, service=13, whose=-12)
    talk(north, name="Airship Administrator", at=None, service=13, whose=-11)
    got = rows()
    assert got["1081|Airship Administrator|332,102"]["place"] == {"alone": 1}
    assert got["1081|Airship Administrator|345,219"]["place"] == {"no known cell": 1}        # noted where it stands


def test_an_npc_the_data_lacks_is_noted_by_the_place_asked_for() -> None:
    talk(being(-13, "Circle", 50, 60), name="Circle", at=(50, 60), service=9, whose=-13)
    row = rows()["1081|Circle|50,60"]
    assert row["place"] == {"alone": 1} and row["fits"] == {"not listed": 1} and row["service"] == {"9": 1} and "role" not in row


def test_a_treasure_chest_is_not_noted() -> None:
    talk(being(-14, "Chest", 50, 60, kind="monster", side=-2), name="Chest", at=(50, 60))
    npccheck.store.save()
    assert not os.path.exists(file())


# ---------------------------------------------------------------- it never costs a talk
def test_the_check_presses_nothing_and_asks_the_game_nothing() -> None:
    asked: list[str] = []

    def answer(line: str) -> dict[str, Any]:
        asked.append(line)
        return {}
    b = DlgBot(top={"rows": [[entry("x")]], "row": 0, "col": 0, "service": 31, "npc": -5})
    b.a = JsonOnly(answer)
    b.__dict__.update(_snap_map_id=MID, _snap_seen=[BROKER])
    npccheck.note(as_bot(b), BROKER, "Shard Broker", None, {"open": 1, "top": b.top})
    assert not asked and not b.keys
    assert "1081|Shard Broker|364,171" in rows()


def test_a_talk_that_opens_a_menu_is_checked_and_one_that_doesn_t_is_not(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[str, Any]] = []

    def note(b: Any, npc: dict[str, Any], name: str, at: Any, dialog: dict[str, Any]) -> None:
        seen.append((name, dialog["top"]["service"]))
    monkeypatch.setattr(npccheck, "note", note)
    menu = {"open": 1, "top": {"rows": [[entry("x")]], "row": 0, "col": 0, "service": 31, "npc": -5}}
    for opened in (menu, None):
        b = FakeNpcBot()
        b.approach_result = being(-5, "Shard Broker", 1, 1)
        b.wait_dialog = lambda seconds=3.0, want_open=True, opened=opened: opened
        assert b.talk("Shard Broker") is (opened is not None)
    assert seen == [("Shard Broker", 31)]


def test_a_failure_in_it_is_carried_on_from(monkeypatch: pytest.MonkeyPatch, allow_ignored_failures: None) -> None:
    def broken(*_a: object) -> Any:
        raise KeyError("x")
    monkeypatch.setattr(npccheck, "known", broken)
    talk(BROKER)                                                        # no exception
    assert not npccheck.store.new


def test_without_a_reading_there_is_nothing_to_note() -> None:
    npccheck.note(as_bot(DlgBot()), BROKER, "Shard Broker", (364, 171), {"open": 1, "top": {}})
    assert not npccheck.store.new


# ---------------------------------------------------------------- the file
def test_counts_add_up_over_sessions_and_the_file_is_private() -> None:
    talk(BROKER)
    rows()
    first = rows()["1081|Shard Broker|364,171"]["first"]
    npccheck.store = npccheck.Store()
    talk(BROKER)
    talk(BROKER)
    row = rows()["1081|Shard Broker|364,171"]
    assert row["talks"] == 3 and row["place"] == {"alone": 3} and row["first"] == first
    assert not any(npccheck.FILE in p for p, _n in report.files_for(1)) and settings.profiles() == []


def test_a_held_file_keeps_the_counts_for_later(monkeypatch: pytest.MonkeyPatch) -> None:
    talk(BROKER)
    rows()
    talk(BROKER)
    real = jsonio.read

    def held(*_a: object, **_k: object) -> Any:
        raise PermissionError("held")
    monkeypatch.setattr(jsonio, "read", held)
    npccheck.store.save()
    monkeypatch.setattr(jsonio, "read", real)
    talk(BROKER)
    assert rows()["1081|Shard Broker|364,171"]["talks"] == 3


def test_a_broken_file_is_kept_aside_and_a_newer_one_left_alone() -> None:
    with open(file(), "w", encoding="utf-8") as f:
        f.write("{not json")
    talk(BROKER)
    assert rows()["1081|Shard Broker|364,171"]["talks"] == 1 and os.path.exists(file() + ".corrupt")
    jsonio.save(file(), {"format": 2, "npcs": "something else"})
    talk(BROKER)
    npccheck.store.save()
    assert jsonio.read(file()) == {"format": 2, "npcs": "something else"}


def test_an_entry_edited_by_hand_begins_again() -> None:
    jsonio.save(file(), {"format": 1, "npcs": {"1081|Shard Broker|364,171": {"talks": "many", "place": 3}}})
    talk(BROKER)
    assert rows()["1081|Shard Broker|364,171"]["talks"] == 1


# ---------------------------------------------------------------- the blind test
class BlindBot(FakeNpcBot):
    """Beings with menus of their own; walking always gets there."""

    def __init__(self, beings: list[dict[str, Any]], services: dict[int, int]) -> None:
        super().__init__()
        self.entities, self.services = beings, services
        self.asked: list[int] = []
        self.approaches = 0

    def snap(self) -> dict[str, Any]:
        self.__dict__.update(_snap_map_id=MID, _snap_seen=self.entities)
        return {"self": self.me(), "map": {"id": MID}, "entities": list(self.entities)}

    def me(self) -> dict[str, Any]:
        return {"x": 344.0, "y": 161.0}

    def map_id(self) -> int:
        return MID

    def approach(self, name: str, at: tuple[float, float] | None = None, stand: tuple[float, float] | None = None) -> dict[str, Any] | None:
        self.approaches += 1                   # the real one walks the town when it finds nobody
        return self.find_npc(name, at, self.NPC_SPOT if at else None)

    def wait_dialog(self, seconds: float = 3.0, want_open: bool = True) -> dict[str, Any] | None:
        npc = self.selects[-1]
        self.asked.append(npc["id"])
        if npc["id"] not in self.services:
            return None                        # says nothing (a guard)
        return {"open": 1, "top": {"rows": [], "npc": npc["id"], "service": self.services[npc["id"]]}}


@pytest.fixture
def blind(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(npccheck.BLIND_ENV, "1")


def trio() -> tuple[list[dict[str, Any]], dict[int, int]]:
    """Three on one cell, named in a language nobody knows."""
    return [being(-7, "aaa", 344, 160), being(-8, "bbb", 344, 160), being(-9, "ccc", 344, 160)], {-7: 26, -8: 27, -9: 21}


def test_blind_the_service_tells_who_is_who_on_one_cell(blind: None) -> None:
    for name, right in (("Ansible Storehouse", -9), ("Soul Storehouse", -7)):
        b = BlindBot(*trio())
        assert b.talk(name, at=(344, 160)) is True
        assert b.asked[-1] == right and len(set(b.asked)) == len(b.asked)       # each one asked once at most
        assert b.closed >= len(b.asked) - 1                                     # the wrong menus closed, nothing chosen


def test_blind_a_name_is_never_looked_at(blind: None) -> None:
    far = being(-20, "Ansible Storehouse", 300, 160)                            # the right name, the wrong place
    b = BlindBot([far], {-20: 21})
    assert b.talk("Ansible Storehouse", at=(344, 160)) is False and b.talk_problem == "not found" and not b.asked


def test_blind_nobody_there_with_the_service_is_a_failure_and_the_town_isnt_walked_again(blind: None) -> None:
    beings, services = trio()
    b = BlindBot(beings[:2], services)
    assert b.talk("Ansible Storehouse", at=(344, 160)) is False and sorted(b.asked) == [-8, -7]
    assert b.approaches == 2 and b.talk_problem == "not found"


def test_blind_the_log_says_when_the_name_disagrees(blind: None, data: list[str]) -> None:
    b = BlindBot([being(-5, "Ansible Storehouse", 344, 160)], {-5: 21})
    assert b.talk("Ansible Storehouse", at=(344, 160))
    assert BlindBot(*trio()).talk("Ansible Storehouse", at=(344, 160))
    told = [line for line in data if line.startswith("NPC blind test")]
    assert told[0].endswith("taken: right") and told[-1].endswith("taken: WRONG")        # (a name in another language is, too)


def test_blind_each_talk_begins_afresh(blind: None) -> None:
    b = BlindBot(*trio())
    assert b.talk("Ansible Storehouse", at=(344, 160)) and b.talk("Soul Storehouse", at=(344, 160))


def test_the_blind_test_is_off_unless_asked_for(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(npccheck.BLIND_ENV, raising=False)
    beings, services = trio()
    b = BlindBot([*beings, being(-20, "Ansible Storehouse", 344, 162)], {**services, -20: 99})
    assert b.talk("Ansible Storehouse", at=(344, 160)) is True and b.asked == [-20]       # by its name, as ever


def guard(pid: int, x: float, y: float) -> dict[str, Any]:
    return being(pid, "Guard", x, y, kind="other", side=0, model=800)


def test_a_guard_on_the_cell_is_one_of_those_there() -> None:
    talk(BROKER, guard(-30, 364, 172))
    assert rows()["1081|Shard Broker|364,171"]["place"] == {"among others": 1}


def test_a_summon_or_a_trap_is_no_guard() -> None:
    talk(BROKER, being(-31, "Totem", 364, 171, kind="other", side=0, hp=500, maxhp=500),
         being(-32, "Fire", 364, 171, kind="other", side=1))
    assert rows()["1081|Shard Broker|364,171"]["place"] == {"alone": 1}


def test_the_traveling_merchant_is_known_by_its_model_wherever_it_walks(data: list[str]) -> None:
    merchant = being(-33, "Traveling Merchant", 377, 158, model=398)
    talk(merchant, being(-34, "Civilian", 341, 158), name="Traveling Merchant", at=None, service=13, whose=-33)
    row = rows()["1081|Traveling Merchant|341,158"]
    assert row["place"] == {"alone": 1} and row["cells"] == {"377,158": 1} and not data


def test_blind_what_the_data_lacks_is_talked_to_by_its_name_once(blind: None) -> None:
    b = BlindBot([guard(-35, 345, 160)], {})
    assert b.talk("Guard", at=(345, 160)) is False and b.talk_problem == "no answer" and b.selects
    assert b.approaches == 1                                            # a guard has no menu: asked once, as ever


def test_blind_a_silent_one_on_the_cell_doesn_t_hide_the_one_asked_for(blind: None) -> None:
    b = BlindBot([guard(-35, 344, 160), trio()[0][2]], {-9: 21})
    assert b.talk("Ansible Storehouse", at=(344, 160)) is True and b.asked[-1] == -9


def test_blind_nobody_is_left_out_after_the_talk(blind: None) -> None:
    b = BlindBot(*trio())
    assert b.talk("Ansible Storehouse", at=(344, 160))
    assert not b.__dict__["npcs_refused"] and b.find_npc("Soul Storehouse", (344, 160)) is not None


def test_blind_what_the_data_lacks_is_found_by_its_name(blind: None) -> None:
    chest = being(-40, "Chest", 343, 161, kind="monster", side=-2)
    b = BlindBot([chest], {-40: 0})
    assert b.find_npc("Chest", (343, 161), b.NPC_SPOT) is chest


def test_blind_a_failure_is_no_npc_and_no_menu(blind: None, monkeypatch: pytest.MonkeyPatch, allow_ignored_failures: None) -> None:
    def broken(*_a: object) -> Any:
        raise KeyError("x")
    monkeypatch.setattr(npccheck, "_without_name", broken)
    monkeypatch.setattr(npccheck, "_confirmed", broken)
    b = BlindBot(*trio())
    assert b.find_npc("Ansible Storehouse", (344, 160)) is None
    assert npccheck.confirmed(as_bot(b), BROKER, "Shard Broker", None, {"top": {}}) is False
    assert b.__dict__["npcs_refused"] == {-5}


def test_blind_the_traveling_merchant_is_found_far_from_its_cell(blind: None) -> None:
    merchant = being(-33, "Traveling Merchant", 347, 159, model=398)                 # 6 steps from its cell
    b = BlindBot([being(-34, "Civilian", 341, 158), merchant], {-33: 13, -34: 13})
    assert b.talk("Traveling Merchant") is True and b.asked == [-33]


def test_a_thing_on_the_ground_is_no_npc() -> None:
    loot = {"id": -50, "kind": "monster", "name": "Wolf Fur", "x": 364.0, "y": 171.0}
    talk(BROKER, loot)
    row = rows()["1081|Shard Broker|364,171"]
    assert row["place"] == {"alone": 1} and row["others"] == []
    assert npccheck.is_npc({"id": -51, "hp": None, "x": 0, "y": 0})        # an older record, with no kind


def test_a_walker_s_cells_are_counted_up_to_a_limit() -> None:
    for x in range(30):
        talk(being(-33, "Traveling Merchant", 300 + x, 158, model=398), name="Traveling Merchant", at=None, service=13, whose=-33)
    row = rows()["1081|Traveling Merchant|341,158"]
    assert row["talks"] == 30 and len(row["cells"]) == npccheck.KEYS_MOST


def test_a_due_save_is_made_off_the_talk(monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[str] = []

    class Thread:
        def __init__(self, target: Any, daemon: bool, name: str) -> None:
            self.target = target
            started.append(name)

        def start(self) -> None:
            self.target()
    monkeypatch.setattr(npccheck.threading, "Thread", Thread)
    npccheck.store.saved_at -= npccheck.SAVE_EVERY
    talk(BROKER)
    talk(BROKER)                                                           # not due again at once
    assert started == ["unclefarmer-npc-checks"] and jsonio.read(file())["npcs"]["1081|Shard Broker|364,171"]["talks"] == 1


def test_a_save_that_fails_in_any_way_keeps_the_counts(monkeypatch: pytest.MonkeyPatch) -> None:
    talk(BROKER)
    real = npccheck.Store._write

    def broken(*_a: object) -> bool:
        raise RuntimeError("x")
    monkeypatch.setattr(npccheck.Store, "_write", broken)
    npccheck.store.save()
    monkeypatch.setattr(npccheck.Store, "_write", real)
    assert rows()["1081|Shard Broker|364,171"]["talks"] == 1


class Link(JsonOnly):
    def __init__(self, pid: int) -> None:
        super().__init__(lambda line: {})
        self.pid = pid


def test_each_game_s_own_language_pack_is_noted(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    for name, lang in (("one", "french"), ("two", "")):
        (tmp_path / name / "language").mkdir(parents=True)
        (tmp_path / name / "language" / "lang.txt").write_text(lang, encoding="utf-8")
    folders = {1: str(tmp_path / "one"), 2: str(tmp_path / "two")}

    def folder_of(pid: int | None, fallback: str = "") -> str:
        return folders.get(pid or 0, fallback)
    monkeypatch.setattr(npccheck.gameinstall, "folder_of", folder_of)
    monkeypatch.setattr(npccheck, "_packs", {})
    for pid in (1, 2):
        b = DlgBot()
        b.a = Link(pid)
        b.__dict__.update(_snap_map_id=MID, _snap_seen=[BROKER])
        npccheck.note(as_bot(b), BROKER, "Shard Broker", (364, 171), {"open": 1, "top": {"service": 31, "npc": -5}})
    assert rows()["1081|Shard Broker|364,171"]["packs"] == {"french": 1, "english": 1}
