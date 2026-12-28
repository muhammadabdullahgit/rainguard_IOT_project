"""Synthetic micro-weather generator shared by model training and the digital twin.

There is no public data set that pairs a resistive rain plate with DHT22 and LDR
readings, so the project generates its own. Each scenario combines simple physical
relations (evaporation, dew-point spread, cloud cover) with sensor noise, gain spread
and offsets drawn at random. Label rules are in `label()`.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

DT = 0.5  # s, the firmware's sampling period
CLEAR, RISK, RAIN = 0, 1, 2
CLASS_NAMES = ["CLEAR", "RISK", "RAIN"]
RISK_HORIZON_S = 300  # RISK means rain starts within five minutes

KINDS = ("clear", "cloudy", "shower", "drizzle", "storm", "dew", "splash", "humid")
RAINY = ("shower", "drizzle", "storm")


def dew_point(t: float, rh: float) -> float:
    g = math.log(max(rh, 1.0) / 100.0) + 17.62 * t / (243.12 + t)
    return 243.12 * g / (17.62 - g)


@dataclass
class Reading:
    t: float
    wet: float
    temp: float
    hum: float
    light: float
    intensity: float  # ground truth, mm/h
    label: int


class Scenario:
    """Steps one weather episode at 2 Hz. Same kind + seed always gives the same data."""

    def __init__(self, kind: str, seed: int, duration_s: float = 1500.0,
                 onset_s: float | None = None):
        if kind not in KINDS:
            raise ValueError(f"unknown scenario {kind!r}, expected one of {KINDS}")
        self.kind, self.duration = kind, duration_s
        r = self.rng = np.random.default_rng([seed, KINDS.index(kind)])
        self.t = 0.0
        self.rainy = kind in RAINY
        self.onset = self.end = math.inf
        if self.rainy:
            self.onset = onset_s if onset_s is not None else r.uniform(330, 0.5 * duration_s)
            self.end = self.onset + r.uniform(180, 420)
        self.peak = {"shower": r.uniform(4, 15), "drizzle": r.uniform(0.6, 2.5),
                     "storm": r.uniform(20, 60)}.get(kind, 0.0)
        self.ramp = {"shower": 25, "drizzle": 60, "storm": 8}.get(kind, 1) * r.uniform(0.6, 1.5)

        night = kind == "dew" or (kind != "clear" and r.random() < 0.3)
        self.temp0 = r.uniform(8, 18) if kind == "dew" else r.uniform(16, 38)
        self.hum0 = {"clear": r.uniform(20, 55), "cloudy": r.uniform(45, 75),
                     "dew": r.uniform(93, 99), "splash": r.uniform(25, 75),
                     "humid": r.uniform(80, 95)}.get(kind, r.uniform(50, 82))
        self.light0 = r.uniform(0, 8) if night else r.uniform(55, 95)
        self.cloud = 0.0
        self.cloud_target = {"cloudy": r.uniform(0.3, 0.8), "shower": r.uniform(0.4, 0.8),
                             "drizzle": r.uniform(0.3, 0.7), "storm": r.uniform(0.6, 0.95)}.get(kind, 0.0)
        self.cloud_start = self.onset - r.uniform(150, 420) if self.rainy else r.uniform(100, 700)
        self.hum_rise = r.uniform(6, 20) if self.rainy else (r.uniform(0, 6) if kind == "cloudy" else 0.0)
        self.temp_drop = r.uniform(1, 6) if self.rainy else 0.0

        # Device-to-device spread of the rain plate and its divider.
        self.gain, self.offset = r.uniform(0.85, 1.1), r.uniform(0, 5)
        self.noise = r.uniform(0.2, 0.9)
        self.water = 0.0
        self.dew_rate = r.uniform(0.0004, 0.0012) if kind == "dew" else 0.0
        self.dew_cap = r.uniform(0.25, 0.6)
        self.splashes = sorted(r.uniform(200, duration_s - 200, r.integers(1, 4))) if kind == "splash" else []
        self.hum = self.hum0
        self.temp = self.temp0

    def intensity(self) -> float:
        if not self.onset <= self.t < self.end:
            return 0.0
        rise = min(1.0, (self.t - self.onset) / self.ramp + 0.15)
        fall = min(1.0, (self.end - self.t) / 40.0)
        return self.peak * rise * fall

    def label(self) -> int:
        if self.onset <= self.t < self.end:
            return RAIN
        if self.rainy and 0 < self.onset - self.t <= RISK_HORIZON_S:
            return RISK
        return CLEAR

    def step(self, dt: float = DT) -> Reading:
        r = self.rng
        rain = self.intensity()

        # Clouds build up before rain and thin out afterwards.
        goal = self.cloud_target if self.cloud_start <= self.t < self.end + 60 else 0.0
        self.cloud += (goal - self.cloud) * dt / 90.0
        k = self.cloud / self.cloud_target if self.cloud_target else 0.0
        raining = rain > 0
        hum_goal = min(99.0, self.hum0 + self.hum_rise * k + (10 if raining else 0))
        self.hum += (hum_goal - self.hum) * dt / (60 if raining else 150)
        self.temp += (self.temp0 - self.temp_drop * k - self.temp) * dt / 200.0

        # Water on the plate: Poisson droplet hits, dew growth, splashes, evaporation.
        if raining:
            drops = r.poisson(rain * 0.35 * dt + 0.25 * dt)
            for _ in range(min(drops, 25)):
                self.water += r.uniform(0.01, 0.07) * (1.0 - self.water)
        if self.dew_rate and self.water < self.dew_cap:
            self.water += self.dew_rate * dt
        if self.splashes and self.t >= self.splashes[0]:
            self.splashes.pop(0)
            self.water = min(1.0, self.water + r.uniform(0.35, 0.95))
        dryness = max(0.0, (100 - self.hum) / 100.0) * (0.5 + self.temp / 40.0)
        self.water -= self.water * (0.004 + 0.03 * dryness) * dt
        self.water = float(np.clip(self.water, 0.0, 1.0))

        light = self.light0 * (1 - self.cloud) + r.normal(0, 0.8)
        out = Reading(
            t=self.t,
            wet=float(np.clip(100 * self.water * self.gain + self.offset + r.normal(0, self.noise), 0, 100)),
            temp=float(self.temp + r.normal(0, 0.15)),
            hum=float(np.clip(self.hum + r.normal(0, 0.5), 0, 100)),
            light=float(np.clip(light, 0, 100)),
            intensity=rain,
            label=self.label(),
        )
        self.t += dt
        return out

    def __iter__(self):
        while self.t < self.duration:
            yield self.step()
