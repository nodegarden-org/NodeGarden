#include "drivers/bmp280_driver.h"

#include <Wire.h>
#include <math.h>

#include "core/board_profile.h"
#include "core/logging.h"
#include "drivers/i2c_util.h"

namespace {
// Trailing numeric index of a device id ("air_1" -> "1").
String trailingIndex(const String& deviceId) {
    int i = deviceId.length();
    while (i > 0 && isDigit(deviceId[i - 1])) i--;
    String idx = deviceId.substring(i);
    return idx.length() ? idx : String("1");
}
}  // namespace

Bmp280Driver::Bmp280Driver(const String& deviceId)
    : idx_(trailingIndex(deviceId)) {}

bool Bmp280Driver::ensure() {
    if (ok_) return true;
    Wire.begin(BoardProfile::i2cSda(), BoardProfile::i2cScl());
    // begin() reloads calibration + reconfigures — essential after a hot-replug,
    // since the sensor resets when unpowered. Chip id BMP280_CHIPID (0x58).
    if (bmp_.begin(0x76))      { addr_ = 0x76; ok_ = true; }
    else if (bmp_.begin(0x77)) { addr_ = 0x77; ok_ = true; }
    else                       { ok_ = false; }
    return ok_;
}

bool Bmp280Driver::begin() {
    bool present = ensure();
    LOG_I("bmp280[idx=%s]: %s", idx_.c_str(),
          present ? "found" : "not found (will retry on read)");
    return true;
}

void Bmp280Driver::read(std::vector<Measurement>& out) {
    const char* channels[2] = {"air_temp", "pressure"};

    if (!ok_) ensure();  // (re)initialise on return

    // Trust a read only if the device still ACKs, values are finite, and within
    // the BMP280 operating range (a wobbling sensor can ACK but return garbage).
    bool  good = ok_ && I2CUtil::present(addr_);
    float t = 0, p = 0;
    if (good) {
        t = bmp_.readTemperature();        // °C
        p = bmp_.readPressure() / 100.0f;  // Pa -> hPa
        if (isnan(t) || isnan(p)) good = false;
        if (t < -40.0f || t > 85.0f)   good = false;  // spec: -40..85 °C
        if (p < 300.0f || p > 1100.0f) good = false;  // spec: 300..1100 hPa
    }

    auto emitFailed = [&](const char* why) {
        for (int i = 0; i < 2; i++) {
            Measurement m;
            m.measurementId = String(channels[i]) + "_" + idx_;
            m.ok = false; m.error = "read_failed";
            out.push_back(m);
        }
        LOG_W("bmp280[idx=%s]: read_failed (%s)", idx_.c_str(), why);
    };

    if (!good) {
        ok_ = false;               // force re-begin next cycle (sensor gone / bad read)
        tG_.clear(); pG_.clear();  // re-baseline after recovery
        jumpRejects_ = 0;
        emitFailed("I2C loss / out of range -> will reinit");
        return;
    }

    // Jump guard: implausible step vs last accepted read = glitch, not reinit.
    if (tG_.jumped(t) || pG_.jumped(p)) {
        if (jumpRejects_ < NG_JUMP_MAX_CONSECUTIVE) {
            jumpRejects_++;
            emitFailed("implausible jump");
            return;  // keep baseline + ok_, just skip this cycle
        }
        LOG_W("bmp280[idx=%s]: re-baselining after %d jumps", idx_.c_str(), jumpRejects_);
    }
    tG_.set(t); pG_.set(p);
    jumpRejects_ = 0;

    Measurement mt;
    mt.measurementId = "air_temp_" + idx_;
    mt.value = t; mt.unit = "\u00B0C";   // "°C"
    out.push_back(mt);

    Measurement mp;
    mp.measurementId = "pressure_" + idx_;
    mp.value = p; mp.unit = "hPa";
    out.push_back(mp);
}
