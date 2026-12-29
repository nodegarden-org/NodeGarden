// Host shim of the pinned ESP-IDF 4.4.7 esp_task_wdt.h subset: the calling
// task's subscription (IdfShim::Device::wdt_enrolled).
#pragma once
#include "esp_err.h"

typedef void* TaskHandle_t;
esp_err_t esp_task_wdt_status(TaskHandle_t handle);
