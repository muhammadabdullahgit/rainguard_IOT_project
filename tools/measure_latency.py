"""Measure command round trip and telemetry delivery on the running stack.

    docker compose run --rm tests python -m tools.measure_latency
"""
from __future__ import annotations

import json
import queue
import random
import statistics as st
import sys
import time
import uuid

from services.common import bus

DEVICE = "rg-twin-01"


def summary(v):
    v = sorted(v)
    return {"n": len(v), "median_ms": round(st.median(v), 1), "p95_ms": round(v[int(0.95 * (len(v) - 1))], 1),
            "max_ms": round(v[-1], 1)}


def main(n=200):
    acks, tel = queue.Queue(), []
    c = bus.make_client("tester", "tester-latency")

    def on_message(_c, _u, m):
        now, p = time.time_ns() / 1e6, bus.parse(m)
        if not p:
            return
        if p[1] == "ack":
            acks.put((now, p[2]["id"]))
        elif p[1] == "telemetry" and not p[2].get("late"):
            tel.append(max(0.0, now - p[2]["ts"]))

    ready = queue.Queue()
    c.on_message, c.on_subscribe = on_message, lambda *a: ready.put(1)
    bus.connect(c)
    c.subscribe([(bus.topic(DEVICE, "ack"), 1), (bus.topic(DEVICE, "telemetry"), 1)])
    c.loop_start()
    ready.get(timeout=10)
    rtt, lost = [], 0
    for _ in range(n):
        cid, t0 = uuid.uuid4().hex, time.time_ns() / 1e6
        c.publish(bus.topic(DEVICE, "cmd"), bus.dumps({"id": cid, "cmd": "AUTO", "ts": bus.now_ms()}), 1)
        try:
            while True:
                t, got = acks.get(timeout=3)
                if got == cid:
                    rtt.append(t - t0)
                    break
        except queue.Empty:
            lost += 1
        time.sleep(random.uniform(0.05, 0.25))  # avoid locking onto the 100 ms control period
    c.loop_stop()
    print(json.dumps({"command_round_trip": summary(rtt), "commands_lost": lost, "telemetry_delivery": summary(tel)},
                     indent=2))


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 200)
