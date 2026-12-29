#include "runtime/publish_buffer.h"

#include <deque>

#include "config.h"
#include "core/logging.h"
#include "net/mqtt_client.h"

namespace {
struct Item {
    String topic;
    String payload;
};
std::deque<Item> s_buf;
}  // namespace

void PublishBuffer::push(const String& topic, const String& payload) {
    if (s_buf.size() >= NG_PUBLISH_BUFFER_MAX) {
        s_buf.pop_front();  // drop oldest — newest data takes priority
    }
    s_buf.push_back({topic, payload});
    LOG_W("buffer: stored %s (size=%u/%d)", topic.c_str(),
          (unsigned)s_buf.size(), NG_PUBLISH_BUFFER_MAX);
}

void PublishBuffer::flush(size_t maxCount) {
    size_t n = 0;
    while (!s_buf.empty() && n < maxCount) {
        if (!NgMqtt::connected()) break;
        Item& f = s_buf.front();
        if (!NgMqtt::publish(f.topic, f.payload)) break;  // keep it if enqueue failed
        s_buf.pop_front();
        n++;
    }
    if (n > 0) LOG_I("buffer: flushed %u (remaining=%u)", (unsigned)n,
                     (unsigned)s_buf.size());
}

size_t PublishBuffer::size()  { return s_buf.size(); }
bool   PublishBuffer::empty() { return s_buf.empty(); }
