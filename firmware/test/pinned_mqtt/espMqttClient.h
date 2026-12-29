#pragma once
// The REAL espMqttClient 1.7.3 client (MqttClient.cpp, its parser and
// outbox, compiled from PlatformIO's libdeps) over an offline transport, for
// host tests whose claim depends on the library's own ordering: when it
// reads input, when it calls back, and what disconnect(true) stops. Put this
// directory before test/shim on the include path; the shim's espMqttClient.h
// is a hand-written stand-in and does not model that ordering.
//
// Only the transport is fake. It models Arduino's WiFiClient as the pinned
// ESP32 build uses it (ClientSync): connected() is what the test says (on
// the target a zero-length recv, which keeps reporting a live socket while
// lwIP still holds received bytes, or across a short Wi-Fi outage that kept
// the address), read() serves the queued bytes, stop() drops the socket and
// its buffer (WiFiClient::stop resets _rxBuffer), and a new connect() is a
// new socket. Nothing touches a network.

#include <algorithm>
#include <cstring>
#include <functional>
#include <vector>

#include "MqttClientSetup.h"
#undef millis  // Helpers.h's host millis(); the Arduino shim's is used here

class OfflineTransport : public espMqttClientInternals::Transport {
public:
    bool up = false;        // what connected() reports
    bool connectOk = true;  // whether the next connect() succeeds
    std::vector<uint8_t> incoming;
    std::vector<uint8_t> written;  // every byte the client sent, in order
    int connects = 0, stops = 0, reads = 0, nonEmptyReads = 0;
    int socket = 0;                  // incremented by every successful connect()
    std::function<void()> onRead;    // runs inside read(), before it serves bytes
    // Set by a test to a flag that is non-zero while a library callback
    // runs: any transport use meanwhile means a callback pumped the client.
    const int* busy = nullptr;
    int usedWhileBusy = 0;

    bool connect(IPAddress, uint16_t) override { return open(); }
    bool connect(const char*, uint16_t) override { return open(); }
    size_t write(const uint8_t* p, size_t n) override {
        note();
        if (up) written.insert(written.end(), p, p + n);
        return up ? n : 0;
    }
    int read(uint8_t* p, size_t n) override {
        note();
        ++reads;
        if (onRead) onRead();
        const size_t k = std::min(n, incoming.size());
        if (k) ++nonEmptyReads;
        std::copy(incoming.begin(), incoming.begin() + static_cast<long>(k), p);
        incoming.erase(incoming.begin(), incoming.begin() + static_cast<long>(k));
        return static_cast<int>(k);
    }
    void stop() override {
        note();
        ++stops;
        up = false;
        incoming.clear();
    }
    bool connected() override {
        note();
        return up;
    }
    bool disconnected() override {
        note();
        return !up;
    }

private:
    void note() {
        if (busy && *busy) ++usedWhileBusy;
    }
    bool open() {
        note();
        ++connects;
        incoming.clear();
        up = connectOk;
        if (up) ++socket;
        return up;
    }
};

class espMqttClient : public MqttClientSetup<espMqttClient> {
public:
    explicit espMqttClient(espMqttClientTypes::UseInternalTask t) : MqttClientSetup(t) { _transport = &io; }
    OfflineTransport io;
    // The library's state, for assertions (MqttClient::State, protected).
    int state() const { return static_cast<int>(_state.load()); }
};
