# pyright: reportPrivateUsage=false
"""NPCs and other players are solid: walk_to plans round them from the first try, on the real
map data. The map knows walls but not who stands where; the bot used to plan round NPCs only after
a walk had already stuck on one, and never round players.

The ground is a real open stretch of central plains (1041) with a wall drawn across it (a gate
with two gaps), so the searches are the real ones (C or Python)."""

from __future__ import annotations

from typing import Any

import pytest
from conftest import stand_in

from test_walking import MapBot
from unclefarmer import atlas
from unclefarmer.atlaslib import MapModel
from unclefarmer.engine.botparts.base import NoWay

MID = 1041
X0, Y0 = 68, 20                     # a 24 x 16 open patch (checked below)
WALL_X = X0 + 12
GAP_A, GAP_B = (WALL_X, Y0 + 3), (WALL_X, Y0 + 12)
START, GOAL = (X0 + 2, Y0 + 3), (X0 + 22, Y0 + 3)


@pytest.fixture
def ground(monkeypatch: pytest.MonkeyPatch) -> MapModel:
    real = atlas.model(MID)
    assert real.walk[Y0:Y0 + 16, X0:X0 + 24].all(), "the open patch moved: pick another"
    wall = {(WALL_X, y) for y in range(0, real.h + 2)} - {GAP_A, GAP_B}     # all the way across
    m = real.without(wall)
    monkeypatch.setattr(atlas, "model", stand_in(atlas.model, lambda mid: m))
    monkeypatch.setattr(atlas, "label", stand_in(atlas.label, lambda mid: "map %s" % mid))
    return m


class Crowd(MapBot):
    """MapBot on the real ground, with people standing about."""

    def __init__(self, m: Any, people: list[dict[str, Any]]) -> None:
        super().__init__(m, pos=START, map_id=MID)
        self.people = people
        self.walks: list[tuple[float, float]] = []

    def snap(self) -> dict[str, Any]:
        return {"map": {"id": MID}, "self": {"id": 1007, "x": self.pos[0], "y": self.pos[1], "name": "Hero"}, "entities": self.people}


def npc(x: int, y: int) -> dict[str, Any]:
    return {"id": -5, "kind": "npc", "name": "Guard", "x": float(x), "y": float(y), "maxhp": 20000000, "hp": 20000000}


def player(x: int, y: int, pid: int = 1900, name: str = "Someone") -> dict[str, Any]:
    return {"id": pid, "kind": "player", "name": name, "x": float(x), "y": float(y), "hp": 100, "maxhp": 100}


def cells_walked(m: MapModel, start: tuple[int, int], hops: list[tuple[int, int]]) -> set[tuple[int, int]]:
    out: set[tuple[int, int]] = set()
    at = start
    for hop in hops:
        for _a, b in m.diag_steps(at, hop):
            out.add(b)
        at = hop
    return out


def plan(b: Crowd, m: MapModel) -> tuple[MapModel, list[tuple[int, int]]]:
    p, solid = b._obstacle_map(m, GOAL, START)
    hops = b._walk_hops(m, p, MID, START, GOAL, True, solid=solid)
    assert hops is not None
    return p, hops


def test_open_ground_with_nobody_about_goes_straight(ground: MapModel) -> None:
    b = Crowd(ground, [])
    p, hops = plan(b, ground)
    assert p is ground and hops == [GOAL]


def test_an_npc_in_the_gap_sends_the_walk_through_the_other_one(ground: MapModel) -> None:
    b = Crowd(ground, [npc(*GAP_A)])
    _p, hops = plan(b, ground)
    walked = cells_walked(ground, START, hops)
    assert GAP_A not in walked and GAP_B in walked


def test_npc_near_the_destination_still_blocks_the_shortcut(ground: MapModel) -> None:
    guard = (GOAL[0] - 2, GOAL[1])
    b = Crowd(ground, [npc(*guard)])
    _p, hops = plan(b, ground)
    assert guard not in cells_walked(ground, START, hops)


def test_no_route_through_solid_npcs_when_all_gaps_are_blocked(ground: MapModel) -> None:
    b = Crowd(ground, [npc(*GAP_A), npc(*GAP_B)])
    with pytest.raises(NoWay):
        plan(b, ground)


def test_relaxed_map_avoids_weighted_search_when_npcs_cut_every_route(
    ground: MapModel, monkeypatch: pytest.MonkeyPatch,
) -> None:
    b = Crowd(ground, [npc(*GAP_A), npc(*GAP_B)])
    preferred, solid = b._obstacle_map(ground, GOAL, START)
    searches: list[MapModel] = []
    route = MapModel.route

    def record(model: MapModel, *args: Any, **kwargs: Any):
        searches.append(model)
        return route(model, *args, **kwargs)

    monkeypatch.setattr(MapModel, "route", record)
    with pytest.raises(NoWay):
        b._walk_hops(ground, preferred, MID, START, GOAL, True, solid=solid)
    assert searches and all(model is preferred for model in searches)


def test_walk_to_an_occupied_goal_stops_beside_the_npc(ground: MapModel) -> None:
    b = Crowd(ground, [npc(*GOAL)])
    b.walk_diag = lambda target, map_before=None, tol=0.5, timeout=None, near=None: (
        b.walks.append(target) or "arrived"
    )
    assert b.walk_to(GOAL) == "arrived"
    assert b.walks and b.walks[-1] != GOAL
    assert sum(abs(a - b) for a, b in zip(b.walks[-1], GOAL)) == 1


def test_a_player_standing_in_the_way_is_walked_round(ground: MapModel) -> None:
    b = Crowd(ground, [player(*GAP_A)])
    _p, hops = plan(b, ground)
    walked = cells_walked(ground, START, hops)
    assert GAP_A not in walked and GAP_B in walked


def test_several_people_blocking_a_narrow_passage(ground: MapModel) -> None:
    b = Crowd(ground, [player(*GAP_A, pid=1901), player(WALL_X - 1, Y0 + 3, pid=1902), npc(WALL_X + 1, Y0 + 3)])
    _p, hops = plan(b, ground)
    walked = cells_walked(ground, START, hops)
    assert not walked & {GAP_A, (WALL_X - 1, Y0 + 3), (WALL_X + 1, Y0 + 3)}


def test_players_block_both_gaps_even_on_fallback(ground: MapModel) -> None:
    b = Crowd(ground, [player(*GAP_A), player(*GAP_B, pid=1902)])
    with pytest.raises(NoWay):
        plan(b, ground)


def test_walk_retries_when_a_player_leaves_the_only_passage(ground: MapModel) -> None:
    b = Crowd(ground, [player(*GAP_A), player(*GAP_B, pid=1902)])
    b.sleep = lambda seconds: b.people.clear()
    b.walk_diag = lambda target, map_before=None, tol=0.5, timeout=None, near=None: (
        b.walks.append(target) or "arrived"
    )
    assert b.walk_to(GOAL) == "arrived"
    assert b.walks == [GOAL]


def test_blocked_walk_tries_escape_and_requests_a_fresh_plan(ground: MapModel) -> None:
    b = Crowd(ground, [player(*GAP_A), player(*GAP_B, pid=1902)])
    tried: list[tuple[int, int]] = []

    def escape(hops: list[tuple[int, int]], solid: frozenset[tuple[int, int]] = frozenset()) -> bool:
        tried.extend(hops)
        return True

    b._jump_ahead = escape
    assert b._walk_plan(ground, MID, START, GOAL, True, False, replan=True) is None
    assert tried == [GOAL]


def test_player_moves_from_one_gap_to_the_other(ground: MapModel) -> None:
    b = Crowd(ground, [player(*GAP_A)])
    assert GAP_B in cells_walked(ground, START, plan(b, ground)[1])
    b.people[:] = [player(*GAP_B)]
    assert plan(b, ground)[1] == [GOAL]


def test_only_outdoor_players_above_1000_are_solid(ground: MapModel) -> None:
    b = Crowd(ground, [player(140, 140), player(38, 2), player(*GAP_A, pid=1000),
                       player(*GAP_B, pid=1007), player(GOAL[0] - 1, GOAL[1], pid=1001)])
    assert b._walk_obstacle_cells(GOAL) == ({(GOAL[0] - 1, GOAL[1])}, set())


def test_player_steps_into_active_hop_and_walk_replans(ground: MapModel) -> None:
    b = Crowd(ground, [])
    walked: list[tuple[int, int]] = []

    def walk(target: tuple[float, float], map_before: Any = None, tol: float = 0.5,
             timeout: Any = None, near: Any = None) -> str:
        if not b.people:
            b.people.append(player(*GAP_A))
            assert near and near(b.me())
            return "near"
        walked.append((int(target[0]), int(target[1])))
        return "arrived"

    b.walk_diag = walk
    assert b.walk_to(GOAL) == "arrived"
    assert GAP_B in cells_walked(ground, START, walked)
    assert b.fight_count == 0


def test_player_on_axis_walk_stops_the_current_leg(ground: MapModel) -> None:
    b = Crowd(ground, [])

    def axis_walk(axis: int, target: float, map_before: Any = None, tol: float = 0.5,
                  timeout: Any = None, near: Any = None) -> str:
        assert axis == 0
        b.people.append(player(*GAP_A))
        assert near and near(b.me())
        return "near"

    b.walk_axis = axis_walk
    assert b._walk_hops_go([GOAL], False, None, None) == "player"


def test_persistent_players_stop_the_walk_without_crossing(ground: MapModel) -> None:
    b = Crowd(ground, [player(*GAP_A), player(*GAP_B, pid=1902)])
    waits: list[float] = []
    b.sleep = lambda seconds: waits.append(seconds)
    with pytest.raises(NoWay):
        b.walk_to(GOAL)
    assert waits == [b.NEAR_EVERY, b.NEAR_EVERY]
    assert not b.keys


def test_our_own_pet_and_ourselves_are_no_walls(ground: MapModel) -> None:
    pet = player(*GAP_A, pid=10001, name="Wild Eagle Sky belongs to Hero")
    me_too = player(*START, pid=1007, name="Hero")
    b = Crowd(ground, [pet, me_too])
    p, hops = plan(b, ground)
    assert p is ground and hops == [GOAL]


def test_the_npc_walked_up_to_keeps_only_its_own_cell_blocked(ground: MapModel) -> None:
    b = Crowd(ground, [npc(GOAL[0] + 1, GOAL[1])])
    assert b._walk_obstacle_cells(GOAL) == ({(GOAL[0] + 1, GOAL[1])}, set())


def test_walk_to_plans_round_people_on_its_first_try(ground: MapModel) -> None:
    b = Crowd(ground, [player(*GAP_A)])
    first: list[tuple[float, float]] = []
    b.walk_diag = lambda target, map_before=None, tol=0.5, timeout=None, near=None: first.append(target) or "arrived"
    assert b.walk_to(GOAL) == "arrived"
    assert first and first[0] != GOAL            # not straight through the player in the gap
    assert GAP_A not in cells_walked(ground, START, [(int(x), int(y)) for x, y in first])


def test_a_stuck_walk_plans_again_with_whoever_stands_there_now(ground: MapModel) -> None:
    people: list[dict[str, Any]] = []
    b = Crowd(ground, people)
    tries: list[list[tuple[float, float]]] = [[]]

    def walk_axis(axis: int, target: float, map_before: Any = None, tol: float = 0.5, timeout: Any = None, near: Any = None) -> str:
        return "arrived"

    def walk_diag(target: tuple[float, float], map_before: Any = None, tol: float = 0.5, timeout: Any = None, near: Any = None) -> str:
        tries[-1].append(target)
        if len(tries) == 1:
            people.append(player(*GAP_A))       # someone stepped into the gap: stuck
            tries.append([])
            return "stuck"
        return "arrived"
    b.walk_diag = walk_diag
    b.walk_axis = walk_axis
    assert b.walk_to(GOAL) == "arrived"
    assert b.fight_count == 1                    # the stuck was looked at once (fight first)


@pytest.mark.parametrize("diagonal", [True, False])
def test_an_npc_seen_only_on_the_way_is_walked_round(ground: MapModel, diagonal: bool) -> None:
    # the case seen in the game: Instructor Kay, not shown when the way was planned
    b = Crowd(ground, [])
    b.p["walk_diagonal"] = diagonal
    walked: list[tuple[int, int]] = []

    def show() -> None:
        if not b.people:
            b.people.append(npc(*GAP_A))

    def diag(target: tuple[float, float], map_before: Any = None, tol: float = 0.5,
             timeout: Any = None, near: Any = None) -> str:
        if not b.people:
            show()
            assert near and near(b.me())
            return "near"
        walked.append((int(target[0]), int(target[1])))
        return "arrived"

    def axis(axis: int, target: float, map_before: Any = None, tol: float = 0.5,
             timeout: Any = None, near: Any = None) -> str:
        if not b.people:
            show()
            assert near and near(b.me())
            return "near"
        return "arrived"

    b.walk_diag = diag
    b.walk_axis = axis
    assert b.walk_to(GOAL) == "arrived"
    assert b._npcs_seen == {GAP_A}
    assert GAP_A in b._planned_round
    if diagonal:
        assert GAP_B in cells_walked(ground, START, walked)


def test_an_npc_the_way_was_planned_round_does_not_stop_it(ground: MapModel) -> None:
    b = Crowd(ground, [npc(*GAP_A)])
    asked: list[bool] = []

    def diag(target: tuple[float, float], map_before: Any = None, tol: float = 0.5,
             timeout: Any = None, near: Any = None) -> str:
        asked.append(bool(near(b.me())))
        return "arrived"

    b.walk_diag = diag
    assert b.walk_to(GOAL) == "arrived"
    assert asked and not any(asked)


def test_an_npc_that_keeps_moving_does_not_replan_for_ever(ground: MapModel) -> None:
    b = Crowd(ground, [])
    calls: list[int] = []

    def diag(target: tuple[float, float], map_before: Any = None, tol: float = 0.5,
             timeout: Any = None, near: Any = None) -> str:
        calls.append(1)
        assert len(calls) < 40, "the walk never ends"
        ahead = (START[0] + 2 + len(calls) % 2, START[1])
        b.people[:] = [npc(*ahead)]
        return "near" if near(b.me()) else "arrived"

    b.walk_diag = diag
    b.walk_to(GOAL)
    assert len(b._npcs_seen) <= b.NPC_REPLANS


def test_an_npc_met_in_the_only_passage_does_not_end_the_run(ground: MapModel, monkeypatch: pytest.MonkeyPatch) -> None:
    shut = ground.without([GAP_B])
    monkeypatch.setattr(atlas, "model", stand_in(atlas.model, lambda mid: shut))
    b = Crowd(shut, [])
    walked: list[tuple[int, int]] = []

    def diag(target: tuple[float, float], map_before: Any = None, tol: float = 0.5,
             timeout: Any = None, near: Any = None) -> str:
        if not b.people:
            b.people.append(npc(*GAP_A))
            assert near(b.me())
            return "near"
        assert not near(b.me())
        walked.append((int(target[0]), int(target[1])))
        return "arrived"

    b.walk_diag = diag
    assert b.walk_to(GOAL) == "arrived"
    assert walked[-1] == GOAL


def test_an_npc_beside_us_is_not_new_because_of_rounding(ground: MapModel) -> None:
    # at x = 71.6 the walk plans from cell 71, where the NPC stands, and the leg check from 72
    b = Crowd(ground, [npc(START[0] + 1, START[1])])
    b.__dict__["pos"] = [START[0] + 1.6, float(START[1])]     # (a fraction, as in the game)
    asked: list[bool] = []

    def diag(target: tuple[float, float], map_before: Any = None, tol: float = 0.5,
             timeout: Any = None, near: Any = None) -> str:
        asked.append(bool(near(b.me())))
        return "arrived"

    b.walk_diag = diag
    goal = (START[0] - 2, START[1])
    b.walk_to(goal)
    assert asked and not any(asked)
    assert not b._npcs_seen
