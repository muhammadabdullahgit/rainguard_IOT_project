"""Closed-loop comparison on unseen weather: fixed threshold vs RainGuard.

    python -m ml.evaluate         # writes ml/artifacts/closed_loop.json

Each policy sees the same 200 test episodes (25 per scenario kind). An episode without
rain in which the cover is asked to extend counts as a false activation.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from ml.weather import KINDS, RAINY, Scenario
from services.common.core import Detector

ART = Path(__file__).resolve().parent / "artifacts"
SEEDS = range(2000, 2025)
TRAVEL_S = 4.0


class Threshold:
    """The usual hobby design: one comparator level, `n` samples of debounce."""

    def __init__(self, level: float, n: int, hold_s: float = 120):
        self.level, self.n, self.hold = level, n, hold_s
        self.count, self.active, self.last = 0, False, 0.0

    def __call__(self, r) -> bool:
        self.count = self.count + 1 if r.wet >= self.level else 0
        if self.count >= self.n:
            self.active, self.last = True, r.t
        elif self.active and r.t - self.last >= self.hold:
            self.active = False
        return self.active


class RainGuard:
    def __init__(self):
        self.d = Detector()

    def __call__(self, r) -> bool:
        return bool(self.d.update(round(r.t * 1000), r.wet, r.temp, r.hum, r.light).raining)


POLICIES = {
    "threshold_15_single": lambda: Threshold(15, 1),
    "threshold_30_single": lambda: Threshold(30, 1),
    "threshold_30_debounced": lambda: Threshold(30, 4),
    "rainguard": RainGuard,
}


def main():
    result = {}
    for name, make in POLICIES.items():
        lat, false_by_kind, missed, early = [], {k: 0 for k in KINDS if k not in RAINY}, 0, 0
        lat_kind = {k: [] for k in RAINY}
        for kind in KINDS:
            for seed in SEEDS:
                sc, policy = Scenario(kind, seed), make()
                first = None
                pre = False
                for r in sc:
                    on = policy(r)
                    if on and r.t < sc.onset and kind in RAINY:
                        pre = True
                    if on and first is None and r.t >= sc.onset:
                        first = r.t
                    if on and kind not in RAINY:
                        false_by_kind[kind] += 1
                        break
                    if kind in RAINY and r.t > sc.end:
                        break
                if kind in RAINY:
                    early += pre
                    if first is None:
                        missed += 1
                    else:
                        lat.append(first - sc.onset)
                        lat_kind[kind].append(first - sc.onset)
        n_dry = len(false_by_kind) * len(SEEDS)
        result[name] = {
            "false_activation_rate": round(sum(false_by_kind.values()) / n_dry, 4),
            "false_by_kind": false_by_kind, "dry_episodes": n_dry,
            "rain_episodes": len(RAINY) * len(SEEDS), "missed": missed, "extended_before_onset": early,
            "latency_s": {"median": float(np.median(lat)), "p95": float(np.percentile(lat, 95)),
                          "max": float(np.max(lat))},
            "latency_median_by_kind": {k: float(np.median(v)) if v else None for k, v in lat_kind.items()},
        }
    result["note"] = f"latency = rain onset to extend command; add {TRAVEL_S:.0f} s cover travel for full protection"
    ART.mkdir(exist_ok=True)
    (ART / "closed_loop.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=1))


if __name__ == "__main__":
    main()
