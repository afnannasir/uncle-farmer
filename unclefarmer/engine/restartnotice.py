"""The words of the server's announcements: when does the restart they tell of come?

As the game had them (2026): "We will reboot the server for maintenance at 6:00 am on November 25,
Coordinated Universal Time.", and once "We will be conducting temporary maintenance on our server
network at 16:20 ...", with no date, 19 minutes before. Other ways of writing a date are read too, but
nothing is guessed: a date or a time zone that isn't understood gives no time at all, since a restart
said for the wrong day is worse than none (the server is waited for without an announcement too).

English only: the game gives the announcements in English, and turns its own words ("issued at") back
into English for the bot in another language. Month names are written out here, not taken from the
calendar module: those follow the language of Uncle Farmer's window.
"""

from __future__ import annotations

import datetime as dt
import re

_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_MONTH = (r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|"
          r"oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)")

ABOUT = re.compile(r"\b(re-?boot|re-?start|maintenance|shut(?:ting)?[ -]?down)", re.I)
SERVER = re.compile(r"\b(servers?|maintenance)\b", re.I)
COMING = re.compile(r"\b(will|going to|about to|schedul|plan(?:s|ned)?\b|conducting|postponed|moved|rescheduled)", re.I)
OVER = re.compile(r"\b(apolog|sorry|compensat|completed|finished|unexpected|cancel)", re.I)
CANCELLED = re.compile(r"\bcancel", re.I)
# "is about to shut down", "will be restarted now", "is now restarting", "is shutting down." - a cut to come at
# once; never one done ("has now restarted", "is now restarted") nor one with more to say ("restarting soon",
# "shutting down for maintenance tomorrow")
_GOES = r"(?:shut(?:ting)?[ -]?down|re-?(?:boot|start)(?:ing)?)"
_NOW = re.compile(r"\bservers?\b.*\b(?:"
                  r"about to\s+(?:be\s+)?%s\b|"
                  r"(?:will\s+)?(?:be\s+)?(?:shut[ -]?down|re-?(?:boot|start)(?:ed)?)\s+now\b|"
                  r"is\s+now\s+(?:shutting[ -]?down|re-?(?:booting|starting))\b|"
                  r"is\s+(?:shutting[ -]?down|re-?(?:booting|starting))(?:\s+now)?\s*[.!]*\s*$)" % _GOES, re.I)
MOVED = re.compile(r"\b(postponed|moved|rescheduled|changed)\b.*\bto\b", re.I)

_TIME = re.compile(r"(?<![\d:])(\d{1,2}):(\d{2})(?::\d{2})?(?![\d:])\s*(am|pm)?\b|(?<![\d:])(\d{1,2})\s*(am|pm)\b", re.I)
_DATE = re.compile(r"\b%s\s+(\d{1,2})(?:st|nd|rd|th)?\b(?![:\d])(?:\s*,?\s*(20\d{2})\b)?|"
                   r"(?<![\d:])(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?%s\b(?:\s*,?\s*(20\d{2})\b)?" % (_MONTH, _MONTH), re.I)
_TOMORROW = re.compile(r"\btomorrow\b", re.I)
_SOME_DAY = re.compile(r"\b(mon|tues|wednes|thurs|fri|satur|sun)day\b|\bnext\b|(?<![\d:])\d{1,4}[/.-]\d{1,2}\b", re.I)
_OFFSET = re.compile(r"\b(?:UTC|GMT)\s*([+-])\s*(\d{1,2})(?::?(\d{2}))?\b")
_OTHER_ZONE = re.compile(r"\b([ECMP][SD]?T|CES?T|BST|JST|KST|IST|MSK)\b|(?i:\b(beijing|china|tokyo|local|server)\s+(standard\s+)?time\b)")
_ISSUED = re.compile(r"issued at\s+([A-Za-z]{3})[a-z]*\.?\s+(\d{1,2}),\s*(\d{1,2}):(\d{2}):(\d{2}),\s*(\d{4})", re.I)
FAR = 45 * 86400.0          # an announcement this long before isn't one: a date gone by, read as next year's


def month(name: str) -> int | None:
    short = name.lower()[:3]
    return _MONTHS.index(short) + 1 if short in _MONTHS else None


def issued_at(line: str) -> float | None:
    """When "issued at Nov 24, 06:08:31, 2026" was, in UTC: the server's own text, the same for every
    player (the ones after a restart come minutes after it in UTC)."""
    m = _ISSUED.search(line)
    number = month(m.group(1)) if m else None
    if m is None or number is None:
        return None
    try:
        return dt.datetime(int(m.group(6)), number, int(m.group(2)), int(m.group(3)), int(m.group(4)), int(m.group(5)),
                           tzinfo=dt.timezone.utc).timestamp()
    except ValueError:
        return None


def _sentences(text: str) -> list[str]:
    """The text a sentence at a time, the dots of "a.m." and "Nov." not taken for a sentence's end."""
    flat = " ".join(text.split())
    flat = re.sub(r"\b([ap])\.\s?m\b\.?", r"\1m", flat, flags=re.I)
    flat = re.sub(r"\b(jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec)\.(?=[\s,])", r"\1", flat, flags=re.I)
    return re.split(r"(?<=[.!?])\s+", flat)


def restart_in(text: str, issued: float, near: float | None = None) -> float | None:
    """When the restart this announcement tells of comes, None when it tells of none, or of one whose
    time isn't understood. An hour with no date is the first one after the announcement - and none at
    all when that is more than `near` seconds after it (a line of the chat read after the hour it
    gives would otherwise tell of the next day's); a date with no year, the first one from the day
    before it."""
    for sentence in _sentences(text):
        if ABOUT.search(sentence) and COMING.search(sentence) and not OVER.search(sentence):
            at = _moment(sentence, issued, near)
            if at is not None:
                return at
    return None


def shutting_down(text: str) -> bool:
    """Does it say that the server goes down now? The game's last line, seconds before it does (2026-12-11:
    "The server is about to shut down", 6 s before the cut). A sentence giving an hour is restart_in's."""
    return any(_NOW.search(s) and not OVER.search(s) and not _TIME.search(s) for s in _sentences(text))


def cancels(text: str) -> bool:
    """Does it say that a restart announced before won't come?"""
    return any(ABOUT.search(s) and CANCELLED.search(s) for s in _sentences(text))


def unclear(text: str) -> bool:
    """With no time found in it: is this about a restart to come all the same (for the log)?"""
    return any(ABOUT.search(s) and SERVER.search(s) for s in _sentences(text)) and not OVER.search(text)


def _moment(sentence: str, issued: float, near: float | None = None) -> float | None:
    times, dates = list(_TIME.finditer(sentence)), list(_DATE.finditer(sentence))
    offset = _offset(sentence)
    if not times or offset is None:
        return None
    which = -1 if MOVED.search(sentence) else 0          # "moved from 6:00 am to 9:00 am"
    clock = _clock(times[which])
    if clock is None:
        return None
    zone = dt.timezone(offset)
    then = dt.datetime.fromtimestamp(issued, zone)
    try:
        if dates:
            at = _on_day(dates[which], clock, then, zone)
        elif _SOME_DAY.search(sentence):
            return None                                  # a day is given, in words not read here
        else:
            at = then.replace(hour=clock[0], minute=clock[1], second=0, microsecond=0)
            if _TOMORROW.search(sentence) or at <= then:
                at += dt.timedelta(days=1)
            if near is not None and (at - then).total_seconds() > near:
                return None
    except ValueError:
        return None
    return at.timestamp() if at is not None and at.timestamp() - issued <= FAR else None


def _offset(sentence: str) -> dt.timedelta | None:
    """The time zone given, UTC when none is; None for one not understood."""
    m = _OFFSET.search(sentence)
    if m is not None:
        shift = dt.timedelta(hours=int(m.group(2)), minutes=int(m.group(3) or 0))
        return (shift if m.group(1) == "+" else -shift) if shift < dt.timedelta(hours=15) else None
    return None if _OTHER_ZONE.search(sentence) else dt.timedelta(0)


def _clock(m: re.Match[str]) -> tuple[int, int] | None:
    hour, minute = int(m.group(1) or m.group(4)), int(m.group(2) or 0)
    half = (m.group(3) or m.group(5) or "").lower()
    if half:
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + (12 if half == "pm" else 0)
    return (hour, minute) if hour < 24 and minute < 60 else None


def _on_day(m: re.Match[str], clock: tuple[int, int], then: dt.datetime, zone: dt.timezone) -> dt.datetime | None:
    number = month(m.group(1) or m.group(5))
    day, year = int(m.group(2) or m.group(4)), m.group(3) or m.group(6)
    if number is None:
        return None
    at = dt.datetime(int(year or then.year), number, day, clock[0], clock[1], tzinfo=zone)
    if year is None and at < then - dt.timedelta(days=1):
        at = at.replace(year=at.year + 1)                # issued in December for January
    return at
