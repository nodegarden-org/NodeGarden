#include "node_identity.h"

// esp_read_mac lives in esp_mac.h on Arduino-ESP32 v3 (IDF5) and in
// esp_system.h on v2 (IDF4). Include whichever is present.
#if __has_include(<esp_mac.h>)
  #include <esp_mac.h>
#endif
#include <esp_system.h>

namespace {
String s_nodeId;
String s_mac;
}  // namespace

void NodeIdentity::begin() {
    uint8_t mac[6] = {0};
    esp_read_mac(mac, ESP_MAC_WIFI_STA);  // factory MAC, no WiFi init needed

    char idbuf[7];
    snprintf(idbuf, sizeof(idbuf), "%02x%02x%02x", mac[3], mac[4], mac[5]);
    s_nodeId = idbuf;

    char macbuf[18];
    snprintf(macbuf, sizeof(macbuf), "%02X:%02X:%02X:%02X:%02X:%02X",
             mac[0], mac[1], mac[2], mac[3], mac[4], mac[5]);
    s_mac = macbuf;
}

const String& NodeIdentity::nodeId()     { return s_nodeId; }
const String& NodeIdentity::macAddress() { return s_mac; }
