#pragma once
#include "rg_types.h"

namespace rg {

// Turns the raw sample stream (nominally 2 Hz) into the model's feature vector.
class FeatureExtractor {
 public:
  static constexpr int kWindow = 20;  // 10 s at 2 Hz

  void reset();
  void push(const Sample& s);
  bool ready() const { return count_ >= kWindow; }
  void compute(float out[kNumFeatures]) const;

  static float dewPoint(float temp_c, float hum_pct);

 private:
  float wet_[kWindow] = {};
  uint32_t t_[kWindow] = {};
  int head_ = 0;
  int count_ = 0;
  uint32_t last_t_ = 0;
  float temp_ = 0, hum_fast_ = 0, hum_slow_ = 0, light_fast_ = 0, light_slow_ = 0;
};

}  // namespace rg
