#pragma once
// ============================================================================
//  NVS provisioning store.
//
//  Holds flash-time provisioning data: WiFi credentials, hub address,
//  MQTT credentials, board profile. Set once at flash time and rarely changes.
//
//  This is SEPARATE from the dual-slot device config (devices / intervals /
//  power), which gets its own namespace + two-slot model in a later step.
//
//  ── NVS CONTRACT (must match the hub's /api/flash/config-blob generator) ──
//  Namespace: "ng_prov"
//    Key          NVS type   Meaning
//    wifi_ssid    string     WiFi SSID
//    wifi_pass    string     WiFi password
//    hub_host     string     Hub IP / hostname
//    mqtt_port    u16        MQTT broker port (1883)
//    mqtt_user    string     MQTT username (node_shared role)
//    mqtt_pass    string     MQTT password (node_shared role)
//    board_prof   string     Board profile id, e.g. "bp_devkit30"
//  (NVS keys are capped at 15 chars — all of the above comply.)
// ============================================================================
#include <Arduino.h>

namespace NvsStore {

struct Provisioning {
    String   wifiSsid;
    String   wifiPass;
    String   hubHost;
    uint16_t mqttPort = 1883;
    String   mqttUser;
    String   mqttPass;
    String   boardProfile;  // stored now; consumed from the driver step onward
};

// True if provisioning is present in NVS (wifi_ssid set).
bool isProvisioned();

// Load provisioning from NVS. Returns false if not provisioned / unreadable.
bool load(Provisioning& out);

// Persist provisioning to NVS (single namespace, all keys).
bool save(const Provisioning& p);

// Update only the WiFi credentials (load-modify-save). Used by recovery
// provisioning (captive portal / BLE). Safe even if not yet provisioned.
bool updateWifi(const String& ssid, const String& pass);

// Update only the Hub address (load-modify-save). Used by Hub endpoint
// recovery to store an address that mDNS found AND that then carried a
// successful connection — never a bare resolution.
bool updateHubHost(const String& host);

// Wipe the provisioning namespace (dev/diagnostics — forces re-seed on boot).
bool clear();

}  // namespace NvsStore
