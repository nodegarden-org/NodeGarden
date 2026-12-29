#include "drivers/bme280_driver.h"

#include <Wire.h>
#include <math.h>

#include "core/board_profile.h"
#include "core/logging.h"
#include "drivers/i2c_util.h"

namespace {
// Trailing numeric index of a device id ("air_1" -> "1", "bme280_2" -> "2").
String trailingIndex(const String& deviceId) {
    int i = deviceId.length();
    while (i > 0 && isDigit(deviceId[i - 1])) i--;
    String idx = deviceId.substring(i);
    return idx.length() ? idx : String("1");
}
}  // namespace

Bme280Driver::Bme280Driver(const String& deviceId)
    : idx_(trailingIndex(deviceId)) {}

bool Bme280Driver::ensure() {
    if (ok_) return true;
    // I2C pins come from the board profile (DevKit/FireBeetle 21/22,
    // ESP32-CAM 14/15). begin() reloads calibration + reconfigures the sensor —
    // essential after a hot-replug, since the sensor resets when unpowered.
    Wire.begin(BoardProfile::i2cSda(), BoardProfile::i2cScl());
    if (bme_.begin(0x76))      { addr_ = 0x76; ok_ = true; }
    else if (bme_.begin(0x77)) { addr_ = 0x77; ok_ = true; }
    else                       { ok_ = false; }
    return ok_;
}

bool Bme280Driver::begin() {
    bool present = ensure();
    LOG_I("bme280[idx=%s]: %s", idx_.c_str(),
          present ? "found" : "not found (will retry on read)");
    return true;  // read() reports per-cycle failures
}

void Bme280Driver::read(std::vector<Measurement>& out) {
    const char* channels[3] = {"air_temp", "humidity", "pressure"};

    if (!ok_) ensure();  // (re)initialise on return

    // Trust a read only if the device still ACKs and values are finite.
    bool  good = ok_ && I2CUtil::present(addr_);
    float t = 0, h = 0, p = 0;
    if (good) {
        t = bme_.readTemperature();
        h = bme_.readHumidity();
        p = bme_.readPressure() / 100.0f;  // Pa -> hPa
        if (isnan(t) || isnan(h) || isnan(p)) good = false;
        if (t < -40.0f || t > 85.0f)    good = false;  // spec: -40..85 °C
        if (h < 0.0f   || h > 100.0f)   good = false;  // spec: 0..100 %RH
        if (p < 300.0f || p > 1100.0f)  good = false;  // spec: 300..1100 hPa
    }

    auto emitFailed = [&](const char* why) {
        for (int i = 0; i < 3; i++) {
            Measurement m;
            m.measurementId = String(channels[i]) + "_" + idx_;
            m.ok = false; m.error = "read_failed";
            out.push_back(m);
        }
        LOG_W("bme280[idx=%s]: read_failed (%s)", idx_.c_str(), why);
    };

    if (!good) {
        ok_ = false;                            // force re-begin next cycle
        tG_.clear(); hG_.clear(); pG_.clear();  // re-baseline after recovery
        jumpRejects_ = 0;
        emitFailed("I2C loss / out of range -> will reinit");
        return;
    }

    // Jump guard: implausible step vs last accepted read = glitch, not reinit.
    if (tG_.jumped(t) || hG_.jumped(h) || pG_.jumped(p)) {
        if (jumpRejects_ < NG_JUMP_MAX_CONSECUTIVE) {
            jumpRejects_++;
            emitFailed("implausible jump");
            return;  // keep baseline + ok_, just skip this cycle
        }
        LOG_W("bme280[idx=%s]: re-baselining after %d jumps", idx_.c_str(), jumpRejects_);
    }
    tG_.set(t); hG_.set(h); pG_.set(p);
    jumpRejects_ = 0;

    Measurement mt;
    mt.measurementId = "air_temp_" + idx_;
    mt.value = t; mt.unit = "\u00B0C";   // "°C"
    out.push_back(mt);

    Measurement mh;
    mh.measurementId = "humidity_" + idx_;
    mh.value = h; mh.unit = "%RH";
    out.push_back(mh);

    Measurement mp;
    mp.measurementId = "pressure_" + idx_;
    mp.value = p; mp.unit = "hPa";
    out.push_back(mp);
}
