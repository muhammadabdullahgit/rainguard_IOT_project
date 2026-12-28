"""Runs the digital twin against the real broker, with offline buffering, commands and OTA."""
from __future__ import annotations

import json
import logging
import os
import queue
import threading
import time
import urllib.request
from collections import deque

from security.sign_firmware import verify
from services.common import bus
from services.sim.device import Twin

log = logging.getLogger("twin")
ID = os.environ.get("DEVICE_ID", "rg-twin-01")
OTA_URL = os.environ.get("OTA_URL", "https://ota:8443")
TELEMETRY_S = float(os.environ.get("TELEMETRY_S", "2"))
MAX_CMD_AGE_MS = 30_000


class Node:
    def __init__(self):
        self.twin = Twin(os.environ.get("SCENARIO", "clear"), dry_hold_s=float(os.environ.get("DRY_HOLD_S", "30")))
        self.version, self.seq = "1.0.0", 0
        self.inbox: queue.Queue = queue.Queue()
        self.backlog: deque = deque(maxlen=300)  # store-and-forward while offline
        self.seen: deque = deque(maxlen=32)
        self.online = threading.Event()
        self.offline_until = 0.0
        self.boot = time.monotonic()
        c = self.mq = bus.make_client(ID)
        c.will_set(bus.topic(ID, "status"), bus.dumps({"online": False}), qos=1, retain=True)
        c.on_connect, c.on_disconnect, c.on_message = self._up, self._down, self._msg

    def _up(self, c, *_):
        c.subscribe([(bus.topic(ID, "cmd"), 1), (bus.topic(ID, "sim"), 1)])
        c.publish(bus.topic(ID, "status"), bus.dumps(
            {"online": True, "ver": self.version, "kind": "twin"}), qos=1, retain=True)
        self.online.set()
        log.info("connected, %d buffered messages to send", len(self.backlog))

    def _down(self, *_):
        self.online.clear()

    def _msg(self, _c, _u, msg):
        p = bus.parse(msg)
        if p:
            self.inbox.put((p[1], p[2]))

    def send(self, leaf, body, qos=1):
        self.seq += 1
        body = {"v": 1, "seq": self.seq, "ts": bus.now_ms(), **body}
        if self.online.is_set():
            self.mq.publish(bus.topic(ID, leaf), bus.dumps(body), qos=qos)
        else:
            self.backlog.append((leaf, {**body, "late": True}))

    def flush(self):
        for _ in range(20):  # paced so a long outage does not flood the link
            if not (self.backlog and self.online.is_set()):
                return
            leaf, body = self.backlog.popleft()
            self.mq.publish(bus.topic(ID, leaf), bus.dumps(body), qos=1)

    def on_command(self, body):
        cid, cmd = str(body.get("id", ""))[:40], str(body.get("cmd", ""))[:16]
        age = bus.now_ms() - body.get("ts", 0) if isinstance(body.get("ts"), int) else None
        if not cid or age is None or abs(age) > MAX_CMD_AGE_MS:
            result = "STALE"
        elif cid in self.seen:
            result = "DUPLICATE"
        elif cmd == "OTA_CHECK":
            threading.Thread(target=self.ota, daemon=True).start()
            result = "OK"
        else:
            result = self.twin.command(cmd)
        if cid:
            self.seen.append(cid)
        self.send("ack", {"id": cid, "cmd": cmd, "result": result})

    def ota(self):
        try:
            ctx = bus.tls_context(ID)
            with urllib.request.urlopen(f"{OTA_URL}/twin.json", context=ctx, timeout=10) as r:
                m = json.load(r)
            pub = open(f"{bus.CERTS}/ota_signing.pub", "rb").read()
            result = verify(m, None, pub, "twin", self.version)  # cheap checks before the download
            if result == "OK":
                with urllib.request.urlopen(f"{OTA_URL}/{m['file']}", context=ctx, timeout=30) as r:
                    result = verify(m, r.read(), pub, "twin", self.version)
        except (OSError, ValueError, KeyError) as e:
            log.warning("OTA failed: %s", e)
            self.send("event", {"type": "OTA", "result": "DOWNLOAD_ERROR"})
            return
        old = self.version
        if result == "OK":
            self.version = m["version"]
            self.mq.publish(bus.topic(ID, "status"), bus.dumps(
                {"online": True, "ver": self.version, "kind": "twin"}), qos=1, retain=True)
        self.send("event", {"type": "OTA", "result": result, "from_ver": old, "ver": self.version})
        log.info("OTA %s -> %s: %s", old, m.get("version"), result)

    def on_sim(self, body):
        self.twin.apply(body)
        if "offline_s" in body:
            self.offline_until = time.monotonic() + min(120.0, float(body["offline_s"]))
            self.online.clear()
            self.mq.disconnect()
            log.info("network outage injected")

    def run(self):
        bus.connect(self.mq)
        self.mq.loop_start()
        next_tick, next_tel = time.monotonic(), 0.0
        while True:
            while not self.inbox.empty():
                leaf, body = self.inbox.get()
                try:
                    self.on_command(body) if leaf == "cmd" else self.on_sim(body)
                except (TypeError, ValueError) as e:
                    log.warning("ignored malformed %s: %s", leaf, e)
            if self.offline_until and time.monotonic() >= self.offline_until:
                self.offline_until = 0.0
                self.mq.loop_stop()
                bus.connect(self.mq)
                self.mq.loop_start()

            self.twin.tick()
            for tr in self.twin.fsm.transitions():
                self.send("event", {"type": "STATE", **tr})
                log.info("%s -> %s (%s)", tr["from"], tr["to"], tr["reason"])
            if time.monotonic() >= next_tel:
                next_tel = time.monotonic() + TELEMETRY_S
                self.send("telemetry", {**self.twin.telemetry(), "up_s": int(time.monotonic() - self.boot),
                                        "scenario": self.twin.weather.kind}, qos=0)
            self.flush()
            next_tick += Twin.TICK_MS / 1000
            time.sleep(max(0.0, next_tick - time.monotonic()))


if __name__ == "__main__":
    Node().run()
