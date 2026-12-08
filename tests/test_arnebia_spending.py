"""What a farming run cost in arnebia: what it bought at the shops, and nothing else.

A potion drunk may have been made, given, won in an event or exchanged for gang points, and nothing
in the bag tells it from a bought one: items used up, or taken out of the storehouse, are counted and
never priced. The prices are the project's own stored ones (real data here, not stand-ins): a shop's
fixed price from data/knowledge.json.
"""

from __future__ import annotations

import json as stdjson
from pathlib import Path
from typing import Any

import pytest

from conftest import Clock, as_parts
from test_farming_stats import Bot
from test_stats import bag
from unclefarmer import knowledge, paths, stats

POTION = "Large Red Potion"            # Apothecary Phillips sells it for 450 arnebia (knowledge.json)
PET_POTION = "Pet Small Blue Potion"   # 120 arnebia there
SHARD = "Level 1 Ruby Shard"
NO_PRICE = "Rice Roll"                 # nobody in the game data sells it for arnebia
START = "2026-11-20 10:00:00"


def tally(changes: dict[str, int], bought: dict[str, int] | None = None, withdrawn: dict[str, int] | None = None,
          restocked: dict[str, int] | None = None, tool: str | None = None) -> stats.Tally:
    t = stats.Tally("Hero", "Wolves", tool=tool)
    part = t.parts[t.main]
    part.changes = dict(changes)
    part.moved["bought"] = dict(bought or {})
    part.moved["withdrawn"] = dict(withdrawn or {})
    if restocked:
        job = t.parts.setdefault(stats.RESTOCK, type(part)())
        job.changes = dict(restocked)
        job.moved["bought"] = dict(restocked)
    return t


def saved(tmp_path: Path, *records: dict[str, Any]) -> list[dict[str, Any]]:
    """The farming records read back from a file that holds these."""
    (tmp_path / "Hero.jsonl").write_text("".join(stdjson.dumps(r) + "\n" for r in records), encoding="utf-8")
    return stats.runs("Hero")


def old(**more: Any) -> dict[str, Any]:
    """A farming record of an earlier version: used-up items costed, purchases not."""
    return {"character": "Hero", "run": "Wolves", "kind": "farming", "start": START, "minutes": 60, "kills": 5,
            "deaths": 0, "arnebia": 1000, "arnebia_in": 5000, "arnebia_out": 4000, "picked": {}, "used": {POTION: 30},
            "moved": {}, "spent": {POTION: {"n": 30, "price": 450, "source": "shop", "cost": 13500}}, **more}


def restock(**bought: int) -> dict[str, Any]:
    return {"character": "Hero", "run": "Restocking supplies", "kind": "tool", "tool": "restock", "start": START,
            "minutes": 1, "arnebia": -450, "picked": {}, "used": {},
            "moved": {"bought": {n.replace("_", " "): v for n, v in bought.items()}}}


@pytest.fixture(autouse=True)
def results(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(stats, "RESULTS", str(tmp_path))


# ================================================================ the prices
def test_shop_prices_are_the_fixed_ones() -> None:
    before = (Path(paths.DATA) / "knowledge.json").read_bytes()
    prices = stats.shop_prices()
    assert prices[POTION.lower()] == 450 and prices[PET_POTION.lower()] == 120
    assert NO_PRICE.lower() not in prices and SHARD.lower() not in prices
    assert (Path(paths.DATA) / "knowledge.json").read_bytes() == before       # read, never written


def test_every_price_the_buying_goes_by_is_an_expense_s() -> None:
    prices = stats.shop_prices()
    names = {n for goods in knowledge.shop_lists().values() for n in goods} | set(prices)
    assert {n: prices.get(n) for n in names} == {n: knowledge.unit_price(n) for n in names}


# ================================================================ one run
def test_what_is_used_up_is_counted_and_costs_nothing() -> None:
    r = tally({POTION: -12, SHARD: -4, NO_PRICE: -6}).result()
    assert stats.earnings(r) == (0, 0, 0)
    text = stats.report(r, "Results").splitlines()
    assert "    12 Large Red Potion" in text and "    4 Level 1 Ruby Shard" in text and "    6 Rice Roll" in text
    assert "Total expenses: 0 arnebia (bought at the shops)" in text and "Bought:" not in text


def test_what_comes_out_of_the_storehouse_costs_nothing() -> None:
    r = tally({POTION: -2}, withdrawn={POTION: 160}).result()
    assert r["used"] == {POTION: 162} and stats.earnings(r) == (0, 0, 0)
    text = stats.report(r, "Results").splitlines()
    assert text[text.index("Taken out of the storehouse:") + 1] == "    160 Large Red Potion"


def test_purchases_are_the_expense_the_dearest_first() -> None:
    r = tally({POTION: 7}, bought={PET_POTION: 5, POTION: 10}).result()
    assert r["used"][POTION] == 3
    assert stats.earnings(r) == (0, 5100, -5100)
    text = stats.report(r, "Results").splitlines()
    i = text.index("Bought:")
    assert text[i + 1:i + 3] == ["    10 Large Red Potion for 4,500 arnebia", "    5 Pet Small Blue Potion for 600 arnebia"]


def test_the_run_s_own_restocking_is_its_expense_and_one_from_the_tools_menu_is_not() -> None:
    t = tally({}, bought={POTION: 1}, restocked={POTION: 2, PET_POTION: 1})
    assert stats.earnings(t.result()) == (0, 3 * 450 + 120, -(3 * 450 + 120))
    alone = tally({POTION: 2}, bought={POTION: 2}, tool="restock").result()
    assert alone["kind"] == "tool" and "purchases" not in alone
    assert "    2 Large Red Potion" in stats.report(alone, "Restocking supplies")


def test_the_restocking_before_the_farming_as_a_run_does_it(clock: Clock) -> None:
    t = stats.Tally("Hero", "Wolves", clock=clock)
    b = Bot(bag(Arnebia=10000), t)
    with stats.doing(as_parts(b), "restock"):
        b.rows = bag(Arnebia=5500, Large_Red_Potion=10)
        stats.moved(as_parts(b), "bought", POTION, 10)
    b.rows = bag(Arnebia=7500, Large_Red_Potion=1)
    t.finish(as_parts(b))
    assert stats.earnings(t.result()) == (2000, 4500, -2500)
    t.parts["farming"].kills = 1
    t.save()
    assert stats.earnings(stats.runs("Hero")[0]) == (2000, 4500, -2500)      # read back: not added twice


def test_a_purchase_without_a_stored_price_is_said() -> None:
    text = stats.report(tally({}, bought={POTION: 1, NO_PRICE: 6}).result(), "Results").splitlines()
    assert "Total expenses: 450 arnebia (bought at the shops) - 6 bought with no stored price, not counted" in text
    assert "    6 Rice Roll" in text


def test_a_job_s_report_prices_nothing_it_used() -> None:
    text = stats.report(tally({SHARD: -8, "Level 2 Ruby": 2}, tool="gem_maker").result(), "Gem Maker")
    assert "    8 Level 1 Ruby Shard" in text and "spent" not in text and "estimated" not in text


# ================================================================ many runs, and earlier ones
def test_runs_add_up() -> None:
    total = stats.add_up([tally({}, bought={POTION: 2, NO_PRICE: 1}).result(), tally({}, bought={POTION: 3}).result()])
    assert total["purchases"] == {POTION: {"n": 5, "cost": 2250, "unpriced": 0}, NO_PRICE: {"n": 1, "cost": 0, "unpriced": 1}}
    assert stats.earnings(total) == (0, 2250, -2250)


def test_an_earlier_record_is_shown_the_same_way(tmp_path: Path) -> None:
    got = saved(tmp_path, old(moved={"bought": {POTION: 4}, "withdrawn": {POTION: 20}}))
    assert stats.earnings(got[0]) == (5000, 1800, 3200)
    assert "13,500" not in stats.report(got[0], "Results")


def test_an_earlier_run_s_own_restocking_is_found_by_its_start(tmp_path: Path) -> None:
    job = restock(Large_Red_Potion=2)
    other = dict(restock(Large_Red_Potion=50), start="2026-11-20 18:00:00")        # from the Tools menu
    got = saved(tmp_path, old(), job, job, other)                                  # one line written twice
    assert len(got) == 1 and stats.earnings(got[0]) == (5000, 900, 4100)
    assert stats.earnings(stats.add_up(got)) == (5000, 900, 4100)


@pytest.mark.parametrize("moved", [[], "x", {"bought": [1]}, {"bought": {POTION: "many"}}])
def test_a_broken_restocking_line_costs_only_itself(tmp_path: Path, moved: object) -> None:
    got = saved(tmp_path, old(), dict(restock(), moved=moved))
    assert len(got) == 1 and stats.earnings(got[0]) == (5000, 0, 5000)


@pytest.mark.parametrize("broken", [{"purchases": {"P": 5}}, {"purchases": [1]}, {"picked": [1]}, {"moved": [1]},
                                    {"used": {"a": "x"}}, {"moved": {"sold": {"a": None}}}, {"by_map": {"x": {}}}])
def test_a_broken_farming_line_costs_only_itself(tmp_path: Path, broken: dict[str, Any]) -> None:
    got = saved(tmp_path, old(), dict(old(**broken), start="2026-11-21 10:00:00"))
    assert len(got) == 1 and stats.report(stats.add_up(got), "x")


def test_bytes_that_are_no_text_cost_only_their_line(tmp_path: Path) -> None:
    saved(tmp_path, old())
    with open(tmp_path / "Hero.jsonl", "ab") as f:
        f.write(b'{"kind": \xff\xfe\n' + stdjson.dumps(dict(old(), start="2026-11-22 10:00:00")).encode() + b"\n")
    assert len(stats.runs("Hero")) == 2


def test_a_net_change_has_its_purchases_in_it_already(tmp_path: Path) -> None:
    r = old(moved={"bought": {POTION: 4}})
    del r["arnebia_in"], r["arnebia_out"]
    assert stats.earnings(saved(tmp_path, r)[0]) == (1000, 0, 1000)


def test_a_run_written_twice_counts_once(tmp_path: Path) -> None:
    t = tally({POTION: -3}, bought={POTION: 1})
    t.parts["farming"].kills = 2
    t.save()
    t.save()
    line = (tmp_path / "Hero.jsonl").read_text(encoding="utf-8")
    (tmp_path / "Hero.jsonl").write_text(line + line, encoding="utf-8")   # the same line twice, as a copy would
    got = stats.runs("Hero")
    assert len(got) == 1 and got[0]["used"] == {POTION: 4}
    assert stats.earnings(stats.add_up(got)) == (0, 450, -450)
