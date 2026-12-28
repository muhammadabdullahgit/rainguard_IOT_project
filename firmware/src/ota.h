#pragma once
#include "app.h"

namespace ota {
bool requestCheck();   // false while an update is already running
void taskOta(void*);
}  // namespace ota
