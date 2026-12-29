// Bounded reassembly of inbound MQTT PUBLISH payloads (OTA F1-B1B).
//
// Contract: docs/OTA_F1_B0_GENERATION_JOURNAL_ARCHITECTURE.md §4.6 (FACT T-4).
// espMqttClient 1.7.3 parses one PUBLISH at a time but may hand its payload to
// the message callback in consecutive fragments (index, len, total): one per
// TCP read of at most EMC_RX_BUFFER_SIZE (1440) bytes. A configured receive
// buffer therefore does not mean one callback per message. The payload and
// topic pointers are only valid during that callback.
//
// One context, no allocation. The sink sees only complete messages:
//   * a message delivered whole (len == total) goes straight to the sink, of
//     any size, with the library's own pointers (zero copy, as before);
//   * a fragmented message of at most kBufferSize bytes on a topic of at most
//     kTopicMax bytes is copied into the context and handed over once its
//     last byte arrived, every fragment having continued exactly where the
//     previous one ended;
//   * anything else (a larger fragmented message, a gap, a duplicate, an
//     overlap, a changed topic or total, a new message or a reconnect before
//     the end) is dropped and counted. A partial message is never dispatched.
//
// Every bound check subtracts before it adds or copies, so no size_t sum can
// wrap. Not thread-safe: feed() and reset() run on the task that drives the
// MQTT client (NgMqtt::loop, the application task).
#pragma once

#include <cstddef>
#include <cstdint>

namespace NgMqtt {

class Reassembly {
 public:
  static const size_t kBufferSize = 2048;  // §4.6; every v1 cap is below it
  static const size_t kTopicMax = 64;      // §4.6; the longest v1 topic is 35 B

  // Receives one complete message. `topic` is NUL-terminated; `data` is never
  // null. Both are valid only during the call.
  typedef void (*Sink)(void* ctx, const char* topic, const uint8_t* data, size_t len);

  struct Counters {
    uint32_t whole;         // dispatched from one callback
    uint32_t assembled;     // dispatched after reassembly
    uint32_t inconsistent;  // rx_inconsistent: bad bounds, gap, overlap, duplicate, changed topic/total
    uint32_t truncated;     // rx_truncated: a new message began before the last one ended
    uint32_t oversize;      // rx_oversize: fragmented and above kBufferSize, or topic above kTopicMax
    uint32_t orphan;        // rx_orphan: a continuation without a message in progress
    uint32_t reset;         // a message in progress dropped by reset()
  };

  Reassembly();

  // One library callback. `sink` may be null (nothing is dispatched).
  void feed(const char* topic, const uint8_t* payload, size_t len, size_t index,
            size_t total, Sink sink, void* ctx);

  // Connect, disconnect: drop any message in progress.
  void reset();

  bool idle() const { return mode_ == Mode::Idle; }
  const Counters& counters() const { return counters_; }
  // Sum of every drop counter; changes whenever something was dropped.
  uint32_t dropped() const;

 private:
  enum class Mode : uint8_t { Idle, Active, Skip };

  Mode mode_;
  size_t total_;
  size_t next_;
  Counters counters_;
  char topic_[kTopicMax + 1];
  uint8_t buffer_[kBufferSize];
};

}  // namespace NgMqtt
