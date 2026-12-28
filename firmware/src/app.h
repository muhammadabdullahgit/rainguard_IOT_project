// State shared between the FreeRTOS tasks. Every access goes through a queue or gLock.
#pragma once
#include <Arduino.h>

#include "rg_decision.h"
#include "rg_fsm.h"

struct Snapshot {
  rg::Sample sample;
  rg::Decision decision;
  rg::CoverState state;
  rg::Mode mode;
  float pos;
  uint32_t infer_us;
};

struct CommandMsg {
  rg::Command cmd;
  char id[41];  // empty for the local push button
};

enum class OutKind : uint8_t { Transition, Ack, Ota };
struct OutMsg {
  OutKind kind;
  int64_t ts_ms;
  rg::Transition tr;
  char id[41];
  char cmd[17];
  char result[24];
};

extern QueueHandle_t gDecisionQ;  // sense -> control (length 1, latest value wins)
extern QueueHandle_t gCommandQ;   // network and button -> control
extern QueueHandle_t gOutQ;       // control and OTA -> network

void setSnapshot(const Snapshot& s);
Snapshot getSnapshot();
int64_t epochMs();  // 0 until the clock has been set by SNTP
