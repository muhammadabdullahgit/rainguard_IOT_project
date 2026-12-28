"""Stream analytics: validate MQTT messages, store them in InfluxDB, raise alerts."""
from __future__ import annotations

import logging
import math
import os
import threading
import time
from collections import deque

import requests

from services.analytics.detectors import EwmaZ, Flatline, TravelTrend, WetContext
from services.common import bus

log = logging.getLogger("analytics")
RANGES = {"wet": (0, 100), "temp": (-40, 80), "hum": (0, 100), "light": (0, 100), "pos": (0, 100),
          "conf": (0, 1), "infer_us": (0, 1e7), "rssi": (-120, 0), "heap": (0, 1e7), "up_s": (0, 1e10)}
REQUIRED = ("wet", "temp", "hum", "light", "pos")
TEXT = {"cls", "state", "mode", "type", "from", "to", "reason", "result", "ver", "from_ver", "scenario",
        "kind", "severity", "msg", "cmd"}


def validate(body: dict) -> str | None:
    """None when a telemetry body is acceptable, else the reason it is not."""
    for k in REQUIRED:
        if k not in body:
            return f"missing {k}"
    for k, (lo, hi) in RANGES.items():
        if k in body:
            v = body[k]
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not lo <= v <= hi:
                return f"{k} out of range"
    return None


def line(measurement: str, device: str, body: dict, ts_ms: int) -> str:
    """InfluxDB line protocol with a fixed set of accepted keys."""
    tag = device.replace("\\", "").replace(" ", "\\ ").replace(",", "\\,").replace("=", "\\=")
    f = []
    for k, v in body.items():
        if isinstance(v, bool):
            f.append(f"{k}={'true' if v else 'false'}")
        elif isinstance(v, (int, float)) and k not in ("ts", "v"):
            f.append(f"{k}={float(v)}")
        elif k in TEXT and isinstance(v, str):
            s = v[:120].replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")
            f.append(f'{k}="{s}"')
    return f"{measurement},device={tag} {','.join(f)} {ts_ms}"


class Influx:
    """Batches writes; keeps a bounded backlog while the database is away."""

    def __init__(self):
        self.url = os.environ.get("INFLUX_URL", "http://influxdb:8086")
        self.params = {"org": os.environ.get("INFLUX_ORG", "rainguard"),
                       "bucket": os.environ.get("INFLUX_BUCKET", "telemetry"), "precision": "ms"}
        self.headers = {"Authorization": f"Token {os.environ.get('INFLUX_TOKEN', '')}"}
        self.buf: deque = deque(maxlen=20_000)
        threading.Thread(target=self._loop, daemon=True).start()

    def add(self, ln: str):
        self.buf.append(ln)

    def _loop(self):
        while True:
            time.sleep(1)
            batch = [self.buf.popleft() for _ in range(min(len(self.buf), 1000))]
            if not batch:
                continue
            try:
                r = requests.post(f"{self.url}/api/v2/write", params=self.params, headers=self.headers,
                                  data="\n".join(batch).encode(), timeout=5)
                if r.status_code == 400:
                    log.error("InfluxDB rejected a batch: %s", r.text[:200])  # retrying cannot help
                    continue
                r.raise_for_status()
            except requests.RequestException as e:
                log.warning("InfluxDB write failed, keeping %d lines: %s", len(batch), e)
                self.buf.extendleft(reversed(batch))


class DeviceState:
    def __init__(self):
        self.z = {"temp": EwmaZ(), "hum": EwmaZ(min_std=1.0)}
        self.flat = {"wet": Flatline(), "light": Flatline()}
        self.ctx, self.travel = WetContext(), TravelTrend()
        self.online = None
        self.jumping: set[str] = set()


class Analytics:
    def __init__(self, store, publish):
        self.store, self.publish = store, publish
        self.dev: dict[str, DeviceState] = {}
        self.stats = {"ok": 0, "rejected": 0, "alerts": 0}

    def alert(self, device, kind, severity, msg, ts):
        body = {"v": 1, "ts": ts, "kind": kind, "severity": severity, "msg": msg}
        self.publish(bus.topic(device, "alert"), bus.dumps(body))
        self.store(line("alert", device, body, ts))
        self.stats["alerts"] += 1
        log.info("ALERT %s %s: %s", device, kind, msg)

    def handle(self, device: str, leaf: str, body: dict):
        now = bus.now_ms()
        ts = body.get("ts")
        # Trust device time only when plausible: not before 2024 and not in the future.
        if isinstance(ts, bool) or not isinstance(ts, int) or not 1_704_067_200_000 < ts < now + 5_000:
            ts = now
        s = self.dev.setdefault(device, DeviceState())

        if leaf == "telemetry":
            why = validate(body)
            if why:
                self.stats["rejected"] += 1
                log.warning("rejected telemetry from %s: %s", device, why)
                return
            self.stats["ok"] += 1
            if not body.get("late"):
                body = {**body, "ingest_ms": max(0, now - ts)}
            self.store(line("telemetry", device, body, ts))
            for k, det in s.z.items():
                score = det.update(body[k]) if body.get("dht_ok", True) else None
                if score is not None and k not in s.jumping:  # one alert per jump, not one per sample
                    name = {"temp": "temperature", "hum": "humidity"}[k]
                    self.alert(device, "POINT_ANOMALY", "warning", f"sudden {name} change to {body[k]}", ts)
                (s.jumping.discard if score is None else s.jumping.add)(k)
            if device.startswith("rg-twin"):  # Wokwi potentiometers are legitimately constant
                for k, det in s.flat.items():
                    if det.update(body[k]):
                        self.alert(device, "FLATLINE", "warning", f"{k} has not changed for {det.n} samples", ts)
            if s.ctx.update(body["wet"], str(body.get("cls"))):
                self.alert(device, "WET_WITHOUT_RAIN", "info", "plate wet without rain: dew, splash or dirt", ts)
        elif leaf == "event":
            self.store(line("event", device, body, ts))
            if body.get("to") == "FAULT":
                self.alert(device, "COVER_JAM", "critical", "cover did not reach its end stop in time", ts)
            t = body.get("travel_ms")
            if isinstance(t, int) and 0 < t < 60_000:
                ratio = s.travel.update(t)
                if ratio:
                    self.alert(device, "ACTUATOR_WEAR", "warning", f"cover travel is {ratio:.2f}x its baseline", ts)
            if body.get("type") == "OTA" and body.get("result") not in ("OK", "NOT_NEWER"):
                self.alert(device, "OTA_REFUSED", "critical", f"update refused: {body.get('result')}", ts)
        elif leaf == "status":
            online = bool(body.get("online"))
            self.store(line("status", device, {"online": online, "ver": str(body.get("ver", ""))}, now))
            if s.online and not online:
                self.alert(device, "OFFLINE", "critical", "device lost (MQTT last will)", now)
            s.online = online
        elif leaf == "ack":
            self.store(line("ack", device, body, ts))


def main():
    influx = Influx()
    c = bus.make_client("analytics")
    a = Analytics(influx.add, lambda t, p: c.publish(t, p, qos=1))

    def on_connect(cl, *_):
        cl.subscribe([(f"{bus.PREFIX}/+/{x}", 1) for x in ("telemetry", "event", "status", "ack")])
        log.info("subscribed")

    def on_message(_c, _u, msg):
        p = bus.parse(msg)
        if not p:
            a.stats["rejected"] += 1
            return
        try:
            a.handle(*p)
        except Exception:  # one bad message must not stop the stream
            log.exception("failed on %s", msg.topic)

    c.on_connect, c.on_message = on_connect, on_message
    bus.connect(c)
    c.loop_forever()


if __name__ == "__main__":
    main()
