"""A pretend Giant Rock City for the arnebia transfer (engine/transfer.py): the Weapon Merchant, the
Forger, the Soul Storehouse and the Blacksmith answer exactly as the menus read in the game
(reponses 2026-11-28): every entry carries its command, a choice goes by `choose <row> <col> <sig>`,
a purchase says nothing, a failed try says nothing, the Soul Storehouse's take out lists the
account's own pieces too, under storage numbers that aren't bag uids. The Gem Craftsman and the
Shard Broker are the bot's own tested code: the tests stand them in (crystals made, broken, shards
bought and sold, by the numbers read in the game)."""

from __future__ import annotations

import zlib
from collections.abc import Callable
from typing import Any, cast

PAYER = "Hero\x1fS1\x1f100"
MAIN = "Bob\x1fS1\x1f200"
SCEPTER = 8318            # Ivy Scepter, level 15, 10 000, priest and witcher
BONES = 8400              # Scepter of Bones, level 30, 20 000, witcher
NAMES = {SCEPTER: "Ivy Scepter", BONES: "Scepter of Bones", 8317: "Ivy Staff"}
PRICES = {SCEPTER: 10000, BONES: 20000, 8317: 10000}
LEVELS = {SCEPTER: 15, BONES: 30, 8317: 15}


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def time(self) -> float:
        return self.now

    def wait(self, event: Any, seconds: float) -> bool:
        self.now += seconds
        return False


class World:
    """The city's menus and the character's bag, purse and equipment."""

    def __init__(self, arnebia: int = 1_000_000) -> None:
        self.bag: dict[str, int] = {"Arnebia": arnebia}
        self.gear: dict[int, dict[str, Any]] = {}          # bag uid -> {type, p, n}
        self.soul: dict[int, tuple[str, dict[str, Any]]] = {
            322907: ("Great Bronze Belt;common ; bound", {"type": 8441, "p": 6}),       # the player's own
            337641: ("Great Ivy Scepter;common ; bound", {"type": SCEPTER, "p": 6}),     # same name: theirs
        }
        self.screen: tuple[Any, ...] | None = None
        self.said: list[tuple[int, str]] = []
        self.ms = 1
        self.next_uid = 16744700
        self.next_number = 717150
        self.odds: list[bool] = []                         # the next tries' outcomes (True: success)
        self.limit: int | None = None                      # purchases before "Repeated purchases too many"
        self.purchases = 0
        self.overweight_after: int | None = None           # pieces the bag takes before "overweight"
        self.capacity: int | None = None                   # places in the Soul Storehouse (30 in the game)
        self.class_ok = True
        self.runes_ticked = False
        self.chosen: list[tuple[int, ...]] = []            # every command chosen, in order
        self.recycled: list[int] = []
        self.broke: list[int] = []

    # ---- what the agent reads
    def say(self, text: str) -> None:
        self.ms += 10
        self.said.append((self.ms, text))

    def equipment(self) -> list[dict[str, Any]]:
        return [{"uid": u, "type": r["type"], "name": NAMES.get(r["type"], "piece"), "p": r["p"], "n": r["n"],
                 "equipped": 0, "o": 1} for u, r in self.gear.items()]

    def top(self) -> dict[str, Any] | None:
        s = self.screen
        if s is None:
            return None
        build = getattr(self, "_rows_" + str(s[0]), None)
        rows: list[list[dict[str, Any]]] = build(s) if build is not None else []
        if not rows:
            return None
        sig = zlib.crc32(repr((s, rows)).encode()) & 0x7FFFFFFF
        return {"rows": rows, "row": 0, "col": 0, "sig": sig}

    # one builder per screen: the rows as the agent's `dialog` reads them
    @staticmethod
    def _confirm() -> list[list[dict[str, Any]]]:
        return [[{"options": ["Are you sure?"], "flags": 0}], [{"options": ["Confirm"], "cmd": [-1], "flags": 1024}],
                [{"options": ["cancel"], "cmd": [-2], "flags": 1024}]]

    def _rows_merchant(self, s: tuple[Any, ...]) -> list[list[dict[str, Any]]]:
        return [[{"options": ["Purchase"], "cmd": [1], "flags": 264}], [{"options": ["Recycle"], "cmd": [2], "flags": 8}]]

    def _rows_buy_list(self, s: tuple[Any, ...]) -> list[list[dict[str, Any]]]:
        return [[{"options": [NAMES[t], "unit price %d arnebia" % PRICES[t], "Durability 10.0",
                              "strengthen magic attack; available for priest ,witcher ; level %d; weight 60" % LEVELS[t]],
                  "cmd": [1, t], "flags": 10, "f": "Are you sure you want to buy this equipment?"}]
                for t in (8317, SCEPTER, BONES)]

    def _rows_buy_confirm(self, s: tuple[Any, ...]) -> list[list[dict[str, Any]]]:
        return self._confirm()

    _rows_recycle_confirm = _rows_buy_confirm

    def _rows_recycle_list(self, s: tuple[Any, ...]) -> list[list[dict[str, Any]]]:
        return [[{"options": [" %s;common " % NAMES.get(r["type"], "piece"), "recycling price 500 arnebia"],
                  "cmd": [1, u], "flags": 14}] for u, r in self.gear.items()]

    def _rows_forger(self, s: tuple[Any, ...]) -> list[list[dict[str, Any]]]:
        return [[{"options": ["enhance equipment"], "cmd": [1], "flags": 12}],
                [{"options": ["smelt equipment"], "cmd": [8], "flags": 12}]]

    def _rows_forge_list(self, s: tuple[Any, ...]) -> list[list[dict[str, Any]]]:
        return [[{"options": [" %s;common " % NAMES.get(r["type"], "piece"), "enhancement level: %d" % r["p"]],
                  "cmd": [2, u, 0, 0], "flags": 8}] for u, r in self.gear.items()]

    def _rows_forge_page(self, s: tuple[Any, ...]) -> list[list[dict[str, Any]]]:
        u = int(s[1])
        r = self.gear[u]
        lv = 1 if LEVELS[r["type"]] < 30 else 2
        fee = 800 if lv == 1 else 3200
        return [[{"raw": "forging %s; from %d to %d requires 1 Level %d Weapon Enhance Crystal; costs %d arnebia"
                  % (NAMES[r["type"]], r["p"], r["p"] + 1, lv, fee), "flags": 0}],
                [{"options": ["90.0% success rate"], "flags": 0}],
                [{"options": ["Use 1 Weapon Enhance Boost Rune; increase success rate by 5%; "
                              + ("selected" if self.runes_ticked else "not selected")], "cmd": [2, 1], "flags": 264}],
                [{"options": ["start forging "], "cmd": [3, u, fee, 0, 0], "flags": 12}]]

    def _rows_soul(self, s: tuple[Any, ...]) -> list[list[dict[str, Any]]]:
        return [[{"options": ["Welcome, the soul storage can only store soul-bound equipment"], "flags": 0}],
                [{"options": ["take out"], "cmd": [1], "flags": 8}],
                [{"options": ["deposit equipment"], "cmd": [2], "flags": 8}],
                [{"options": ["deposit fusion beast"], "cmd": [3], "flags": 8}]]

    def _rows_soul_take(self, s: tuple[Any, ...]) -> list[list[dict[str, Any]]]:
        return [[{"options": [words], "cmd": [1, n], "flags": 12}] for n, (words, _r) in self.soul.items()]

    def _rows_soul_deposit(self, s: tuple[Any, ...]) -> list[list[dict[str, Any]]]:
        return [[{"options": ["Refined  %s; common  (bound) " % NAMES.get(r["type"], "piece")], "cmd": [2, u], "flags": 12}]
                for u, r in self.gear.items() if r["n"]]

    def _rows_smith(self, s: tuple[Any, ...]) -> list[list[dict[str, Any]]]:
        return [[{"options": ["Repair equipment"], "cmd": [1], "flags": 264}],
                [{"options": ["Craft Equipment"], "cmd": [2], "flags": 264}],
                [{"options": ["Breakdown Equipment"], "cmd": [3], "flags": 264}]]

    def _rows_smith_list(self, s: tuple[Any, ...]) -> list[list[dict[str, Any]]]:
        return [[{"options": [" %s;common " % NAMES.get(r["type"], "piece"),
                              "enhance Level %d; decomposed can get %d Level %d Weapon Enhance Crystal"
                              % (r["p"], r["p"], 1 if LEVELS[r["type"]] < 30 else 2)],
                  "cmd": [1, u], "flags": 14, "f": "Are you sure you want to decompose this equipment?"}]
                for u, r in self.gear.items() if r["p"] >= 1]

    def _rows_smith_ask(self, s: tuple[Any, ...]) -> list[list[dict[str, Any]]]:
        return [[{"options": ["Are you sure you want to decompose this equipment?"], "flags": 0}],
                [{"options": ["Confirm"], "cmd": [-1], "flags": 1024}], [{"options": ["cancel"], "cmd": [-2], "flags": 1024}]]

    def _rows_smith_again(self, s: tuple[Any, ...]) -> list[list[dict[str, Any]]]:
        return [[{"options": ["Please reconfirm the equipment you want to decompose"], "flags": 0}],
                [{"options": ["confirm"], "cmd": [2, s[1]], "flags": 12}]]

    # ---- what the agent does
    def choose(self, r: int, c: int, sig: int) -> str:
        top = self.top()
        if top is None or top["sig"] != sig:
            return "refused: the menu changed since it was read"
        e = top["rows"][r][c]
        cmd = cast("tuple[int, ...]", tuple(e.get("cmd") or []))
        self.chosen.append(cmd)
        s = self.screen
        assert s is not None
        getattr(self, "_on_" + str(s[0]))(s, cmd)
        return "chosen %d %d enter true selected -1" % (r, c)

    # one handler per screen: what the game does with the entry chosen
    def _on_merchant(self, s: tuple[Any, ...], cmd: tuple[int, ...]) -> None:
        if cmd == (1,):
            self.screen = ("buy_list",)
        elif cmd == (2,):
            self.screen = ("recycle_list",) if self.gear else None
            if not self.gear:
                self.say("You have no equipment to recycle")

    def _on_buy_list(self, s: tuple[Any, ...], cmd: tuple[int, ...]) -> None:
        self.screen = ("buy_confirm", cmd[1])

    def _on_buy_confirm(self, s: tuple[Any, ...], cmd: tuple[int, ...]) -> None:
        self.screen = ("buy_list",)                       # the list stays open, the cursor where it was
        if cmd == (-1,):
            self._purchase(int(s[1]))

    def _on_recycle_list(self, s: tuple[Any, ...], cmd: tuple[int, ...]) -> None:
        self.screen = ("recycle_confirm", cmd[1])

    def _on_recycle_confirm(self, s: tuple[Any, ...], cmd: tuple[int, ...]) -> None:
        self.screen = None
        if cmd == (-1,):
            self.gear.pop(int(s[1]), None)
            self.bag["Arnebia"] += 500
            self.recycled.append(int(s[1]))
            self.say("Recycling is successful")

    def _on_forger(self, s: tuple[Any, ...], cmd: tuple[int, ...]) -> None:
        if cmd == (1,):
            self.screen = ("forge_list",) if self.gear else None
            if not self.gear:
                self.say("No equipment to enhance")

    def _on_forge_list(self, s: tuple[Any, ...], cmd: tuple[int, ...]) -> None:
        if not self.class_ok:
            self.say("The equipment is not suitable for your class")
        else:
            self.screen = ("forge_page", int(cmd[1]))

    def _on_forge_page(self, s: tuple[Any, ...], cmd: tuple[int, ...]) -> None:
        if cmd == (2, 1):
            self.runes_ticked = not self.runes_ticked
        elif cmd[0] == 3:
            self.screen = None
            self._forge(int(cmd[1]), int(cmd[2]))

    def _on_soul(self, s: tuple[Any, ...], cmd: tuple[int, ...]) -> None:
        if cmd == (1,):
            self.screen = ("soul_take",) if self.soul else None
            if not self.soul:
                self.say("No equipments or fusion beasts")
        elif cmd == (2,):
            self.screen = ("soul_deposit",)

    def _on_soul_take(self, s: tuple[Any, ...], cmd: tuple[int, ...]) -> None:
        self.screen = None
        self._take(int(cmd[1]))

    def _on_soul_deposit(self, s: tuple[Any, ...], cmd: tuple[int, ...]) -> None:
        self.screen = None
        self._deposit(int(cmd[1]))

    def _on_smith(self, s: tuple[Any, ...], cmd: tuple[int, ...]) -> None:
        if cmd == (3,):
            ready = any(r["p"] >= 1 for r in self.gear.values())
            self.screen = ("smith_list",) if ready else None
            if not ready:
                self.say("You have no equipment can be decomposed")

    def _on_smith_list(self, s: tuple[Any, ...], cmd: tuple[int, ...]) -> None:
        self.screen = ("smith_ask", cmd[1])

    def _on_smith_ask(self, s: tuple[Any, ...], cmd: tuple[int, ...]) -> None:
        self.screen = ("smith_again", s[1]) if cmd == (-1,) else None

    def _on_smith_again(self, s: tuple[Any, ...], cmd: tuple[int, ...]) -> None:
        self.screen = None
        self._breakdown(int(cmd[1]))

    def _purchase(self, t: int) -> None:
        if self.limit is not None and self.purchases >= self.limit:
            self.say("Repeated purchases too many, please come back later")
            return
        if self.overweight_after is not None and len(self.gear) >= self.overweight_after:
            self.say("overweight")
            return
        if self.bag["Arnebia"] < PRICES[t]:
            self.say("Not enough Arnebia")
            return
        self.purchases += 1
        self.bag["Arnebia"] -= PRICES[t]
        self.gear[self.next_uid] = {"type": t, "p": 0, "n": 0}
        self.next_uid += 1

    def _forge(self, u: int, fee: int) -> None:
        r = self.gear[u]
        lv = 1 if LEVELS[r["type"]] < 30 else 2
        crystal = "Level %d Weapon Enhance Crystal" % lv
        if self.bag.get(crystal, 0) < 1:
            self.say("lack of %s" % crystal)
            return
        if self.runes_ticked:
            self.bag["Weapon Enhance Boost Rune"] = self.bag.get("Weapon Enhance Boost Rune", 1) - 1
        self.bag[crystal] -= 1
        self.bag["Arnebia"] -= fee
        win = self.odds.pop(0) if self.odds else True
        r["n"] = 1
        if win:
            r["p"] += 1
        elif r["p"] >= 3:
            r["p"] -= 1

    def _deposit(self, u: int) -> None:
        if self.capacity is not None and len(self.soul) >= self.capacity:
            self.say("Soul storage is full")
            return
        r = self.gear.pop(u)
        words = "%s%s;common ; bound" % ("Refined " if r["p"] >= 5 else "", NAMES.get(r["type"], "piece"))
        self.soul[self.next_number] = (words, r)
        self.next_number += 1
        self.say("deposited")

    def _take(self, n: int) -> None:
        if self.overweight_after is not None and len(self.gear) >= self.overweight_after:
            self.say("overweight")
            return
        _words, r = self.soul.pop(n)
        self.gear[self.next_uid] = dict(r)
        self.next_uid += 1
        self.say("taken out")

    def _breakdown(self, u: int) -> None:
        r = self.gear.pop(u)
        lv = 1 if LEVELS[r["type"]] < 30 else 2
        crystal = "Level %d Weapon Enhance Crystal" % lv
        self.bag[crystal] = self.bag.get(crystal, 0) + r["p"]
        self.broke.append(u)


class Link:
    def __init__(self, w: World) -> None:
        self.w = w
        self.actions = 0

    def send(self, line: str) -> str:
        words = line.split()
        if words[0] == "choose":
            return self.w.choose(int(words[1]), int(words[2]), int(words[3]))
        return "error: " + line

    def json(self, line: str) -> Any:
        words = line.split()
        if words[0] == "said":
            since = int(words[1])
            return {"now": self.w.ms, "said": [{"t": t, "text": s} for t, s in self.w.said if t > since]}
        if line == "mem equipment":
            return self.w.equipment()
        if words[0] == "input":
            return {"ok": True, "open": False}
        return {}


class Character:
    """Just the bot parts the transfer uses, for one character of the account."""
    agent_version = 82

    def __init__(self, w: World, key: str, scan: dict[str, Any] | None = None) -> None:
        import threading
        self.w = w
        self.a = Link(w)
        self.clock = Clock()
        self.logged: list[str] = []
        self.p: dict[str, Any] = {"scan": scan if scan is not None else {"class": "Witcher", "level": 85},
                                  "gem_keep_arnebia": 20000}
        self.profile_key = key
        self.bag_unread = False
        self.stop_event = threading.Event()
        self.noted: list[str] = []

    def check(self) -> None:
        from unclefarmer.engine.botparts.base import Stopped
        if self.stop_event.is_set():
            raise Stopped("stopped by you")

    def dialog(self) -> dict[str, Any]:
        top = self.w.top()
        return {"ok": True, "open": 1 if top else 0, "top": top}

    def note_dialog(self, d: dict[str, Any], why: str) -> None:
        self.noted.append(why)

    def bag_rows(self) -> list[dict[str, Any]]:
        return [{"name": n, "count": k} for n, k in self.w.bag.items() if k]

    def sleep(self, seconds: float) -> None:
        self.clock.now += seconds

    def log(self, text: str, speak: bool = False) -> None:
        self.logged.append(text)

    def close_dialogs(self) -> None:
        self.w.screen = None


def visits(w: World) -> Callable[..., str]:
    """town.visit: the NPC's menu, as talking to it opens it."""
    roles = {"weapon_merchant": "merchant", "armor_merchant": "merchant", "blacksmith": "smith"}

    def visit(b: Any, role: str | None, name: str | None = None, candidates: Any = None, back_to: Any = None) -> str:
        if name == "Soul Storehouse":
            w.screen = ("soul",)
        elif role in roles:
            w.screen = (roles[role],)
        else:
            raise AssertionError("visit %s %s" % (role, name))
        return name or str(role)
    return visit
