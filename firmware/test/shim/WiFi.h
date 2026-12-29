#pragma once
// Offline stand-in for the Arduino-ESP32 WiFi API (framework-arduinoespressif32
// 3.20017, Arduino core 2.0.17), for host tests that compile the real
// src/net/wifi_manager.cpp. Only what that file uses lives here; there is no
// radio.
//
// deliver() plays Arduino's "arduino_events" task for one event, in the
// pinned order of WiFiGenericClass::_eventCallback: first the status update
// (STA_DISCONNECTED: not WL_CONNECTED; STA_GOT_IP: WL_CONNECTED; STA_LOST_IP:
// WL_IDLE_STATUS; STA_STOP: WL_NO_SHIELD), then every registered callback in
// registration order. The pinned auto-reconnect (WiFi.disconnect();
// WiFi.begin() inside STA_DISCONNECTED) is not modelled: a test delivers the
// reconnection's STA_GOT_IP itself, which is how it arrives on the target.

#include <stdint.h>

#include <string>
#include <vector>

#include "Arduino.h"

typedef enum {
    WL_NO_SHIELD = 255,
    WL_IDLE_STATUS = 0,
    WL_NO_SSID_AVAIL = 1,
    WL_SCAN_COMPLETED = 2,
    WL_CONNECTED = 3,
    WL_CONNECT_FAILED = 4,
    WL_CONNECTION_LOST = 5,
    WL_DISCONNECTED = 6
} wl_status_t;

typedef enum { WIFI_MODE_NULL = 0, WIFI_MODE_STA, WIFI_MODE_AP, WIFI_MODE_APSTA } wifi_mode_t;
#define WIFI_STA WIFI_MODE_STA
#define WIFI_AP_STA WIFI_MODE_APSTA

// The subset of arduino_event_id_t (WiFiGeneric.h) the firmware names.
typedef enum {
    ARDUINO_EVENT_WIFI_READY = 0,
    ARDUINO_EVENT_WIFI_STA_START,
    ARDUINO_EVENT_WIFI_STA_STOP,
    ARDUINO_EVENT_WIFI_STA_CONNECTED,
    ARDUINO_EVENT_WIFI_STA_DISCONNECTED,
    ARDUINO_EVENT_WIFI_STA_AUTHMODE_CHANGE,
    ARDUINO_EVENT_WIFI_STA_GOT_IP,
    ARDUINO_EVENT_WIFI_STA_GOT_IP6,
    ARDUINO_EVENT_WIFI_STA_LOST_IP,
    ARDUINO_EVENT_WIFI_AP_START,
    ARDUINO_EVENT_WIFI_AP_STOP,
    ARDUINO_EVENT_MAX
} arduino_event_id_t;

struct ip_event_got_ip_t {
    bool ip_changed;
};

union arduino_event_info_t {
    ip_event_got_ip_t got_ip;
};

struct arduino_event_t {
    arduino_event_id_t event_id;
    arduino_event_info_t event_info;
};

typedef void (*WiFiEventSysCb)(arduino_event_t* event);

// localIP()'s result; not named IPAddress, which the pinned MQTT library's
// host build defines too.
struct WiFiShimAddress {
    String toString() const { return "0.0.0.0"; }
};

class WiFiClass {
public:
    void persistent(bool) {}
    void mode(wifi_mode_t m) {
        if (modeCalls == 0) callbacksAtFirstMode = callbacks.size();
        ++modeCalls;
        mode_ = m;
    }
    wifi_mode_t getMode() const { return mode_; }
    void setSleep(bool) {}
    void begin(const char*, const char*) { ++beginCalls; }
    wl_status_t status() const { return status_; }
    WiFiShimAddress localIP() const { return WiFiShimAddress(); }
    int RSSI() const { return 0; }

    int onEvent(WiFiEventSysCb cb, arduino_event_id_t event = ARDUINO_EVENT_MAX) {
        callbacks.push_back(Entry{cb, event});
        return static_cast<int>(callbacks.size());
    }

    // One event, as Arduino's event task delivers it (see the top).
    void deliver(arduino_event_id_t id, bool ip_changed = false) {
        switch (id) {
            case ARDUINO_EVENT_WIFI_STA_DISCONNECTED: status_ = WL_DISCONNECTED; break;
            case ARDUINO_EVENT_WIFI_STA_GOT_IP: status_ = WL_CONNECTED; break;
            case ARDUINO_EVENT_WIFI_STA_LOST_IP: status_ = WL_IDLE_STATUS; break;
            case ARDUINO_EVENT_WIFI_STA_STOP: status_ = WL_NO_SHIELD; break;
            default: break;
        }
        arduino_event_t e;
        e.event_id = id;
        e.event_info.got_ip.ip_changed = ip_changed;
        for (size_t i = 0; i < callbacks.size(); ++i)
            if (callbacks[i].event == id || callbacks[i].event == ARDUINO_EVENT_MAX) callbacks[i].cb(&e);
    }

    struct Entry {
        WiFiEventSysCb cb;
        arduino_event_id_t event;
    };
    std::vector<Entry> callbacks;
    size_t callbacksAtFirstMode = 0;  // how many were registered before the first mode()
    int modeCalls = 0, beginCalls = 0;

private:
    wifi_mode_t mode_ = WIFI_MODE_NULL;
    wl_status_t status_ = WL_DISCONNECTED;
};

inline WiFiClass WiFi;
