"""Private conversations by name: what the game shows, what was typed, what an earlier session saw."""

from __future__ import annotations

import os
import threading
from collections.abc import Iterator
from typing import TYPE_CHECKING, Any, ClassVar, cast

import pytest
import wx

from unclefarmer import chat, jsonio, paths, playernames, report
from unclefarmer.gui import chat as gui
from unclefarmer import settings
from conftest import returning

if TYPE_CHECKING:
    from unclefarmer.gui.mainparts.base import FrameParts


def shown(*rows: tuple[int, str], server: int = 1) -> dict[str, Any]:
    return {"ok": True, "last": len(rows), "server": server, "players": [list(r) for r in rows]}


def to(feed: chat.Feed, pid: int, text: str = "hi") -> None:
    """A message we sent, as the agent tells it when it doesn't know the name."""
    feed.add(chat.PRIVATE, "", text, mine=True, to=str(pid), peer_id=pid)


def again() -> None:
    """Uncle Farmer closed and opened again."""
    playernames.store.save()
    playernames.store = playernames.Store()
    playernames.load()


def file() -> str:
    return os.path.join(paths.PROFILES, playernames.FILE)


# ---------------------------------------------------------------- the conversation's name
def test_a_number_becomes_the_name_once_the_game_shows_it() -> None:
    calls: list[int] = []
    feed = chat.Feed(77, on_names=lambda f: calls.append(f.pid))
    to(feed, 4242)
    assert feed.conversations()[0]["name"] == "4242"
    feed.note_names(shown((2001, "Kim")))
    assert calls == []                                    # nobody we write with
    feed.note_names(shown((4242, "Sara")))
    assert calls == [77] and feed.conversations()[0]["name"] == "Sara"
    assert feed.id_of("sara") == 4242


def test_the_typed_name_stays_after_the_first_message() -> None:
    feed = chat.Feed(77)
    feed.begin(4242, "sara")
    to(feed, 4242)
    assert feed.conversations()[0]["name"] == "sara"
    feed.note_names(shown((4242, "Sara")))
    assert feed.conversations()[0]["name"] == "Sara"      # as the game writes it


def test_an_earlier_session_s_name_is_shown_and_nothing_more(monkeypatch: pytest.MonkeyPatch) -> None:
    chat.Feed(77).note_names(shown((4242, "Sara")))
    again()
    feed = chat.Feed(78)
    feed.note_names(shown())
    to(feed, 4242)
    c = feed.conversations()[0]
    assert (c["name"], c["kept"], c["id"]) == ("Sara", True, 4242)
    monkeypatch.setattr(feed, "_ask", returning("0"))     # the game hasn't shown her since it was opened
    assert feed.id_of("Sara") is None


def test_a_new_name_replaces_the_old_one_here_and_on_the_disk() -> None:
    feed = chat.Feed(77)
    to(feed, 4242)
    feed.note_names(shown((4242, "Sara")))
    feed.note_names(shown((4242, "Zara")))
    assert feed.conversations()[0]["name"] == "Zara"
    again()
    assert playernames.name_of("S1", 4242) == "Zara"


def test_a_name_taken_by_another_player_is_theirs_alone() -> None:
    feed = chat.Feed(77)
    to(feed, 4242)
    feed.note_names(shown((4242, "Sara")))
    feed.note_names(shown((5000, "Sara")))
    assert feed.conversations()[0]["name"] == "4242" and feed.id_of("Sara") == 5000
    again()
    assert playernames.name_of("S1", 4242) == "" and playernames.name_of("S1", 5000) == "Sara"


def test_another_server_s_ids_are_other_players() -> None:
    feed = chat.Feed(77)
    feed.note_names(shown((4242, "Sara")))
    to(feed, 4242)
    feed.note_names(shown((2001, "Kim"), (4242, "Other"), server=2))
    assert "sara" not in feed.ids and feed.server == "S2"
    assert feed.conversations()[0]["name"] == "Sara"      # written with on S1
    to(feed, 4242, "hello")
    here, there = feed.conversations()                    # two players, two conversations
    assert (here["name"], here["server"], there["name"], there["server"]) == ("Other", "S2", "Sara", "S1")
    assert feed.elsewhere(there["server"]) and not feed.elsewhere(here["server"])
    assert playernames.name_of("S1", 4242) == "Sara" and playernames.name_of("S2", 4242) == "Other"


def test_what_was_said_before_the_server_was_known_was_said_here() -> None:
    feed = chat.Feed(77)
    to(feed, 4242)
    feed.note_names(shown((4242, "Sara")))
    to(feed, 4242, "again")
    assert [(c["name"], len(c["lines"])) for c in feed.conversations()] == [("Sara", 2)]


def test_a_name_that_differs_only_in_case_is_another_player() -> None:
    feed = chat.Feed(77)
    feed.note_names(shown((1001, "Bobby"), (1002, "bobby")))
    assert feed.id_of("Bobby") == 1001 and feed.id_of("bobby") == 1002 and feed.id_of("BOBBY") == 1002


def test_without_the_server_nothing_is_kept() -> None:
    feed = chat.Feed(77)
    feed.note_names(shown((4242, "Sara"), server=0))
    to(feed, 4242)
    assert feed.conversations()[0]["name"] == "Sara"      # shown all the same, this session
    again()
    assert not os.path.exists(file())


class Game:
    """A pretend game with one private message sent before its name is known."""

    version: ClassVar[int] = 85
    asked: ClassVar[list[str]] = []
    done: ClassVar[threading.Event] = threading.Event()

    def __init__(self, pid: int | None = None, **_kw: object) -> None:
        self.turns = 0

    def send(self, line: str) -> str:
        return "mwagent %d" % Game.version if line == "version" else "ok"

    def json(self, line: str) -> Any:
        Game.asked.append(line)
        if line.startswith("players"):
            return shown((4242, "Sara")) if line == "players 0" else {"last": 1, "server": 1, "players": []}
        if line.startswith("chat 0 "):
            self.turns += 1
            if self.turns > 2:
                Game.done.set()
        if line == "pms 1":
            return {"last": 2, "pms": [{"n": 2, "id": 4242, "name": "", "text": "hi", "mine": True}]}
        return {"last": 2 if line == "pms 2" else 1 if line == "pms 0" else 0, "pms": [], "chat": []}

    def close(self) -> None:
        pass


@pytest.mark.parametrize(("version", "name"), [(85, "Sara"), (84, "4242")])
def test_the_feed_asks_only_an_agent_that_knows(monkeypatch: pytest.MonkeyPatch, version: int, name: str) -> None:
    Game.version, Game.asked, Game.done = version, [], threading.Event()
    monkeypatch.setattr(chat, "AgentLink", Game)
    feed = chat.Feed(77)
    feed.start()
    assert Game.done.wait(5)
    feed.stop()
    feed.join(5)
    assert feed.conversations()[0]["name"] == name
    assert [x for x in Game.asked if x.startswith("players")][:2] == (["players 0", "players 1"] if version == 85 else [])


# ---------------------------------------------------------------- the file
def test_the_file_is_never_in_a_report() -> None:
    playernames.note("S1", [(4242, "Sara")])
    playernames.store.save()
    assert os.path.exists(file())
    assert not any(playernames.FILE in path for path, _name in report.files_for(1))
    assert settings.profiles() == []                      # nor a character


def test_a_file_that_can_t_be_read_is_not_written_over(monkeypatch: pytest.MonkeyPatch) -> None:
    playernames.note("S1", [(2001, "Kim")])
    playernames.store.save()
    playernames.store = playernames.Store()               # opened again, the file not read yet
    real = jsonio.read

    def busy(*_a: object, **_k: object) -> Any:
        raise PermissionError("held")

    monkeypatch.setattr(jsonio, "read", busy)
    playernames.note("S1", [(4242, "Sara")])
    playernames.store.save()
    assert playernames.name_of("S1", 2001) == ""
    monkeypatch.setattr(jsonio, "read", real)
    playernames.store.retry_at = 0.0
    assert playernames.name_of("S1", 2001) == ""          # the window's question never reads the file
    again()                                               # read at last: both are there
    assert playernames.name_of("S1", 2001) == "Kim" and playernames.name_of("S1", 4242) == "Sara"


def test_a_broken_file_is_kept_aside() -> None:
    with open(file(), "w", encoding="utf-8") as f:
        f.write("{not json")
    playernames.note("S1", [(4242, "Sara")])
    again()
    assert playernames.name_of("S1", 4242) == "Sara" and os.path.exists(file() + ".corrupt")


def test_rows_edited_by_hand_are_left_out() -> None:
    jsonio.save(file(), {"format": 1, "servers": {"S1": {"1": ["Kim", "2026-01-01"], "x": ["A", "b"], "2": "Ali",
                                                         "3": [5, "b"]}, "S2": []}})
    assert playernames.load()
    assert [playernames.name_of("S1", n) for n in (1, 2, 3)] == ["Kim", "", ""]


def test_a_newer_bot_s_file_is_left_alone() -> None:
    jsonio.save(file(), {"format": 2, "servers": "something else"})
    playernames.note("S1", [(4242, "Sara")])
    playernames.store.save()
    assert jsonio.read(file())["format"] == 2 and playernames.name_of("S1", 4242) == "Sara"


def test_the_ones_not_seen_for_longest_go_first(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(playernames, "MOST", 2)
    jsonio.save(file(), {"format": 1, "servers": {"S1": {"1": ["Old", "2026-01-01"], "2": ["Kim", "2026-02-01"]}}})
    playernames.note("S1", [(3, "Sara")])
    again()
    assert [playernames.name_of("S1", n) for n in (1, 2, 3)] == ["", "Kim", "Sara"]


def test_a_failed_save_is_tried_again(monkeypatch: pytest.MonkeyPatch) -> None:
    real = jsonio.save

    def full(*_a: object, **_k: object) -> None:
        raise OSError("no room")

    playernames.note("S1", [(4242, "Sara")])
    monkeypatch.setattr(jsonio, "save", full)
    playernames.store.save()
    playernames.save_if_due()                             # not due yet: no second try right away
    monkeypatch.setattr(jsonio, "save", real)
    playernames.store.saved_at -= playernames.SAVE_EVERY
    playernames.save_if_due()
    assert jsonio.read(file())["servers"]["S1"]["4242"][0] == "Sara"


# ---------------------------------------------------------------- the window
@pytest.fixture
def window(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[gui.ChatFrame, chat.Feed]]:
    app = wx.GetApp() or wx.App(False)
    host: Any = wx.Frame(None)
    host.s = settings.load_app()
    feed = chat.Feed(77)
    host.chat_windows, host.chats, host.messengers = {}, {77: feed}, {}
    notices: list[str] = []
    host.notices, host.say = notices, notices.append
    host.cached = host.snapshot = returning(None)
    monkeypatch.setattr(feed, "_ask", returning("0"))
    frame = gui.ChatFrame(cast("FrameParts", host), 77, "Hero")
    yield frame, feed
    frame.Destroy()
    host.Destroy()
    app.ProcessPendingEvents()


def test_a_chat_begun_with_an_id_shows_the_name_when_it_comes(window: Any) -> None:
    frame, feed = window
    for who in ("2001", "4242"):
        frame.new_chat.SetValue(who)
        frame.start_chat()
    frame.people.SetSelection(1)                          # reading the other one
    frame.show_conversation()
    feed.note_names(shown((4242, "Sara")))
    frame.names_learnt()
    assert frame.people.GetStrings() == ["Sara", "2001"] and frame.peer_key() == "id:2001@S1"
    to(feed, 4242)
    frame.add(feed.buffer(chat.PRIVATE)[-1])
    assert sorted(frame.people.GetStrings()) == ["2001", "Sara"] and frame.peer_key() == "id:2001@S1"


class Outbox:
    ready = True

    def __init__(self, sent: list[str]) -> None:
        self.sent = sent

    def send(self, to: int, name: str, text: str, first: bool = False) -> None:
        self.sent.append(text)


def test_nothing_is_sent_to_another_server_s_id(window: Any) -> None:
    frame, feed = window
    feed.note_names(shown((4242, "Sara")))
    frame.new_chat.SetValue("4242")
    frame.start_chat()
    feed.note_names(shown((4242, "Other"), server=2))
    frame.names_learnt()
    assert frame.people.GetStrings() == ["Sara"]
    sent: list[str] = []
    frame.host.messengers[77] = Outbox(sent)
    frame.nb.ChangeSelection(1)
    frame.pm_text.SetValue("hi")
    frame.send()
    assert not sent and "server S1" in frame.host.notices[-1] and frame.pm_text.GetValue() == "hi"
    assert frame.voice_target()[0] is None


def test_a_kept_name_is_never_offered_for_a_new_chat(window: Any) -> None:
    frame, feed = window
    playernames.note("S1", [(4242, "Sara")])
    feed.note_names(shown((2001, "Kim")))
    for who in ("4242", "kim"):
        frame.new_chat.SetValue(who)
        frame.start_chat()
    assert sorted(frame.people.GetStrings()) == ["Kim", "Sara"]
    frame.fill_names()
    assert frame.names == ["Kim"]
    frame.new_chat.SetValue("Sara")
    frame.start_chat()                                    # typed all the same: not looked up in the file
    assert "isn't known" in frame.host.notices[-1]
