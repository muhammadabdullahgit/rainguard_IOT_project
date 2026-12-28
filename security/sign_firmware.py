"""Sign a firmware image and publish it to the OTA store.

    python -m security.sign_firmware --target esp32 --version 1.1.0 --file firmware.bin

The ECDSA P-256 signature covers target, version, size and SHA-256, so none of them can
be changed without the signing key. Devices also refuse versions that are not newer.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

ROOT = Path(__file__).resolve().parents[1]
CERTS = Path(os.environ.get("RG_CERTS", ROOT / "certs"))
STORE = Path(os.environ.get("RG_OTA_STORE", ROOT / "ota-store"))


def message(m: dict) -> bytes:
    return f"{m['target']}|{m['version']}|{m['size']}|{m['sha256']}".encode()


def parse_version(v: str) -> tuple[int, int, int]:
    if not re.fullmatch(r"\d{1,3}\.\d{1,3}\.\d{1,3}", v):
        raise ValueError(f"version must look like 1.2.3, got {v!r}")
    return tuple(map(int, v.split(".")))


def sign(data: bytes, target: str, version: str, key_pem: bytes) -> dict:
    parse_version(version)
    m = {"target": target, "version": version, "size": len(data), "sha256": hashlib.sha256(data).hexdigest(),
         "file": f"{target}-{version}.bin"}
    key = serialization.load_pem_private_key(key_pem, None)
    m["sig"] = base64.b64encode(key.sign(message(m), ec.ECDSA(hashes.SHA256()))).decode()
    return m


def verify(m: dict, data: bytes | None, pub_pem: bytes, target: str, current: str) -> str:
    """Returns "OK" or the reason for refusing. Mirrors firmware/src/ota.cpp."""
    try:
        serialization.load_pem_public_key(pub_pem).verify(
            base64.b64decode(m["sig"]), message(m), ec.ECDSA(hashes.SHA256()))
    except (InvalidSignature, ValueError, KeyError):
        return "BAD_SIGNATURE"
    if m["target"] != target:
        return "WRONG_TARGET"
    if parse_version(m["version"]) <= parse_version(current):
        return "NOT_NEWER"
    if data is not None and (len(data) != m["size"] or hashlib.sha256(data).hexdigest() != m["sha256"]):
        return "HASH_MISMATCH"
    return "OK"


def publish(data: bytes, target: str, version: str) -> dict:
    m = sign(data, target, version, (CERTS / "ota_signing.key").read_bytes())
    STORE.mkdir(parents=True, exist_ok=True)
    (STORE / m["file"]).write_bytes(data)
    tmp = STORE / f"{target}.json.tmp"
    tmp.write_text(json.dumps(m))
    tmp.replace(STORE / f"{target}.json")  # atomic: devices never see half a manifest
    return m


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", required=True, choices=["esp32", "twin"])
    ap.add_argument("--version", required=True)
    ap.add_argument("--file", required=True, type=Path)
    a = ap.parse_args()
    print(json.dumps(publish(a.file.read_bytes(), a.target, a.version), indent=2))
