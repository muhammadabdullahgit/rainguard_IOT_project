// Shared types for the RainGuard core. No Arduino headers here: the same code is
// compiled for the ESP32 and, unchanged, for the Linux digital twin and the tests.
#pragma once
#include <stdint.h>

namespace rg {

enum class WeatherClass : uint8_t { Clear = 0, Risk = 1, Rain = 2 };

// One acquisition cycle. Percentages are 0..100.
struct Sample {
  uint32_t t_ms;
  float wet_pct;
  float temp_c;
  float hum_pct;
  float light_pct;
  bool wet_ok;  // false: rain plate open-circuit or out of range
  bool dht_ok;  // false: DHT22 read failed
};

constexpr int kNumFeatures = 8;
constexpr int kNumClasses = 3;

struct Decision {
  WeatherClass cls;
  float prob[kNumClasses];
  bool raining;       // debounced decision used by the cover controller
  bool overridden;    // the hard wetness limit fired, regardless of the model
  bool sensor_fault;  // rain plate unusable, cover fails safe (extended)
  bool degraded;      // DHT22 unusable, plain threshold used instead of the model
};

}  // namespace rg
