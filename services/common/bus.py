"""MQTT over mutual TLS, shared by all Python services."""
from __future__ import annotations

import json
import logging
import os
import ssl
import time

import paho.mqtt.client as mqtt

PREFIX = "rainguard/v1"
CERTS = os.environ.get("RG_CERTS", "certs")
HOST = os.environ.get("MQTT_HOST", "localhost")
PORT = int(os.environ.get("MQTT_PORT", "8883"))

logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"),
                    format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def tls_context(identity: str | None) -> ssl.SSLContext:
    ctx = ssl.create_default_context(cafile=f"{CERTS}/ca.crt")
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    if identity:
        ctx.load_cert_chain(f"{CERTS}/{identity}.crt", f"{CERTS}/{identity}.key")
    return ctx


def make_client(identity: str, client_id: str | None = None) -> mqtt.Client:
    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id or identity)
    c.tls_set_context(tls_context(identity))
    c.reconnect_delay_set(1, 30)
    return c


def connect(c: mqtt.Client, retries: int = 30):
    for i in range(retries):
        try:
            c.connect(HOST, PORT, keepalive=30)
            return
        except OSError as e:
            logging.warning("broker not reachable (%s), retry %d", e, i + 1)
            time.sleep(2)
    raise SystemExit("broker unreachable")


def topic(device: str, leaf: str) -> str:
    return f"{PREFIX}/{device}/{leaf}"


def now_ms() -> int:
    return time.time_ns() // 1_000_000


def dumps(o) -> str:
    return json.dumps(o, separators=(",", ":"))


def parse(msg) -> tuple[str, str, dict] | None:
    """(device, leaf, body) for a well-formed project message, else None."""
    parts = msg.topic.split("/")
    try:
        body = json.loads(msg.payload)
    except (ValueError, UnicodeDecodeError):
        return None
    if len(parts) != 4 or not isinstance(body, dict):
        return None
    return parts[2], parts[3], body
