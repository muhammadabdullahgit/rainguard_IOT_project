// RainGuard ESP32 node: task set-up and the two real-time tasks.
//
//   core 1  sense   prio 3  500 ms  sensors -> features -> int8 model -> rain decision
//   core 1  control prio 4  100 ms  state machine -> servo, button
//   core 0  net     prio 2          Wi-Fi, MQTT over mutual TLS, offline buffer
//   core 0  ota     prio 1          sleeps until an OTA_CHECK command arrives
//   core 1  ui      prio 1  250 ms  LCD, LEDs, buzzer
//
// Sensing and control never wait for the network, so protection works offline.
#include <Arduino.h>
#include <sys/time.h>

#include "app.h"
#include "config.h"
#include "hal.h"
#include "net.h"
#include "ota.h"

QueueHandle_t gDecisionQ, gCommandQ, gOutQ;
static SemaphoreHandle_t gLock;
static Snapshot gSnap = {};

struct SenseMsg {
  rg::Sample sample;
  rg::Decision decision;
  uint32_t infer_us;
};

void setSnapshot(const Snapshot& s) {
  xSemaphoreTake(gLock, portMAX_DELAY);
  gSnap = s;
  xSemaphoreGive(gLock);
}

Snapshot getSnapshot() {
  xSemaphoreTake(gLock, portMAX_DELAY);
  const Snapshot s = gSnap;
  xSemaphoreGive(gLock);
  return s;
}

int64_t epochMs() {
  timeval tv;
  gettimeofday(&tv, nullptr);
  return tv.tv_sec > 1704067200 ? (int64_t)tv.tv_sec * 1000 + tv.tv_usec / 1000 : 0;
}

static void taskSense(void*) {
  rg::DecisionConfig dc;
  dc.dry_hold_ms = cfg::kDryHoldMs;
  static rg::RainDetector detector(dc);
  TickType_t wake = xTaskGetTickCount();
  for (;;) {
    SenseMsg m;
    m.sample = hal::readSample();
    const uint32_t t0 = micros();
    m.decision = detector.update(m.sample);
    m.infer_us = micros() - t0;
    xQueueOverwrite(gDecisionQ, &m);
    vTaskDelayUntil(&wake, pdMS_TO_TICKS(cfg::kSamplePeriodMs));
  }
}

static void execute(const CommandMsg& c, rg::CoverFsm& fsm, bool raining) {
  const rg::CmdResult r = fsm.command(c.cmd, millis(), raining);
  static const char* names[] = {"", "EXTEND", "RETRACT", "AUTO", "RESET"};
  Serial.printf("[cmd] %s from %s: %s\r\n", names[(int)c.cmd], c.id[0] ? "cloud" : "button", rg::toString(r));
  if (!c.id[0]) return;
  OutMsg o = {};
  o.kind = OutKind::Ack;
  o.ts_ms = epochMs();
  strlcpy(o.id, c.id, sizeof o.id);
  strlcpy(o.cmd, names[(int)c.cmd], sizeof o.cmd);
  strlcpy(o.result, rg::toString(r), sizeof o.result);
  xQueueSend(gOutQ, &o, 0);
}

static void taskControl(void*) {
  static rg::CoverFsm fsm;
  SenseMsg last = {};
  TickType_t wake = xTaskGetTickCount();
  for (;;) {
    xQueueReceive(gDecisionQ, &last, 0);
    const bool raining = last.decision.raining;

    CommandMsg c = {};
    while (xQueueReceive(gCommandQ, &c, 0) == pdTRUE) execute(c, fsm, raining);
    const bool extended = fsm.state() == rg::CoverState::Extended || fsm.state() == rg::CoverState::Extending;
    c = {};
    c.cmd = hal::pollButton(extended);
    if (c.cmd != rg::Command::None) execute(c, fsm, raining);

    const int dir = fsm.tick(millis(), hal::coverPosition(), raining);
    hal::driveCover(dir, cfg::kControlPeriodMs);

    rg::Transition t;
    while (fsm.popTransition(t)) {
      Serial.printf("[fsm] %s -> %s (%s)\r\n", rg::toString(t.from), rg::toString(t.to), rg::toString(t.reason));
      OutMsg o = {};
      o.kind = OutKind::Transition;
      o.ts_ms = epochMs();
      o.tr = t;
      xQueueSend(gOutQ, &o, 0);
    }
    setSnapshot({last.sample, last.decision, fsm.state(), fsm.mode(), hal::coverPosition(), last.infer_us});
    vTaskDelayUntil(&wake, pdMS_TO_TICKS(cfg::kControlPeriodMs));
  }
}

static void taskUi(void*) {
  uint32_t lastLog = 0;
  for (;;) {
    const Snapshot s = getSnapshot();
    hal::showStatus(s, net::online());
    if (millis() - lastLog >= 5000) {
      lastLog = millis();
      Serial.printf("[ui] wet %.0f%% hum %.0f%% temp %.1fC light %.0f%% | class %d (%.2f) | %s %s | model %uus heap %u\r\n",
                    s.sample.wet_pct, s.sample.hum_pct, s.sample.temp_c, s.sample.light_pct, (int)s.decision.cls,
                    s.decision.prob[(int)s.decision.cls], rg::toString(s.state), rg::toString(s.mode),
                    (unsigned)s.infer_us, (unsigned)ESP.getFreeHeap());
    }
    vTaskDelay(pdMS_TO_TICKS(250));
  }
}

void setup() {
  Serial.begin(115200);
  Serial.println("\nRainGuard " RG_VERSION " starting");
  gLock = xSemaphoreCreateMutex();
  gDecisionQ = xQueueCreate(1, sizeof(SenseMsg));
  gCommandQ = xQueueCreate(8, sizeof(CommandMsg));
  gOutQ = xQueueCreate(16, sizeof(OutMsg));
  hal::begin();
  xTaskCreatePinnedToCore(taskControl, "control", 4096, nullptr, 4, nullptr, 1);
  xTaskCreatePinnedToCore(taskSense, "sense", 4096, nullptr, 3, nullptr, 1);
  xTaskCreatePinnedToCore(taskUi, "ui", 4096, nullptr, 1, nullptr, 1);
  xTaskCreatePinnedToCore(net::taskNet, "net", 8192, nullptr, 2, nullptr, 0);
  xTaskCreatePinnedToCore(ota::taskOta, "ota", 10240, nullptr, 1, nullptr, 0);
}

void loop() { vTaskDelete(nullptr); }  // everything runs in the tasks above
