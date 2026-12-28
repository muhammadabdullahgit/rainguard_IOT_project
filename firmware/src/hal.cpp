#include "hal.h"

#include <ESP32Servo.h>
#include <LiquidCrystal_I2C.h>
#include <Preferences.h>

#include "config.h"

namespace hal {

static Servo servo;
static LiquidCrystal_I2C lcd(cfg::kLcdAddr, 16, 2);
static float pos = 0;  // modelled end-to-end position, 0..100 %
static Preferences prefs;  // remembers the cover position across resets and OTA reboots
static portMUX_TYPE dhtMux = portMUX_INITIALIZER_UNLOCKED;

void begin() {
  analogReadResolution(12);
  pinMode(cfg::kPinDht, INPUT_PULLUP);
  pinMode(cfg::kPinButton, INPUT_PULLUP);
  pinMode(cfg::kPinJam, INPUT_PULLUP);
  for (int p : {cfg::kPinBuzzer, cfg::kPinLedOpen, cfg::kPinLedCover, cfg::kPinLedAlarm})
    pinMode(p, OUTPUT);
  servo.setPeriodHertz(50);
  servo.attach(cfg::kPinServo, 500, 2400);
  prefs.begin("rainguard");
  pos = prefs.getFloat("pos", 0.0f);
  servo.write((int)(pos * 1.8f + 0.5f));
  lcd.init();
  lcd.backlight();
  lcd.print("RainGuard " RG_VERSION);
}

// Returns the length of the current pin level in us, or 0 after a timeout.
static uint32_t levelLength(int level) {
  const uint32_t t0 = micros();
  while (digitalRead(cfg::kPinDht) == level)
    if (micros() - t0 > 100) return 0;
  return micros() - t0;
}

// DHT22 single-wire read. The ~4 ms bit phase runs in a critical section because one
// Wi-Fi interrupt would corrupt a bit; the checksum catches whatever still goes wrong.
static bool readDht(float& temp, float& hum) {
  uint8_t d[5] = {};
  pinMode(cfg::kPinDht, OUTPUT);
  digitalWrite(cfg::kPinDht, LOW);
  delayMicroseconds(1100);
  bool ok = true;
  portENTER_CRITICAL(&dhtMux);
  digitalWrite(cfg::kPinDht, HIGH);
  pinMode(cfg::kPinDht, INPUT_PULLUP);
  delayMicroseconds(5);
  ok = levelLength(HIGH) && levelLength(LOW) && levelLength(HIGH);
  for (int i = 0; ok && i < 40; i++) {
    const uint32_t lo = levelLength(LOW), hi = levelLength(HIGH);
    ok = lo && hi;
    d[i / 8] = (uint8_t)(d[i / 8] << 1 | (hi > lo ? 1 : 0));
  }
  portEXIT_CRITICAL(&dhtMux);
  if (!ok || (uint8_t)(d[0] + d[1] + d[2] + d[3]) != d[4]) return false;
  hum = (d[0] << 8 | d[1]) * 0.1f;
  temp = ((d[2] & 0x7F) << 8 | d[3]) * 0.1f;
  if (d[2] & 0x80) temp = -temp;
  return hum <= 100.0f;
}

static int adcAverage(int pin) {
  int sum = 0;
  for (int i = 0; i < 8; i++) sum += analogRead(pin);
  return sum / 8;
}

rg::Sample readSample() {
  static uint32_t lastDht = 0;
  static float temp = 25, hum = 50;
  static bool dhtOk = false, first = true;
  rg::Sample s = {};
  s.t_ms = millis();

  const int rain = adcAverage(cfg::kPinRain);
  s.wet_ok = rain >= cfg::kRainOpenCircuit;
  s.wet_pct = constrain(100.0f * (rain - cfg::kRainDry) / (cfg::kRainWet - cfg::kRainDry), 0.0f, 100.0f);
  // The Wokwi LDR module's voltage falls as light rises.
  s.light_pct = 100.0f - 100.0f * adcAverage(cfg::kPinLight) / 4095.0f;

  if (first || s.t_ms - lastDht >= cfg::kDhtPeriodMs) {  // the DHT22 allows one read per 2 s
    first = false;
    lastDht = s.t_ms;
    dhtOk = readDht(temp, hum);
  }
  s.temp_c = temp;
  s.hum_pct = hum;
  s.dht_ok = dhtOk;
  return s;
}

float coverPosition() { return pos; }

void driveCover(int dir, uint32_t dt_ms) {
  static int lastDir = 0;
  if (lastDir != 0 && dir == 0) prefs.putFloat("pos", pos);  // one flash write per movement
  lastDir = dir;
  const bool jammed = digitalRead(cfg::kPinJam) == LOW;
  if (dir != 0 && !jammed) {
    pos = constrain(pos + dir * cfg::kCoverRatePctPerS * dt_ms / 1000.0f, 0.0f, 100.0f);
    servo.write((int)(pos * 1.8f + 0.5f));
  }
}

rg::Command pollButton(bool extended) {
  static uint32_t downAt = 0;
  static bool down = false;
  const bool now = digitalRead(cfg::kPinButton) == LOW;
  rg::Command c = rg::Command::None;
  if (now && !down) downAt = millis();
  if (!now && down) {
    const uint32_t held = millis() - downAt;
    if (held >= 1500) c = rg::Command::Reset;  // clears a fault and returns to AUTO
    else if (held >= 50) c = extended ? rg::Command::Retract : rg::Command::Extend;
  }
  down = now;
  return c;
}

void showStatus(const Snapshot& s, bool online) {
  using rg::CoverState;
  const bool blink = (millis() / 400) % 2;
  const bool moving = s.state == CoverState::Extending || s.state == CoverState::Retracting;
  const bool fault = s.state == CoverState::Fault || s.decision.sensor_fault;
  digitalWrite(cfg::kPinLedOpen, s.state == CoverState::Retracted);
  digitalWrite(cfg::kPinLedCover, s.state == CoverState::Extended || (moving && blink));
  digitalWrite(cfg::kPinLedAlarm, fault || (s.decision.cls == rg::WeatherClass::Risk && blink));
  digitalWrite(cfg::kPinBuzzer, s.state == CoverState::Fault && blink);

  static const char* cls[] = {"CLEAR", "RISK", "RAIN"};
  char l1[40], l2[40];  // formatted wide, printed as 16 columns
  snprintf(l1, sizeof l1, "%-5s W%3d H%3d  ", cls[(int)s.decision.cls], (int)s.sample.wet_pct,
           (int)s.sample.hum_pct);
  snprintf(l2, sizeof l2, "%-10s %c %c   ", rg::toString(s.state), s.mode == rg::Mode::Auto ? 'A' : 'M',
           online ? '+' : '-');
  lcd.setCursor(0, 0);
  lcd.printf("%.16s", l1);
  lcd.setCursor(0, 1);
  lcd.printf("%.16s", l2);
}

}  // namespace hal
