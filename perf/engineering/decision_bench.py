# pyright: reportPrivateUsage=false
"""Compare a frozen checkout and the working tree on identical offline decision inputs."""

import argparse
import json
import platform
import statistics
import sys
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from time import perf_counter_ns
from typing import Any


def measure(call: Callable[[], object], count: int) -> dict[str, Any]:
    first_start = perf_counter_ns()
    outcome = call()
    first_ns = perf_counter_ns() - first_start
    samples = []
    for _ in range(count):
        start = perf_counter_ns()
        result = call()
        samples.append(perf_counter_ns() - start)
        assert result == outcome
    ordered = sorted(samples)
    return {"first_ns": first_ns, "median_ns": statistics.median(ordered),
            "p95_ns": ordered[int(0.95 * (count - 1))], "p99_ns": ordered[int(0.99 * (count - 1))],
            "worst_ns": ordered[-1], "runs_per_second": 1e9 * count / sum(samples),
            "outcome": outcome, "samples_ns": samples}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="source root containing unclefarmer and tests")
    args = parser.parse_args()
    root = args.source.resolve()
    sys.path[:0] = [str(root), str(root / "tests")]
    from conftest import Clock, fight
    from test_walk_obstacles import GAP_A, GOAL, MID, START, X0, Y0, Crowd, cells_walked, npc
    from unclefarmer import atlas
    from unclefarmer.engine.botparts.base import NoWay

    atlas_start = perf_counter_ns()
    model = atlas.model(MID)
    model_ns = perf_counter_ns() - atlas_start
    guard_near = GOAL[0] - 2, GOAL[1]

    def walk(guard: tuple[int, int], *, wall: bool) -> object:
        ground = corridor if wall else model
        bot = Crowd(ground, [npc(*guard)])
        obstacles = bot._obstacle_map(ground, GOAL, START)
        try:
            if isinstance(obstacles, tuple):
                plan, solid = obstacles
                hops = bot._walk_hops(ground, plan, MID, START, GOAL, True, solid=solid)
            else:
                hops = bot._walk_hops(ground, obstacles, MID, START, GOAL, True)
        except NoWay:
            return "no route"
        assert hops is not None
        return {"hops": hops, "crosses_npc": guard in cells_walked(ground, START, hops)}

    # Close a real open 24 x 16 patch with one occupied doorway. Keeping the reachable component
    # small makes the Python-only comparison practical while preserving the full map's mask size.
    border = {(x, y) for x in range(X0 - 1, X0 + 25) for y in (Y0 - 1, Y0 + 16)}
    border.update((x, y) for x in (X0 - 1, X0 + 24) for y in range(Y0, Y0 + 16))
    border.update((GAP_A[0], y) for y in range(Y0, Y0 + 16) if y != GAP_A[1])
    corridor = model.without(border)

    def combat() -> dict[str, int]:
        game, _bot, _book = fight(Clock(), ["Shadow Arrow", "Corrosion Spell", "Incessant Pain",
                                          "Skeleton Explosion", "Dead Toxin"], seconds=20, dist=6.0)
        return dict(Counter(game.log))

    data = {"python": sys.version, "platform": platform.platform(), "processor": platform.processor(),
            "native": Path(str(getattr(model._c(), "_name", "disabled"))).name, "model_first_ns": model_ns,
            "near_goal_npc": measure(lambda: walk(guard_near, wall=False), 201),
            "blocked_corridor": measure(lambda: walk(GAP_A, wall=True), 201),
            "simulated_20s_combat": measure(combat, 101)}
    print(json.dumps(data, indent=2))


if __name__ == "__main__":
    main()
