#include "rg_decision.h"

#include "rg_nn.h"

namespace rg {

static int popcount5(uint8_t v) {
  int n = 0;
  for (int i = 0; i < 5; i++) n += (v >> i) & 1;
  return n;
}

Decision RainDetector::update(const Sample& in) {
  Decision d = {};
  Sample s = in;

  // Hold the last good value through short glitches; long ones become faults.
  if (s.wet_ok) { wet_bad_ = 0; last_wet_ = s.wet_pct; }
  else { if (wet_bad_ < 1000) wet_bad_++; s.wet_pct = last_wet_; }
  if (s.dht_ok) { dht_bad_ = 0; have_dht_ = true; last_temp_ = s.temp_c; last_hum_ = s.hum_pct; }
  else { if (dht_bad_ < 1000) dht_bad_++; s.temp_c = last_temp_; s.hum_pct = last_hum_; }

  d.sensor_fault = wet_bad_ >= kFaultSamples;
  d.degraded = dht_bad_ >= kFaultSamples;

  // Do not seed the slow averages with placeholder values before the first good DHT read.
  if (have_dht_) fx_.push(s);

  bool vote = false;
  d.cls = WeatherClass::Clear;
  d.prob[0] = 1.0f;
  if (d.degraded) {
    vote = s.wet_pct >= cfg_.fallback_pct;
    d.cls = vote ? WeatherClass::Rain : WeatherClass::Clear;
    d.prob[0] = vote ? 0.0f : 1.0f;
    d.prob[2] = vote ? 1.0f : 0.0f;
  } else if (fx_.ready()) {
    fx_.compute(feat_);
    d.cls = classify(feat_, d.prob);
    vote = d.cls == WeatherClass::Rain && d.prob[2] >= cfg_.min_rain_prob;
    if (d.cls == WeatherClass::Risk) { risk_seen_ = true; last_risk_ms_ = s.t_ms; }
  }

  votes_ = (uint8_t)(((votes_ << 1) | (vote ? 1 : 0)) & 0x1F);
  if (risk_seen_ && s.t_ms - last_risk_ms_ > kRiskMemoryMs) risk_seen_ = false;
  const int needed = risk_seen_ ? kNeededAfterRisk : kNeeded;

  over_count_ = s.wet_pct >= cfg_.override_pct ? over_count_ + 1 : 0;
  d.overridden = over_count_ >= cfg_.override_samples;

  // A broken plate counts as rain, so an intermittent wire cannot make the cover chatter.
  const bool rain_now = popcount5(votes_) >= needed || d.overridden || d.sensor_fault;
  if (rain_now) raining_ = true;
  if (rain_now || vote) last_wet_ms_ = s.t_ms;
  if (raining_ && !rain_now && s.t_ms - last_wet_ms_ >= cfg_.dry_hold_ms) raining_ = false;

  d.raining = raining_;
  return d;
}

}  // namespace rg
