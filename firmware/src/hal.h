#pragma once
#include "app.h"

namespace hal {
void begin();
rg::Sample readSample();
float coverPosition();
void driveCover(int direction, uint32_t dt_ms);  // +1 extend, -1 retract, 0 hold
rg::Command pollButton(bool extended);
void showStatus(const Snapshot& s, bool online);
}  // namespace hal
