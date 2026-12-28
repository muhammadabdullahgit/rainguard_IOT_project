"""OTA signature rules and certificate profile."""
import subprocess
import sys

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from security import pki
from security.sign_firmware import sign, verify


def keypair():
    k = ec.generate_private_key(ec.SECP256R1())
    return pki._key_pem(k), k.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)


KEY, PUB = keypair()
IMAGE = b"\xe9firmware" * 100


def test_valid_update_is_accepted():
    assert verify(sign(IMAGE, "esp32", "1.1.0", KEY), IMAGE, PUB, "esp32", "1.0.9") == "OK"


@pytest.mark.parametrize("field,value", [("version", "9.9.9"), ("size", 1), ("sha256", "0" * 64), ("target", "twin")])
def test_any_changed_field_breaks_the_signature(field, value):
    m = {**sign(IMAGE, "esp32", "1.1.0", KEY), field: value}
    assert verify(m, IMAGE, PUB, "esp32", "1.0.0") == "BAD_SIGNATURE"


def test_other_key_is_refused():
    assert verify(sign(IMAGE, "esp32", "1.1.0", keypair()[0]), IMAGE, PUB, "esp32", "1.0.0") == "BAD_SIGNATURE"


def test_tampered_image_is_refused():
    assert verify(sign(IMAGE, "esp32", "1.1.0", KEY), IMAGE[:-1] + b"X", PUB, "esp32", "1.0.0") == "HASH_MISMATCH"


@pytest.mark.parametrize("current", ["1.1.0", "1.2.0", "1.10.0"])
def test_downgrade_is_refused(current):
    assert verify(sign(IMAGE, "esp32", "1.1.0", KEY), IMAGE, PUB, "esp32", current) == "NOT_NEWER"


def test_wrong_target_and_garbage():
    assert verify(sign(IMAGE, "twin", "1.1.0", KEY), IMAGE, PUB, "esp32", "1.0.0") == "WRONG_TARGET"
    assert verify({"sig": "!!"}, IMAGE, PUB, "esp32", "1.0.0") == "BAD_SIGNATURE"


def test_pki_profile_and_idempotence(tmp_path):
    import os
    env = {**os.environ, "RG_CERTS": str(tmp_path / "c"), "RG_CERT_HEADER": str(tmp_path / "h.h")}
    run = [sys.executable, "-m", "security.pki"]
    subprocess.run(run, check=True, env=env)
    first = (tmp_path / "c/broker.crt").read_bytes()
    subprocess.run(run, check=True, env=env)
    assert (tmp_path / "c/broker.crt").read_bytes() == first
    broker = x509.load_pem_x509_certificate(first)
    san = broker.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    names = san.get_values_for_type(x509.DNSName)
    assert {"mosquitto", "localhost", "host.wokwi.internal"} <= set(names)
    ca = x509.load_pem_x509_certificate((tmp_path / "c/ca.crt").read_bytes())
    broker.verify_directly_issued_by(ca)
    dev = x509.load_pem_x509_certificate((tmp_path / "c/rg-esp32-01.crt").read_bytes())
    eku = dev.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
    assert [e._name for e in eku] == ["clientAuth"]
    assert "BEGIN PRIVATE KEY" in (tmp_path / "h.h").read_text()
