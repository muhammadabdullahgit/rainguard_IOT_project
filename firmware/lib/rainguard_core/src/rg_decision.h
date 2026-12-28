#pragma once
#include "rg_features.h"
#include "rg_types.h"

namespace rg {

struct DecisionConfig {
  float min_rain_prob = 0.60f;       // a RAIN vote needs at least this confidence
  float override_pct = 75.0f;        // wetness that forces protection without the model...
  uint8_t override_samples = 20;     // ...once held for this many samples (10 s)
  float fallback_pct = 40.0f;        // plain threshold used when the DHT22 is down
  uint32_t dry_hold_ms = 120000;     // continuous no-rain time before reopening
};

// Sample in, debounced rain decision out.
class RainDetector {
 public:
  explicit RainDetector(const DecisionConfig& cfg = DecisionConfig()) : cfg_(cfg) {}
  Decision update(const Sample& s);
  const float* features() const { return feat_; }

 private:
  static constexpr int kVotes = 5;
  static constexpr int kNeeded = 4;
  static constexpr int kNeededAfterRisk = 3;
  static constexpr uint32_t kRiskMemoryMs = 600000;
  static constexpr int kFaultSamples = 6;  // 3 s of bad reads before a sensor is declared bad

  DecisionConfig cfg_;
  FeatureExtractor fx_;
  float feat_[kNumFeatures] = {};
  uint8_t votes_ = 0;
  int over_count_ = 0, wet_bad_ = 0, dht_bad_ = 0;
  bool raining_ = false, risk_seen_ = false, have_dht_ = false;
  uint32_t last_risk_ms_ = 0, last_wet_ms_ = 0;
  float last_temp_ = 25.0f, last_hum_ = 50.0f, last_wet_ = 0.0f;
};

}  // namespace rg
