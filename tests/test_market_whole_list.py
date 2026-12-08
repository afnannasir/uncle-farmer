"""Search my whole list (Tools, Market searcher and buyer; `market search mylist`): every remembered
item at once, each category read once, each item with its own most a unit."""

from __future__ import annotations

from typing import Any

import pytest

from unclefarmer.engine import market, script
from unclefarmer.engine.botparts.base import Stopped
from unclefarmer.engine.market import ALL, ListRow, Lot, Search

from test_market import lots_of, shopper

ROWS = [ListRow(100, "Lesser Blood"), ListRow(100, "Worthless Blood"), ListRow(101, "Stone"),
        ListRow(0, "Bow", "perfect"), ListRow(102, "Bow string")]


def _with_list(monkeypatch: pytest.MonkeyPatch, rows: list[ListRow]) -> None:
    def load_list(server: str) -> tuple[list[ListRow], dict[str, Any]]:
        return list(rows), {}
    monkeypatch.setattr(market, "load_list", load_list)


def _pages() -> int:
    return int(market.read_file(market.job_file(market.STATUS_FILE, 0))["pages"])


# ---------------------------------------------------------------- the plan (pure)
def test_each_category_is_read_once_in_the_games_order_with_its_own_names() -> None:
    plan = market.list_plan(["Stone", "Lesser Blood", "Worthless Blood"], ROWS)
    assert plan == [(100, ["Lesser Blood", "Worthless Blood"]), (101, ["Stone"])]


def test_a_name_in_two_categories_reads_both() -> None:
    assert market.list_plan(["Bow"], ROWS) == [(0, ["Bow"]), (102, ["Bow"])]


def test_one_name_the_market_list_doesnt_know_reads_all_goods_alone() -> None:
    assert market.list_plan(["Stone", "Dragon scale"], ROWS) == [(ALL, ["Stone", "Dragon scale"])]
    assert market.list_plan(["Stone"], []) == [(ALL, ["Stone"])]            # no market list at all


def test_my_list_gives_each_name_once_with_its_most_a_unit() -> None:
    items: list[dict[str, Any]] = [{"name": "Lesser Blood", "max": 12}, {"name": " lesser  blood "},
                                   {"name": "Stone", "max": "lots"}, {"name": "Bow", "max": True},
                                   {"name": ""}, {"name": "Gem", "max": -3}]
    assert market.list_limits(items) == {"Lesser Blood": 12, "Stone": 0, "Bow": 0, "Gem": 0}


def test_the_widest_limit_of_the_names_that_name_a_lot_counts() -> None:
    lot = Lot(1, 100, "Lesser Blood", 1, 20)
    assert market.limit_for(lot, {"Blood": 30, "Lesser Blood": 10}) == 30
    assert market.limit_for(lot, {"Blood": 0, "Lesser Blood": 10}) == 0          # no limit wins
    assert market.limit_for(lot, {"Stone": 10}) is None
    assert market.limit_for(lot, {"Blood": 30, "Lesser Blood": 10}, ["Lesser Blood"]) == 10


def test_the_search_keeps_its_limits_through_its_file() -> None:
    s = Search(kind="list", limits={"Lesser Blood": 12, "Stone": 0})
    back = Search.from_json(s.to_json())
    assert back.kind == "list" and back.limits == {"Lesser Blood": 12, "Stone": 0}
    assert Search.from_json({"kind": "item", "names": ["x"]}).limits == {}          # an older file
    assert Search.from_json({"kind": "list", "limits": ["not", "a", "map"]}).limits == {}


# ---------------------------------------------------------------- in the market
def test_the_whole_list_finds_each_item_under_its_own_price(monkeypatch: pytest.MonkeyPatch) -> None:
    _with_list(monkeypatch, ROWS)
    b = shopper({100: lots_of("Lesser Blood", 10, 9000, price=1) + lots_of("Worthless Blood", 10, 8000, price=1),
                 101: lots_of("Stone", 10, 7000, price=1), 0: lots_of("Bow", 5, 6000, price=1)})
    found = market.search(b, Search(kind="list", limits={"Lesser Blood": 3, "Stone": 0}))  # type: ignore[arg-type]
    assert sorted((x.name, x.price) for x in found) == sorted(
        [("Lesser Blood", p) for p in (1, 2, 3)] + [("Stone", p) for p in range(1, 11)])
    assert {x.cat for x in found} == {100, 101}                      # weapons never read


def test_a_category_stops_once_its_items_are_all_past_their_price(monkeypatch: pytest.MonkeyPatch) -> None:
    _with_list(monkeypatch, ROWS)
    b = shopper({100: lots_of("Lesser Blood", 100, 9000, price=1)})   # prices 1..100, five pages
    found = market.search(b, Search(kind="list", limits={"Lesser Blood": 30}))  # type: ignore[arg-type]
    assert [x.price for x in found] == list(range(1, 31))
    assert _pages() == 3                                             # page 3 starts at 41


def test_a_name_with_no_limit_reads_its_whole_category(monkeypatch: pytest.MonkeyPatch) -> None:
    _with_list(monkeypatch, ROWS)
    b = shopper({100: lots_of("Lesser Blood", 100, 9000, price=1) + lots_of("Worthless Blood", 5, 500, price=1)})
    found = market.search(b, Search(kind="list", limits={"Lesser Blood": 2, "Worthless Blood": 0}))  # type: ignore[arg-type]
    assert sorted(x.price for x in found if x.name == "Lesser Blood") == [1, 2]
    assert sum(1 for x in found if x.name == "Worthless Blood") == 5
    assert _pages() == 6


def test_a_lot_two_names_name_is_found_once(monkeypatch: pytest.MonkeyPatch) -> None:
    _with_list(monkeypatch, ROWS)
    b = shopper({100: lots_of("Lesser Blood", 4, 9000, price=1)})
    found = market.search(b, Search(kind="list", limits={"Blood": 0, "Lesser Blood": 2}))  # type: ignore[arg-type]
    assert sorted(x.id for x in found) == [8997, 8998, 8999, 9000]


def test_an_item_off_the_market_list_is_looked_for_in_all_goods(monkeypatch: pytest.MonkeyPatch) -> None:
    _with_list(monkeypatch, ROWS)
    b = shopper({100: lots_of("Lesser Blood", 3, 9000), 101: lots_of("Dragon scale", 2, 500)})
    found = market.search(b, Search(kind="list", limits={"Lesser Blood": 0, "Dragon scale": 0}))  # type: ignore[arg-type]
    assert len(found) == 5 and {x.cat for x in found} == {ALL}


def test_pages_at_most_counts_in_each_category(monkeypatch: pytest.MonkeyPatch) -> None:
    _with_list(monkeypatch, ROWS)
    b = shopper({100: lots_of("Lesser Blood", 60, 9000), 101: lots_of("Stone", 60, 7000)})
    found = market.search(b, Search(kind="list", limits={"Lesser Blood": 0, "Stone": 0}, pages=1))  # type: ignore[arg-type]
    assert len(found) == 40 and _pages() == 2


def test_the_status_line_names_only_the_first_few_items(monkeypatch: pytest.MonkeyPatch) -> None:
    _with_list(monkeypatch, [])
    b = shopper({100: lots_of("Lesser Blood", 3, 9000)})
    names = ["A1", "A2", "A3", "A4", "A5"]
    market.search(b, Search(kind="list", limits={n: 0 for n in names}))  # type: ignore[arg-type]
    lines = market.read_file(market.job_file(market.STATUS_FILE, 0))["lines"]
    assert lines[0] == "reading all goods for A1, A2, A3, ..."


def test_an_empty_list_stops_with_a_reason(monkeypatch: pytest.MonkeyPatch) -> None:
    _with_list(monkeypatch, ROWS)
    b = shopper({100: lots_of("Lesser Blood", 3, 9000)})
    with pytest.raises(Stopped, match="list is empty"):
        market.search(b, Search(kind="list"))  # type: ignore[arg-type]


def test_a_stop_halfway_keeps_what_was_found(monkeypatch: pytest.MonkeyPatch) -> None:
    _with_list(monkeypatch, ROWS)
    b = shopper({100: lots_of("Lesser Blood", 5, 9000), 101: lots_of("Stone", 5, 7000)})
    real = market.read_pages
    calls: list[int] = []

    def read_pages(b: Any, cat: int, *a: Any, **k: Any) -> int:
        calls.append(cat)
        if len(calls) == 2:
            raise Stopped("stopped by the player")
        return real(b, cat, *a, **k)
    monkeypatch.setattr(market, "read_pages", read_pages)
    with pytest.raises(Stopped):
        market.search(b, Search(kind="list", limits={"Lesser Blood": 0, "Stone": 0}))  # type: ignore[arg-type]
    status = market.read_file(market.job_file(market.STATUS_FILE, 0))
    assert status["state"] == "stopped" and len(status["lots"]) == 5


# ---------------------------------------------------------------- the script command
def test_market_search_mylist_reads_my_list(monkeypatch: pytest.MonkeyPatch) -> None:
    _with_list(monkeypatch, ROWS)
    market.write_file(market.SAVED_FILE, {"items": [{"name": "Stone", "max": 3}, "junk"]})
    b = shopper({101: lots_of("Stone", 10, 7000, price=1)})
    found = market.run(b, "search", {"mylist": True})  # type: ignore[arg-type]
    assert isinstance(found, list) and [x.price for x in found] == [1, 2, 3]   # type: ignore[union-attr]


def test_the_script_takes_mylist_after_search_only() -> None:
    main, _subs, _stop = script.parse("market search mylist pages=2\n")
    assert main[0].opts["mylist"] is True and main[0].opts["pages"] == 2
    with pytest.raises(script.ScriptError):
        script.parse("market buy mylist\n")
    for extra in ('item="Stone"', "max=5", "cheapest", "category=materials"):
        with pytest.raises(script.ScriptError, match="only pages"):
            script.parse("market search mylist %s\n" % extra)


# ---------------------------------------------------------------- the window
def _window(monkeypatch: pytest.MonkeyPatch, items: list[dict[str, Any]]):  # type: ignore[no-untyped-def]
    pytest.importorskip("wx")
    from test_market_window import _host  # pyright: ignore[reportPrivateUsage]

    from unclefarmer.gui import market as window
    said: list[str] = []

    def error(parent: object, text: str) -> None:
        said.append(text)
    monkeypatch.setattr(window, "error", error)
    market.write_file(market.SAVED_FILE, {"items": items})
    host = _host()
    return window, host, window.MarketFrame(host, 0, "someone"), said  # type: ignore[arg-type]


def test_the_button_with_an_empty_list_says_so_and_starts_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    import wx
    app = wx.GetApp() or wx.App(False)
    _window_mod, host, w, said = _window(monkeypatch, [])
    try:
        w.start_list_search()
        assert said and "My list is empty" in said[0]
        assert host.started == []            # type: ignore[attr-defined]
        w.Destroy()
    finally:
        host.Destroy()
        del app


def test_the_button_searches_my_list_and_buys_under_each_items_price(monkeypatch: pytest.MonkeyPatch) -> None:
    import wx
    app = wx.GetApp() or wx.App(False)
    _window_mod, host, w, _said = _window(monkeypatch, [{"name": "Lesser Blood", "max": 12}, {"name": "Stone"}])
    try:
        w.max_price.SetValue(5)              # the box doesn't count for my whole list
        w.start_list_search()
        assert host.started == ["end_at here\nmarket search\n"]   # type: ignore[attr-defined]
        request = Search.from_json(market.read_file(market.job_file(market.REQUEST_FILE, 0)))
        assert request.kind == "list" and request.limits == {"Lesser Blood": 12, "Stone": 0}
        blood, stone = Lot(1, 100, "Lesser Blood", 2, 10), Lot(2, 101, "Stone", 2, 400)
        w.show_results([blood, stone])
        w.ticked = {1, 2}
        assert {o.lot.id: o.max_price for o in w.orders()} == {1: 12, 2: 0}
        w.Destroy()
    finally:
        host.Destroy()
        del app


def test_a_seller_search_never_buys_under_the_hidden_boxs_leftover(monkeypatch: pytest.MonkeyPatch) -> None:
    import wx
    app = wx.GetApp() or wx.App(False)
    _window_mod, host, w, _said = _window(monkeypatch, [])
    try:
        w.max_price.SetValue(5)              # left from an item search
        w.kind.SetSelection(2)
        w.sync_kind()
        w.seller_ids.SetValue("1234")
        w.start_search()
        w.show_results([Lot(1, 100, "Lesser Blood", 2, 50)])
        w.ticked = {1}
        assert [o.max_price for o in w.orders()] == [0]
        w.Destroy()
    finally:
        host.Destroy()
        del app


def test_the_results_of_a_search_a_script_started_bring_their_own_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    import wx
    app = wx.GetApp() or wx.App(False)
    _window_mod, host, w, _said = _window(monkeypatch, [])
    try:
        lot = Lot(1, 100, "Lesser Blood", 2, 10)
        w.show_status({"job": "search", "state": "done", "summary": "1 lots found", "lots": [lot.to_json()],
                       "search": Search(kind="list", limits={"Lesser Blood": 11}).to_json()})
        w.ticked = {1}
        assert [o.max_price for o in w.orders()] == [11]
        w.Destroy()
    finally:
        host.Destroy()
        del app
