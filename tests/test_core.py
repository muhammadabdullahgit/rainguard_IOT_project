"""Firmware core: features, int8 model, rain decision. Runs the real C++ through ctypes."""
import json
import math
from pathlib import Path

import numpy as np
import pytest

from ml.weather import Scenario
from services.common.core import Detector, Features, classify, lib

GOLDEN = json.loads((Path(__file__).parents[1] / "ml/artifacts/golden.json").read_text())


def feed(det, seconds, wet, t0=0, temp=30, hum=45, light=85, **ok):
    d = None
    for i in range(int(seconds * 2)):
        d = det.update(t0 + i * 500, wet(i / 2) if callable(wet) else wet, temp, hum, light, **ok)
    return d, t0 + int(seconds * 1000)


@pytest.mark.parametrize("t,rh,expected", [(20, 50, 9.3), (30, 80, 26.2), (10, 100, 10.0)])
def test_dew_point_matches_published_values(t, rh, expected):
    assert lib.rg_dew_point(t, rh) == pytest.approx(expected, abs=0.15)


def test_features_on_a_known_ramp():
    fx, f = Features(), None
    for i in range(20):
        f = fx.push(i * 500, 10 + i, 25, 60, 50)  # +1 % per sample = +20 % per 10 s
    mean, slope, rough, hum, hum_trend, spread, light, light_trend = f
    assert mean == pytest.approx(19.5)
    assert slope == pytest.approx(20.0, rel=1e-3)
    assert rough == pytest.approx(1.0)
    assert (hum, light) == (60, 50)
    assert (hum_trend, light_trend) == (0, 0)
    assert spread == pytest.approx(25 - lib.rg_dew_point(25, 60))


def test_no_features_until_the_window_is_full():
    fx = Features()
    assert [fx.push(i * 500, 0, 25, 50, 50) is not None for i in range(20)] == [False] * 19 + [True]


def test_model_reproduces_golden_vectors():
    assert [classify(f)[0] for f in GOLDEN["features"]] == GOLDEN["classes"]


def test_probabilities_are_a_distribution_even_for_extreme_inputs():
    for f in ([1e9] * 8, [-1e9] * 8, [0] * 8):
        _, p = classify(f)
        assert sum(p) == pytest.approx(1, abs=1e-5) and all(0 <= x <= 1 for x in p)


def test_dry_weather_is_not_rain():
    d, _ = feed(Detector(), 60, 2)
    assert not d.raining


@pytest.mark.parametrize("kind,limit_s", [("storm", 6), ("shower", 12), ("drizzle", 25)])
def test_rain_is_detected_in_time(kind, limit_s):
    for seed in range(5000, 5010):
        sc, det = Scenario(kind, seed), Detector()
        for r in sc:
            d = det.update(round(r.t * 1000), r.wet, r.temp, r.hum, r.light)
            if r.t >= sc.onset and d.raining:
                assert r.t - sc.onset <= limit_s
                break
        else:
            pytest.fail(f"{kind} seed {seed} was never detected")


def test_hard_limit_works_without_the_model():
    det = Detector()
    _, t = feed(det, 30, 2, hum=20)
    d, t = feed(det, 9, 90, t, hum=20)
    assert not d.overridden
    d, _ = feed(det, 2, 90, t, hum=20)
    assert d.overridden and d.raining


def test_broken_rain_plate_fails_safe_after_debounce():
    det = Detector()
    _, t = feed(det, 30, 2)
    d, t = feed(det, 2.5, 0, t, wet_ok=False)
    assert not d.raining  # a glitch is ignored
    d, t = feed(det, 1, 0, t, wet_ok=False)
    assert d.sensor_fault and d.raining
    d, t = feed(det, 60, 2, t)
    assert d.raining and not d.sensor_fault  # still held after recovery
    d, _ = feed(det, 70, 2, t)
    assert not d.raining


def test_dht_failure_degrades_to_threshold():
    det = Detector()
    _, t = feed(det, 30, 2)
    d, t = feed(det, 5, 10, t, dht_ok=False)
    assert d.degraded and not d.raining
    d, _ = feed(det, 5, 50, t, dht_ok=False)
    assert d.degraded and d.raining


def test_nan_free_when_dht_never_answers():
    d, _ = feed(Detector(), 30, 50, dht_ok=False)
    assert d.raining and all(math.isfinite(p) for p in d.prob)


def test_rain_clears_only_after_dry_hold():
    det = Detector(dry_hold_ms=30_000)
    _, t = feed(det, 30, 2, dht_ok=True)
    d, t = feed(det, 12, 95, t)
    assert d.raining
    d, t = feed(det, 25, 2, t)
    assert d.raining
    d, _ = feed(det, 15, 2, t)
    assert not d.raining


def test_millis_wraparound_is_harmless():
    det, rng = Detector(), np.random.default_rng(0)
    for i in range(200):
        d = det.update((2**32 - 50_000 + i * 500) % 2**32, 2 + rng.random(), 30, 45, 85)
    assert not d.raining and all(math.isfinite(p) for p in d.prob)
