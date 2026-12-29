#include "drivers/ds18b20_driver.h"

#include "core/logging.h"

Ds18b20Driver::Ds18b20Driver(const String& deviceId, uint8_t pin)
    : deviceId_(deviceId), pin_(pin), oneWire_(pin), dallas_(&oneWire_) {}

bool Ds18b20Driver::begin() {
    dallas_.begin();
    dallas_.setResolution(12);
    int n = dallas_.getDeviceCount();
    LOG_I("ds18b20[%s]: pin=%u devices=%d", deviceId_.c_str(), pin_, n);
    return true;  // read() reports per-cycle failures
}

void Ds18b20Driver::read(std::vector<Measurement>& out) {
    Measurement m;
    m.measurementId = deviceId_;

    dallas_.requestTemperatures();           // blocking ~750ms at 12-bit
    float c = dallas_.getTempCByIndex(0);

    if (c == DEVICE_DISCONNECTED_C || c < -55.0f || c > 125.0f) {
        m.ok    = false;
        m.error = "read_failed";
        LOG_W("ds18b20[%s]: read_failed (no sensor on pin %u?)",
              deviceId_.c_str(), pin_);
    } else {
        m.ok    = true;
        m.value = c;
        m.unit  = "\u00B0C";  // "°C"
    }
    out.push_back(m);
}
