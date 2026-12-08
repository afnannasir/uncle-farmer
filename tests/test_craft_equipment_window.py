"""Tools, Craft equipment, the window (gui/craftgear.py): the list is built from the recipes (level,
class, piece, quality), changed and saved with the other settings; nothing to craft is refused."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from unclefarmer import settings
from unclefarmer.engine import craftgear as cg

wx = pytest.importorskip("wx")


@pytest.fixture
def frame(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    monkeypatch.setattr(cg, "LEARNED", str(tmp_path / "_learned_craft_recipes.json"))
    cg.reset_catalogue()
    app = wx.GetApp() or wx.App(False)
    try:
        window = wx.Frame(None)
    except Exception as e:                      # no desktop to make windows on
        pytest.skip("no windows here: %s" % e)
    yield window
    window.Destroy()
    app.ProcessPendingEvents()


def test_a_list_is_built_changed_and_saved(frame: Any) -> None:
    from unclefarmer.gui.craftgear import CraftGearDialog
    from unclefarmer.gui.crafting import START
    p = settings.load_profile("Hero")
    p["scan"] = {"class": "Witcher", "bag": [{"name": "Vulture's Claw", "count": 7}]}
    p["craft_equipment"] = {"lines": [{"level": 30, "class": "Warrior", "piece": "fighter's Courage",
                                       "quality": "normal", "count": 2, "id": 84040}],
                            "throw": ["crude"], "prices": {"Vulture's Claw": 40}}
    settings.save_profile("Hero", p)
    d = CraftGearDialog(frame, "Hero")
    codes: list[int] = []
    d.EndModal = codes.append                   # type: ignore[method-assign]
    try:
        assert d.chosen_class() == "Sorcerer"   # the character's Witcher, as the list names it
        assert d.list.GetCount() == 1 and "fighter's Courage" in d.list.GetString(0)
        assert d.throw.IsChecked(0) and not d.throw.IsChecked(5)
        assert d.price_list.GetCount() == 1
        d.cls.SetSelection(0)
        d.fill_pieces()
        assert d.chosen_piece() == "fighter's Courage"
        assert d.qualities == ["normal", "sophisticated", "rare"]          # no perfect at level 30
        assert "you had 7" in d.needs.GetValue()
        d.quality.SetSelection(2)
        d.show_needs()
        d.count.SetValue(0)
        d.on_add(wx.CommandEvent())
        assert d.list.GetCount() == 2 and d.lines[1]["quality"] == "rare" and d.lines[1]["count"] == 0
        d.on_move(-1)
        assert d.lines[0]["quality"] == "rare"
        d.list.SetSelection(1)
        d.count.SetValue(5)
        d.on_count(wx.CommandEvent())
        assert d.lines[1]["count"] == 5
        d.stop_grades.Check(5, True)
        d.done(START)
    finally:
        d.Destroy()
    assert codes == [START]
    saved = settings.load_profile("Hero")["craft_equipment"]
    assert [x["quality"] for x in saved["lines"]] == ["rare", "normal"] and saved["lines"][1]["count"] == 5
    assert saved["stop_grades"] == ["legendary"] and saved["throw"] == ["crude"]
    assert saved["prices"] == {"Vulture's Claw": 40}


def test_an_empty_list_is_refused(frame: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from unclefarmer.gui.craftgear import CraftGearDialog
    from unclefarmer.gui.crafting import START
    shown: list[str] = []
    def box(text: str, *_a: object, **_k: object) -> int:
        shown.append(text)
        return wx.OK
    monkeypatch.setattr(wx, "MessageBox", box)
    d = CraftGearDialog(frame, "Nobody")
    codes: list[int] = []
    d.EndModal = codes.append                   # type: ignore[method-assign]
    try:
        d.done(START)
    finally:
        d.Destroy()
    assert codes == [] and shown and "at least one piece" in shown[0]


def test_save_keeps_an_empty_list_and_a_material_shows_its_price(frame: Any) -> None:
    from unclefarmer.gui.craftgear import CraftGearDialog
    p = settings.load_profile("Hero")
    p["scan"] = {"class": "Warrior", "level": 72}
    p["craft_equipment"] = {"lines": [{"level": 30, "class": "Warrior", "piece": "fighter's Courage",
                                       "quality": "normal", "count": "x", "id": 84040}],
                            "prices": {"Vulture's Claw": 40, "Bactrian camel's metatarsal": "junk"}}
    settings.save_profile("Hero", p)
    d = CraftGearDialog(frame, "Hero")
    codes: list[int] = []
    d.EndModal = codes.append                   # type: ignore[method-assign]
    try:
        assert d.chosen_level() == 70                                       # the highest the character can use
        assert d.list.GetSelection() == 0 and ": 1" in d.list.GetString(0)  # an unreadable count is 1
        mats = [d.material.GetString(i) for i in range(d.material.GetCount())]
        d.material.SetSelection(mats.index("Vulture's Claw"))
        d.show_price()
        assert d.price.GetValue() == 40
        d.material.SetSelection(mats.index("Bactrian camel's metatarsal"))
        d.show_price()
        assert d.price.GetValue() == 0
        d.lines = []
        d.show_lines()
        d.done(wx.ID_OK)
    finally:
        d.Destroy()
    assert codes == [wx.ID_OK]
    assert settings.load_profile("Hero")["craft_equipment"]["lines"] == []
