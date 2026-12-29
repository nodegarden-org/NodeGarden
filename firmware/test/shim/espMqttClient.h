#pragma once
// Offline stand-in for espMqttClient 1.7.3, for host tests that compile the
// real src/net/mqtt_client.cpp. Only the API that file uses lives here; there
// is no network. A test plays the library: it calls the registered callbacks
// itself, with the same arguments the library's parser would pass, and reads
// what the wrapper asked the client to do (subscriptions, publishes).

#include <stddef.h>
#include <stdint.h>

#include <functional>
#include <string>
#include <vector>

namespace espMqttClientTypes {

enum class UseInternalTask { NO = 0, YES = 1 };

enum class DisconnectReason : uint8_t { TCP_DISCONNECTED = 0 };

struct MessageProperties {
    uint8_t qos;
    bool dup;
    bool retain;
    uint16_t packetId;
};

typedef std::function<void(bool)> OnConnectCallback;
typedef std::function<void(DisconnectReason)> OnDisconnectCallback;
typedef std::function<void(uint16_t)> OnPublishCallback;
typedef std::function<void(const MessageProperties&, const char*, const uint8_t*,
                           size_t, size_t, size_t)>
    OnMessageCallback;

}  // namespace espMqttClientTypes

// The library's outbox as far as mqtt_client.cpp reads it (heldHellos(), via
// MqttClient::_outbox). This stand-in keeps no outbox (nothing waits for a
// PUBACK), so it is always empty and the outbound budget never holds a
// packet here. The budget runs against the real library in
// test_mqtt_session_control.cpp.
namespace espMqttClientInternals {
constexpr struct {
    const uint8_t PUBLISH = 3 << 4;
} PacketType;
struct Packet {
    uint8_t packetType() const { return 0; }
    const uint8_t* data(size_t) const { return nullptr; }
    size_t size() const { return 0; }
};
template <typename T>
struct Outbox {
    struct Iterator {
        explicit operator bool() const { return false; }
        void operator++() {}
        T* get() const { return nullptr; }
    };
    Iterator front() const { return Iterator(); }
};
}  // namespace espMqttClientInternals

class MqttClient {
    struct OutgoingPacket {
        espMqttClientInternals::Packet packet;
    };
    espMqttClientInternals::Outbox<OutgoingPacket> _outbox;
};

class espMqttClient : public MqttClient {
public:
    explicit espMqttClient(espMqttClientTypes::UseInternalTask) {}

    void setServer(const char*, uint16_t) {}
    void setCredentials(const char*, const char*) {}
    void setClientId(const char*) {}
    void setKeepAlive(uint16_t) {}

    void onConnect(espMqttClientTypes::OnConnectCallback cb) { onConnect_ = cb; }
    void onDisconnect(espMqttClientTypes::OnDisconnectCallback cb) { onDisconnect_ = cb; }
    void onPublish(espMqttClientTypes::OnPublishCallback cb) { onPublish_ = cb; }
    void onMessage(espMqttClientTypes::OnMessageCallback cb) { onMessage_ = cb; }

    bool connected() const { return connected_; }
    bool connect() {
        connected_ = true;
        if (onConnect_) onConnect_(false);
        return true;
    }
    bool disconnect(bool = false) {
        connected_ = false;
        if (onDisconnect_) onDisconnect_(espMqttClientTypes::DisconnectReason::TCP_DISCONNECTED);
        return true;
    }
    void loop() { ++loops; }  // counted: a test can show that a callback never pumps

    uint16_t subscribe(const char* topic, uint8_t) {
        subscribed.push_back(topic);
        return 1;
    }
    uint16_t unsubscribe(const char* topic) {
        unsubscribed.push_back(topic);
        return 1;
    }
    uint16_t publish(const char* topic, uint8_t, bool, const char* payload) {
        published.push_back(std::string(topic) + " " + payload);
        return 1;
    }
    uint16_t publish(const char* topic, uint8_t, bool, const uint8_t* payload, size_t len) {
        published.push_back(std::string(topic) + " " +
                            std::string(reinterpret_cast<const char*>(payload), len));
        return 1;
    }

    // What the library would do on receiving one PUBLISH fragment.
    void deliver(const char* topic, const uint8_t* payload, size_t len, size_t index,
                 size_t total) {
        if (onMessage_) onMessage_(espMqttClientTypes::MessageProperties{1, false, false, 1},
                                   topic, payload, len, index, total);
    }

    std::vector<std::string> subscribed, unsubscribed, published;
    int loops = 0;

private:
    bool connected_ = false;
    espMqttClientTypes::OnConnectCallback onConnect_;
    espMqttClientTypes::OnDisconnectCallback onDisconnect_;
    espMqttClientTypes::OnPublishCallback onPublish_;
    espMqttClientTypes::OnMessageCallback onMessage_;
};
