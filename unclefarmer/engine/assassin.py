"""The Assassin's way of fighting, from the game's skill and talent texts and a player's logs.

Kidney Strike and Leap Gouge ("Increase 100% Critical Hit for 10 seconds", 30 s cooldown shared)
and Piercing Shriek (+50% critical hit for every ally, the Assassin too, 2 minutes, 20 combos)
multiply the character's own critical hit stat: they never make every hit critical (that would
let Relentless Slash, which "recover[s] 8 combos on critical hits", loop for ever). An Assassin's
log bore it out: 41-42% critical hits on every day before, 50% the day the bot opened 288 such
windows, and Relentless Slash crit 49% of the time inside them.

So Relentless Slash is never free: at half the hits critical it costs about 4 combos for some
35,000 (its +30% a cast builds up), the best use of a combo; Rapid Sting costs 8 for about 42,500,
with its own 6 s cooldown, so it goes whenever it is up with its 8 (RAPID_KEEP): combos come back by
themselves, about one a second (measured in game), and a full bar wastes them; Blade
Fury Dance hit 110,000-280,000 a cast on a pack; Fan of Knives costs no combos at all.

The order (pick), after the player's own "whenever ready" skills:
  1. Kidney Strike with at least 8 combos to spend while its critical hits last, unless the target
     dies before it pays and no other monster is there to take the rest;
  2. a long fight: Puncture and Slit Throat when they are not on the target;
  3. three or more monsters round us: Blade Fury Dance; two or more in its arc: Fan of Knives;
  4. Rapid Sting when it is up and RAPID_KEEP combos are there (its own 8), or
     with no T-key reading;
  5. Relentless Slash, else Rapid Sting.
Then the usual picker (Blade Strike).

Combos are saved for Shriek only for HOLD_MOST seconds in a row: if the bar never gets to 20 (a
smaller bar, combos that go with each monster - nothing in the texts says how they come), the bot
spends for HOLD_REST seconds and then tries again, instead of pressing Blade Strike for ever. A full
bar is always spent.

Leap Gouge opens the fight from 15-20 yards when nothing is hitting us (a hit breaks a channel) and
there are combos for its critical hits; nearer, walking up and Kidney Strike do as well (the same
cooldown). Shadow Steps (+50% speed) starts a walk to a monster more than 12 yards off (fighting.py).

Every cast goes to the field log with its critical hits and the combos before it (combat.py), so a
player's log can settle what is still guessed. A level 89 Assassin's night (2026-12-09) settled two: the +30%
of Relentless Slash lasts under 5 s (RELENTLESS_KEEP), and combos come back by themselves, about one a
second. Still open: how much a Rapid Sting with fewer than 8 combos hits."""

from __future__ import annotations

from collections.abc import Collection
from typing import TYPE_CHECKING, Any, Protocol

from ..i18n import _

if TYPE_CHECKING:
    from .combat import SkillBook

Skill = dict[str, Any]


class View(Protocol):
    """What a pick sees (combat._PickView)."""

    skills: list[Skill]
    target: dict[str, Any]
    big: bool
    pack: int

    def in_range(self, s: Skill) -> bool: ...
    def running(self, s: Skill) -> bool: ...
    def area_hits(self, s: Skill) -> int: ...


ASSASSIN = "Assassin"
KIDNEY = "Kidney Strike"
LEAP_GOUGE = "Leap Gouge"
RELENTLESS = "Relentless Slash"
RAPID = "Rapid Sting"
SHRIEK = "Piercing Shriek"
FURY = "Blade Fury Dance"
KNIVES = "Fan of Knives"
PUNCTURE = "Puncture"
SLIT = "Slit Throat"
DETERMINATION = "Assassin's Determination"   # "Increase Maximum Combo by 2"
SEAL_FATE = "Seal Fate"                      # "each critical hit gives you 1 additional combo"

CRIT_WINDOW = 10.0       # seconds of doubled critical hit after Kidney Strike or Leap Gouge
RELENTLESS_KEEP = 4.0    # seconds Relentless Slash's +30% waits for the next one: measured, a normal hit 5 s or more after
                         # the last one did ~20,000 as a first one, under 5 s ~26,400 (a level 89's night, 2026-12-09)
RELENTLESS_MOST = 4      # "stacks 4 times at max"
COMBO_MOST = 20          # the combo bar (22 with Assassin's Determination)
KIDNEY_COMBOS = 8        # combos at hand for a critical window to be worth opening
KIDNEY_HP = 25           # % HP under which a lone monster dies before the window pays
KNIVES_HITS = 2          # monsters in Fan of Knives' arc for it to beat a single hit
FURY_HITS = 3            # monsters round us for Blade Fury Dance (110,000-280,000 a cast on a pack)
RAPID_KEEP = 8           # combos for Rapid Sting when it is up: its own 8. Combos come back by themselves
                         # (~1 a second, measured) and the bar was full in a quarter of a night's readings:
                         # keeping 8 more for Relentless Slash only lost them
HOLD_MOST = 20.0         # seconds in a row combos are saved for Piercing Shriek...
HOLD_REST = 20.0         # ... then spent this long before saving again
LEAP_FROM = 15.0         # yards: nearer, walking up and Kidney Strike open the same critical hits
SPEED_FROM = 12.0        # yards: a walk to a monster this far starts with Shadow Steps


class Play:
    """One Assassin's fight state: the critical window, Relentless Slash's streak, combos kept."""

    def __init__(self, book: SkillBook, talents: Collection[str]) -> None:
        self.book = book
        self.most = COMBO_MOST + (2 if DETERMINATION in talents else 0)
        self.seal_fate = SEAL_FATE in talents
        self.crit_until = 0.0
        self.streak = 0
        self.streak_at = -1e9
        self.hold_since: float | None = None   # when the saving for Shriek began (None: not saving)
        self.spend_until = 0.0                 # saved too long: spend until then
        self.told: set[str] = set()            # lines said once a run

    # ---------------------------------------------------------------- what the game told us
    def cast(self, name: str, t: float, crit: bool) -> None:
        """One of our casts, confirmed by the game (t: when)."""
        if name in (KIDNEY, LEAP_GOUGE):
            self.crit_until = t + CRIT_WINDOW
            if "window" not in self.told:
                self.tell("window", _("{skill}: critical hits doubled for {seconds} s", skill=name,
                                      seconds=int(CRIT_WINDOW)))
        if name == RELENTLESS:
            self.streak = min(RELENTLESS_MOST, self.streaking(t) + 1)
            self.streak_at = t
        if name == SHRIEK:
            self.hold_since = None

    def combos_after(self, name: str, crit: bool, spent: int) -> int:
        """What a confirmed cast did to our combos: -spent, unless Relentless Slash crit (its 8
        come back), plus Seal Fate's one for a critical hit."""
        delta = 0 if (name == RELENTLESS and crit) else -spent
        return delta + (1 if crit and self.seal_fate else 0)

    def in_window(self, now: float) -> bool:
        return now < self.crit_until

    def streaking(self, now: float) -> int:
        """Relentless Slash's stacks still waiting for the next one."""
        return self.streak if now - self.streak_at <= RELENTLESS_KEEP else 0

    def window_pays(self, now: float) -> bool:
        """There are combos to spend in a critical window opened now (Kidney Strike, Leap Gouge).
        Without the T key: yes; with it but no fresh reading yet (a fight's start): not yet."""
        points = self.book.points(now)
        if points is None:
            return not self.book.b.p.get("points_key")
        return points >= KIDNEY_COMBOS

    # ---------------------------------------------------------------- combos kept for Shriek
    def shriek(self) -> Skill | None:
        """Piercing Shriek on our keys, when the bot may keep it up."""
        b = self.book.b
        if not b.p.get("use_buffs", True):
            return None
        if getattr(b, "following", None) and not getattr(b, "follow_buffs", False):
            return None              # following someone: buffs wait for their word (buff_now)
        x = self.book.skill(SHRIEK)
        return x if x is not None and self.book.allowed(x) else None

    def shriek_up(self, now: float) -> bool:
        x = self.book.skill(SHRIEK)
        return x is not None and now - self.book.used.get(SHRIEK, -1e9) < (self.book.duration(x) or 120.0) - 3

    def keeping(self, now: float) -> bool:
        """Combos are being saved for Piercing Shriek: it is on our keys, it isn't up, and the game
        hasn't just turned it down; not with a full bar, not for more than HOLD_MOST seconds in a
        row. Only with a fresh T-key reading (without one nothing is kept)."""
        points = self.book.points(now)
        if self.shriek() is None or points is None or self.shriek_up(now) or points >= self.most:
            self.hold_since = None
            return False
        sb = self.book
        tried = sb.buff_tried.get(SHRIEK, -1e9)
        from .combat import BUFF_RETRY
        if tried > sb.used.get(SHRIEK, -1e9) + 0.5 and now - tried < BUFF_RETRY:
            return False             # pressed and not cast (too few combos after all): spend meanwhile
        if now < self.spend_until:
            return False
        if self.hold_since is None:
            self.hold_since = now
        elif now - self.hold_since > HOLD_MOST:
            self.hold_since, self.spend_until = None, now + HOLD_REST
            return False
        return True

    def holds(self, x: Skill, now: float) -> bool:
        """This combo spender waits: the combos go to Piercing Shriek first. Relentless Slash too:
        no window makes every hit critical, so it costs combos there as anywhere."""
        if x["name"] == SHRIEK or not x.get("combo_cost"):
            return False
        return self.keeping(now)

    # ---------------------------------------------------------------- choosing
    def pick(self, v: View, now: float) -> Skill | None:
        """The skill the Assassin's order wants now, from v.skills (ready, affordable, allowed), or None."""
        have = {s["name"]: s for s in v.skills if v.in_range(s)}
        kidney = have.get(KIDNEY)
        if kidney is not None and not self.in_window(now) and self.window_pays(now) and self._lasts(v):
            return kidney
        if v.big:
            for name in (PUNCTURE, SLIT):
                if name in have and not v.running(have[name]):
                    return have[name]
        fury = have.get(FURY)
        if fury is not None and v.area_hits(fury) >= FURY_HITS:
            return fury
        knives = have.get(KNIVES)
        if knives is not None and v.area_hits(knives) >= KNIVES_HITS:
            return knives
        rapid = have.get(RAPID)
        if rapid is not None and RELENTLESS in have:
            points = self.book.points(now)
            if points is None or points >= RAPID_KEEP:
                return rapid
        return have.get(RELENTLESS) or rapid

    @staticmethod
    def _lasts(v: View) -> bool:
        """A window opened on this target pays: it lasts long enough, or another monster is there
        to take the rest of the window (it is on us, not on the monster)."""
        t = v.target
        most = t.get("maxhp") or t.get("hp") or 0
        return v.big or v.pack > 1 or not most or 100.0 * (t.get("hp") or 0) / most >= KIDNEY_HP

    def tell(self, what: str, line: str) -> None:
        """A line for the log, once a run."""
        if what in self.told:
            return
        self.told.add(what)
        self.book.b.log(line)
