"""How each class plays: one profile per class, so the fight code asks the class instead of
naming it.

A profile holds what the skill texts alone can't say:
  style          "melee" or "ranged": how close the class fights.
  follows        "auto" attack style walks us in with the game's follow attack (Warrior, Orc).
                 The Assassin walks up itself: its first hit is Kidney Strike or Leap Gouge's
                 teleport, not the base attack pressed all the way in.
  resource       what the T key reads for it ("rage", "marks", "combos", "elements"), or None.
  uses           the bot's own rule for some of its skills (below). A skill a profile doesn't
                 name, or names AUTO, goes by the general rules of combat.py.
  sounds         skills the game casts without any cast report (IN op=41): the sound it plays
                 for them when they go off is the only sign (the agent's `sounds`). Measured in
                 game, one skill at a time, on a quiet map.
  wants_on_keys  (skill, [skills that make it worth a key]): named once when learned but on
                 no key, as the class's heals and buffs are.
  combos         its talent rules (combos.py says what each kind means).
  module         its combos' own logic, when rules can't say it all (the Elf's fire chain): made
                 by the combo engine for a book of that class, and called at fixed points.
  play           the class's own fight order, when it has one (the Assassin's critical window:
                 assassin.Play), made for a book of that class.
  combo_channels channels a combo of the class can free of their channel (the Elf's Blazing Combo
                 for Pyroblast and Blazing Storm): no check of the monsters' swings, no press burst,
                 ready and pressed past their range once freed - combos on or off, as before.

A rule here is the bot's own choice: it applies only while the player leaves the skill to the
bot ("auto" in the profile's skill list). Never, emergency-only and whenever-ready win.

Rules (each skill gets at most one):
  every_fight      pressed in every fight whenever it is ready and not still on us.
  struck           pressed in a fight once a monster is striking at us.
  struck_hurt      the same, but only under `below` % HP or with `pack` monsters striking.
  last_resort      pressed in a fight only under `below` % HP (a guard that stops us fighting).
A skill outside the global cooldown (Scorch, Concentrated Will) is pressed while that cooldown runs,
so it never takes an attack's place; the others between two attacks.
  long_fight_only  an attack kept for a long fight (a target with LONG_FIGHT_HP times our HP).
  never_farm       never pressed while farming (it pushes the monster away, or does nothing alone).
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from typing import Any

from .assassin import Play as AssassinPlay
from .elf_combos import BLAZING_STORM, CHANNEL_SKILLS, ELF_RULES, IGNITION, PYROBLAST, ElfChain

Rule = dict[str, Any]


@dataclass(frozen=True)
class Use:
    """The bot's rule for one skill (see the module's text)."""

    kind: str
    below: int = 0        # struck_hurt: under this % HP...
    pack: int = 0         # ... or with this many monsters striking at us


AUTO = Use("auto")
EVERY_FIGHT = Use("every_fight")
STRUCK = Use("struck")
LONG_FIGHT_ONLY = Use("long_fight_only")
NEVER_FARM = Use("never_farm")


def struck_hurt(below: int, pack: int) -> Use:
    return Use("struck_hurt", below=below, pack=pack)


def last_resort(below: int) -> Use:
    return Use("last_resort", below=below)


USE_KINDS = ("auto", "every_fight", "struck", "struck_hurt", "last_resort", "long_fight_only", "never_farm")
# rules pressed on their own, for us (SkillBook.class_press), the most urgent first when several are due
# (Magic Shield's struck_hurt before Lava Armor's struck), and those that shape the attack choice
PRESSED = ("last_resort", "struck_hurt", "struck", "every_fight")
RESOURCES = ("rage", "marks", "combos", "elements")


@dataclass(frozen=True)
class ClassPlay:
    name: str
    style: str
    follows: bool = False
    resource: str | None = None
    uses: Mapping[str, Use] = field(default_factory=dict[str, Use])
    sounds: Mapping[str, int] = field(default_factory=dict[str, int])
    wants_on_keys: tuple[tuple[str, tuple[str, ...]], ...] = ()
    combos: tuple[Rule, ...] = ()
    module: type[ElfChain] | None = None
    combo_channels: tuple[str, ...] = ()
    play: type[AssassinPlay] | None = None

    def use(self, skill: str) -> Use:
        return self.uses.get(skill, AUTO)

    @property
    def releases(self) -> tuple[str, ...]:
        """Skills of its combos that spend what others built (Ignition): pressed just before the
        attack they go with, outside the global cooldown, never picked on their own."""
        return tuple(r["release"][0] for r in self.combos if "release" in r)


ELF = ClassPlay(
    "Elf", "ranged", resource="elements",
    uses={
        # attacks: the general picker and the fire combos (elf_combos.py) choose between them
        "Fireball": AUTO,              # base attack
        "Fire Impact": AUTO,           # always crits; Flame Combo and Blazing Combo prime it
        "Fire Surge": AUTO,            # its cone counts once per monster it hits
        "Sear": AUTO,                  # a debuff for long fights (the general rule)
        "Pyroblast": AUTO,             # a channel, instant once Blazing Combo allows it
        "Blazing Storm": AUTO,         # the same for a pack
        IGNITION: AUTO,                # spends 3 fire elements on the planned channel
        "Magma": AUTO,                 # control: never chosen to attack (combat.py)
        "Dragon's Breath": AUTO,       # control: the same
        # for ourselves
        "Scorch": EVERY_FIGHT,         # +50% critical hit for 10 s, outside the global cooldown: costs no attack
        "Critical Blaze": EVERY_FIGHT,  # +50% magic critical hit for 30 s; only hard fights before
        "Lava Armor": STRUCK,          # +15% critical hit and -30% physical damage for 10 s
        "Magic Shield": struck_hurt(70, 3),  # absorbs all damage 10 s; 1 minute cooldown
        "Elven Ascension": NEVER_FARM,  # removes a stun: nothing tells the bot it is stunned yet
        "Purification": AUTO,          # our dispel (dispel_now)
        "Invisibility": NEVER_FARM,    # any action ends it: no use while farming
        "Elven Teleportation": AUTO,   # teleports are never pressed in a fight
        "Elven Teleportation Portal": AUTO,
    },
    # Measured 2026-12-08 (one press each, Underwater World): no cast report, the game plays this sound.
    sounds={"Scorch": 12675, "Lava Armor": 12674, "Magic Shield": 12678},
    wants_on_keys=((IGNITION, (PYROBLAST, BLAZING_STORM)),),
    combos=ELF_RULES,
    module=ElfChain,
    combo_channels=CHANNEL_SKILLS,
)

PRIEST = ClassPlay(
    "Priest", "ranged",
    # Measured 2026-12-08 (one press each, `slot n` as the bot does): no cast report, the game plays this.
    sounds={"Concentrated Will": 12806, "Divine Protection": 12841, "Soul of Redemption": 12842},
    uses={
        # attacks
        "Retribution": AUTO,           # base attack: ~80% of a night's damage
        "Holy Light Wave": AUTO,       # its arc counts once per monster it hits
        "Divine Nova": AUTO,           # Wisdom ends its cooldown on any critical hit
        # a 3 s channel any hit breaks, and a burn the monster dies before: 8 of 10 casts hit nothing
        "Divine Fire": LONG_FIGHT_ONLY,
        # its damage comes over 15 s, mostly after the monster is dead (Divine Whip still keeps it up)
        "Mind Whip": LONG_FIGHT_ONLY,
        # pushes the monster 18 yards away: we would walk after it
        "Spiral Blast": NEVER_FARM,
        # heals: Heal is the quick heal (heal_now), the big ones are for a bad moment (emergency)
        "Heal": AUTO,
        "Recover": AUTO,
        "Healing Prayers": AUTO,
        "Light of Miracles": AUTO,
        "Divine Anthem": AUTO,
        "Resurrection": AUTO,          # needs a dead teammate: never pressed farming alone
        # for ourselves
        "Requiem": AUTO,               # a 2-minute buff, kept up all the time (buff_now)
        "Holy Light": AUTO,            # our dispel (dispel_now)
        "Group Dispel": AUTO,
        # -20% damage for 15 s, outside the global cooldown (costs no attack), 40 s cooldown: a fight's
        # monster dies in ~3.5 s, so it goes up at the first strike, not once HP is already down
        "Concentrated Will": STRUCK,
        "Divine Protection": NEVER_FARM,   # removes a root: nothing tells the bot it is rooted yet
        "Soul of Redemption": last_resort(25),   # cannot move or attack for 10 s: the very last thing
    },
    combos=(
        {"talent": None, "reset": ("Divine Nova", "Divine Fire")},
        {"talent": "Wisdom", "reset": ("*", "Divine Nova")},
        {"talent": "Divine Whip", "keep": "Mind Whip", "lasts": 15.0},
        {"talent": "Divine Whip", "while_on": ("Divine Nova", "Mind Whip"), "lasts": 15.0},
    ),
)

# The other classes: how they fight and what they gather. Their skills keep the general rules,
# and their combos stay in combos.RULES until each is studied like the Elf and the Priest.
PLAYS: dict[str, ClassPlay] = {p.name: p for p in (
    ClassPlay("Warrior", "melee", follows=True, resource="rage"),
    ClassPlay("Orc", "melee", follows=True, resource="rage"),
    ClassPlay("Assassin", "melee", resource="combos", play=AssassinPlay),
    ClassPlay("Hunter", "ranged", resource="marks"),
    ClassPlay("Mage", "ranged"),
    ELF,
    PRIEST,
    ClassPlay("Witcher", "ranged"),
)}

UNKNOWN = ClassPlay("", "")       # neither melee nor ranged: no class rule applies


def of(cls: str | None) -> ClassPlay:
    """The profile of a class; an unknown or missing class plays by the general rules alone."""
    return PLAYS.get(cls or "", UNKNOWN)


def melee() -> set[str]:
    return {p.name for p in PLAYS.values() if p.style == "melee"}


def followers() -> set[str]:
    return {p.name for p in PLAYS.values() if p.follows}


def all_combos() -> list[Rule]:
    """Every class's own combo rules, for a book whose class isn't known."""
    return [r for p in PLAYS.values() for r in p.combos]


def module_for(cls: str | None) -> type[ElfChain] | None:
    """The combo module of a class; a book that couldn't tell its class gets the one there is,
    as it gets every class's combo rules (combos.rules_for): its skills say whose it is."""
    if cls in PLAYS:
        return PLAYS[cls].module
    return next((p.module for p in PLAYS.values() if p.module is not None), None)


def kept(play: ClassPlay, talents: Collection[str]) -> set[str]:
    """Skills an activated talent of the class wants on every target (keep) or cast into another
    (while_on): they aren't held back for long fights (Divine Whip: Mind Whip)."""
    out: set[str] = set()
    for r in play.combos:
        if r["talent"] and r["talent"] not in talents:
            continue
        if "keep" in r:
            out.add(r["keep"])
        elif "while_on" in r:
            out.add(r["while_on"][0])
    return out


def all_sounds() -> dict[str, int]:
    return {name: n for p in PLAYS.values() for name, n in p.sounds.items()}
