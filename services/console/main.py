"""Operator console: live state over server-sent events, commands and scenario control.

Compose publishes it on 127.0.0.1 only. It has no login of its own, so put an
authenticating proxy in front before exposing it to a network.
"""
from __future__ import annotations

import asyncio
import uuid
from collections import deque
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from services.common import bus

STATIC = Path(__file__).parent / "static"


class Hub:
    def __init__(self):
        self.devices: dict[str, dict] = {}
        self.log: deque = deque(maxlen=60)
        self.clients: set[asyncio.Queue] = set()
        self.sent: dict[str, int] = {}
        self.loop: asyncio.AbstractEventLoop | None = None

    def ingest(self, device, leaf, body):
        d = self.devices.setdefault(device, {"status": {}, "telemetry": {}})
        if leaf in ("status", "telemetry"):
            if body.get("late"):
                return
            d[leaf] = body
        else:
            if leaf == "ack" and body.get("id") in self.sent:
                body = {**body, "rtt_ms": bus.now_ms() - self.sent.pop(body["id"])}
            self.log.append({"device": device, "leaf": leaf, **body})
        out = bus.dumps({"device": device, "leaf": leaf, "body": body})
        for q in list(self.clients):
            if q.qsize() < 200:  # a stalled browser tab must not grow memory
                q.put_nowait(out)


hub = Hub()
mq = None


@asynccontextmanager
async def lifespan(_app):
    global mq
    hub.loop = asyncio.get_running_loop()
    mq = bus.make_client("console")
    mq.on_connect = lambda c, *_: c.subscribe(
        [(f"{bus.PREFIX}/+/{x}", 1) for x in ("telemetry", "event", "status", "ack", "alert")])

    def on_message(_c, _u, m):
        p = bus.parse(m)
        if p:
            hub.loop.call_soon_threadsafe(hub.ingest, *p)

    mq.on_message = on_message
    await asyncio.to_thread(bus.connect, mq)
    mq.loop_start()
    yield
    mq.loop_stop()


app = FastAPI(title="RainGuard console", lifespan=lifespan)


class Cmd(BaseModel):
    cmd: Literal["EXTEND", "RETRACT", "AUTO", "RESET", "OTA_CHECK"]


class Sim(BaseModel):
    scenario: Literal["clear", "cloudy", "shower", "drizzle", "storm", "dew", "splash", "humid"] | None = None
    onset_s: float | None = Field(None, ge=0, le=1000)
    seed: int | None = Field(None, ge=0, le=100000)
    jam: bool | None = None
    wet_fault: bool | None = None
    dht_fault: bool | None = None
    wear: float | None = Field(None, ge=0, le=0.45)
    offline_s: float | None = Field(None, ge=1, le=120)


def known(device: str):
    if device not in hub.devices:
        raise HTTPException(404, "unknown device")


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/api/health")
def health():
    return {"mqtt": bool(mq and mq.is_connected()), "devices": len(hub.devices)}


@app.get("/api/devices")
async def devices():
    return {"devices": hub.devices, "log": list(hub.log)}


@app.post("/api/devices/{device}/cmd", status_code=202)
async def command(device: str, c: Cmd):
    known(device)
    cid, ts = uuid.uuid4().hex, bus.now_ms()
    hub.sent[cid] = ts
    if len(hub.sent) > 200:
        hub.sent.pop(next(iter(hub.sent)))
    mq.publish(bus.topic(device, "cmd"), bus.dumps({"id": cid, "ts": ts, "cmd": c.cmd}), qos=1)
    return {"id": cid}


@app.post("/api/devices/{device}/sim", status_code=202)
async def simulate(device: str, s: Sim):
    known(device)
    if not device.startswith("rg-twin"):
        raise HTTPException(409, "only digital twins accept simulation control")
    mq.publish(bus.topic(device, "sim"), bus.dumps(s.model_dump(exclude_none=True)), qos=1)
    return {}


@app.get("/api/stream")
async def stream():
    q: asyncio.Queue = asyncio.Queue()

    async def gen():
        hub.clients.add(q)
        try:
            yield ": hello\n\n"
            while True:
                try:
                    yield f"data: {await asyncio.wait_for(q.get(), 15)}\n\n"
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"
        finally:
            hub.clients.discard(q)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})
