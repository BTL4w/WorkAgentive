"""Rank sparse weekly load changes against a common, verified baseline."""

from collections.abc import Iterable, Mapping
from math import inf
from typing import NamedTuple

from work_management_ai.agents.assignment.reassignment import RankingReason


def _utilization(hours: int, capacity: int) -> float:
    if not capacity:
        return inf if hours else 0.0
    return hours / capacity


type LoadRank = tuple[int, int, int, float, float, int]

_RANK_REASONS: tuple[RankingReason, ...] = (
    "LOWER_OVERLOAD",
    "FEWER_STARTED",
    "FEWER_NEWLY_FULL",
    "LOWER_PEAK_LOAD",
    "MORE_EVEN_LOAD",
    "FEWER_STARTED",
    "FEWER_CHANGES",
    "FEWER_OPEN_LINKS",
)


def ranking_reason(
    best: tuple[LoadRank, int, int],
    second: tuple[LoadRank, int, int],
) -> RankingReason | None:
    """Return the first strictly decisive domain ranking criterion between #1 and #2."""
    left_values = (*best[0], best[1], best[2])
    right_values = (*second[0], second[1], second[2])
    for reason, left, right in zip(_RANK_REASONS, left_values, right_values, strict=True):
        if left < right:
            return reason
        if left > right:
            return None
    return None


class LoadImpact(NamedTuple):
    newly_full: int
    peak: float
    pressure_delta: float

    def rank(self, overload: int, started: int, priority: str) -> LoadRank:
        """Continuity promotes the started-task tie break just after relief."""
        return (
            overload,
            started if priority == "CONTINUITY" else 0,
            self.newly_full,
            self.peak,
            self.pressure_delta,
            started,
        )


class LoadProfile[K]:
    def __init__(self, initial: Mapping[K, int], capacity: Mapping[K, int]) -> None:
        self.initial = initial
        self.capacity = capacity
        # The first unchanged slot in this order sets the floor for every peak.
        self._peaks = sorted(
            ((key, _utilization(hours, capacity[key])) for key, hours in initial.items()),
            key=lambda pair: pair[1],
            reverse=True,
        )

    def measure(self, changes: Mapping[K, int]) -> LoadImpact:
        peak = 0.0
        for key, value in self._peaks:
            if key not in changes:
                peak = value
                break
        newly_full = 0
        pressure = 0.0
        for key, after in changes.items():
            before = self.initial[key]
            cap = self.capacity[key]
            newly_full += before < cap == after
            peak = max(peak, _utilization(after, cap))
            # Capacity-weighted squared utilization. Constant terms cancel.
            pressure += (after**2 - before**2) / max(1, cap)
        return LoadImpact(newly_full, peak, round(pressure, 9))


type Assignment[K] = tuple[tuple[K, ...], dict[K, int]]


def assign_parts[K](
    profile: LoadProfile[K],
    released: dict[K, int],
    jobs: Iterable[tuple[int, tuple[K, ...]]],
) -> tuple[Assignment[K] | None, bool]:
    """Pack a fixed set of parts after releasing the parents. Keep at most 32 states."""
    states: list[Assignment[K]] = [((), released)]
    limited = False
    for hours, eligible in jobs:
        pool: list[Assignment[K]] = []
        for owners, loads in states:
            for mid in eligible:
                after = loads.get(mid, profile.initial[mid]) + hours
                if after <= profile.capacity[mid]:
                    pool.append(((*owners, mid), {**loads, mid: after}))
        if not pool:
            return None, limited
        limited |= len(pool) > 32
        states = sorted(pool, key=lambda s: (profile.measure(s[1]), len(set(s[0])), s[0]))[:32]
    return states[0], limited
