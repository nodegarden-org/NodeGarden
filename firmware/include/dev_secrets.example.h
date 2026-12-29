#pragma once
// ============================================================================
//  DEV-ONLY credentials template.
//
//  Copy this file to  include/dev_secrets.h  and fill in real values.
//  dev_secrets.h is gitignored — never commit real credentials.
//
//  This header is a TEMPORARY bring-up shortcut. Final provisioning stores
//  WiFi + MQTT credentials in NVS (a later step); the firmware then reads them
//  from there and this file disappears from the flow. When that happens, only
//  main.cpp changes — the net/* wrappers already take credentials as params.
// ============================================================================

#define DEV_WIFI_SSID     "your-ssid"
#define DEV_WIFI_PASSWORD "your-wifi-password"

// Use the hub's DIRECT IP in dev. nodegarden.local (mDNS) is not guaranteed
// on a laptop dev setup, so we don't rely on it here.
#define DEV_MQTT_HOST     "192.168.1.10"

// Port 1883 = authenticated broker access, the only listener.
#define DEV_MQTT_PORT     1883

// No anonymous access. Username + password are required on 1883.
#define DEV_MQTT_USERNAME "your-mqtt-user"
#define DEV_MQTT_PASSWORD "your-mqtt-password"
