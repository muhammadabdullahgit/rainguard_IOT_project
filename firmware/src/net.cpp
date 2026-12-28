#include "net.h"

#include <ArduinoJson.h>
#include <WiFi.h>
#include <esp_ota_ops.h>
#include <esp_sntp.h>
#include <mqtt_client.h>

#include <atomic>
#include <deque>
#include <string>

#include "config.h"
#include "generated_certs.h"
#include "ota.h"

namespace net {

static esp_mqtt_client_handle_t mq = nullptr;
static std::atomic<bool> up{false};
static uint32_t seq = 0;

bool online() { return up; }

static std::string topic(const char* leaf) {
  return std::string("rainguard/v1/") + RG_DEVICE_ID + "/" + leaf;
}

static void postAck(const char* id, const char* cmd, const char* result) {
  OutMsg o = {};
  o.kind = OutKind::Ack;
  o.ts_ms = epochMs();
  strlcpy(o.id, id, sizeof o.id);
  strlcpy(o.cmd, cmd, sizeof o.cmd);
  strlcpy(o.result, result, sizeof o.result);
  xQueueSend(gOutQ, &o, 0);
}

static void onCommand(const char* data, int len) {
  JsonDocument doc;
  if (deserializeJson(doc, data, len)) return;
  const char* id = doc["id"] | "";
  const char* name = doc["cmd"] | "";
  const int64_t ts = doc["ts"] | (int64_t)0;
  if (!*id || strlen(id) > 40) return;

  // Replay protection: reject old commands and ones already executed.
  static char seen[8][41] = {};
  static int next = 0;
  const int64_t now = epochMs();
  if (now == 0 || llabs(now - ts) > cfg::kMaxCommandAgeMs) return postAck(id, name, "STALE");
  for (auto& s : seen)
    if (!strcmp(s, id)) return postAck(id, name, "DUPLICATE");
  strlcpy(seen[next], id, sizeof seen[0]);
  next = (next + 1) % 8;

  if (!strcmp(name, "OTA_CHECK")) {
    postAck(id, name, ota::requestCheck() ? "OK" : "BUSY");
    return;
  }
  CommandMsg m = {};
  m.cmd = rg::parseCommand(name);
  strlcpy(m.id, id, sizeof m.id);
  if (m.cmd == rg::Command::None) postAck(id, name, "INVALID");
  else if (xQueueSend(gCommandQ, &m, 0) != pdTRUE) postAck(id, name, "BUSY");
}

static void onMqtt(void*, esp_event_base_t, int32_t id, void* data) {
  auto* e = (esp_mqtt_event_handle_t)data;
  switch ((esp_mqtt_event_id_t)id) {
    case MQTT_EVENT_CONNECTED:
      esp_mqtt_client_subscribe(mq, topic("cmd").c_str(), 1);
      esp_mqtt_client_publish(mq, topic("status").c_str(),
                              "{\"online\":true,\"ver\":\"" RG_VERSION "\",\"kind\":\"esp32\"}", 0, 1, 1);
      up = true;
      Serial.println("[net] MQTT connected over mutual TLS");
      // A freshly updated image has now proved it can reach the cloud: keep it.
      esp_ota_mark_app_valid_cancel_rollback();
      break;
    case MQTT_EVENT_DISCONNECTED:
      if (up.exchange(false)) Serial.println("[net] MQTT connection lost, working offline");
      break;
    case MQTT_EVENT_DATA:
      if (e->current_data_offset == 0 && e->data_len == e->total_data_len) onCommand(e->data, e->data_len);
      break;
    default:
      break;
  }
}

static void startMqtt() {
  static const std::string will = topic("status");
  esp_mqtt_client_config_t c = {};
  c.host = cfg::kHost;
  c.port = cfg::kMqttPort;
  c.transport = MQTT_TRANSPORT_OVER_SSL;
  c.client_id = RG_DEVICE_ID;
  c.cert_pem = kCaCert;
  c.client_cert_pem = kClientCert;
  c.client_key_pem = kClientKey;
  c.keepalive = 30;
  c.lwt_topic = will.c_str();
  c.lwt_msg = "{\"online\":false}";
  c.lwt_qos = 1;
  c.lwt_retain = 1;
  c.reconnect_timeout_ms = 5000;
  mq = esp_mqtt_client_init(&c);
  esp_mqtt_client_register_event(mq, MQTT_EVENT_ANY, onMqtt, nullptr);
  esp_mqtt_client_start(mq);
}

struct Pending {
  const char* leaf;
  std::string body;
};
static std::deque<Pending> backlog;  // only touched by taskNet
static constexpr size_t kMaxBacklog = 60;

static void send(const char* leaf, JsonDocument& doc, int64_t ts, int qos) {
  doc["v"] = 1;
  doc["seq"] = ++seq;
  if (ts > 0) doc["ts"] = ts;
  const bool live = up;
  if (!live) doc["late"] = true;
  std::string body;
  serializeJson(doc, body);
  if (live) {
    esp_mqtt_client_enqueue(mq, topic(leaf).c_str(), body.c_str(), 0, qos, 0, true);
    return;
  }
  if (backlog.size() >= kMaxBacklog) backlog.pop_front();
  backlog.push_back({leaf, std::move(body)});
}

static void sendTelemetry() {
  const Snapshot s = getSnapshot();
  static const char* cls[] = {"CLEAR", "RISK", "RAIN"};
  auto r1 = [](float v) { return serialized(String(v, 1)); };
  JsonDocument d;
  d["wet"] = r1(s.sample.wet_pct);
  d["temp"] = r1(s.sample.temp_c);
  d["hum"] = r1(s.sample.hum_pct);
  d["light"] = r1(s.sample.light_pct);
  d["cls"] = cls[(int)s.decision.cls];
  d["conf"] = serialized(String(s.decision.prob[(int)s.decision.cls], 2));
  d["rain"] = s.decision.raining;
  d["ovr"] = s.decision.overridden;
  d["state"] = rg::toString(s.state);
  d["mode"] = rg::toString(s.mode);
  d["pos"] = (int)(s.pos + 0.5f);
  d["infer_us"] = s.infer_us;
  d["wet_ok"] = !s.decision.sensor_fault;
  d["dht_ok"] = !s.decision.degraded;
  d["rssi"] = WiFi.RSSI();
  d["heap"] = ESP.getFreeHeap();
  d["up_s"] = millis() / 1000;
  send("telemetry", d, epochMs(), 0);
}

static void sendOut(const OutMsg& o) {
  JsonDocument d;
  if (o.kind == OutKind::Ack) {
    d["id"] = o.id;
    d["cmd"] = o.cmd;
    d["result"] = o.result;
    send("ack", d, o.ts_ms, 1);
    return;
  }
  if (o.kind == OutKind::Ota) {
    d["type"] = "OTA";
    d["result"] = o.result;
    d["ver"] = RG_VERSION;
  } else {
    d["type"] = "STATE";
    d["from"] = rg::toString(o.tr.from);
    d["to"] = rg::toString(o.tr.to);
    d["reason"] = rg::toString(o.tr.reason);
    d["travel_ms"] = o.tr.travel_ms;
  }
  send("event", d, o.ts_ms, 1);
}

void taskNet(void*) {
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.begin(cfg::kWifiSsid, cfg::kWifiPass, cfg::kWifiChannel);
  sntp_set_sync_interval(cfg::kClockSyncMs);
  configTime(0, 0, "pool.ntp.org", "time.google.com");
  uint32_t lastTelemetry = 0, wifiSince = 0;
  bool announced = false;
  for (;;) {
    if (!mq && WiFi.status() == WL_CONNECTED) {
      if (!announced) {
        announced = true;
        wifiSince = millis();
        Serial.printf("[net] Wi-Fi up, IP %s\n", WiFi.localIP().toString().c_str());
      }
      // Prefer a correct clock before the first handshake, but do not wait forever for it.
      if (epochMs() > 0 || millis() - wifiSince > 20000) startMqtt();
    }
    OutMsg o;
    if (xQueueReceive(gOutQ, &o, pdMS_TO_TICKS(100)) == pdTRUE) sendOut(o);
    if (millis() - lastTelemetry >= cfg::kTelemetryPeriodMs) {
      lastTelemetry = millis();
      sendTelemetry();
    }
    for (int i = 0; i < 5 && up && !backlog.empty(); i++) {
      const Pending& p = backlog.front();
      esp_mqtt_client_enqueue(mq, topic(p.leaf).c_str(), p.body.c_str(), 0, 1, 0, true);
      backlog.pop_front();
    }
  }
}

}  // namespace net
