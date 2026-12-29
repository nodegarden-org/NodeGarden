#include "drivers/bh1750_driver.h"

#include <Wire.h>
#include <math.h>

#include "core/board_profile.h"
#include "core/logging.h"
#include "drivers/i2c_util.h"

Bh1750Driver::Bh1750Driver(const String& deviceId) : deviceId_(deviceId) {}

bool Bh1750Driver::ensure() {
    if (ok_) return true;
    // I2C pins from the board profile (DevKit/FireBeetle 21/22, ESP32-CAM 14/15).
    Wire.begin(BoardProfile::i2cSda(), BoardProfile::i2cScl());
    if (sensor_.begin(BH1750::CONTINUOUS_HIGH_RES_MODE, 0x23, &Wire))      { addr_ = 0x23; ok_ = true; }
    else if (sensor_.begin(BH1750::CONTINUOUS_HIGH_RES_MODE, 0x5C, &Wire)) { addr_ = 0x5C; ok_ = true; }
    else                                                                   { ok_ = false; }
    return ok_;
}

bool Bh1750Driver::begin() {
    bool present = ensure();
    LOG_I("bh1750[%s]: %s", deviceId_.c_str(),
          present ? "found" : "not found (will retry on read)");
    return true;  // read() reports per-cycle failures
}

void Bh1750Driver::read(std::vector<Measurement>& out) {
    Measurement m;
    m.measurementId = deviceId_;  // single-output: id == device_id

    if (!ok_) ensure();  // (re)initialise on return

    if (!ok_ || !I2CUtil::present(addr_)) {
        ok_ = false;  // sensor gone -> reinit next cycle
        m.ok = false; m.error = "read_failed";
        out.push_back(m);
        LOG_W("bh1750[%s]: read_failed (I2C loss?) -> will reinit", deviceId_.c_str());
        return;
    }

    float lux = sensor_.readLightLevel();  // negative on error / not ready
    if (lux < 0.0f || isnan(lux)) {
        ok_ = false;  // re-init next cycle
        m.ok = false; m.error = "read_failed";
        out.push_back(m);
        return;
    }

    m.ok    = true;
    m.value = lux;
    m.unit  = "lux";
    out.push_back(m);
}
