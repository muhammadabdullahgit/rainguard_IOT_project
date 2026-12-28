// Plain C interface used by services/common/core.py (ctypes). Not built for the ESP32.
#ifndef ARDUINO
#include <string.h>

#include "rg_decision.h"
#include "rg_fsm.h"
#include "rg_nn.h"

using namespace rg;

extern "C" {

struct CDecision {
  int32_t cls;
  float prob[3];
  int32_t raining, overridden, sensor_fault, degraded;
};
struct CTransition { int32_t from, to, reason; uint32_t t_ms, travel_ms; };

void* rg_detector_new(uint32_t dry_hold_ms) {
  DecisionConfig c;
  c.dry_hold_ms = dry_hold_ms;
  return new RainDetector(c);
}
void rg_detector_free(void* p) { delete (RainDetector*)p; }
void rg_detector_update(void* p, uint32_t t, float wet, float temp, float hum, float light,
                        int wet_ok, int dht_ok, CDecision* out) {
  const Decision d =
      ((RainDetector*)p)->update({t, wet, temp, hum, light, wet_ok != 0, dht_ok != 0});
  out->cls = (int)d.cls;
  memcpy(out->prob, d.prob, sizeof d.prob);
  out->raining = d.raining;
  out->overridden = d.overridden;
  out->sensor_fault = d.sensor_fault;
  out->degraded = d.degraded;
}

void* rg_fx_new() { return new FeatureExtractor(); }
void rg_fx_free(void* p) { delete (FeatureExtractor*)p; }
int rg_fx_push(void* p, uint32_t t, float wet, float temp, float hum, float light, float* out) {
  auto* fx = (FeatureExtractor*)p;
  fx->push({t, wet, temp, hum, light, true, true});
  if (!fx->ready()) return 0;
  fx->compute(out);
  return 1;
}
int rg_classify(const float* f, float* prob) { return (int)classify(f, prob); }
float rg_dew_point(float t, float h) { return FeatureExtractor::dewPoint(t, h); }

void* rg_fsm_new() { return new CoverFsm(); }
void rg_fsm_free(void* p) { delete (CoverFsm*)p; }
int rg_fsm_tick(void* p, uint32_t now, float pos, int rain) {
  return ((CoverFsm*)p)->tick(now, pos, rain != 0);
}
int rg_fsm_command(void* p, const char* cmd, uint32_t now, int rain) {
  return (int)((CoverFsm*)p)->command(parseCommand(cmd), now, rain != 0);
}
int rg_fsm_state(void* p) { return (int)((CoverFsm*)p)->state(); }
int rg_fsm_mode(void* p) { return (int)((CoverFsm*)p)->mode(); }
int rg_fsm_pop(void* p, CTransition* out) {
  Transition t;
  if (!((CoverFsm*)p)->popTransition(t)) return 0;
  *out = {(int)t.from, (int)t.to, (int)t.reason, t.t_ms, t.travel_ms};
  return 1;
}
}
#endif
