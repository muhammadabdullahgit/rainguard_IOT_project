"""Black-box checks against the running stack: docker compose run --rm tests"""
import json
import os
import queue
import ssl
import time
import urllib.error
import urllib.request
import uuid

import paho.mqtt.client as mqtt
import pytest

from services.common import bus

pytestmark = pytest.mark.skipif(os.environ.get("RG_SYSTEM_TEST") != "1", reason="needs the Compose stack")
TWIN = "rg-twin-01"
OTA = os.environ.get("OTA_URL", "https://localhost:8443")


class Client:
    def __init__(self, identity="tester"):
        self.q, self.sub, self.ready = queue.Queue(), queue.Queue(), queue.Queue()
        self.c = bus.make_client(identity, f"{identity}-{uuid.uuid4().hex[:6]}")
        self.c.on_message = lambda c, u, m: self.q.put((m.topic, json.loads(m.payload)))
        self.c.on_subscribe = lambda c, u, mid, rc, p: self.sub.put(rc)
        self.c.on_connect = lambda *a: self.ready.put(1)
        bus.connect(self.c)
        self.c.loop_start()
        self.ready.get(timeout=10)

    def subscribe(self, t):
        self.c.subscribe(t, 1)
        return self.sub.get(timeout=5)

    def wait(self, pred, timeout=10):
        end = time.time() + timeout
        while time.time() < end:
            try:
                t, b = self.q.get(timeout=max(0.01, end - time.time()))
            except queue.Empty:
                break
            if pred(t, b):
                return b
        pytest.fail("expected message did not arrive")

    def cmd(self, cmd, cid=None, ts=None):
        cid = cid or uuid.uuid4().hex
        self.c.publish(bus.topic(TWIN, "cmd"), bus.dumps({"id": cid, "cmd": cmd, "ts": ts or bus.now_ms()}), 1)
        return self.wait(lambda t, b: t.endswith("/ack") and b["id"] == cid)["result"]

    def sim(self, **kw):
        self.c.publish(bus.topic(TWIN, "sim"), bus.dumps(kw), 1)

    def state(self, *states, timeout=20):
        return self.wait(lambda t, b: t.endswith("/telemetry") and b["state"] in states and not b.get("late"), timeout)


@pytest.fixture
def cl():
    c = Client()
    c.subscribe(f"{bus.PREFIX}/{TWIN}/#")
    c.sim(scenario="clear", jam=False, wet_fault=False, dht_fault=False, wear=0)
    c.cmd("RESET")
    c.state("RETRACTED", timeout=60)  # an earlier storm test needs its dry-hold time to pass
    yield c
    c.sim(scenario="clear", jam=False, wet_fault=False, dht_fault=False)
    c.c.loop_stop()
    c.c.disconnect()


def raw_connect(ctx):
    """True if an MQTT session is established with this TLS context."""
    ok = queue.Queue()
    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    c.tls_set_context(ctx)
    c.on_connect = lambda _c, _u, _f, rc, _p: ok.put(not rc.is_failure)
    try:
        c.connect(bus.HOST, bus.PORT)
        c.loop_start()
        return ok.get(timeout=3)
    except (OSError, queue.Empty):
        return False
    finally:
        c.loop_stop()


def test_client_without_certificate_is_refused():
    assert not raw_connect(bus.tls_context(None))


def test_certificate_from_another_ca_is_refused(tmp_path):
    from cryptography.hazmat.primitives.asymmetric import ec

    from security import pki
    k = ec.generate_private_key(ec.SECP256R1())
    (tmp_path / "x.crt").write_bytes(pki._cert(TWIN, k.public_key(), pki._name("Fake CA"), k, 1))
    (tmp_path / "x.key").write_bytes(pki._key_pem(k))
    ctx = bus.tls_context(None)
    ctx.load_cert_chain(tmp_path / "x.crt", tmp_path / "x.key")
    assert not raw_connect(ctx)


def test_valid_certificate_is_accepted():
    assert raw_connect(bus.tls_context("tester"))


def test_acl_stops_one_device_writing_as_another(cl):
    rogue = Client("rg-esp32-01")
    mark = uuid.uuid4().hex
    rogue.c.publish(bus.topic(TWIN, "event"), bus.dumps({"type": mark}), 1)
    rogue.c.publish(bus.topic(TWIN, "cmd"), bus.dumps({"id": mark, "cmd": "EXTEND", "ts": bus.now_ms()}), 1)
    end = time.time() + 2
    while time.time() < end:
        try:
            assert mark not in json.dumps(cl.q.get(timeout=0.2))
        except queue.Empty:
            pass
    rogue.c.disconnect()


def test_command_round_trip_and_replay(cl):
    cid = uuid.uuid4().hex
    assert cl.cmd("EXTEND", cid) == "OK"
    assert cl.cmd("EXTEND", cid) == "DUPLICATE"
    assert cl.cmd("EXTEND", ts=bus.now_ms() - 60_000) == "STALE"
    assert cl.cmd("SELF_DESTRUCT") == "INVALID"
    cl.state("EXTENDED")
    assert cl.cmd("AUTO") == "OK"


def test_storm_closes_the_cover_and_blocks_opening(cl):
    cl.sim(scenario="storm", onset_s=5, seed=3)
    b = cl.state("EXTENDED", timeout=40)
    assert b["rain"]
    assert cl.cmd("RETRACT") == "REJECTED_RAIN"


def test_jam_raises_alert(cl):
    cl.sim(jam=True)
    time.sleep(0.5)
    cl.cmd("EXTEND")
    cl.wait(lambda t, b: t.endswith("/alert") and b["kind"] == "COVER_JAM", 25)
    cl.sim(jam=False)


def test_outage_is_buffered_and_replayed(cl):
    cl.sim(offline_s=6)
    late = cl.wait(lambda t, b: b.get("late"), 25)
    assert abs(bus.now_ms() - late["ts"]) < 20_000


def test_ota_store_requires_a_client_certificate():
    with pytest.raises((urllib.error.HTTPError, ssl.SSLError, urllib.error.URLError)) as e:
        urllib.request.urlopen(f"{OTA}/twin.json", context=bus.tls_context(None), timeout=5)
    assert getattr(e.value, "code", 400) == 400
    with urllib.request.urlopen(f"{OTA}/twin.json", context=bus.tls_context("tester"), timeout=5) as r:
        assert json.load(r)["target"] == "twin"


def test_ota_updates_once_then_refuses_the_same_version(cl):
    assert cl.cmd("OTA_CHECK") == "OK"
    first = cl.wait(lambda t, b: b.get("type") == "OTA", 20)
    assert first["result"] in ("OK", "NOT_NEWER")  # NOT_NEWER when the stack was already updated
    cl.cmd("OTA_CHECK")
    assert cl.wait(lambda t, b: b.get("type") == "OTA", 20)["result"] == "NOT_NEWER"


def test_console_api():
    url = os.environ.get("CONSOLE_URL", "http://localhost:8080")
    with urllib.request.urlopen(f"{url}/api/health", timeout=5) as r:
        assert json.load(r)["mqtt"] is True
    with urllib.request.urlopen(f"{url}/api/devices", timeout=5) as r:
        assert TWIN in json.load(r)["devices"]
