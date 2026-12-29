// Host shim of the pinned ESP-IDF 4.4.7 esp_system.h subset: esp_restart()
// is recorded (IdfShim::Device::restarts) and returns.
#pragma once

void esp_restart(void);
