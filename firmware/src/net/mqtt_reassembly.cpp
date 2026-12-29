#include "net/mqtt_reassembly.h"

#include <cstring>

namespace NgMqtt {

namespace {
// strlen, but stops looking after `max + 1` bytes.
size_t boundedLength(const char* s, size_t max) {
  size_t n = 0;
  while (n <= max && s[n] != '\0') ++n;
  return n;
}
}  // namespace

Reassembly::Reassembly() : mode_(Mode::Idle), total_(0), next_(0) {
  std::memset(&counters_, 0, sizeof(counters_));
  topic_[0] = '\0';
}

uint32_t Reassembly::dropped() const {
  return counters_.inconsistent + counters_.truncated + counters_.oversize +
         counters_.orphan + counters_.reset;
}

void Reassembly::reset() {
  if (mode_ != Mode::Idle) ++counters_.reset;
  mode_ = Mode::Idle;
}

void Reassembly::feed(const char* topic, const uint8_t* payload, size_t len,
                      size_t index, size_t total, Sink sink, void* ctx) {
  // 1. Bounds first: index <= total and len <= total - index.
  if (topic == nullptr || (payload == nullptr && len != 0) || index > total ||
      len > total - index) {
    mode_ = Mode::Idle;
    ++counters_.inconsistent;
    return;
  }

  // 2. A new PUBLISH.
  if (index == 0) {
    if (mode_ != Mode::Idle) {
      ++counters_.truncated;
      mode_ = Mode::Idle;
    }
    if (len == total) {
      ++counters_.whole;
      if (sink != nullptr) sink(ctx, topic, payload != nullptr ? payload : buffer_, len);
      return;
    }
    const size_t topicLen = boundedLength(topic, kTopicMax);
    total_ = total;
    next_ = len;
    if (total <= kBufferSize && topicLen <= kTopicMax) {
      std::memcpy(topic_, topic, topicLen);
      topic_[topicLen] = '\0';
      if (len != 0) std::memcpy(buffer_, payload, len);  // payload may be null when empty
      mode_ = Mode::Active;
    } else {
      mode_ = Mode::Skip;
      ++counters_.oversize;
    }
    return;
  }

  // 4. A zero-length continuation makes no progress and changes nothing.
  if (len == 0) return;

  // 3. A continuation.
  switch (mode_) {
    case Mode::Idle:
      ++counters_.orphan;
      return;
    case Mode::Skip:
      if (total != total_ || index != next_) {
        mode_ = Mode::Idle;
        ++counters_.inconsistent;
        return;
      }
      next_ += len;  // index == next_ and len <= total - index: next_ <= total_
      if (next_ == total_) mode_ = Mode::Idle;
      return;
    case Mode::Active:
      if (total != total_ || index != next_ || std::strcmp(topic, topic_) != 0) {
        mode_ = Mode::Idle;
        ++counters_.inconsistent;
        return;
      }
      // next_ <= total_ <= kBufferSize and len <= total_ - next_.
      std::memcpy(buffer_ + next_, payload, len);
      next_ += len;
      if (next_ == total_) {
        mode_ = Mode::Idle;  // before the sink: it sees a finished context
        ++counters_.assembled;
        if (sink != nullptr) sink(ctx, topic_, buffer_, total_);
      }
      return;
  }
}

}  // namespace NgMqtt
