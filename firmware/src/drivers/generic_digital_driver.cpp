#include "drivers/generic_digital_driver.h"

#include "core/logging.h"

GenericDigitalDriver::GenericDigitalDriver(const String& deviceId, uint8_t pin,
                                           const String& type, uint8_t pinMode,
                                           bool inverted)
    : deviceId_(deviceId), type_(type), pin_(pin), pinMode_(pinMode),
      inverted_(inverted) {}

bool GenericDigitalDriver::begin() {
    pinMode(pin_, pinMode_);
    const char* pm = (pinMode_ == INPUT_PULLUP)   ? "pullup"
                   : (pinMode_ == INPUT_PULLDOWN) ? "pulldown"
                                                  : "none";
    LOG_I("digital[%s]: pin=%u pull=%s inverted=%d", deviceId_.c_str(), pin_,
          pm, inverted_ ? 1 : 0);
    return true;
}

void GenericDigitalDriver::read(std::vector<Measurement>& out) {
    int level = digitalRead(pin_);
    int state = inverted_ ? (level ? 0 : 1) : (level ? 1 : 0);

    Measurement m;
    m.measurementId = deviceId_;
    m.ok            = true;
    m.value         = (float)state;   // 0 or 1
    m.unit          = "state";        // VERIFY: hub/frontend unit expectation
    // No raw — not an ADC device.
    out.push_back(m);
}
