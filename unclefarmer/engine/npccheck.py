"""Would the bot have found this NPC without its name? Noted each time it talks to one; nothing changes.

The bot finds an NPC by its name, and a name depends on the game's language pack: one English pack
shows "Shard Broker" where another shows the server's "Shard Marketplace". What doesn't depend on it
is where the NPC stands (the bot's data has the cell of every city NPC it uses) and the number of the
service its first menu belongs to (agent 85), so those are to come first one day and the name last.

Before anything is decided by them, they are checked against the name, on every talk of every run:

  place    the NPCs within SPOT steps of the cell the data gives: the one the bot talked to alone
           there, among others, not there while another one is, or nobody there
  menu     the menu that opened carries the number of the being the bot talked to, or another one's
  service  its number, and whether it is the one this kind of NPC has (SERVICES)

Only what the bot has read anyway is looked at: no key, no reading of the game, no request. The counts
stay on this PC, in profiles/_learned_npc_checks.json: NPCs, cells and numbers, no player, no character,
no word of a menu. What doesn't agree is also said in the day's log, once. Never raises.

The blind test (a developer's: UNCLEFARMER_NPCS_BLIND=1 in the environment, nothing in the app sets it)
does the choosing that way, with no name to fall back on: the NPC is the one at the cell, its first menu
must be its own and of the right service, and one that isn't is closed, nothing chosen in it, and the
next one there asked. The day's log says of each whether the name agrees.
"""

from __future__ import annotations

import atexit
import datetime
import math
import os
import threading
import time
from typing import Any, TYPE_CHECKING

from .. import applog, gameinstall, jsonio, knowledge, paths, settings
from ..errors import TESTING_ENV
from .botparts.base import NPC_HP, note_failure, snap_map

if TYPE_CHECKING:
    from .bot import Bot

FILE = "_learned_npc_checks.json"
FORMAT = 1
SPOT = 1.5                  # steps: an NPC that doesn't walk stands this close to its cell (0 in two surveyed cities)
KNOWN_SPOT = 10.0           # the data's entry for a place asked for: that name this close to it (DialogsMixin.NPC_SPOT)
SAVE_EVERY = 300.0          # seconds between saves while there is something new
OTHERS_MOST = 6             # names kept of who else stands there
KEYS_MOST = 12              # different values counted for one NPC (the cells a walker was found on)
PACK_EVERY = 60.0           # seconds a game's language pack (its lang.txt) is taken as read
ENTRIES_MOST = 2000         # NPCs kept

# The service number of the first menu, by the data's role: the same in both cities surveyed on
# 2026-12-02, and in the seven others on 2026-12-06. 13 is the general menu and 30 the buyers': shared by several kinds,
# the cell tells them. Not the priests: a class master in one city, bounties or missions in another (24, 53, 13).
SERVICES = {
    "storehouse": 21, "gang_entrance": 23, "market": 27, "bank": 29, "fish_buyer": 30, "herb_buyer": 30,
    "ore_buyer": 30, "shard_market": 31, "gem_craftsman": 37, "chef": 38, "forger": 40, "artificer": 41, "recycle": 42,
    "board": 64, "pet_trainer": 65, "airship": 13, "armor_merchant": 13, "blacksmith": 13, "grocer": 13,
    "instructor": 13, "jewelry_merchant": 13, "potions": 13, "traveling_merchant": 13, "weapon_merchant": 13,
}
# Of the data's storehouses, the one that isn't one: on the cell of the other, with a service of its own.
BY_ENTRY = {"soul storehouse": 26}

BLIND_ENV = "UNCLEFARMER_NPCS_BLIND"
# A kind that walks about its town, by the model only it has: the Traveling Merchant was 36 steps from its
# cell, and 398 in all four cities it was seen in (surveys of 2026-12-02 to 06). Other walkers (the
# villagers: Little Jack) share their model with many, and the bot has no business with them.
WALKS = {"traveling_merchant": 398}

ALONE, AMONG, OTHER, NOBODY, UNKNOWN = "alone", "among others", "another one", "nobody", "no known cell"
OWN, NOT_OWN, NOT_SAID = "its own", "another's", "not said"
FITS, DOESNT_FIT, UNLISTED = "as expected", "unexpected", "not listed"


def is_npc(e: dict[str, Any]) -> bool:
    """A town NPC or object, as the survey takes them; a town guard too, which the game counts with what
    stands on neither side (kind other, side 0, an NPC's HP; models 800 and 803 in all nine cities). Not a
    duck (a thousand HP, and it wanders), a player or a pet."""
    if int(e.get("id") or 0) >= 0:
        return False                        # a player, or a pet
    hp = e.get("maxhp") or e.get("hp")
    if hp is not None and 0 < hp < NPC_HP // 100:
        return False
    if "side" not in e:
        # the agent gives a side to every living being: without one it is a thing on the ground (an
        # item, an object); only a record of an older agent, which gives no kind, goes by its HP
        return "kind" not in e and hp in (None, NPC_HP)
    return e.get("kind") == "npc" or (e.get("kind") == "other" and e.get("side") == 0 and hp == NPC_HP)


def known(mid: int, name: str, at: tuple[float, float] | None) -> tuple[tuple[float, float] | None, str]:
    """(the cell, the role) the bot's data gives for the NPC asked for. at: the place it was asked for
    at; without one, two of a name on the map (the airship administrators) are no known cell."""
    want = name.strip().lower()
    npcs: list[dict[str, Any]] = knowledge.data().get("npcs", [])
    rows = [n for n in npcs if n.get("map") == mid and str(n.get("name") or "").strip().lower() == want]
    if at is not None:
        near = min(rows, key=lambda n: math.hypot(n["x"] - at[0], n["y"] - at[1]), default=None)
        if near is not None and math.hypot(near["x"] - at[0], near["y"] - at[1]) <= KNOWN_SPOT:
            return (near["x"], near["y"]), str(near.get("role") or "")
        return (at[0], at[1]), ""            # a ride's or a dungeon's own table
    if len(rows) == 1:
        return (rows[0]["x"], rows[0]["y"]), str(rows[0].get("role") or "")
    return None, ""


def standing(entities: list[dict[str, Any]], cell: tuple[float, float], role: str) -> list[dict[str, Any]]:
    """The NPCs that are where one of that kind is: at the cell, or for a kind that walks about the town
    (WALKS) anywhere in sight with its model."""
    model = WALKS.get(role)
    if model is not None:
        return [e for e in entities if is_npc(e) and e.get("model") == model]
    return [e for e in entities if is_npc(e) and math.hypot(e["x"] - cell[0], e["y"] - cell[1]) <= SPOT]


def by_place(entities: list[dict[str, Any]], cell: tuple[float, float] | None,
             npc: dict[str, Any], role: str = "") -> tuple[str, list[str]]:
    """(what choosing by the cell alone would have given, the names of who else stands there)."""
    if cell is None:
        return UNKNOWN, []
    there = standing(entities, cell, role)
    others = [str(e.get("name") or "?").strip() for e in there if e.get("id") != npc.get("id")]
    if len(others) == len(there):
        return (OTHER if others else NOBODY), others
    return (AMONG if others else ALONE), others


def service_of(name: str, role: str) -> int | None:
    """The service number its first menu should have, None when it isn't known for this kind."""
    return BY_ENTRY.get(name.strip().lower(), SERVICES.get(role))


_packs: dict[str, tuple[float, str]] = {}
_packs_lock = threading.Lock()


def pack(b: Bot) -> str:
    """The language pack of the game this bot plays in (its own folder's lang.txt), "" when unknown.
    Two games can run from two folders."""
    link = getattr(b, "a", None)
    folder = gameinstall.folder_of(getattr(link, "pid", None), str(settings.load_app().get("game_folder") or ""))
    if not folder:
        return ""
    now = time.monotonic()
    with _packs_lock:
        seen = _packs.get(folder)
        if seen is not None and now - seen[0] < PACK_EVERY:
            return seen[1]
    try:
        with open(os.path.join(folder, "language", "lang.txt"), "rb") as f:
            lang = f.read().decode("utf-8", "replace").strip().strip("\ufeff").strip().lower() or "english"
    except OSError:
        lang = "english"
    with _packs_lock:
        _packs[folder] = (now, lang)
    return lang


# ---------------------------------------------------------------- the blind test
def blind() -> bool:
    return os.environ.get(BLIND_ENV) == "1"


def in_data(mid: int, name: str) -> bool:
    """The bot's data has an NPC of that name on that map: the blind test goes by its cell. Anything else
    (a treasure chest, a survey's townsfolk the data lacks) is still found by its name."""
    want = name.strip().lower()
    npcs: list[dict[str, Any]] = knowledge.data().get("npcs", [])
    return any(n.get("map") == mid and str(n.get("name") or "").strip().lower() == want for n in npcs)


def without_name(b: Bot, snap: dict[str, Any], name: str, at: tuple[float, float] | None) -> dict[str, Any] | None:
    """The NPC at the cell the data gives for what was asked for, its name not looked at; not one whose
    menu was already the wrong one (refuse). Never raises: a failure is no NPC."""
    try:
        return _without_name(b, snap, name, at)
    except Exception as e:  # noqa: BLE001 - a test of a way to find NPCs must not end a run
        note_failure(b, "finding an NPC without its name", e)
        return None


def _without_name(b: Bot, snap: dict[str, Any], name: str, at: tuple[float, float] | None) -> dict[str, Any] | None:
    cell, role = known(int(snap_map(snap) or 0), name, at)
    if cell is None:
        return None
    refused: set[int] = b.__dict__.get("npcs_refused") or set()
    entities: list[dict[str, Any]] = snap.get("entities") or []
    there = [(math.hypot(e["x"] - cell[0], e["y"] - cell[1]), int(e["id"]), e)
             for e in standing(entities, cell, role) if int(e["id"]) not in refused]
    near = min(there, key=lambda t: t[:2], default=None)
    return near[2] if near else None


def confirmed(b: Bot, npc: dict[str, Any], name: str, at: tuple[float, float] | None, dialog: dict[str, Any]) -> bool:
    """The open menu is the one asked for, by its numbers alone. When it isn't, the NPC is not taken
    again for this talk. Either way the day's log says whether the name agrees. A failure is a no."""
    try:
        return _confirmed(b, npc, name, at, dialog)
    except Exception as e:  # noqa: BLE001 - see without_name
        note_failure(b, "checking an NPC's menu by its numbers", e)
        refuse(b, npc)
        return False


def refuse(b: Bot, npc: dict[str, Any]) -> None:
    """Not that NPC again in this talk."""
    b.__dict__.setdefault("npcs_refused", set()).add(int(npc.get("id") or 0))


def _confirmed(b: Bot, npc: dict[str, Any], name: str, at: tuple[float, float] | None, dialog: dict[str, Any]) -> bool:
    top: dict[str, Any] = dialog.get("top") or {}
    mid = int(b.__dict__.get("_snap_map_id") or 0)
    _cell, role = known(mid, name, at)
    wanted, service, whose = service_of(name, role), top.get("service"), top.get("npc")
    yes = whose in (None, 0, npc.get("id")) and (wanted is None or service == wanted)
    same = name.strip().lower() in {str(npc.get(k) or "").strip().lower() for k in ("name", "server_name")}
    applog.write("NPC blind test: %s on map %d: %s (service %s, wanted %s) %s: %s" % (
        name, mid, npc.get("name"), service, "any" if wanted is None else wanted, "taken" if yes else "left",
        "right" if yes == same else "WRONG"))
    if not yes:
        refuse(b, npc)
    return yes


def _add(dst: dict[str, Any], src: dict[str, Any]) -> None:
    """src's counts, lists and dates into dst."""
    for k, v in src.items():
        if jsonio.is_object(v):
            into = dst.setdefault(k, {})
            for name, n in v.items():
                if name in into or len(into) < KEYS_MOST:
                    into[name] = into.get(name, 0) + n
        elif jsonio.is_array(v):
            have: list[Any] = dst.setdefault(k, [])
            have += [x for x in v if x not in have][:max(0, OTHERS_MOST - len(have))]
        elif k == "talks":
            dst[k] = dst.get(k, 0) + v
        elif k != "first" or "first" not in dst:
            dst[k] = v


class Store:
    """The counts not yet in the file. Every game's bot thread adds to it."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.saving = threading.Lock()
        self.new: dict[str, dict[str, Any]] = {}
        self.saved_at = time.monotonic()
        self.told: set[tuple[str, str]] = set()

    def path(self) -> str:
        return os.path.join(paths.PROFILES, FILE)

    def add(self, key: str, row: dict[str, Any]) -> None:
        """Count it. When a save is due it is made on a thread of its own: a talk has a menu open, and
        whoever asked for it chooses in it next."""
        with self.lock:
            _add(self.new.setdefault(key, {}), row)
            due = time.monotonic() - self.saved_at >= SAVE_EVERY
            if due:
                self.saved_at = time.monotonic()
        if due:
            threading.Thread(target=self.save, daemon=True, name="unclefarmer-npc-checks").start()

    def tell(self, key: str, what: str, line: str) -> None:
        """One line in the day's log for a thing that doesn't agree, once per run of the app."""
        with self.lock:
            if (key, what) in self.told:
                return
            self.told.add((key, what))
        applog.write(line)

    def _file(self) -> dict[str, Any] | None:
        """The file's table; None when it can't be read just now, or is a newer bot's."""
        path = self.path()
        try:
            got = jsonio.read(path, None)
        except OSError:
            return None
        except ValueError:
            return {} if jsonio.copy_aside(path) is not None else None
        if got is None:
            return {}
        if not jsonio.is_object(got) or got.get("format") != FORMAT or not jsonio.is_object(got.get("npcs")):
            if jsonio.is_object(got) and isinstance(got.get("format"), int) and got["format"] > FORMAT:
                return None
            return {} if jsonio.copy_aside(path) is not None else None
        return got["npcs"]

    def save(self) -> None:
        """Add what is new to the file. A save that fails keeps it for the next one."""
        with self.saving:
            self.saved_at = time.monotonic()
            with self.lock:
                pending, self.new = self.new, {}
            if not pending:
                return
            try:
                written = self._write(pending)
            except Exception:  # noqa: BLE001 - the counts wait for the next save
                written = False
            if not written:
                with self.lock:
                    later, self.new = self.new, pending
                    for key, row in later.items():
                        _add(self.new.setdefault(key, {}), row)

    def _write(self, pending: dict[str, dict[str, Any]]) -> bool:
        table = self._file()
        if table is None:
            return False
        for key, row in pending.items():
            old = table.get(key)
            if old is None and len(table) >= ENTRIES_MOST:
                continue
            try:
                _add(table.setdefault(key, {}), row)
            except (AttributeError, TypeError):      # edited by hand: that one begins again
                table[key] = row
        try:
            jsonio.save(self.path(), {
                "format": FORMAT,
                "about": "How Uncle Farmer would have found each NPC it talked to without its name: its cell, its model and "
                         "its menu's service number. No player, no character, no menu text. Nothing is sent.",
                "updated": datetime.date.today().isoformat(), "npcs": table}, indent=1, sort_keys=True)
        except (OSError, TypeError):
            return False
        return True


store = Store()


def _count(value: object) -> dict[str, int]:
    return {} if value in (None, "") else {str(value): 1}


def note(b: Bot, npc: dict[str, Any], name: str, at: tuple[float, float] | None, dialog: dict[str, Any]) -> None:
    """The bot has talked to npc, found by that name (at that place), and its menu is open."""
    try:
        _note(b, npc, name, at, dialog)
    except Exception as e:  # noqa: BLE001 - a check must never cost a talk
        note_failure(b, "checking an NPC's place and menu", e)


def _note(b: Bot, npc: dict[str, Any], name: str, at: tuple[float, float] | None, dialog: dict[str, Any]) -> None:
    here: dict[str, Any] = b.__dict__
    mid = int(here.get("_snap_map_id") or 0)
    entities: list[dict[str, Any]] = here.get("_snap_seen") or []
    if not mid or not entities or int(npc.get("id") or 0) >= 0:
        return                                # nothing read to check against
    cell, role = known(mid, name, at)
    if not role and not is_npc(npc):
        return                                # a treasure chest, which stands anywhere
    stands = (int(round(npc["x"])), int(round(npc["y"])))
    place, others = by_place(entities, cell, npc, role)
    top: dict[str, Any] = dialog.get("top") or {}
    whose, service = top.get("npc"), top.get("service")
    menu = NOT_SAID if not whose else OWN if whose == npc["id"] else NOT_OWN
    wanted = service_of(name, role)
    fits = UNLISTED if wanted is None or service is None else FITS if service == wanted else DOESNT_FIT
    x, y = (int(round(cell[0])), int(round(cell[1]))) if cell else stands
    key = "%d|%s|%d,%d" % (mid, name.strip(), x, y)
    today = datetime.date.today().isoformat()
    row: dict[str, Any] = {
        "talks": 1, "place": {place: 1}, "menu": {menu: 1}, "fits": {fits: 1}, "cells": {"%d,%d" % stands: 1},
        "service": _count(service), "model": _count(npc.get("model")), "packs": _count(pack(b)),
        "servers": _count(settings.profile_server(str(here.get("profile_key") or ""))),
        "others": others[:OTHERS_MOST], "first": today, "last": today}
    if role:
        row["role"] = role
    if npc.get("server_name"):
        row["sent"] = npc["server_name"]
    store.add(key, row)
    if place in (OTHER, NOBODY):
        store.tell(key, place, "NPC check: %s stands at %d,%d on map %d, not at its cell %d,%d (%s there%s)" % (
            name, *stands, mid, x, y, place, ": " + ", ".join(others) if others else ""))
    if menu == NOT_OWN:
        store.tell(key, menu, "NPC check: the menu of %s on map %d says it is another's (%s, not %s)" % (name, mid, whose, npc["id"]))
    if fits == DOESNT_FIT:
        store.tell(key, fits, "NPC check: %s (%s) on map %d answers with service %s, not %s" % (
            name, role, mid, service, wanted))


def _at_exit() -> None:
    if os.environ.get(TESTING_ENV):
        return
    try:
        store.save()
    except Exception:  # noqa: BLE001 - closing the app never fails over this
        pass


atexit.register(_at_exit)
