// Host test: bounded MQTT reassembly (src/net/mqtt_reassembly.cpp, §4.6) and
// inbound OTA routing (src/ota/ota_inbound.cpp, §4.1/§4.2.1) up to the v1
// codec, fed the way espMqttClient 1.7.3 calls the message callback:
// (topic, payload, len, index, total) per fragment of one PUBLISH.
//
// Run (from firmware/), or via scripts/ci/run-firmware-host-tests.sh:
//   g++ -std=c++17 -Wall -Wextra -I src test/test_mqtt_reassembly.cpp
//       src/net/mqtt_reassembly.cpp src/ota/ota_inbound.cpp
//       src/ota/protocol_v1.cpp src/ota/canonical_json.cpp src/ota/sha256.cpp
//       -o /tmp/t && /tmp/t
//
// The "dispatcher" below is the sink: it records every message it receives,
// so "never dispatches a partial message" is checked on everything it saw.
// The cmd/grant vectors of test/vectors/ota_protocol_v1.txt are pushed
// through every single split, every two-split pair (n <= 768), 1-byte
// fragments and a disconnect at every split, and must reach the codec with
// the codec's own verdict. A randomized stream with gaps, duplicates,
// reordering, changed totals/topics and resets checks that every dispatched
// message is a whole original, at most once, and that every clean one arrives.
//
// Exit status: 0 all checks passed, 1 a check failed, 2 the vectors could not
// be read.
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <map>
#include <string>
#include <vector>

#include "net/mqtt_reassembly.h"
#include "ota/ota_inbound.h"
#include "ota/protocol_v1.h"

using NgMqtt::Reassembly;
using namespace OtaInbound;
using OtaProtocol::Error;

static int failures = 0;
static int checks = 0;

static void check(bool ok, const std::string& id, const std::string& what) {
  ++checks;
  if (!ok) {
    ++failures;
    if (failures <= 60) std::printf("FAIL %-44s %s\n", id.c_str(), what.c_str());
  }
}

static const char* kSelf = "3c71bf";
static const std::string kCmd = "nodegarden/3c71bf/cmd";
static const std::string kGrant = "nodegarden/session/3c71bf/grant";
static const std::string kUnprov = "nodegarden/unprovisioned/3c71bf/cmd";

// ---- the sink ------------------------------------------------------------

struct Received {
  std::string topic;
  std::string data;
  const uint8_t* ptr;
};

struct Recorder {
  std::vector<Received> got;
};

static void recordSink(void* ctx, const char* topic, const uint8_t* data, size_t len) {
  Recorder* r = static_cast<Recorder*>(ctx);
  Received m;
  m.topic = topic;
  m.data.assign(reinterpret_cast<const char*>(data), len);
  m.ptr = data;
  r->got.push_back(m);
}

static const uint8_t* bytes(const std::string& s) {
  return reinterpret_cast<const uint8_t*>(s.data());
}

static void feed(Reassembly& rx, Recorder& rec, const std::string& topic, const std::string& msg,
                 size_t index, size_t len, size_t total) {
  rx.feed(topic.c_str(), bytes(msg) + index, len, index, total, recordSink, &rec);
}

// Delivers `msg` cut at the ascending offsets `cuts` (each 0 < c < size).
static void deliver(Reassembly& rx, Recorder& rec, const std::string& topic,
                    const std::string& msg, const std::vector<size_t>& cuts) {
  size_t at = 0;
  for (size_t i = 0; i <= cuts.size(); ++i) {
    const size_t end = i < cuts.size() ? cuts[i] : msg.size();
    feed(rx, rec, topic, msg, at, end - at, msg.size());
    at = end;
  }
}

static std::string filler(size_t n, char seed = 'a') {
  std::string s(n, ' ');
  for (size_t i = 0; i < n; ++i) s[i] = static_cast<char>(seed + i % 23);
  return s;
}

// ---- reassembly: normal path ----------------------------------------------

static void testNormal() {
  {
    Reassembly rx;
    Recorder rec;
    const std::string m = "{\"cmd\":\"config\"}";
    feed(rx, rec, kCmd, m, 0, m.size(), m.size());
    check(rec.got.size() == 1 && rec.got[0].data == m && rec.got[0].topic == kCmd,
          "single/whole", "dispatched once, unchanged");
    check(rec.got.size() == 1 && rec.got[0].ptr == bytes(m), "single/zero_copy",
          "a whole message is handed over in the library's own buffer");
    check(rx.idle() && rx.counters().whole == 1, "single/idle", "context stays idle");
  }
  {
    Reassembly rx;
    Recorder rec;
    rx.feed(kCmd.c_str(), nullptr, 0, 0, 0, recordSink, &rec);
    check(rec.got.size() == 1 && rec.got[0].data.empty() && rec.got[0].ptr != nullptr,
          "single/empty", "total 0 is dispatched as empty with a non-null pointer");
  }
  {
    Reassembly rx;
    Recorder rec;
    const std::string big = filler(5000);
    feed(rx, rec, kCmd, big, 0, big.size(), big.size());
    check(rec.got.size() == 1 && rec.got[0].data == big, "single/any_size",
          "a whole message above the buffer still passes unchanged (as before)");
  }
  for (size_t n : {2u, 3u, 7u}) {
    Reassembly rx;
    Recorder rec;
    const std::string m = filler(1500);
    std::vector<size_t> cuts;
    for (size_t i = 1; i < n; ++i) cuts.push_back(m.size() * i / n);
    deliver(rx, rec, kCmd, m, cuts);
    check(rec.got.size() == 1 && rec.got[0].data == m && rec.got[0].topic == kCmd,
          "multi/" + std::to_string(n), "assembled exactly");
    check(rx.counters().assembled == 1 && rx.dropped() == 0 && rx.idle(),
          "multi/" + std::to_string(n) + "/counters", "one assembled, nothing dropped");
  }
  {
    Reassembly rx;
    Recorder rec;
    const std::string m = filler(300);
    std::vector<size_t> cuts;
    for (size_t i = 1; i < m.size(); ++i) cuts.push_back(i);
    deliver(rx, rec, kCmd, m, cuts);
    check(rec.got.size() == 1 && rec.got[0].data == m, "multi/1byte", "1-byte fragments");
  }
  {
    // The library's own chunking: 1440-byte TCP reads.
    Reassembly rx;
    Recorder rec;
    const std::string m = filler(2048);
    deliver(rx, rec, kCmd, m, {1440 - 40});
    check(rec.got.size() == 1 && rec.got[0].data == m, "multi/library_chunks", "1400 + 648");
  }
  {
    // Zero-length continuations make no progress and change nothing.
    Reassembly rx;
    Recorder rec;
    const std::string m = filler(100);
    feed(rx, rec, kCmd, m, 0, 40, 100);
    feed(rx, rec, kCmd, m, 40, 0, 100);
    feed(rx, rec, kCmd, m, 77, 0, 100);
    feed(rx, rec, kCmd, m, 100, 0, 100);
    feed(rx, rec, kCmd, m, 40, 60, 100);
    check(rec.got.size() == 1 && rec.got[0].data == m && rx.dropped() == 0, "zero_len/ignored",
          "zero-length fragments are inert");
  }
  {
    // An empty first fragment with a null payload (F1-B1B review F-03): no
    // copy from null, nothing dispatched, and assembly proceeds from index 0.
    Reassembly rx;
    Recorder rec;
    const std::string m = filler(10);
    rx.feed(kCmd.c_str(), nullptr, 0, 0, 10, recordSink, &rec);
    check(rec.got.empty() && !rx.idle() && rx.dropped() == 0, "zero_len/null_first",
          "an empty null first fragment starts an assembly, dispatches nothing");
    feed(rx, rec, kCmd, m, 0, 4, 10);  // a new index 0 replaces it, as any index 0 does
    feed(rx, rec, kCmd, m, 4, 0, 10);
    check(rec.got.empty(), "zero_len/null_first/partial", "still nothing dispatched");
    feed(rx, rec, kCmd, m, 4, 6, 10);
    check(rec.got.size() == 1 && rec.got[0].data == m && rx.idle(),
          "zero_len/null_first/then", "the following message assembles normally");
    Reassembly rx2;
    Recorder rec2;
    rx2.feed(kCmd.c_str(), nullptr, 0, 0, 10, recordSink, &rec2);
    feed(rx2, rec2, kCmd, m, 0, 10, 10);  // index 0 again: whole, replaces the empty start
    check(rec2.got.size() == 1 && rec2.got[0].data == m && rx2.counters().truncated == 1,
          "zero_len/null_first/whole_after", "a whole message after it passes, the start is dropped");
    Reassembly rx3;
    Recorder rec3;
    rx3.feed(kCmd.c_str(), nullptr, 0, 0, 10, recordSink, &rec3);
    feed(rx3, rec3, kCmd, m, 5, 5, 10);  // skips bytes 0..4: not index == next
    check(rec3.got.empty() && rx3.idle() && rx3.counters().inconsistent == 1,
          "zero_len/null_first/gap", "a continuation past the empty start is inconsistent");
  }
  {
    Reassembly rx;
    Recorder rec;
    const std::string a = filler(900, 'a'), b = filler(1200, 'A');
    deliver(rx, rec, kCmd, a, {450});
    deliver(rx, rec, kGrant, b, {1, 600});
    check(rec.got.size() == 2 && rec.got[0].data == a && rec.got[1].data == b &&
              rec.got[1].topic == kGrant,
          "back_to_back", "two fragmented messages in a row");
  }
}

// ---- reassembly: limits ----------------------------------------------------

static void testLimits() {
  {
    Reassembly rx;
    Recorder rec;
    const std::string m = filler(Reassembly::kBufferSize);
    deliver(rx, rec, kCmd, m, {1000});
    check(rec.got.size() == 1 && rec.got[0].data == m, "limit/total_2048", "exactly the buffer");
  }
  {
    Reassembly rx;
    Recorder rec;
    const std::string m = filler(Reassembly::kBufferSize + 1);
    deliver(rx, rec, kCmd, m, {1000, 2000});
    check(rec.got.empty() && rx.counters().oversize == 1 && rx.idle(), "limit/total_2049",
          "one byte above: skipped to its end, never dispatched");
    const std::string next = filler(10);
    feed(rx, rec, kCmd, next, 0, 10, 10);
    check(rec.got.size() == 1 && rec.got[0].data == next, "limit/after_skip", "next message ok");
  }
  {
    Reassembly rx;
    Recorder rec;
    const std::string m = filler(1000);
    const std::string t64 = "nodegarden/" + std::string(64 - 15, 'x') + "/cmd";
    const std::string t65 = t64 + "x";
    deliver(rx, rec, t64, m, {500});
    check(t64.size() == 64 && rec.got.size() == 1 && rec.got[0].topic == t64, "limit/topic_64",
          "a 64-byte topic is assembled");
    deliver(rx, rec, t65, m, {500});
    check(rec.got.size() == 1 && rx.counters().oversize == 1, "limit/topic_65",
          "a 65-byte topic is skipped when fragmented");
    feed(rx, rec, t65, m, 0, m.size(), m.size());
    check(rec.got.size() == 2, "limit/topic_65_whole", "but passes whole, as before");
  }
  {
    // Skip mode: a bad continuation resets; skip ends at a new message.
    Reassembly rx;
    Recorder rec;
    const std::string m = filler(3000);
    feed(rx, rec, kCmd, m, 0, 1000, 3000);
    feed(rx, rec, kCmd, m, 1500, 100, 3000);
    check(rx.idle() && rx.counters().inconsistent == 1, "skip/gap", "gap in skip resets");
    feed(rx, rec, kCmd, m, 0, 1000, 3000);
    feed(rx, rec, kCmd, m, 1000, 100, 2999);
    check(rx.idle() && rx.counters().inconsistent == 2, "skip/total", "changed total resets");
    feed(rx, rec, kCmd, m, 0, 1000, 3000);
    const std::string w = filler(20);
    feed(rx, rec, kCmd, w, 0, 20, 20);
    check(rec.got.size() == 1 && rec.got[0].data == w && rx.counters().truncated == 1,
          "skip/new_message", "skip exits at the next index 0");
  }
}

// ---- reassembly: failures --------------------------------------------------

static void expectDrop(const std::string& id, void (*scenario)(Reassembly&, Recorder&),
                       uint32_t Reassembly::Counters::*counter) {
  Reassembly rx;
  Recorder rec;
  scenario(rx, rec);
  check(rec.got.empty(), id, "nothing dispatched");
  check(rx.counters().*counter >= 1, id + "/counted", "the drop is counted");
  check(rx.idle(), id + "/idle", "context back to idle");
  // The next message is not affected.
  const std::string m = filler(700);
  deliver(rx, rec, kCmd, m, {350});
  check(rec.got.size() == 1 && rec.got[0].data == m, id + "/recovers", "next message assembled");
}

static const std::string kM = filler(1000);

static void testFailures() {
  using C = Reassembly::Counters;
  expectDrop("fail/missing_middle", [](Reassembly& rx, Recorder& rec) {
    feed(rx, rec, kCmd, kM, 0, 300, 1000);
    feed(rx, rec, kCmd, kM, 600, 400, 1000);
  }, &C::inconsistent);
  expectDrop("fail/missing_last", [](Reassembly& rx, Recorder& rec) {
    feed(rx, rec, kCmd, kM, 0, 300, 1000);
    feed(rx, rec, kCmd, kM, 300, 300, 1000);
    rx.reset();  // the connection ends; the message never completes
  }, &C::reset);
  expectDrop("fail/missing_first", [](Reassembly& rx, Recorder& rec) {
    feed(rx, rec, kCmd, kM, 300, 700, 1000);
  }, &C::orphan);
  expectDrop("fail/duplicate", [](Reassembly& rx, Recorder& rec) {
    feed(rx, rec, kCmd, kM, 0, 300, 1000);
    feed(rx, rec, kCmd, kM, 300, 300, 1000);
    feed(rx, rec, kCmd, kM, 300, 300, 1000);
    feed(rx, rec, kCmd, kM, 600, 400, 1000);
  }, &C::inconsistent);
  expectDrop("fail/overlap", [](Reassembly& rx, Recorder& rec) {
    feed(rx, rec, kCmd, kM, 0, 300, 1000);
    feed(rx, rec, kCmd, kM, 200, 800, 1000);
  }, &C::inconsistent);
  expectDrop("fail/reordered", [](Reassembly& rx, Recorder& rec) {
    feed(rx, rec, kCmd, kM, 0, 300, 1000);
    feed(rx, rec, kCmd, kM, 600, 400, 1000);
    feed(rx, rec, kCmd, kM, 300, 300, 1000);
  }, &C::inconsistent);
  expectDrop("fail/changed_topic", [](Reassembly& rx, Recorder& rec) {
    feed(rx, rec, kCmd, kM, 0, 300, 1000);
    feed(rx, rec, kGrant, kM, 300, 700, 1000);
  }, &C::inconsistent);
  expectDrop("fail/changed_total", [](Reassembly& rx, Recorder& rec) {
    feed(rx, rec, kCmd, kM, 0, 300, 1000);
    feed(rx, rec, kCmd, kM, 300, 699, 999);
  }, &C::inconsistent);
  expectDrop("fail/index_gt_total", [](Reassembly& rx, Recorder& rec) {
    feed(rx, rec, kCmd, kM, 0, 300, 1000);
    rx.feed(kCmd.c_str(), bytes(kM), 0, 1001, 1000, recordSink, &rec);
  }, &C::inconsistent);
  expectDrop("fail/len_gt_rest", [](Reassembly& rx, Recorder& rec) {
    feed(rx, rec, kCmd, kM, 0, 300, 1000);
    rx.feed(kCmd.c_str(), bytes(kM), 701, 300, 1000, recordSink, &rec);
  }, &C::inconsistent);
  expectDrop("fail/len_gt_total_at_0", [](Reassembly& rx, Recorder& rec) {
    rx.feed(kCmd.c_str(), bytes(kM), 1000, 0, 999, recordSink, &rec);
  }, &C::inconsistent);
  expectDrop("fail/overflow_sum", [](Reassembly& rx, Recorder& rec) {
    // index + len wraps size_t to exactly total: a naive "index+len <= total"
    // would accept it and copy SIZE_MAX bytes.
    feed(rx, rec, kCmd, kM, 0, 300, 1000);
    rx.feed(kCmd.c_str(), bytes(kM), SIZE_MAX - 299, 300, 1000, recordSink, &rec);
  }, &C::inconsistent);
  expectDrop("fail/overflow_huge_total", [](Reassembly& rx, Recorder& rec) {
    feed(rx, rec, kCmd, kM, 0, 300, SIZE_MAX);
    rx.feed(kCmd.c_str(), bytes(kM), 300, SIZE_MAX - 300, SIZE_MAX, recordSink, &rec);
  }, &C::oversize);
  expectDrop("fail/null_payload", [](Reassembly& rx, Recorder& rec) {
    rx.feed(kCmd.c_str(), nullptr, 5, 0, 5, recordSink, &rec);
  }, &C::inconsistent);
  expectDrop("fail/null_topic", [](Reassembly& rx, Recorder& rec) {
    rx.feed(nullptr, bytes(kM), 5, 0, 5, recordSink, &rec);
  }, &C::inconsistent);
  expectDrop("fail/reconnect_mid", [](Reassembly& rx, Recorder& rec) {
    feed(rx, rec, kCmd, kM, 0, 500, 1000);
    rx.reset();  // disconnect / connect
    feed(rx, rec, kCmd, kM, 500, 500, 1000);
  }, &C::reset);
  {
    // A new PUBLISH before the previous one ended: the first is dropped,
    // the second (here a library redelivery of the same bytes) is whole.
    Reassembly rx;
    Recorder rec;
    feed(rx, rec, kCmd, kM, 0, 500, 1000);
    deliver(rx, rec, kCmd, kM, {400});
    check(rec.got.size() == 1 && rec.got[0].data == kM && rx.counters().truncated == 1,
          "fail/early_index0", "previous dropped, new message assembled");
  }
  {
    // A whole message in the middle of an assembly also ends it: a stale
    // continuation afterwards must not complete the old message.
    Reassembly rx;
    Recorder rec;
    const std::string w = filler(30, 'W');
    feed(rx, rec, kCmd, kM, 0, 500, 1000);
    feed(rx, rec, kCmd, w, 0, w.size(), w.size());
    feed(rx, rec, kCmd, kM, 500, 500, 1000);
    check(rec.got.size() == 1 && rec.got[0].data == w && rx.counters().truncated == 1 &&
              rx.counters().orphan == 1 && rx.idle(),
          "fail/whole_interrupts", "the whole message passes, the old one is gone");
  }
}

// ---- reassembly: randomized stream -------------------------------------------

static uint64_t s_rng = 0x9e3779b97f4a7c15ull;
static uint32_t rnd(uint32_t n) {
  s_rng ^= s_rng << 13;
  s_rng ^= s_rng >> 7;
  s_rng ^= s_rng << 17;
  return static_cast<uint32_t>(s_rng % n);
}

struct Event {
  bool reset;
  std::string topic;
  size_t index, len, total;
  size_t pub;          // which publish's bytes
};

static void testRandom() {
  const int trials = 20000;
  int clean = 0, dirty = 0;
  for (int trial = 0; trial < trials; ++trial) {
    const size_t pubs = 1 + rnd(4);
    std::vector<std::string> topic(pubs), msg(pubs);
    std::vector<bool> perturbed(pubs, false), eligible(pubs, false);
    std::vector<Event> ev;
    for (size_t p = 0; p < pubs; ++p) {
      // Distinct topics, so a stray fragment of one is never taken for another.
      const uint32_t tk = rnd(10);
      const std::string tail = "/c" + std::string(1, char('a' + p)) + "d";
      topic[p] = tk == 0 ? "nodegarden/" + std::string(49, 'y') + tail   // 64 bytes
               : tk == 1 ? "nodegarden/" + std::string(50, 'z') + tail   // 65 bytes
                         : "nodegarden/3c71bf" + tail;
      const uint32_t lk = rnd(10);
      const size_t n = lk == 0 ? 0 : lk == 1 ? 2040 + rnd(20) : rnd(2100);
      msg[p] = filler(n, static_cast<char>('!' + (trial + p) % 60));
      std::vector<Event> frags;
      size_t at = 0;
      do {
        const size_t len = std::min<size_t>(n - at, 1 + rnd(rnd(2) ? 8 : 1500));
        frags.push_back({false, topic[p], at, len, n, p});
        at += len;
      } while (at < n);
      eligible[p] = frags.size() == 1 || (n <= Reassembly::kBufferSize && topic[p].size() <= 64);
      const uint32_t what = frags.size() > 1 ? rnd(12) : 9 + rnd(3);
      const size_t k = frags.size() > 1 ? 1 + rnd(static_cast<uint32_t>(frags.size() - 1)) : 0;
      switch (what) {
        case 0: frags.erase(frags.begin() + k); break;                          // gap / missing last
        case 1: frags.insert(frags.begin() + k, frags[k]); break;               // duplicate
        case 2: std::swap(frags[k - 1], frags[k]); break;                      // reorder
        case 3: frags.insert(frags.begin() + k, Event{true, "", 0, 0, 0, p}); break;  // reconnect
        case 4: frags[k].total += 1 + rnd(3); break;                           // changed total
        case 5: frags[k].topic += "x"; break;                                   // changed topic
        case 6: frags.resize(k); break;                                         // truncated
        case 7: frags[k].index -= std::min<size_t>(frags[k].index, 1 + rnd(5)); break;  // overlap
        default: break;                                                         // clean
      }
      // A truncated message followed by nothing counts as never completing.
      perturbed[p] = what <= 7 && !(what == 4 && frags[k].total == n);
      if (what == 7 && frags[k].index == 0) {
        // Moved to index 0: that is a fresh PUBLISH (with fewer bytes): drop it.
        frags.resize(k);
      }
      ev.insert(ev.end(), frags.begin(), frags.end());
    }
    Reassembly rx;
    Recorder rec;
    for (const Event& e : ev) {
      if (e.reset) {
        rx.reset();
        continue;
      }
      // Fragments carry at most the bytes the PUBLISH has; past its end
      // (after a changed total) they carry the filler's own bytes.
      std::string src = msg[e.pub];
      if (src.size() < e.index + e.len) src.resize(e.index + e.len, '#');
      rx.feed(e.topic.c_str(), bytes(src) + e.index, e.len, e.index, e.total, recordSink, &rec);
    }
    std::vector<int> seen(pubs, 0);
    bool ok = true;
    for (const Received& r : rec.got) {
      size_t p = 0;
      while (p < pubs && topic[p] != r.topic) ++p;
      if (p == pubs || r.data != msg[p]) {
        ok = false;  // a partial, foreign or corrupted message
        continue;
      }
      ++seen[p];
    }
    for (size_t p = 0; p < pubs; ++p) {
      if (seen[p] > 1) ok = false;
      if (seen[p] == 1 && !eligible[p]) ok = false;
      if (!perturbed[p] && eligible[p] && seen[p] != 1) ok = false;
      (perturbed[p] ? dirty : clean) += 1;
    }
    check(ok, "random/" + std::to_string(trial), "only whole originals, at most once, every clean one");
  }
  std::printf("random streams: %d trials, %d clean and %d perturbed publishes\n", trials, clean, dirty);
}

// ---- topics -------------------------------------------------------------------

static void testTopics() {
  struct Case {
    const char* topic;
    TopicKind kind;
    TopicError error;
  };
  const Case cases[] = {
      {"nodegarden/3c71bf/cmd", TopicKind::Cmd, TopicError::None},
      {"nodegarden/session/3c71bf/grant", TopicKind::SessionGrant, TopicError::None},
      {"nodegarden/unprovisioned/3c71bf/cmd", TopicKind::UnprovisionedCmd, TopicError::None},
      // another node, another root ("garden")
      {"nodegarden/3c71be/cmd", TopicKind::Invalid, TopicError::OtherNode},
      {"nodegarden/session/000000/grant", TopicKind::Invalid, TopicError::OtherNode},
      {"nodegarden/unprovisioned/ffffff/cmd", TopicKind::Invalid, TopicError::OtherNode},
      {"othergarden/3c71bf/cmd", TopicKind::Invalid, TopicError::WrongRoot},
      {"NodeGarden/3c71bf/cmd", TopicKind::Invalid, TopicError::WrongRoot},
      {"nodegarden2/3c71bf/cmd", TopicKind::Invalid, TopicError::WrongRoot},
      {"cmd", TopicKind::Invalid, TopicError::WrongRoot},
      // identifiers
      {"nodegarden/3C71BF/cmd", TopicKind::Invalid, TopicError::BadNodeId},
      {"nodegarden/3c71b/cmd", TopicKind::Invalid, TopicError::BadNodeId},
      {"nodegarden/3c71bf0/cmd", TopicKind::Invalid, TopicError::BadNodeId},
      {"nodegarden/3c71bg/cmd", TopicKind::Invalid, TopicError::BadNodeId},
      {"nodegarden/session/3c71bf /grant", TopicKind::Invalid, TopicError::Malformed},
      {"nodegarden/unprovisioned/xyz/cmd", TopicKind::Invalid, TopicError::BadNodeId},
      // depth
      {"nodegarden", TopicKind::Invalid, TopicError::WrongDepth},
      {"nodegarden/3c71bf", TopicKind::Invalid, TopicError::WrongDepth},
      {"nodegarden/3c71bf/cmd/x", TopicKind::Invalid, TopicError::WrongDepth},
      {"nodegarden/session/3c71bf", TopicKind::Invalid, TopicError::WrongDepth},
      {"nodegarden/session/3c71bf/grant/x", TopicKind::Invalid, TopicError::WrongDepth},
      {"nodegarden/unprovisioned/3c71bf/cmd/x", TopicKind::Invalid, TopicError::WrongDepth},
      {"nodegarden/a/b/c/d/e/f", TopicKind::Invalid, TopicError::WrongDepth},
      // channels the node does not consume
      {"nodegarden/3c71bf/status", TopicKind::Invalid, TopicError::UnsupportedChannel},
      {"nodegarden/3c71bf/config", TopicKind::Invalid, TopicError::UnsupportedChannel},
      {"nodegarden/3c71bf/CMD", TopicKind::Invalid, TopicError::UnsupportedChannel},
      {"nodegarden/session/3c71bf/hello", TopicKind::Invalid, TopicError::UnsupportedChannel},
      {"nodegarden/unprovisioned/3c71bf/status", TopicKind::Invalid, TopicError::UnsupportedChannel},
      {"nodegarden/unprovisioned/3c71bf/grant", TopicKind::Invalid, TopicError::UnsupportedChannel},
      // malformed
      {"", TopicKind::Invalid, TopicError::Malformed},
      {"/nodegarden/3c71bf/cmd", TopicKind::Invalid, TopicError::Malformed},
      {"nodegarden/3c71bf/cmd/", TopicKind::Invalid, TopicError::Malformed},
      {"nodegarden//3c71bf/cmd", TopicKind::Invalid, TopicError::Malformed},
      {"nodegarden/+/cmd", TopicKind::Invalid, TopicError::Malformed},
      {"nodegarden/3c71bf/#", TopicKind::Invalid, TopicError::Malformed},
      {"nodegarden/3c71bf/cmd\x01", TopicKind::Invalid, TopicError::Malformed},
      {"nodegarden/3c71bf/cm\xc3\xa4", TopicKind::Invalid, TopicError::Malformed},
  };
  for (const Case& c : cases) {
    const TopicInfo t = classifyTopic(c.topic, kSelf);
    check(t.kind == c.kind && t.error == c.error, std::string("topic/") + c.topic,
          std::string("got ") + topicErrorName(t.error) + ", want " + topicErrorName(c.error));
  }
  check(classifyTopic(nullptr, kSelf).error == TopicError::Malformed, "topic/null", "null topic");
  const std::string t64 = "nodegarden/3c71bf/cmd" + std::string(43, 'x');
  const std::string t65 = t64 + "x";
  check(classifyTopic(t64.c_str(), kSelf).error == TopicError::UnsupportedChannel, "topic/len64",
        "64 bytes: checked by grammar");
  check(classifyTopic(t65.c_str(), kSelf).error == TopicError::Malformed, "topic/len65",
        "65 bytes: malformed");
  check(classifyTopic(kCmd.c_str(), "3C71BF").error == TopicError::OtherNode, "topic/bad_self",
        "an invalid own id matches nothing");
  check(classifyTopic(kCmd.c_str(), nullptr).error == TopicError::OtherNode, "topic/null_self",
        "a null own id matches nothing");
}

// ---- v1 / legacy split ----------------------------------------------------------

static void testSplit() {
  const Command L = Command::Legacy, V = Command::V1, A = Command::Ambiguous;
  struct Case {
    const char* payload;
    Command want;
  };
  const Case cases[] = {
      {"{\"cmd\":\"ota\",\"ota_v\":1}", V},
      {"{\"cmd\":\"ota_authorize\",\"ota_v\":1}", V},
      {"{\"cmd\":\"ota_receipt\",\"ota_v\":1}", V},
      {"{\"ota_v\":1,\"cmd\":\"ota\"}", V},
      {" { \"cmd\" : \"ota\" , \"ota_v\" : 1 } ", V},          // non-canonical v1 is still v1
      {"{\"cmd\":\"ota\",\"ota_v\":\"x\"}", V},                 // the codec refuses the type
      {"{\"a\":{\"b\":[1,{\"c\":\"}\"}]},\"cmd\":\"ota\",\"ota_v\":2}", V},
      {"{\"cmd\":\"ota\"}", L},                                // H3-B shape stays legacy
      {"{\"cmd\":\"ota\",\"command_id\":\"cmd_1\",\"artifact\":{\"ota_v\":1}}", L},
      {"{\"cmd\":\"config\",\"command_id\":\"c\",\"devices\":{\"x\":{\"cmd\":\"ota\",\"ota_v\":1}}}", L},
      {"{\"note\":\"\\\"cmd\\\":\\\"ota\\\",\\\"ota_v\\\":1\",\"cmd\":\"config\"}", L},
      {"{\"cmd\":\"config\",\"name\":\"K\\u00fcche\",\"a\":[1,'x',{\"b\":null}],\"t\":true}", L},
      {"{\"cmd\":7,\"command_id\":\"c\"}", L},                 // no string cmd: legacy ignores it
      {"{\"config_version\":7,\"cmd\":\"config\",\"command_id\":\"c\"}", L},
      {"{}", L},
      {"{\"cmd\":\"config\"} trailing", L},                    // ArduinoJson stops at the object, too
      // Final review P2: an ordinary key may be escaped or '-quoted.
      {"{\"cmd\":\"config\",\"command\\u005fid\":\"c\",\"config_version\":2,\"power_policy\":"
       "\"wired\",\"devices\":{\"x\":{\"type\":\"bme280\"}},\"intervals\":{\"x\":60}}", L},
      {"{\"cmd\":\"config\",\"power\\u005fpolicy\":\"wired\"}", L},
      {"{\"cmd\":\"config\",\"\\u0078\":0}", L},
      {"{\"cmd\":\"config\",'x':0}", L},
      {"{\"\\u0078\":0,\"cmd\":\"ota\",\"ota_v\":1}", V},
      {"{\"cmd\":\"config\",\"\\u0063mdx\":1,\"ota\\u005fv2\":1,\"\\u0043md\":1}", L},
      {"{\"cmd\":\"config\",\"\\\"cmd\\\"\":1,\"\\/cmd\":1,\"K\\u00fcche\":1}", L},
      {"{\"cmd\":\"config\",\"\\ud83c\\udf31\":1,\"\\udc00cmd\":1,\"\\ud800\\udc00cmd\":1}", L},
      // ... but a key decoding to cmd/ota_v must be spelled plainly.
      {"{\"\\ud800cmd\":\"config\"}", A},                     // lone high surrogate: nothing
      {"{\"cmd\\ud800\":\"config\"}", A},
      {"{\"\\ud800\\u0063md\":\"config\"}", A},
      {"{\"\\u0063\\u006D\\u0064\":\"config\"}", A},
      {"{'cmd':\"config\"}", A},
      {"{\"cmd\":\"config\",'ota_v':1}", A},
      {"{\"cmd\":\"ota\",\"\\u006F\\u0074\\u0061\\u005F\\u0076\":1}", A},
      {"{\"cmd\":\"config\",\"\\ud800ota_v\":1}", A},
      // ... and a key the walk cannot decode with certainty fails closed.
      {"{\"cmd\":\"config\",\"c\\md\":1}", A},
      {"{\"cmd\":\"config\",\"\\q\":1}", A},                  // unknown escape, not a discriminator
      {"{\"cmd\":\"config\",\"\\u00zz\":1}", A},
      {"{\"cmd\":\"config\",\"\\u00:3\":1}", A},              // ArduinoJson takes ':' as a digit
      {"{\"cmd\":\"config\",\"\\u006\":1}", A},
      {"{\"cmd\":\"config\",\"x\\u0000\":1}", A},
      // F1-B1B review F-01: OTA markers ArduinoJson would read differently.
      {"{\"cmd\":\"ota\",\"cmd\":\"config\",\"ota_v\":1}", A},
      {"{\"cmd\":\"config\",\"cmd\":\"ota\",\"ota_v\":1}", A},
      {"{\"cmd\":\"ota\",\"ota_v\":1,\"cmd\":\"calibrate_abort\"}", A},
      {"{\"cmd\":\"ota\",\"cmd\":\"ota\",\"ota_v\":1}", A},
      {"{\"cmd\":\"config\",\"cmd\":\"config\"}", A},          // duplicate cmd, no marker
      {"{\"cmd\":\"\\u006fta\",\"ota_v\":1}", A},
      {"{\"cmd\":\"\\u006fta\",\"command_id\":\"c\"}", A},
      {"{\"cmd\":\"config\",\"ota\\u005fv\":1}", A},
      {"{\"cmd\":\"ota\",\"ota\\u005fv\":1}", A},
      {"{\"\\u0063md\":\"config\",\"cmd\":\"ota\",\"ota_v\":1}", A},
      {"{\"cmd\":\"ota\",\"ota_v\":1,\"ota_v\":1}", A},
      {"{\"cmd\":\"ota\",\"ota_v\":1,\"ota_v\":2}", A},
      {"{\"cmd\":\"config\",\"ota_v\":1}", A},                 // a v1 marker on a legacy command
      {"{\"ota_v\":1}", A},
      {"{\"x\":\"cmd\",\"y\":\"ota\",\"ota_v\":1}", A},
      {"{\"cmd\":\"OTA\",\"ota_v\":1}", A},
      {"{\"cmd\":\"ota \",\"ota_v\":1}", A},
      {"{'cmd':'config','ota_v':1}", A},
      {"{\"cmd\":'ota',\"ota_v\":1}", A},
      {"{cmd:\"config\",\"command_id\":\"c\"}", A},
      {"{\"a\":{'k':'\"'},\"cmd\":\"config\",\"ota_v\":1}", A},
      {"{\"a\":{'k':'\"'},\"cmd\":\"config\",\"command_id\":\"c\"}", L},
      {"{\"cmd\":\"config\",\"x\":1/*,\"ota_v\":1*/}", A},
      {"{\"cmd\":\"config\",\"x\":tru\"e,\"ota_v\":1}", A},
      {"{\"cmd\":\"config\",\"command_id\":\"c\",\"x\":1\"ota_v\":1}", A},
      // Malformed or incomplete: nothing settles the command.
      {"{\"cmd\":\"ota\",\"ota_v\":1,", A},
      {"{\"cmd\":\"ota\" \"ota_v\":1}", A},
      {"{\"cmd\":\"config\",}", A},
      {"[\"cmd\",\"ota\",\"ota_v\"]", A},
      {"", A},
      {"{", A},
      {"not json", A},
  };
  for (const Case& c : cases) {
    const std::string p = c.payload;
    const Command got = classifyCommand(bytes(p), p.size());
    check(got == c.want, "split/" + p,
          "got " + std::to_string(int(got)) + ", want " + std::to_string(int(c.want)));
    const Decision d = route(kCmd.c_str(), bytes(p), p.size(), kSelf);
    const Route want = c.want == L ? Route::Legacy : c.want == V ? Route::V1 : Route::Drop;
    check(d.route == want && d.command == c.want && d.channel == OtaProtocol::Channel::Cmd,
          "route/cmd/" + p, "route follows the split; ambiguous is dropped");
    const Decision u = route(kUnprov.c_str(), bytes(p), p.size(), kSelf);
    check(u.route == (c.want == L ? Route::Legacy : Route::Drop), "route/unprov/" + p,
          "the unprovisioned topic passes legacy only");
    const Decision g = route(kGrant.c_str(), bytes(p), p.size(), kSelf);
    check(g.route == Route::V1 && g.channel == OtaProtocol::Channel::Grant, "route/grant/" + p,
          "session grant is always v1");
    const Decision x = route("nodegarden/aaaaaa/cmd", bytes(p), p.size(), kSelf);
    check(x.route == Route::Drop && x.topicError == TopicError::OtherNode, "route/other/" + p,
          "another node's topic is dropped");
  }
  check(classifyCommand(nullptr, 0) == A, "split/null", "null payload is ambiguous");
  {
    static const char raw[] = "{\"cmd\":\"config\",\"x\0\":1}";  // a NUL in a plain key
    check(classifyCommand(reinterpret_cast<const uint8_t*>(raw), sizeof(raw) - 1) == A,
          "split/nul_key", "an undecidable key fails closed");
  }
  check(route(kCmd.c_str(), nullptr, 0, kSelf).route == Route::Drop, "route/null", "dropped");
}

// ---- codec boundary -------------------------------------------------------------

static OtaProtocol::Parsed s_parsed;  // ~3.6 KiB: static, as on the target

static void testBoundary() {
  // Cap: one byte above the channel cap never reaches the codec's grammar.
  for (size_t extra : {0u, 1u}) {
    std::string p = "{\"cmd\":\"ota\",\"ota_v\":1,\"x\":\"";
    p += std::string(OtaProtocol::channelCap(OtaProtocol::Channel::Cmd) + extra - p.size() - 2, 'a');
    p += "\"}";
    const Decision d = route(kCmd.c_str(), bytes(p), p.size(), kSelf);
    const Error e = parseV1(d, bytes(p), p.size(), kSelf, s_parsed);
    check(d.route == Route::V1 && (extra ? e == Error::TooLarge : e != Error::TooLarge),
          "cap/cmd+" + std::to_string(extra), OtaProtocol::errorName(e));
  }
  {
    const std::string p = "{}";
    Decision d = route(kUnprov.c_str(), bytes(p), p.size(), kSelf);
    check(parseV1(d, bytes(p), p.size(), kSelf, s_parsed) == Error::UnknownMessage &&
              s_parsed.kind == OtaProtocol::Kind::None && s_parsed.doc.count == 0,
          "boundary/legacy_refused", "a legacy decision never reaches the codec");
    d = route("nodegarden/3c71bf/status", bytes(p), p.size(), kSelf);
    check(parseV1(d, bytes(p), p.size(), kSelf, s_parsed) == Error::UnknownMessage,
          "boundary/drop_refused", "a dropped decision never reaches the codec");
  }
}

// ---- vectors end to end ---------------------------------------------------------

typedef std::map<std::string, std::string> Vector;

static std::vector<Vector> loadVectors(const char* path) {
  std::vector<Vector> out;
  FILE* f = std::fopen(path, "rb");
  if (f == nullptr) {
    std::printf("cannot open %s\n", path);
    std::exit(2);
  }
  static char line[8192];
  while (std::fgets(line, sizeof(line), f) != nullptr) {
    size_t n = std::strlen(line);
    if (n > 0 && line[n - 1] == '\n') line[--n] = '\0';
    if (n == 0 || line[0] == '#') continue;
    if (line[0] == '[') {
      Vector v;
      v["id"] = std::string(line + 1, n - 2);
      out.push_back(v);
      continue;
    }
    const char* eqs = std::strchr(line, '=');
    if (eqs == nullptr || out.empty()) {
      std::printf("bad vector line: %s\n", line);
      std::exit(2);
    }
    std::string key(line, static_cast<size_t>(eqs - line));
    while (!key.empty() && key.back() == ' ') key.pop_back();
    const char* value = eqs + 1;
    if (*value == ' ') ++value;
    out.back()[key] = value;
  }
  std::fclose(f);
  return out;
}

static std::string unhex(const std::string& h) {
  std::string out;
  for (size_t i = 0; i + 1 < h.size(); i += 2) {
    out += static_cast<char>(std::strtoul(h.substr(i, 2).c_str(), nullptr, 16));
  }
  return out;
}

// The dispatcher as mqtt_client.cpp's dispatchComplete, recording the codec
// verdict of every v1 message (test_mqtt_inbound.cpp drives the real one).
struct Dispatch {
  int legacy = 0, v1 = 0, dropped = 0;
  std::vector<std::string> verdicts;  // errorName per v1 message
  std::vector<std::string> payloads;  // every message dispatched, any route
  bool zeroCopy = true;               // parsed strings point into the delivered bytes
};

static void dispatchSink(void* ctx, const char* topic, const uint8_t* data, size_t len) {
  Dispatch* d = static_cast<Dispatch*>(ctx);
  d->payloads.push_back(std::string(reinterpret_cast<const char*>(data), len));
  const Decision dec = route(topic, data, len, kSelf);
  if (dec.route == Route::Drop) {
    ++d->dropped;
    return;
  }
  if (dec.route == Route::Legacy) {
    ++d->legacy;
    return;
  }
  ++d->v1;
  const Error e = parseV1(dec, data, len, kSelf, s_parsed);
  d->verdicts.push_back(OtaProtocol::errorName(e));
  if (e == Error::None) {
    for (int i = 0; i < s_parsed.doc.count; ++i) {
      const OtaProtocol::JMember& m = s_parsed.doc.m[i];
      const uint8_t* k = reinterpret_cast<const uint8_t*>(m.key);
      if (k < data || k + m.keyLen > data + len) d->zeroCopy = false;
      if (m.type == OtaProtocol::JType::String) {
        const uint8_t* s = reinterpret_cast<const uint8_t*>(m.str);
        if (s < data || s + m.strLen > data + len) d->zeroCopy = false;
      }
    }
  }
}

// A delivery of one known message: nothing may be dispatched before mark()
// (the last fragment), then exactly that message once.
struct Expect {
  const std::string& topic;
  const std::string& payload;
  bool ok = true;
  bool armed = false;
  int count = 0;
  Expect(const std::string& t, const std::string& p) : topic(t), payload(p) {}
  void begin() { armed = false; count = 0; }
  void mark() { armed = true; }
  void end() { if (count != 1) ok = false; }
};

static void expectSink(void* ctx, const char* topic, const uint8_t* data, size_t len) {
  Expect* x = static_cast<Expect*>(ctx);
  ++x->count;
  if (!x->armed || x->topic != topic || len != x->payload.size() ||
      std::memcmp(data, x->payload.data(), len) != 0) {
    x->ok = false;
  }
}

static void testVectors(const char* path) {
  std::vector<Vector> all = loadVectors(path);
  int used = 0, asV1 = 0, deliveries = 0;
  for (const Vector& v : all) {
    if (v.count("type") || !v.count("channel")) continue;
    const std::string ch = v.at("channel");
    if (ch != "cmd" && ch != "grant") continue;  // the node receives only these
    const std::string& id = v.at("id");
    const std::string payload = v.count("payload_hex") ? unhex(v.at("payload_hex")) : v.at("payload");
    const std::string want = v.at("expect");
    const std::string& topic = ch == "cmd" ? kCmd : kGrant;
    ++used;

    // Expected route and verdict, computed once from the whole message.
    Dispatch whole;
    {
      Reassembly rx;
      rx.feed(topic.c_str(), bytes(payload), payload.size(), 0, payload.size(), dispatchSink, &whole);
    }
    if (whole.v1 == 1) {
      ++asV1;
      check(whole.verdicts[0] == want, "vec/" + id, "codec verdict " + whole.verdicts[0] + ", want " + want);
      check(whole.zeroCopy, "vec/" + id + "/zero_copy", "parsed values point into the message");
    } else {
      // Only cmd messages without clean v1 markers may be legacy or dropped
      // as ambiguous (§4.2.1), and the codec refuses every one of them.
      check(ch == "cmd" && whole.legacy + whole.dropped == 1 && want != "ok",
            "vec/" + id + "/legacy", "a non-v1 cmd vector must be an invalid message");
    }
    // The fragmented deliveries below must hand the boundary exactly these
    // bytes on this topic, once; route() and the codec are deterministic on
    // them, so their verdict is the one checked above.
    const size_t n = payload.size();
    static Reassembly rx;  // 2 KiB; one is reused, reset() between deliveries
    Expect x(topic, payload);
    // every single split
    for (size_t c = 1; c < n; ++c) {
      rx.reset();
      x.begin();
      rx.feed(topic.c_str(), bytes(payload), c, 0, n, expectSink, &x);
      x.mark();
      rx.feed(topic.c_str(), bytes(payload) + c, n - c, c, n, expectSink, &x);
      x.end();
      ++deliveries;
    }
    check(x.ok, "vec/" + id + "/single_splits", "every single split");
    // every two-split pair (n <= 768: every v1 Hub-to-node message)
    x.ok = true;
    if (n <= 768) {
      for (size_t a = 1; a < n; ++a) {
        for (size_t b = a + 1; b < n; ++b) {
          rx.reset();
          x.begin();
          rx.feed(topic.c_str(), bytes(payload), a, 0, n, expectSink, &x);
          rx.feed(topic.c_str(), bytes(payload) + a, b - a, a, n, expectSink, &x);
          x.mark();
          rx.feed(topic.c_str(), bytes(payload) + b, n - b, b, n, expectSink, &x);
          x.end();
          ++deliveries;
        }
      }
    }
    check(x.ok, "vec/" + id + "/two_splits", "every two-split pair");
    // 1-byte fragments, with a zero-length fragment between each
    x.ok = true;
    rx.reset();
    x.begin();
    for (size_t i = 0; i < n; ++i) {
      if (i + 1 == n) x.mark();
      rx.feed(topic.c_str(), bytes(payload) + i, 1, i, n, expectSink, &x);
      if (i + 1 < n) rx.feed(topic.c_str(), bytes(payload) + i + 1, 0, i + 1, n, expectSink, &x);
    }
    x.end();
    check(x.ok, "vec/" + id + "/one_byte", "1-byte and zero-length fragments");
    // a disconnect at every split, then the redelivery
    x.ok = true;
    for (size_t c = 1; c < n; ++c) {
      rx.reset();
      x.begin();
      rx.feed(topic.c_str(), bytes(payload), c, 0, n, expectSink, &x);
      rx.reset();
      rx.feed(topic.c_str(), bytes(payload) + c, n - c, c, n, expectSink, &x);
      x.mark();
      rx.feed(topic.c_str(), bytes(payload), n, 0, n, expectSink, &x);
      x.end();
    }
    check(x.ok, "vec/" + id + "/reconnect", "a disconnect at every split drops, redelivery passes");
    // another node's topic: dropped, never parsed
    {
      const std::string other = ch == "cmd" ? "nodegarden/aaaaaa/cmd" : "nodegarden/session/aaaaaa/grant";
      Dispatch e;
      Reassembly rx2;
      rx2.feed(other.c_str(), bytes(payload), n, 0, n, dispatchSink, &e);
      check(e.dropped == 1 && e.v1 == 0 && e.legacy == 0, "vec/" + id + "/other_node",
            "dropped before routing");
    }
  }
  std::printf("vectors: %d cmd/grant vectors (%d routed v1), %d fragmented deliveries\n", used,
              asV1, deliveries);
  check(used >= 100 && asV1 >= 30, "vec/coverage", "vectors loaded");
}

// The contract's challenge example (§4.5.13), canonical.
static const std::string kChallenge =
    "{\"boot_id\":\"9f2c4e1a7b3d5f6081a2b3c4d5e6f708\",\"challenge\":\"e3b0c44298fc1c149afbf4c8996fb924\","
    "\"conn_seq\":1,\"msg\":\"challenge\",\"node_id\":\"3c71bf\",\"session_nonce\":"
    "\"5d1f0c9e8a7b6c5d4e3f2a1b0c9d8e7f\",\"session_v\":1}";

// A message the codec would accept never reaches it without a V1 decision.
static void testBoundaryGate() {
  Decision d = route(kGrant.c_str(), bytes(kChallenge), kChallenge.size(), kSelf);
  check(parseV1(d, bytes(kChallenge), kChallenge.size(), kSelf, s_parsed) == Error::None,
        "gate/v1", "the codec accepts it on a V1 decision");
  d.route = Route::Legacy;
  check(parseV1(d, bytes(kChallenge), kChallenge.size(), kSelf, s_parsed) == Error::UnknownMessage &&
            s_parsed.kind == OtaProtocol::Kind::None && s_parsed.doc.count == 0,
        "gate/legacy", "not on a legacy decision");
  d.route = Route::Drop;
  check(parseV1(d, bytes(kChallenge), kChallenge.size(), kSelf, s_parsed) == Error::UnknownMessage,
        "gate/drop", "not on a dropped decision");
}

// Payload node_id on a session topic must be the topic's (§4.1).
static void testSessionNodeId() {
  const std::string& ok = kChallenge;
  std::string other = ok;
  other.replace(other.find("3c71bf"), 6, "3c71be");
  Decision d = route(kGrant.c_str(), bytes(ok), ok.size(), kSelf);
  check(parseV1(d, bytes(ok), ok.size(), kSelf, s_parsed) == Error::None &&
            s_parsed.kind == OtaProtocol::Kind::Challenge,
        "session/match", "challenge for this node");
  d = route(kGrant.c_str(), bytes(other), other.size(), kSelf);
  const Error e = parseV1(d, bytes(other), other.size(), kSelf, s_parsed);
  check(e == Error::BadValue && std::strcmp(s_parsed.field, "topic.node_id") == 0 &&
            s_parsed.kind == OtaProtocol::Kind::None && s_parsed.doc.count == 0,
        "session/mismatch", "payload for another node on this node's topic is refused");
}

// A legacy config, spaced as delivery.py's json.dumps writes it, fragmented
// like the library would: it now arrives whole at the legacy handler.
static void testLegacy() {
  std::string cfg = "{\"cmd\": \"config\", \"command_id\": \"cmd_0123456789abcdef\", "
                    "\"node_generation\": \"g1\", \"config_version\": 1730000000, \"devices\": [";
  for (int i = 0; cfg.size() < 1900; ++i) {
    if (i) cfg += ", ";
    cfg += "{\"id\": \"dev" + std::to_string(i) + "\", \"type\": \"ds18b20\", \"interval_s\": 60}";
  }
  cfg += "]}";
  Dispatch f;
  Reassembly rx2;
  rx2.feed(kCmd.c_str(), bytes(cfg), 1400, 0, cfg.size(), dispatchSink, &f);
  rx2.feed(kCmd.c_str(), bytes(cfg) + 1400, cfg.size() - 1400, 1400, cfg.size(), dispatchSink, &f);
  check(f.legacy == 1 && f.payloads.size() == 1 && f.payloads[0] == cfg, "legacy/fragmented_config",
        "a fragmented legacy config reaches the legacy handler intact");
  Dispatch u;
  Reassembly rx3;
  rx3.feed(kUnprov.c_str(), bytes(cfg), cfg.size(), 0, cfg.size(), dispatchSink, &u);
  check(u.legacy == 1 && u.payloads[0] == cfg, "legacy/unprovisioned", "unprovisioned config, whole");
}

int main(int argc, char** argv) {
  const char* path = argc > 1 ? argv[1] : "test/vectors/ota_protocol_v1.txt";
  testNormal();
  testLimits();
  testFailures();
  testRandom();
  testTopics();
  testSplit();
  testBoundary();
  testBoundaryGate();
  testSessionNodeId();
  testLegacy();
  testVectors(path);
  std::printf("mqtt reassembly + inbound: %d checks, %d failed\n", checks, failures);
  std::printf("sizeof Reassembly %zu, Parsed %zu\n", sizeof(Reassembly), sizeof(OtaProtocol::Parsed));
  return failures == 0 ? 0 : 1;
}
