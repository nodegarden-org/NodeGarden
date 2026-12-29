#include "config/calibration_store.h"

#include <Preferences.h>
#include <ArduinoJson.h>
#include <vector>

#include "core/logging.h"
#include "runtime/time_sync.h"

namespace {
const char* NS  = "ng_cal";
const char* KEY = "coeffs";

struct Entry {
    String   id;
    float    slope;
    float    offset;
    uint32_t ts;
};
std::vector<Entry> s_coeffs;
}  // namespace

void CalibrationStore::begin() {
    s_coeffs.clear();

    Preferences p;
    p.begin(NS, /*readOnly=*/true);
    String json = p.getString(KEY, "");
    p.end();

    if (json.isEmpty()) {
        LOG_I("cal-store: no coefficients stored");
        return;
    }
    JsonDocument doc;
    if (deserializeJson(doc, json)) {
        LOG_W("cal-store: parse failed -> ignoring stored blob");
        return;
    }
    for (JsonPair kv : doc.as<JsonObject>()) {
        JsonObject o = kv.value().as<JsonObject>();
        Entry e;
        e.id     = kv.key().c_str();
        e.slope  = o["s"] | 0.0f;
        e.offset = o["o"] | 0.0f;
        e.ts     = o["t"] | 0;
        s_coeffs.push_back(e);
        LOG_I("cal-store: loaded %s slope=%.6f offset=%.6f", e.id.c_str(),
              e.slope, e.offset);
    }
}

CalibrationStore::Coeff CalibrationStore::get(const String& deviceId) {
    for (auto& e : s_coeffs)
        if (e.id == deviceId) return {true, e.slope, e.offset};
    return {false, 0.0f, 0.0f};
}

bool CalibrationStore::save(const String& deviceId, float slope, float offset) {
    const uint32_t ts = TimeSync::synced() ? TimeSync::nowEpoch() : 0;

    // Build the would-be new blob from current RAM + this change.
    JsonDocument doc;
    bool replaced = false;
    for (auto& e : s_coeffs) {
        JsonObject o = doc[e.id].to<JsonObject>();
        if (e.id == deviceId) {
            o["s"] = slope; o["o"] = offset; o["t"] = ts;
            replaced = true;
        } else {
            o["s"] = e.slope; o["o"] = e.offset; o["t"] = e.ts;
        }
    }
    if (!replaced) {
        JsonObject o = doc[deviceId].to<JsonObject>();
        o["s"] = slope; o["o"] = offset; o["t"] = ts;
    }
    String json;
    serializeJson(doc, json);

    // Write, then read-back-verify the device is actually present.
    Preferences p;
    p.begin(NS, /*readOnly=*/false);
    p.putString(KEY, json);
    p.end();

    Preferences q;
    q.begin(NS, /*readOnly=*/true);
    String check = q.getString(KEY, "");
    q.end();

    JsonDocument vd;
    bool ok = !check.isEmpty() && !deserializeJson(vd, check) &&
              vd[deviceId].is<JsonObject>();

    if (ok) {  // commit to RAM only after NVS is confirmed
        bool found = false;
        for (auto& e : s_coeffs) {
            if (e.id == deviceId) {
                e.slope = slope; e.offset = offset; e.ts = ts;
                found = true; break;
            }
        }
        if (!found) s_coeffs.push_back({deviceId, slope, offset, ts});
    }
    LOG_I("cal-store: save %s slope=%.6f offset=%.6f -> %s", deviceId.c_str(),
          slope, offset, ok ? "ok" : "FAIL");
    return ok;
}
