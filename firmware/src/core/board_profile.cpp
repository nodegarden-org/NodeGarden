#include "core/board_profile.h"

#include "core/logging.h"

namespace {
struct Profile {
    const char* id;
    uint8_t     sda;
    uint8_t     scl;
    bool        camera;
};

// Mirrors the hub's board_profiles seed (only the fields the firmware needs).
const Profile PROFILES[] = {
    {"bp_devkit30",  21, 22, false},
    {"bp_devkit38",  21, 22, false},
    {"bp_firebeetle", 21, 22, false},
    {"bp_esp32cam",  14, 15, true},
};

const Profile* s_active = &PROFILES[0];  // default: DevKit 30-pin

// Camera bus for the active profile, resolved alongside it. Defaults to the
// 30-pin DevKit's entry, which declares no camera — an unrecognised board must
// never inherit a camera it does not have.
const CameraBoard::Profile* s_camera = &CameraBoard::PROFILES[0];

const CameraBoard::Profile& resolveCamera(const char* boardId) {
    for (unsigned i = 0; i < CameraBoard::PROFILE_COUNT; ++i) {
        if (String(boardId) == CameraBoard::PROFILES[i].boardProfileId)
            return CameraBoard::PROFILES[i];
    }
    return CameraBoard::PROFILES[0];
}

// Flash-time declaration, verbatim from NVS. Kept separate from s_active so an
// unrecognised id is reported honestly instead of being laundered into the
// default profile's id.
String s_configured;
}  // namespace

void BoardProfile::begin(const String& boardProfId) {
    s_configured = boardProfId;
    s_active     = &PROFILES[0];  // resolve from the default, not from whatever
                                  // a previous call left behind
    for (const auto& p : PROFILES) {
        if (boardProfId == p.id) {
            s_active = &p;
            s_camera = &resolveCamera(p.id);
            LOG_I("board: %s (I2C %u/%u, camera=%d)", p.id, p.sda, p.scl, p.camera);
            return;
        }
    }
    s_camera = &resolveCamera(s_active->id);
    LOG_W("board: unknown profile '%s' -> pins default to %s (reported "
          "identity stays '%s')", boardProfId.c_str(), s_active->id,
          boardProfId.c_str());
}

const char* BoardProfile::configuredId() { return s_configured.c_str(); }
const char* BoardProfile::id()        { return s_active->id; }
uint8_t     BoardProfile::i2cSda()    { return s_active->sda; }
uint8_t     BoardProfile::i2cScl()    { return s_active->scl; }
bool        BoardProfile::hasCamera() { return s_active->camera; }

const CameraBoard::Profile& BoardProfile::camera() { return *s_camera; }

bool BoardProfile::isAdc1(int g)      { return g >= 32 && g <= 39; }
bool BoardProfile::isInputOnly(int g) { return g >= 34 && g <= 39; }

bool BoardProfile::canDigital(int g) {
    if (g < 0 || g > 39)      return false;  // out of range
    if (g >= 6 && g <= 11)    return false;  // SPI flash pins
    if (isInputOnly(g))       return false;  // 34-39: no drive / no pull
    return true;
}
