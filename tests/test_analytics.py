import json
import random

import pytest

from services.analytics.detectors import EwmaZ, Flatline, TravelTrend, WetContext
from services.analytics.main import Analytics, line, validate
from services.common import bus

GOOD = {"wet": 3.0, "temp": 25.0, "hum": 50.0, "light": 80.0, "pos": 0, "cls": "CLEAR", "state": "RETRACTED"}


@pytest.fixture
def rig():
    stored, alerts = [], []
    a = Analytics(stored.append, lambda t, p: alerts.append((t, json.loads(p))))
    a.stored, a.alerts = stored, alerts
    return a


def test_validation():
    assert validate(GOOD) is None
    assert validate({**GOOD, "hum": 140}) == "hum out of range"
    assert validate({**GOOD, "wet": "3"}) == "wet out of range"
    assert validate({**GOOD, "temp": float("nan")}) == "temp out of range"
    assert validate({k: v for k, v in GOOD.items() if k != "pos"}) == "missing pos"


def test_line_protocol_cannot_be_injected():
    ln = line("event", "a b,c=d", {"reason": 'x" 1\nevil v=1', "unknown": "dropped", "pos": 5}, 7)
    assert ln == 'event,device=a\\ b\\,c\\=d reason="x\\" 1 evil v=1",pos=5.0 7'


def test_ewma_flags_spike_but_not_noise(rig):
    d, rng = EwmaZ(), random.Random(1)
    assert not any(d.update(25 + rng.gauss(0, 0.2)) for _ in range(500))
    assert d.update(40) > 5
    for i in range(60):  # a lasting jump raises one alert, not one per sample
        rig.handle("d", "telemetry", {**GOOD, "hum": 50.0 if i < 50 else 90.0})
    assert [a["msg"] for _, a in rig.alerts] == ["sudden humidity change to 90.0"]


def test_flatline_fires_once():
    f = Flatline(n=5)
    assert [f.update(1.0) for _ in range(8)].count(True) == 1


def test_wet_context():
    w = WetContext(n=3)
    assert [w.update(50, c) for c in ("RAIN", "CLEAR", "CLEAR", "CLEAR")] == [False, False, False, True]


def test_travel_trend_alerts_once_on_wear():
    t = TravelTrend()
    assert not any(t.update(x) for x in (4000, 4000, 4100, 4000, 4050, 4000))
    hits = [t.update(x) for x in (5500, 5600, 5700, 5800)]
    assert sum(h is not None for h in hits) == 1


def test_bad_telemetry_is_rejected_and_not_stored(rig):
    rig.handle("rg-twin-01", "telemetry", {**GOOD, "hum": 900})
    assert rig.stats["rejected"] == 1 and rig.stored == []


def test_implausible_device_time_is_replaced(rig):
    rig.handle("rg-twin-01", "telemetry", {**GOOD, "ts": 5})
    assert abs(int(rig.stored[0].split()[-1]) - bus.now_ms()) < 2000


def test_jam_and_last_will_raise_alerts(rig):
    rig.handle("d", "event", {"type": "STATE", "from": "EXTENDING", "to": "FAULT", "reason": "JAM", "travel_ms": 0})
    rig.handle("d", "status", {"online": True, "ver": "1.0.0"})
    rig.handle("d", "status", {"online": False})
    assert [a["kind"] for _, a in rig.alerts] == ["COVER_JAM", "OFFLINE"]
    assert rig.alerts[0][0] == "rainguard/v1/d/alert"
