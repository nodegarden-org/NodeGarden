// The hardware RNG behind OtaSession::IdSource (D-13), target builds only.
//
// esp_random.h (ESP-IDF 4.4, framework-arduinoespressif32 3.20017): "If
// Wi-Fi or Bluetooth are enabled, this function returns true random
// numbers"; esp_fill_random is implemented with esp_random. Bluetooth is not
// used, so RF-backed here means: Wi-Fi started in station mode
// (WiFi.getMode() reports WIFI_MODE_NULL until esp_wifi_start) and
// associated with an address (WL_CONNECTED). Every MQTT connection needs
// both. Whether the bench RNG meets D-13 is a bench item (TA-2, §17 item 8).
#include <WiFi.h>
#include <esp_random.h>

#include "ota/ota_session_link.h"

namespace OtaSession {

namespace {

class EspIdSource : public IdSource {
 public:
  bool rfBacked() override { return (WiFi.getMode() & WIFI_MODE_STA) != 0 && WiFi.isConnected(); }
  void fill(uint8_t* out, size_t n) override { esp_fill_random(out, n); }
};

EspIdSource s_esp;

}  // namespace

IdSource& hardwareIdSource() { return s_esp; }

}  // namespace OtaSession
