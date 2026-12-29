#include "drivers/generic_analog_driver.h"

#include "config.h"
#include "core/logging.h"
#include "drivers/analog_scale.h"

GenericAnalogDriver::GenericAnalogDriver(const String& deviceId, uint8_t pin,
                                         const String& type, float vMin, float vMax,
                                         float outMin, float outMax, const String& unit)
    : deviceId_(deviceId), type_(type), unit_(unit), pin_(pin), scaled_(true),
      vMin_(vMin), vMax_(vMax), outMin_(outMin), outMax_(outMax) {}

GenericAnalogDriver::GenericAnalogDriver(const String& deviceId, uint8_t pin,
                                         const String& type)
    : deviceId_(deviceId), type_(type), unit_(""), pin_(pin), scaled_(false),
      vMin_(0), vMax_(0), outMin_(0), outMax_(0) {}

bool GenericAnalogDriver::begin() {
    analogReadResolution(12);
    analogSetAttenuation(ADC_11db);  // full 0..4095 range (ADC1)
    if (scaled_) {
        // v_min/v_max are RAW ADC anchors (counts), not voltage.
        LOG_I("analog[%s]: pin=%u rawanchors=%.0f..%.0f -> %.1f..%.1f %s",
              deviceId_.c_str(), pin_, vMin_, vMax_, outMin_, outMax_, unit_.c_str());
    } else {
        LOG_I("analog[%s]: pin=%u UNSCALED (raw evidence only)",
              deviceId_.c_str(), pin_);
    }
    return true;
}

void GenericAnalogDriver::read(std::vector<Measurement>& out) {
    analogRead(pin_);        // discard first read after mux switch
    delay(10);               // settling

    uint32_t sum = 0;
    const int N = 8;
    for (int i = 0; i < N; i++) {
        sum += analogRead(pin_);
        delayMicroseconds(200);
    }
    int raw = (int)(sum / N);

    Measurement m;
    m.measurementId = deviceId_;
    m.ok            = true;
    m.hasRaw        = true;
    m.raw           = raw;

    if (scaled_) {
        // Map raw ADC directly against the raw anchors — no voltage conversion.
        m.hasValue = true;
        m.value    = scaleAnalog(raw, vMin_, vMax_, outMin_, outMax_);
        m.unit     = unit_;
    } else {
        // No anchors -> no semantic value and no unit to claim.
        m.hasValue = false;
        m.unscaled = true;
    }
    out.push_back(m);
}
