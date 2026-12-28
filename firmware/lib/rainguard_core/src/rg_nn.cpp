#include "rg_nn.h"

#include <math.h>

#include "rg_model.h"

namespace rg {

static int32_t clampI8(int32_t v) { return v < -128 ? -128 : (v > 127 ? 127 : v); }

// Rounded v * m / 2^31, m being a Q31 fixed-point multiplier (< 1.0).
static int32_t requant(int32_t v, int32_t m) {
  return (int32_t)(((int64_t)v * m + (int64_t(1) << 30)) >> 31);
}

template <int IN, int OUT>
static void dense(const int8_t* x, const int8_t (&w)[OUT][IN], const int32_t (&b)[OUT],
                  int32_t mult, bool relu, int8_t* y) {
  for (int o = 0; o < OUT; o++) {
    int32_t acc = b[o];
    for (int i = 0; i < IN; i++) acc += (int32_t)w[o][i] * x[i];
    int32_t q = clampI8(requant(acc, mult));
    y[o] = (int8_t)(relu && q < 0 ? 0 : q);
  }
}

WeatherClass classify(const float f[kNumFeatures], float prob[kNumClasses]) {
  int8_t x[kNumFeatures], h1[model::kH1], h2[model::kH2], z[kNumClasses];
  for (int i = 0; i < kNumFeatures; i++) {
    const float v = (f[i] - model::kMean[i]) / model::kStd[i] / model::kInScale;
    x[i] = (int8_t)clampI8((int32_t)floorf(fmaxf(-1000.0f, fminf(1000.0f, v)) + 0.5f));
  }
  dense(x, model::kW1, model::kB1, model::kM1, true, h1);
  dense(h1, model::kW2, model::kB2, model::kM2, true, h2);
  dense(h2, model::kW3, model::kB3, model::kM3, false, z);

  int best = 0;
  for (int i = 1; i < kNumClasses; i++)
    if (z[i] > z[best]) best = i;
  float sum = 0;
  for (int i = 0; i < kNumClasses; i++) {
    prob[i] = expf((z[i] - z[best]) * model::kOutScale);
    sum += prob[i];
  }
  for (int i = 0; i < kNumClasses; i++) prob[i] /= sum;
  return (WeatherClass)best;
}

}  // namespace rg
