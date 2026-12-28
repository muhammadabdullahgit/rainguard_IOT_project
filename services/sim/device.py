"""Digital twin of one RainGuard node: simulated weather and mechanics around the real C++ core.

Pure logic, no networking, so tests can step it as fast as they like.
"""
from __future__ import annotations

import time

from ml.weather import DT, KINDS, Scenario
from services.common.core import CLASSES, Detector, Fsm

NOMINAL_RATE = 25.0  # cover speed, % of travel per second (4 s end to end)


class Twin:
    TICK_MS = 100

    def __init__(self, scenario="clear", seed=1, dry_hold_s=120.0, onset_s=None):
        self.detector = Detector(int(dry_hold_s * 1000))
        self.fsm = Fsm()
        self.now_ms = 0
        self.pos = 0.0
        self.jam = self.wet_fault = self.dht_fault = False
        self.wear = 0.0
        self.decision = None
        self.reading = None
        self.infer_us = 0
        self.dry_hold_s = dry_hold_s
        self.set_scenario(scenario, seed, onset_s)

    def set_scenario(self, kind, seed=1, onset_s=None):
        self.weather = Scenario(kind, seed, onset_s=onset_s)

    def apply(self, cfg: dict):
        """Fault injection and scenario control from the console."""
        if cfg.get("scenario") in KINDS:
            onset = cfg.get("onset_s")
            self.set_scenario(cfg["scenario"], int(cfg.get("seed", 1)),
                              float(onset) if onset is not None else None)
        for k in ("jam", "wet_fault", "dht_fault"):
            if k in cfg:
                setattr(self, k, bool(cfg[k]))
        if "wear" in cfg:
            self.wear = min(0.45, max(0.0, float(cfg["wear"])))

    @property
    def raining(self) -> bool:
        return bool(self.decision and self.decision.raining)

    def command(self, cmd: str) -> str:
        return self.fsm.command(cmd, self.now_ms, self.raining)

    def tick(self) -> bool:
        """Advance 100 ms. Returns True when a new sensor sample was taken."""
        sampled = self.now_ms % int(DT * 1000) == 0
        if sampled:
            if self.weather.t >= self.weather.duration:  # endless run: next episode, next seed
                k = KINDS[(KINDS.index(self.weather.kind) + 1) % len(KINDS)]
                self.set_scenario(k, int(self.now_ms / 1000) % 1000)
            r = self.reading = self.weather.step()
            t0 = time.perf_counter_ns()
            self.decision = self.detector.update(self.now_ms, r.wet, r.temp, r.hum, r.light,
                                                 not self.wet_fault, not self.dht_fault)
            self.infer_us = (time.perf_counter_ns() - t0) // 1000
        motor = self.fsm.tick(self.now_ms, self.pos, self.raining)
        if motor and not self.jam:
            self.pos += motor * NOMINAL_RATE * (1 - self.wear) * self.TICK_MS / 1000
            self.pos = min(100.0, max(0.0, self.pos))
        self.now_ms += self.TICK_MS
        return sampled

    def telemetry(self) -> dict:
        r, d = self.reading, self.decision
        return {"wet": round(r.wet, 1), "temp": round(r.temp, 1), "hum": round(r.hum, 1),
                "light": round(r.light, 1), "cls": CLASSES[d.cls], "conf": round(max(d.prob), 2),
                "rain": bool(d.raining), "ovr": bool(d.overridden), "state": self.fsm.state,
                "mode": self.fsm.mode, "pos": round(self.pos), "infer_us": self.infer_us,
                "wet_ok": not d.sensor_fault, "dht_ok": not d.degraded}
