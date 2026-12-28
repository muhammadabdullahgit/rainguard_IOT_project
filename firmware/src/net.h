#pragma once
#include "app.h"

namespace net {
void taskNet(void*);  // Wi-Fi, SNTP, MQTT over mutual TLS, store-and-forward
bool online();
}  // namespace net
