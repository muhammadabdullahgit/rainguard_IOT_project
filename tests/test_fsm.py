"""Cover state machine and closed-loop behaviour of the digital twin."""
import pytest

from services.common.core import Fsm
from services.sim.device import Twin


class Rig:
    """State machine plus an ideal cover, stepped at the firmware's 100 ms period."""

    def __init__(self, pos=0.0):
        self.f, self.t, self.pos, self.jam, self.rain, self.log = Fsm(), 0, pos, False, False, []

    def run(self, seconds):
        for _ in range(round(seconds * 10)):
            m = self.f.tick(self.t, self.pos, self.rain)
            if not self.jam:
                self.pos = min(100, max(0, self.pos + m * 2.5))
            self.t += 100
            self.log += self.f.transitions()
        return self.f.state

    def cmd(self, c):
        return self.f.command(c, self.t, self.rain)


def test_rain_extends_and_dry_retracts():
    r = Rig()
    assert r.run(1) == "RETRACTED"
    r.rain = True
    assert r.run(0.1) == "EXTENDING"
    assert r.run(5) == "EXTENDED" and r.pos == 100
    assert r.log[-1]["travel_ms"] == pytest.approx(4000, abs=200)
    r.rain = False
    assert r.run(5) == "RETRACTED" and r.pos == 0


def test_rain_during_opening_reverses_at_once():
    r = Rig(pos=100.0)
    r.run(2)
    assert r.f.state == "RETRACTING"
    r.rain = True
    assert r.run(0.1) == "EXTENDING"
    r.run(5)
    assert r.f.state == "EXTENDED" and r.log[-1]["travel_ms"] == 0  # partial travel is not a wear sample


def test_jam_retries_twice_then_latches():
    r = Rig()
    r.run(1)
    r.rain = r.jam = True
    r.run(120)
    assert r.f.state == "FAULT"
    assert [x["reason"] for x in r.log].count("RETRY") == 2
    r.jam = False
    assert r.run(60) == "FAULT"
    assert r.cmd("EXTEND") == "REJECTED_FAULT"
    assert r.cmd("RESET") == "OK"
    assert r.run(6) == "EXTENDED"


def test_jam_that_clears_recovers_by_itself():
    r = Rig()
    r.run(1)
    r.rain = r.jam = True
    r.run(10)
    assert r.f.state == "FAULT"
    r.jam = False
    assert r.run(12) == "EXTENDED"


def test_cannot_be_opened_by_hand_in_rain():
    r = Rig()
    r.rain = True
    r.run(6)
    assert r.cmd("RETRACT") == "REJECTED_RAIN"
    assert r.run(5) == "EXTENDED"


def test_rain_overrides_a_cover_opened_by_hand():
    r = Rig()
    r.cmd("EXTEND")
    r.run(5)
    assert r.cmd("RETRACT") == "OK" and r.run(5) == "RETRACTED" and r.f.mode == "MANUAL"
    r.rain = True
    assert r.run(5) == "EXTENDED" and r.f.mode == "AUTO"


def test_manual_mode_expires():
    r = Rig()
    r.cmd("EXTEND")
    r.run(899)
    assert (r.f.mode, r.f.state) == ("MANUAL", "EXTENDED")
    r.run(10)
    assert (r.f.mode, r.f.state) == ("AUTO", "RETRACTED")


@pytest.mark.parametrize("pos,rain,state", [
    (0, False, "RETRACTED"), (100, True, "EXTENDED"), (40, False, "RETRACTING"), (40, True, "EXTENDING")])
def test_power_up_position(pos, rain, state):
    r = Rig(pos=float(pos))
    r.rain = rain
    assert r.run(0.1) == state


def test_unknown_command_is_refused():
    assert Rig().cmd("OPEN_SESAME") == "INVALID"


def run_twin(twin, seconds):
    seen = []
    for _ in range(int(seconds * 10)):
        twin.tick()
        seen += twin.fsm.transitions()
    return seen


def test_twin_storm_end_to_end():
    tw = Twin("storm", seed=3, onset_s=60)
    run_twin(tw, 60)
    assert tw.fsm.state == "RETRACTED"
    run_twin(tw, 12)
    assert tw.fsm.state == "EXTENDED"


@pytest.mark.parametrize("kind", ["clear", "cloudy", "dew", "humid"])
def test_twin_stays_open_without_rain(kind):
    assert run_twin(Twin(kind, seed=11), 1200) == []


def test_twin_telemetry_shape():
    tw = Twin()
    run_twin(tw, 20)
    t = tw.telemetry()
    assert t["state"] == "RETRACTED" and t["cls"] == "CLEAR" and 0 <= t["wet"] <= 100
