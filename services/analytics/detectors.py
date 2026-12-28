"""Streaming detectors. Each keeps O(1) or small bounded state per device."""
from __future__ import annotations

import math
from collections import deque


class EwmaZ:
    """Point anomaly: distance from an exponentially weighted mean in standard deviations."""

    def __init__(self, alpha=0.05, z=5.0, min_std=0.3, warmup=30):
        self.a, self.z, self.min_std, self.warmup = alpha, z, min_std, warmup
        self.mean = self.var = 0.0
        self.n = 0

    def update(self, x: float) -> float | None:
        self.n += 1
        if self.n == 1:
            self.mean = x
            return None
        std = max(self.min_std, math.sqrt(self.var))
        score = (x - self.mean) / std
        hit = self.n > self.warmup and abs(score) > self.z
        d = max(-3 * std, min(3 * std, x - self.mean)) if hit else x - self.mean  # limit outlier influence
        self.mean += self.a * d
        self.var = (1 - self.a) * (self.var + self.a * d * d)
        return score if hit else None


class Flatline:
    """Collective anomaly: a live analogue sensor never repeats one value this long."""

    def __init__(self, n=150):
        self.n, self.last, self.count = n, None, 0

    def update(self, x: float) -> bool:
        self.count = self.count + 1 if x == self.last else 1
        self.last = x
        return self.count == self.n


class WetContext:
    """Contextual anomaly: the plate is wet but the edge model sees no rain for minutes.

    Typical causes are dew, a splash that does not dry, or a dirty plate.
    """

    def __init__(self, wet=30.0, n=60):
        self.wet, self.n, self.count = wet, n, 0

    def update(self, wet: float, cls: str) -> bool:
        self.count = self.count + 1 if wet >= self.wet and cls != "RAIN" else 0
        return self.count == self.n


class TravelTrend:
    """Predictive maintenance: recent cover travel time against the device's own baseline."""

    def __init__(self, base_n=3, recent_n=3, ratio=1.25):
        self.base_n, self.ratio = base_n, ratio
        self.base: list[int] = []
        self.recent: deque = deque(maxlen=recent_n)
        self.alerted = False

    def update(self, travel_ms: int) -> float | None:
        if len(self.base) < self.base_n:
            self.base.append(travel_ms)
            return None
        self.recent.append(travel_ms)
        if len(self.recent) < self.recent.maxlen:
            return None
        r = (sum(self.recent) / len(self.recent)) / (sum(self.base) / len(self.base))
        if r < self.ratio:
            self.alerted = False
        elif not self.alerted:
            self.alerted = True
            return r
        return None
