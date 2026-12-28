"""ctypes binding to the firmware core (firmware/lib/rainguard_core).

The digital twin, the evaluation scripts and the tests all run the exact C++ sources
that are compiled into the ESP32 image, so results carry over to the firmware logic.
"""
from __future__ import annotations

import ctypes as C
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "firmware" / "lib" / "rainguard_core" / "src"

CLASSES = ["CLEAR", "RISK", "RAIN"]
STATES = ["RETRACTED", "EXTENDING", "EXTENDED", "RETRACTING", "FAULT"]
MODES = ["AUTO", "MANUAL"]
REASONS = ["BOOT", "RAIN", "DRY", "MANUAL", "END_STOP", "JAM", "RETRY", "RESET"]
CMD_RESULTS = ["OK", "REJECTED_RAIN", "REJECTED_FAULT", "INVALID"]


class CDecision(C.Structure):
    _fields_ = [("cls", C.c_int32), ("prob", C.c_float * 3), ("raining", C.c_int32),
                ("overridden", C.c_int32), ("sensor_fault", C.c_int32), ("degraded", C.c_int32)]


class CTransition(C.Structure):
    _fields_ = [("frm", C.c_int32), ("to", C.c_int32), ("reason", C.c_int32),
                ("t_ms", C.c_uint32), ("travel_ms", C.c_uint32)]


def build(out: Path) -> Path:
    cmd = ["g++", "-O2", "-std=c++11", "-Wall", "-Wextra", "-Werror", "-shared", "-fPIC",
           *map(str, sorted(SRC.glob("*.cpp"))), "-o", str(out)]
    subprocess.run(cmd, check=True)
    return out


def _load() -> C.CDLL:
    prebuilt = os.environ.get("RG_CORE_LIB")  # set in the Docker image
    path = Path(prebuilt) if prebuilt else build(Path(tempfile.mkdtemp()) / "librgcore.so")
    lib = C.CDLL(str(path))
    vp, u32, f32, i32 = C.c_void_p, C.c_uint32, C.c_float, C.c_int
    sig = {
        "rg_detector_new": (vp, [u32]), "rg_detector_free": (None, [vp]),
        "rg_detector_update": (None, [vp, u32, f32, f32, f32, f32, i32, i32, C.POINTER(CDecision)]),
        "rg_fx_new": (vp, []), "rg_fx_free": (None, [vp]),
        "rg_fx_push": (i32, [vp, u32, f32, f32, f32, f32, C.POINTER(f32)]),
        "rg_classify": (i32, [C.POINTER(f32), C.POINTER(f32)]),
        "rg_dew_point": (f32, [f32, f32]),
        "rg_fsm_new": (vp, []), "rg_fsm_free": (None, [vp]),
        "rg_fsm_tick": (i32, [vp, u32, f32, i32]),
        "rg_fsm_command": (i32, [vp, C.c_char_p, u32, i32]),
        "rg_fsm_state": (i32, [vp]), "rg_fsm_mode": (i32, [vp]),
        "rg_fsm_pop": (i32, [vp, C.POINTER(CTransition)]),
    }
    for name, (res, args) in sig.items():
        fn = getattr(lib, name)
        fn.restype, fn.argtypes = res, args
    return lib


if sys.platform == "win32":
    raise ImportError("Run this inside Docker (see README); the core library is built for Linux.")
lib = _load()


class Detector:
    def __init__(self, dry_hold_ms: int = 120_000):
        self._p = lib.rg_detector_new(dry_hold_ms)

    def update(self, t_ms, wet, temp, hum, light, wet_ok=True, dht_ok=True) -> CDecision:
        d = CDecision()
        lib.rg_detector_update(self._p, int(t_ms) & 0xFFFFFFFF, wet, temp, hum, light, wet_ok, dht_ok, C.byref(d))
        return d

    def __del__(self):
        lib.rg_detector_free(self._p)


class Features:
    def __init__(self):
        self._p, self._buf = lib.rg_fx_new(), (C.c_float * 8)()

    def push(self, t_ms, wet, temp, hum, light):
        ok = lib.rg_fx_push(self._p, int(t_ms) & 0xFFFFFFFF, wet, temp, hum, light, self._buf)
        return list(self._buf) if ok else None

    def __del__(self):
        lib.rg_fx_free(self._p)


def classify(features) -> tuple[int, list[float]]:
    p = (C.c_float * 3)()
    return lib.rg_classify((C.c_float * 8)(*features), p), list(p)


class Fsm:
    def __init__(self):
        self._p = lib.rg_fsm_new()

    def tick(self, now, pos, raining) -> int:
        return lib.rg_fsm_tick(self._p, int(now) & 0xFFFFFFFF, pos, raining)

    def command(self, cmd: str, now, raining) -> str:
        return CMD_RESULTS[lib.rg_fsm_command(self._p, cmd.encode(), int(now) & 0xFFFFFFFF, raining)]

    @property
    def state(self) -> str:
        return STATES[lib.rg_fsm_state(self._p)]

    @property
    def mode(self) -> str:
        return MODES[lib.rg_fsm_mode(self._p)]

    def transitions(self):
        t = CTransition()
        while lib.rg_fsm_pop(self._p, C.byref(t)):
            yield {"from": STATES[t.frm], "to": STATES[t.to], "reason": REASONS[t.reason],
                   "travel_ms": t.travel_ms}

    def __del__(self):
        lib.rg_fsm_free(self._p)
