"""No window leaves a timer running once it is gone. A wx.Timer is not a part of the window that owns it: it
lives as long as the Python object holding it, which can outlast the window, and a tick delivered to a
window already freed corrupts memory. The program (or a test worker) then dies later, somewhere else."""

from __future__ import annotations

from typing import Any

import pytest

pytest.importorskip("wx")

import wx  # noqa: E402
from alt_letters import built, windows  # noqa: E402


@pytest.fixture
def made(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """The timers made since the list was last cleared."""
    timers: list[Any] = []

    class Watched(wx.Timer):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            timers.append(self)
    monkeypatch.setattr(wx, "Timer", Watched)
    return timers


def gone(window: Any, timers: list[Any]) -> int:
    """Destroy window and say how many of timers still run. They are stopped whatever the answer: a failure
    here must not leave one behind for a later test to die of."""
    window.Destroy()
    wx.GetApp().Yield(True)
    running = [timer for timer in timers if timer.IsRunning()]
    for timer in running:
        timer.Stop()
    return len(running)


def test_no_window_leaves_a_timer_running_once_it_is_destroyed(made: list[Any]) -> None:
    app = wx.GetApp() or wx.App(False)
    top = wx.Frame(None)
    timed: list[str] = []
    left: list[str] = []
    try:
        for name, make in windows(top).items():
            made.clear()
            window = built(make)
            timers = list(made)
            if timers:
                timed.append(name)
            if gone(window, timers):
                left.append("%s, by its own Destroy()" % name)
        for name in timed:                    # and taken down by their parent, which sends no close event either
            parent = wx.Frame(None)
            made.clear()
            built(windows(parent)[name])
            if gone(parent, list(made)):
                left.append("%s, with its parent" % name)
    finally:
        top.Destroy()
        app.Yield(True)
    assert {"market", "results"} <= set(timed)         # the watch does see the windows' timers
    assert not left, "a timer still runs after its window went: %s" % "; ".join(left)


def test_a_part_of_a_window_going_leaves_its_timers_running(made: list[Any]) -> None:
    """A part's destroy event reaches the window's handlers too."""
    app = wx.GetApp() or wx.App(False)
    top = wx.Frame(None)
    checked: set[str] = set()
    stopped: list[str] = []
    try:
        for name, make in windows(top).items():
            made.clear()
            window = built(make)
            running = [timer for timer in made if timer.IsRunning()]
            if running:
                checked.add(name)
                wx.Panel(window).Destroy()
                app.Yield(True)
                if not all(timer.IsRunning() for timer in running):
                    stopped.append(name)
            gone(window, running)
    finally:
        top.Destroy()
        app.Yield(True)
    assert {"carry on", "filter manager", "market", "results"} <= checked
    assert not stopped, "a timer stopped with a part of its window: %s" % "; ".join(stopped)
