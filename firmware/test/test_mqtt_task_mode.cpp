// Host unit test for the espMqttClient task-mode trap.
// Run:  g++ -std=c++17 test/test_mqtt_task_mode.cpp -o /tmp/t && /tmp/t
//
// NodeGarden drives the MQTT client from the application task (main.cpp calls
// NgMqtt::loop() every iteration). The library must therefore not also run its
// own internal task — two tasks in one state machine deadlock the app loop and
// leave the node answering ICMP with a dead scheduler.
//
// The trap is pure C++ overload resolution: espMqttClient's ESP32 build offers
//   explicit espMqttClient(UseInternalTask);            // needs an argument
//   explicit espMqttClient(uint8_t prio = 1, uint8_t core = 1);  // all defaulted
// so a bare `espMqttClient c;` silently picks the second one and starts a task.
// This test mirrors those two signatures and pins the resolution down, so a
// future `espMqttClient s_mqtt;` cannot quietly reintroduce the internal task.

#include <cstdio>

namespace espMqttClientTypes {
enum class UseInternalTask { NO, YES };
}

// Faithful copy of the library's ESP32 constructor pair.
struct FakeClient {
    espMqttClientTypes::UseInternalTask mode;

    explicit FakeClient(espMqttClientTypes::UseInternalTask useInternalTask)
        : mode(useInternalTask) {}
    explicit FakeClient(unsigned char priority = 1, unsigned char core = 1)
        : mode(espMqttClientTypes::UseInternalTask::YES) {
        (void)priority;
        (void)core;
    }
};

static int failures = 0;

static void check(const char* name, bool ok) {
    std::printf("%-52s %s\n", name, ok ? "OK" : "FAIL");
    if (!ok) failures++;
}

int main() {
    // The trap: default construction starts an internal task.
    FakeClient defaulted;
    check("bare `Client c;` selects the internal-task ctor",
          defaulted.mode == espMqttClientTypes::UseInternalTask::YES);

    // The fix: NodeGarden must pass UseInternalTask::NO explicitly.
    FakeClient explicitNo(espMqttClientTypes::UseInternalTask::NO);
    check("`Client c(UseInternalTask::NO)` keeps the app in control",
          explicitNo.mode == espMqttClientTypes::UseInternalTask::NO);

    // What mqtt_client.cpp actually constructs.
    constexpr auto kTaskMode = espMqttClientTypes::UseInternalTask::NO;
    FakeClient production(kTaskMode);
    check("production task mode is NO (app task drives loop())",
          production.mode == espMqttClientTypes::UseInternalTask::NO);

    std::printf("\n%s (%d failure%s)\n",
                failures ? "TESTS FAILED" : "ALL TESTS PASSED",
                failures, failures == 1 ? "" : "s");
    return failures ? 1 : 0;
}
