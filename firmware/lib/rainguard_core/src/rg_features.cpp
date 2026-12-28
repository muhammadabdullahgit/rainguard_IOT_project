#include "rg_features.h"

#include <math.h>

namespace rg {

static constexpr float kFastTauS = 20.0f;
static constexpr float kSlowTauS = 300.0f;

void FeatureExtractor::reset() { *this = FeatureExtractor(); }

// Magnus approximation, valid for roughly -45..60 degC.
float FeatureExtractor::dewPoint(float temp_c, float hum_pct) {
  const float a = 17.62f, b = 243.12f;
  const float rh = hum_pct < 1.0f ? 1.0f : hum_pct;
  const float g = logf(rh / 100.0f) + a * temp_c / (b + temp_c);
  return b * g / (a - g);
}

void FeatureExtractor::push(const Sample& s) {
  if (count_ == 0) {
    temp_ = s.temp_c;
    hum_fast_ = hum_slow_ = s.hum_pct;
    light_fast_ = light_slow_ = s.light_pct;
  } else {
    const float dt = (s.t_ms - last_t_) / 1000.0f;  // unsigned maths survives millis() wrap
    const float af = 1.0f - expf(-dt / kFastTauS);
    const float as = 1.0f - expf(-dt / kSlowTauS);
    temp_ += af * (s.temp_c - temp_);
    hum_fast_ += af * (s.hum_pct - hum_fast_);
    hum_slow_ += as * (s.hum_pct - hum_slow_);
    light_fast_ += af * (s.light_pct - light_fast_);
    light_slow_ += as * (s.light_pct - light_slow_);
  }
  last_t_ = s.t_ms;
  wet_[head_] = s.wet_pct;
  t_[head_] = s.t_ms;
  head_ = (head_ + 1) % kWindow;
  if (count_ < kWindow) count_++;
}

void FeatureExtractor::compute(float out[kNumFeatures]) const {
  // Oldest sample sits at head_ once the window is full.
  const int start = count_ < kWindow ? 0 : head_;
  const uint32_t t0 = t_[start];
  float sx = 0, sy = 0, sxx = 0, sxy = 0, diff2 = 0, prev = 0;
  for (int i = 0; i < count_; i++) {
    const int k = (start + i) % kWindow;
    const float x = (t_[k] - t0) / 1000.0f, y = wet_[k];
    sx += x; sy += y; sxx += x * x; sxy += x * y;
    if (i > 0) diff2 += (y - prev) * (y - prev);
    prev = y;
  }
  const float n = (float)count_;
  const float den = n * sxx - sx * sx;
  const float slope = den > 1e-6f ? (n * sxy - sx * sy) / den : 0.0f;

  out[0] = sy / n;                                   // mean wetness, %
  out[1] = slope * 10.0f;                            // wetness trend, % per 10 s
  out[2] = count_ > 1 ? sqrtf(diff2 / (n - 1)) : 0;  // droplet-impact roughness
  out[3] = hum_fast_;                                // relative humidity, %
  out[4] = hum_fast_ - hum_slow_;                    // humidity trend
  out[5] = temp_ - dewPoint(temp_, hum_fast_);       // dew-point spread, degC
  out[6] = light_fast_;                              // ambient light, %
  out[7] = light_fast_ - light_slow_;                // light trend (cloud cover)
}

}  // namespace rg
