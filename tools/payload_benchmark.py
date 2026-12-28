"""Encoding size, protocol overhead and LoRaWAN airtime for one RainGuard report.

    python -m tools.payload_benchmark

Supports the access-technology and protocol choice in section V of the report.
"""
from __future__ import annotations

import json
import math
import struct

import msgpack

REPORT = {"v": 1, "seq": 1234, "ts": 1767225600000, "wet": 41.3, "temp": 27.4, "hum": 78.2, "light": 36.5,
          "cls": "RAIN", "conf": 0.98, "rain": True, "ovr": False, "state": "EXTENDED", "mode": "AUTO", "pos": 100,
          "infer_us": 43, "wet_ok": True, "dht_ok": True}


def packed(r) -> bytes:
    """12-byte fixed layout: enough for LPWAN, unreadable without the schema."""
    flags = (["CLEAR", "RISK", "RAIN"].index(r["cls"])
             | ["RETRACTED", "EXTENDING", "EXTENDED", "RETRACTING", "FAULT"].index(r["state"]) << 2
             | (r["mode"] == "MANUAL") << 5 | r["wet_ok"] << 6 | r["dht_ok"] << 7)
    return struct.pack("<BHIBbBBB", r["v"], r["seq"] & 0xFFFF, r["ts"] // 1000, round(r["wet"] * 2),
                       round(r["temp"]), round(r["hum"] * 2), round(r["light"] * 2), flags)


def mqtt_publish(payload: int, topic: str, qos: int) -> int:
    body = 2 + len(topic) + (2 if qos else 0) + payload
    return 1 + (1 if body < 128 else 2) + body


def coap_non(payload: int, path: str) -> int:
    opts = sum(1 + (len(s) >= 13) + len(s) for s in path.split("/")) + 1  # Uri-Path + Content-Format
    return 4 + 2 + opts + 1 + payload  # header, 2-byte token, options, payload marker


def lora_airtime_ms(payload: int, sf: int, bw=125_000, cr=1, preamble=8) -> float:
    """Semtech SX127x time-on-air formula. `payload` includes the 13-byte LoRaWAN overhead."""
    ts = 2**sf / bw * 1000
    de = 1 if sf >= 11 else 0
    n = 8 + max(math.ceil((8 * payload - 4 * sf + 28 + 16) / (4 * (sf - 2 * de))) * (cr + 4), 0)
    return (preamble + 4.25 + n) * ts


def main():
    enc = {"JSON": len(json.dumps(REPORT, separators=(",", ":"))), "MessagePack": len(msgpack.packb(REPORT)),
           "packed struct": len(packed(REPORT))}
    topic = "rainguard/v1/rg-esp32-01/telemetry"
    print(f"{'encoding':<15}{'payload':>8}{'MQTT QoS1':>11}{'CoAP NON':>10}   bytes")
    for k, n in enc.items():
        print(f"{k:<15}{n:>8}{mqtt_publish(n, topic, 1):>11}{coap_non(n, topic):>10}")
    print("\nLoRaWAN, 125 kHz, CR 4/5, 13 B overhead; reports per hour at 1 % duty cycle")
    for sf in range(7, 13):
        t = lora_airtime_ms(enc["packed struct"] + 13, sf)
        print(f"SF{sf:<3} packed struct {t:7.1f} ms  max {int(36_000 / t):4d}/h")


if __name__ == "__main__":
    main()
