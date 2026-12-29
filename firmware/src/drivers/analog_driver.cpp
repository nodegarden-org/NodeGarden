#include "drivers/analog_driver.h"

#include "config/calibration_store.h"
#include "core/logging.h"

AnalogDriver::AnalogDriver(const String& deviceId, uint8_t pin, const String& kind)
    : deviceId_(deviceId), pin_(pin), kind_(kind) {
    unit_ = (kind_ == "ph") ? "pH" : "\u00B5S/cm";  // "µS/cm"
}

bool AnalogDriver::begin() {
    analogReadResolution(12);            // 0..4095
    analogSetAttenuation(ADC_11db);      // full ~0..3.3V input range (ADC1)
    LOG_I("analog[%s]: pin=%u kind=%s unit=%s", deviceId_.c_str(), pin_,
          kind_.c_str(), unit_.c_str());
    return true;
}

void AnalogDriver::read(std::vector<Measurement>& out) {
    analogRead(pin_);        // discard first read after mux switch
    delay(10);               // sample-and-hold settling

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
    m.hasRaw        = true;   // raw is always published alongside
    m.raw           = raw;
    m.unit          = unit_;

    CalibrationStore::Coeff c = CalibrationStore::get(deviceId_);
    if (c.calibrated) {
        m.hasValue     = true;
        m.value        = (float)raw * c.slope + c.offset;
        m.uncalibrated = false;  // Payload omits the flag when false
    } else {
        // Pre-calibration: the ADC count is hardware evidence, not a pH/EC
        // reading. Publishing raw under the semantic unit would be a lie, so
        // the payload carries `raw` with NO `value` at all.
        m.hasValue     = false;
        m.uncalibrated = true;
    }
    out.push_back(m);
}
