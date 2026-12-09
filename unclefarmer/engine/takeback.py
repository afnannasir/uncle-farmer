"""Our character was logged in from somewhere else: take it back.

The game lets an account in once: a login elsewhere puts ours out ("Account is logging in elsewhere,
you have been replaced offline."). Most of the time the other person didn't know the character was
farming, so the bot takes it back at once and the run goes on. The other person may insist, though -
and two logins putting each other out for ever help nobody: once the character was taken back
AT_ONCE times in a row without staying HELD seconds, the next tries are LATER seconds apart, for as
long as it takes (Stop, or the end of the farming day, ends it).

The agent gives the reason as the game's own number (`kicked`, agent 83), so it is the same in
every language. With an older agent nothing is known: a dropped connection, logged back in to as ever.

A login by another of our own games (a schedule opening another character of the account) is never
fought: the run whose character went ends there.

Some reasons no try brings back (REFUSED: a banned account, a game too old...): the run ends there,
and the game isn't opened again for it.
"""

from __future__ import annotations

from ..i18n import _

AGENT_KICKED = 83        # from here `kicked` tells why the server ended the connection
ELSEWHERE = -11          # the account was logged in somewhere else
TOO_OLD = -2             # the game's version: it updates itself as it starts
ILLEGAL_LOGIN = -4      # the server refused the sign-in without giving its policy
ILLEGAL_LOGIN_STATUS = "the server ended the login (reason -4)"  # autologinstatus, even if the socket is still open
BANNED = (-9, -12)       # the account itself: carrying the run on later is no use either
AT_ONCE = 3              # times in a row the character is taken back at once ...
LATER = 300.0            # ... then this many seconds before each next try
HELD = 600.0             # kept this long, a character taken again is a new story: at once again


def refused(code: int) -> str | None:
    """Why no login will work now, for the player, or None for a reason another try may get past."""
    if code in BANNED:
        return _("the account is banned or may not log in")
    if code in (-6, -7, -8):
        return _("the saved account was refused: log in to it by hand once")
    if code == TOO_OLD:
        return _("the game is too old: update Mist World")
    if code == -3:
        return _("the PC's clock is wrong: set it, then start again")
    if code == ILLEGAL_LOGIN:
        return _("Illegal login: the server refused this sign-in. Check the account in Mist World before retrying.")
    if code == -5:
        return _("the server refuses this PC")
    return None


class TakeBack:
    """How often the character was taken back, and when the next try may come."""

    def __init__(self) -> None:
        self.times = 0                        # taken back in a row without being kept
        self.took: float | None = None        # when it was last taken back
        self.due: float | None = None         # the next try, while waiting for it
        self.out = False                      # taken, and not back yet
        self.said = False                     # this time was told to the player

    def gone(self, now: float) -> None:
        """The character was found taken (asked at every try): how long it was kept is settled the
        first time, so the minutes spent waiting for it never count as kept."""
        if self.out:
            return
        self.out, self.said = True, False
        if self.took is not None and now - self.took >= HELD:
            self.times = 0

    def wait(self, now: float) -> float:
        """Seconds before the character may be taken back: 0 for at once."""
        if self.due is not None:
            if now < self.due:
                return self.due - now
            self.due = None                   # its time has come: this try goes ahead
            return 0.0
        if self.times < AT_ONCE:
            return 0.0
        self.due = now + LATER
        return LATER

    def kicked(self) -> bool:
        """Whether to tell the player of it: once each time the character goes, not at every try."""
        first, self.said = not self.said, True
        return first

    def done(self, now: float) -> None:
        """The character is back in the game, whatever the try that did it said of itself."""
        self.times += 1
        self.took, self.due, self.out = now, None, False
