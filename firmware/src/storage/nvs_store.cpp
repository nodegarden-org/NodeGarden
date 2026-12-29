#include "storage/nvs_store.h"

#include <Preferences.h>

#include "core/logging.h"

namespace {
constexpr const char* NS = "ng_prov";  // NVS namespace (<= 15 chars)
Preferences prefs;
}  // namespace

bool NvsStore::isProvisioned() {
    // Open read-WRITE: this creates the namespace if absent and therefore
    // avoids the spurious "[E] nvs_open failed: NOT_FOUND" that a read-only
    // open logs on a fresh chip. The empty namespace is harmless — it is
    // populated immediately by the seed path when we return false.
    if (!prefs.begin(NS, /*readOnly=*/false)) return false;
    bool has = prefs.isKey("wifi_ssid") &&
               prefs.getString("wifi_ssid", "").length() > 0;
    prefs.end();
    return has;
}

bool NvsStore::load(Provisioning& out) {
    if (!prefs.begin(NS, /*readOnly=*/true)) return false;
    if (!prefs.isKey("wifi_ssid")) {
        prefs.end();
        return false;
    }
    out.wifiSsid     = prefs.getString("wifi_ssid", "");
    out.wifiPass     = prefs.getString("wifi_pass", "");
    out.hubHost      = prefs.getString("hub_host", "");
    out.mqttPort     = prefs.getUShort("mqtt_port", 1883);
    out.mqttUser     = prefs.getString("mqtt_user", "");
    out.mqttPass     = prefs.getString("mqtt_pass", "");
    out.boardProfile = prefs.getString("board_prof", "");
    prefs.end();
    return out.wifiSsid.length() > 0;
}

bool NvsStore::save(const Provisioning& p) {
    if (!prefs.begin(NS, /*readOnly=*/false)) {
        LOG_E("nvs: open(rw) failed");
        return false;
    }
    prefs.putString("wifi_ssid",  p.wifiSsid);
    prefs.putString("wifi_pass",  p.wifiPass);
    prefs.putString("hub_host",   p.hubHost);
    prefs.putUShort("mqtt_port",  p.mqttPort);
    prefs.putString("mqtt_user",  p.mqttUser);
    prefs.putString("mqtt_pass",  p.mqttPass);
    prefs.putString("board_prof", p.boardProfile);
    prefs.end();
    LOG_I("nvs: provisioning saved (ssid=%s hub=%s:%u board=%s)",
          p.wifiSsid.c_str(), p.hubHost.c_str(), (unsigned)p.mqttPort,
          p.boardProfile.c_str());
    return true;
}

bool NvsStore::updateWifi(const String& ssid, const String& pass) {
    Provisioning p;     // defaults (mqttPort=1883, empty strings)
    load(p);            // best-effort: fills the rest if already provisioned
    p.wifiSsid = ssid;
    p.wifiPass = pass;
    LOG_I("nvs: updating WiFi credentials (ssid=%s)", ssid.c_str());
    return save(p);
}

bool NvsStore::updateHubHost(const String& host) {
    if (host.length() == 0) return false;   // never persist an empty endpoint
    Provisioning p;
    if (!load(p)) return false;             // nothing to modify yet
    if (p.hubHost == host) return true;     // already stored
    p.hubHost = host;
    LOG_I("nvs: updating hub address -> %s", host.c_str());
    return save(p);
}

bool NvsStore::clear() {
    if (!prefs.begin(NS, /*readOnly=*/false)) return false;
    bool ok = prefs.clear();
    prefs.end();
    LOG_W("nvs: provisioning namespace cleared (ok=%d)", ok ? 1 : 0);
    return ok;
}
