"""Rank sparse weekly load changes against a common, verified baseline."""

from collections.abc import Mapping
from math import inf
from typing import NamedTuple


def _utilization(hours: int, capacity: int) -> float:
    if not capacity:
        return inf if hours else 0.0
    return hours / capacity


class LoadImpact(NamedTuple):
    newly_full: int
    peak: float
    pressure_delta: float

    def rank(
        self, overload: int, started: int, priority: str
    ) -> tuple[int, int, int, float, float, int]:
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
