// Pin map and tunables. Matches diagram.json.
#pragma once
#include <stdint.h>

namespace cfg {
// Analogue inputs must be on ADC1: ADC2 is unavailable while Wi-Fi is active.
constexpr int kPinRain = 34;
constexpr int kPinLight = 35;
constexpr int kPinDht = 15;
constexpr int kPinServo = 18;
constexpr int kPinBuzzer = 19;
constexpr int kPinLedOpen = 25;     // green: area open
constexpr int kPinLedCover = 26;    // blue: cover extended
constexpr int kPinLedAlarm = 27;    // red: solid = fault, blinking = RISK
constexpr int kPinButton = 32;      // manual toggle, long press = back to AUTO / reset fault
constexpr int kPinJam = 33;         // slide switch simulating a blocked mechanism
constexpr int kLcdAddr = 0x27;

// Rain plate: raw ADC below kRainOpenCircuit means a broken wire.
constexpr int kRainOpenCircuit = 60;
constexpr int kRainDry = 200;
constexpr int kRainWet = 4095;

constexpr uint32_t kSamplePeriodMs = 500;
constexpr uint32_t kControlPeriodMs = 100;
constexpr uint32_t kDhtPeriodMs = 2000;
constexpr uint32_t kTelemetryPeriodMs = 2000;
constexpr uint32_t kDryHoldMs = 30000;  // demo value; use 600000 (10 min) on a real roof
constexpr float kCoverRatePctPerS = 25.0f;

constexpr char kWifiSsid[] = "Wokwi-GUEST";
constexpr char kWifiPass[] = "";
constexpr int kWifiChannel = 6;
constexpr char kHost[] = "host.wokwi.internal";  // the PC running Docker Compose
constexpr int kMqttPort = 8883;
constexpr int kOtaPort = 8443;
constexpr uint32_t kMaxCommandAgeMs = 30000;
constexpr uint32_t kClockSyncMs = 15000;  // Wokwi runs slower than real time; use 3600000 on hardware
}  // namespace cfg

#ifndef RG_VERSION
#define RG_VERSION "0.0.0-dev"
#endif
