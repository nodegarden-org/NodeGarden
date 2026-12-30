#include "net/mqtt_client.h"

#include <espMqttClient.h>

#include <cstring>

#include "core/logging.h"
#include "net/mqtt_reassembly.h"
#include "ota/ota_hello.h"
#include "ota/ota_inbound.h"
#include "ota/ota_ingress.h"
#include "ota/ota_session.h"
#include "ota/ota_session_link.h"
#include "net/wifi_manager.h"
#include "runtime/diagnostics.h"

namespace {
// The application task drives the client: main.cpp calls NgMqtt::loop() every
// iteration. espMqttClient must therefore NOT also run its own internal task.
//
// On ESP32 the library offers espMqttClient(UseInternalTask) and
// espMqttClient(priority = 1, core = 1). A bare `espMqttClient s_mqtt;`
// silently selects the *second* one and starts an internal task, so the state
// machine ends up driven by two tasks at once. That deadlocks the application:
// MqttClient::loop() calls vTaskSuspend() on the internal task when the state
// is `disconnected`, and if it is suspended while holding the library's
// semaphore (taken with portMAX_DELAY) the next publish/connect from the app
// task blocks forever — connect() takes that same semaphore *before* it would
// vTaskResume(). The node then keeps answering ICMP while its loop is dead.
constexpr auto             kTaskMode = espMqttClientTypes::UseInternalTask::NO;
static_assert(kTaskMode == espMqttClientTypes::UseInternalTask::NO,
              "NgMqtt::loop() is called from the app task; enabling the "
              "library's internal task reintroduces the reconnect deadlock");
espMqttClient              s_mqtt(kTaskMode);
String                     s_host, s_user, s_pass, s_clientId;
uint16_t                   s_port = 1883;
uint32_t                   s_lastAttempt = 0;
NgMqtt::MessageHandler s_handler;
// The one reassembly context (§4.6): ~2.1 KiB of static storage, so it never
// lands on the application task's stack.
NgMqtt::Reassembly         s_rx;
// The v1 codec's result (~3.6 KiB, §4.2): static, never on the app task's
// stack. Used by dispatchComplete, which runs synchronously inside
// cbMessage on the app task (no internal library task, above) and does not
// re-enter itself (nested callbacks are refused below, and no handler may
// pump the client); its string slices point into the message being
// dispatched, so they are used before dispatchComplete returns and never
// kept. Outside the pump (serviceSession), and only there, it is also the
// scratch that checks an outgoing hello: the two never overlap, since
// both run on the application task and the pump is not running then.
OtaProtocol::Parsed        s_v1;

// The live connection's session (§5.9), static (ota/ota_session_link.h),
// the one session authority of this build. The connection lifecycle drives
// its identity: cbConnect gives it a fresh RF-backed identity, cbDisconnect
// and the Wi-Fi-loss barrier (below) clear it. The v1 owner (sessionOwner)
// hands it every grant-channel message; it alone decides challenge and
// grant acceptance (§4.5.13, §4.5.2, C-6). All of this runs in the
// application task, one input at a time; nothing here pumps the client.
OtaSession::Tracker        s_session;
OtaSession::Link           s_link(s_session);

// The hello side of the session (ota/ota_hello.h): when to send, and the
// evidence it reports, supplied by the application (onHelloEvidence).
OtaHello::Scheduler        s_hello;
NgMqtt::HelloEvidenceFn    s_helloEvidence = nullptr;
String                     s_helloTopic, s_grantTopic;
bool                       s_subscribeSession = false;  // a CONNACK since the last service
char                       s_helloBuf[OtaHello::kHelloCap];  // static: never on the stack

// The outbound budget of the session (docs/OTA_SESSION_CONTROL_PLANE.md §4a).
// The pinned espMqttClient 1.7.3 keeps a QoS 1 PUBLISH in its outbox until
// an acknowledgement removes it (_onPuback; also _onUnsuback, below): across
// a disconnect (_clearQueue(0)) and a clean-session CONNACK (_clearQueue(1))
// it keeps them and resends them on the next connection.
// Without a bound, a broker that stops acknowledging collects one ~0.6 KiB
// hello per retry. So at most kHelloInFlight hellos are unacknowledged at a
// time: a hello counts while its PUBLISH is in the library's outbox. While
// kHelloInFlight are there, a due hello waits (no hello_seq is used, nothing
// is counted as sent) and goes out on the first service after one has left.
// Two let the ordinary handshake (`connect`, then the echoing `retry`)
// proceed without waiting for the first PUBACK. Only these hellos count;
// every other packet in the outbox is untouched.
//
// heldHellos() reads the outbox itself; NodeGarden keeps no copy of it. No
// callback or packet id can say which packet the library removed: 1.7.3 does
// not keep ids unique among outstanding packets (_getNextPacketId only
// increments and wraps; a refused allocation, SUBSCRIBE and UNSUBSCRIBE
// consume ids too), and _onUnsuback removes the first packet of ANY type
// carrying the UNSUBACK's id, a PUBLISH included, without onPublish. So a
// count of acknowledgements, by id or by order, can miss a removed hello and
// hold its place for good. The outbox is the library's own record of what it
// will still send: a hello is counted exactly while it is there, and stops
// counting when anything removes it (PUBACK, UNSUBACK, clearQueue). A hello
// is recognised by its topic, which begin() sets once per
// boot before the first connection and which nothing else publishes to.
//
// The outbox is private to MqttClient. An explicit instantiation may name a
// private member (the usual access checks do not apply to names in it,
// C++11 [temp.explicit]/12), so OutboxView's friend gets a pointer to
// MqttClient::_outbox and walks it through the public Outbox and Packet
// interfaces (front(), get(), packetType(), data(), size()). It reads only,
// on this task (kTaskMode: no other task drives the client), never inside a
// library call; a library version that renames any of it fails to compile.
const size_t               kHelloInFlight = 2;
uint32_t                   s_helloWaits = 0;  // services that found kHelloInFlight queued
bool                       s_helloWaiting = false;  // logged once per wait
uint32_t                   s_helloStale = 0;  // hellos dropped by the pre-publish check

// Whether `p` is a PUBLISH to `topic` (MQTT 3.1.1 §3.3: fixed header, 1-4
// byte remaining length, 2-byte topic length, topic). The library builds the
// whole header into data(0) (Packet::_fillPublishHeader).
bool publishesTo(const espMqttClientInternals::Packet& p, const char* topic, size_t len) {
    const uint8_t* d = p.data(0);
    const size_t   size = p.size();
    if (d == nullptr || p.packetType() != espMqttClientInternals::PacketType.PUBLISH) return false;
    size_t i = 1;
    while (i < size && i < 4 && (d[i] & 0x80) != 0) ++i;
    i += 1;
    if (i + 2 > size) return false;
    const size_t topicLen = (static_cast<size_t>(d[i]) << 8) | d[i + 1];
    i += 2;
    return topicLen == len && i + len <= size && std::memcmp(d + i, topic, len) == 0;
}

size_t queuedPublishes(MqttClient& client, const char* topic, size_t len);

template <typename Member, Member kOutbox>
struct OutboxView {
    static size_t count(MqttClient& client, const char* topic, size_t len) {
        size_t n = 0;
        for (auto it = (client.*kOutbox).front(); it; ++it) {
            if (publishesTo(it.get()->packet, topic, len)) ++n;
        }
        return n;
    }
    // Only forwards: GCC 8.4 (the target toolchain) rejects local variables
    // in a friend defined in a class template.
    friend size_t queuedPublishes(MqttClient& client, const char* topic, size_t len) {
        return count(client, topic, len);
    }
};
template struct OutboxView<decltype(&MqttClient::_outbox), &MqttClient::_outbox>;

size_t heldHellos() { return queuedPublishes(s_mqtt, s_helloTopic.c_str(), s_helloTopic.length()); }

// The Wi-Fi-loss barrier (docs/OTA_SESSION_CONTROL_PLANE.md §3).
// A Wi-Fi loss does not reliably reach cbDisconnect before old input: the
// TCP socket can outlive a short outage (same address), and even a dead
// one first serves the bytes lwIP already buffered, because
// WiFiClient::connected() is a zero-length recv. So the Wi-Fi driver's own
// loss events are counted (WifiManager::lossCount(), event task) and this
// task acts on the count:
//   * lossPending(): a loss newer than the last retirement. While it holds,
//     no v1 message reaches the v1 owner and no CONNACK opens a session.
//   * retireOnWifiLoss(): outside the library pump only, first in every
//     NgMqtt::loop() and in NgMqtt::applyWifiLoss(). Takes the count, drops
//     the session and the reassembly, and force-disconnects the client, so
//     the old transport is never read again (no state after disconnect(true)
//     reads input; the next loop() closes the socket, discarding its
//     buffer). Only a new TCP connection and a new CONNACK give a new
//     identity.
// The event task never touches s_session, s_link, s_rx or s_mqtt.
uint32_t                   s_lossSeen = 0;  // application task only

bool lossPending() { return WifiManager::lossCount() != s_lossSeen; }

// The last grant-channel disposition (diagnostics and tests).
OtaSession::Disposition    s_lastDisposition = OtaSession::Disposition::NotConnected;

// Durable OTA admission (docs/OTA_DURABLE_ADMISSION.md). The one
// OtaCore::Core of this build owns the boot's journal (the hello reads it;
// there is no second copy). Its ports are the application's (beginOta);
// these forwarders exist only because the Core binds its ports at
// construction, before setup() runs.
class PortStore : public OtaJournal::JournalStore {
 public:
    OtaJournal::JournalStore* port = nullptr;
    OtaJournal::ReadStatus readBlob(const char* key, uint8_t* buf, size_t cap, size_t* len) override {
        return port != nullptr ? port->readBlob(key, buf, cap, len) : OtaJournal::ReadStatus::Error;
    }
    bool writeBlob(const char* key, const uint8_t* buf, size_t len) override {
        return port != nullptr && port->writeBlob(key, buf, len);
    }
};
class PortRng : public OtaCore::NonceSource {
 public:
    OtaCore::NonceSource* port = nullptr;
    bool draw(uint8_t out[16]) override { return port != nullptr && port->draw(out); }
};
// §8.4 of the control-plane report: the Core asks this immediately before a
// consequential journal write (T01, T02, T16, baseline), after any lengthy
// evidence collection. The input's connection must still be the live one,
// with no loss pending (the event task may have counted one meanwhile).
// The application's hold (OtaPorts::authority_hold, R4 F2) is not part of
// it (R4c F2.1: it made T16 drop a regressed grant's fence); it gates the
// new-work inputs instead (newWorkHeld).
class OwnerAuthority : public OtaCore::AuthorityProbe {
 public:
    bool current(const OtaJournal::Session& s) override {
        const OtaJournal::Session& live = s_session.session();
        return !lossPending() && s_mqtt.connected() && s_session.state() != OtaSession::State::Disconnected &&
               live.conn.conn_seq == s.conn.conn_seq &&
               std::memcmp(live.conn.session_nonce, s.conn.session_nonce, 16) == 0 &&
               std::memcmp(live.conn.boot_id, s.conn.boot_id, 16) == 0;
    }
};
PortStore                  s_store;
PortRng                    s_rng;
OwnerAuthority             s_authority;
// R4 F2 / R4c F2.1: the application holds new identity-bound OTA work (a
// committed successor configuration superseded the hello's cfg).
bool (*s_authorityHold)() = nullptr;
bool newWorkHeld(const char* what) {
    if (s_authorityHold == nullptr || !s_authorityHold()) return false;
    LOG_W("ota: %s not processed: the configuration is superseded, restart pending (no new OTA work)", what);
    return true;
}
OtaCore::Core              s_core(s_store, s_rng);   // static: ~17 KiB, never on a stack
NgMqtt::AdmissionEvidenceFn s_otaEvidence = nullptr;
bool                       s_coreReady = false;
bool                       s_otaRestart = false;     // §7.3: UNCERTAIN / invariant; restart at idle
bool                       s_activation = false;     // Firmware Execution: the activation boundary reached
bool                       s_executor = false;       // an executor is bound (regular firmware, Package 5)
bool                       s_bootCtl = false;        // a BootControl is bound (deferred-validation builds)
const char* (*s_resetReason)() = nullptr;            // this boot's reset reason token
// PB-7 (ota/restart_budget.h): the cross-boot storage-restart budget; the
// budget was consulted for this boot's restart request; OTA held stopped
// without a restart; the budget cleared after kSettleMs.
OtaRestartBudget::Cell*    s_budget = nullptr;
bool                       s_budgetDecided = false;
bool                       s_storageHold = false;
bool                       s_budgetSettled = false;
String                     s_statusTopic;
OtaJournal::NodeEvidence   s_nodeEv;                 // this input's observation (static, ~150 B)

// At most kOtaInFlight OTA status publications (admission_request, durable
// events, replies) unacknowledged at a time, like the hello budget above:
// a status-topic PUBLISH counts while it is in the library's outbox.
const size_t               kOtaInFlight = 2;

// One stateless reply decided in the pump (§4.5.8), sent by serviceOta
// after it, in the connection it was decided in. Copies only: no pointer
// into the message or the Core is kept. A second reply decided before the
// first went out replaces it (counted): stateless replies are recomputed
// on every redelivery, so the Hub's transport retry repairs the loss.
struct PendingReply {
    bool     due;
    uint32_t conn_seq;
    uint8_t  nonce[16];
    bool     already_current;
    char     command_id[21], node_generation[37];
    uint32_t op_seq;
    char     reason[33];
    char     fw_version[33], fw_build_hash[41], app_sha256[65];
    uint32_t image_len;
};
PendingReply               s_reply;
uint32_t                   s_replyDropped = 0;

bool nodeEvidence(OtaJournal::NodeEvidence* ev) {
    if (s_otaEvidence == nullptr || !s_otaEvidence(ev)) return false;
    ev->platform.executor = OtaHello::kBuildExecutor;  // the build's, never the callback's
    return true;
}

// One Core step's consequences: a journal change refreshes the hello at once
// (§4.4); a restart disposition stops OTA work (§7.3).
void applyStep(const OtaCore::Step& st, const char* input) {
    switch (st.effect) {
        case OtaCore::StepEffect::None:
            if (st.why != nullptr && st.row != nullptr)
                LOG_I("ota %s: %s %s", input, st.row, st.why);
            return;
        case OtaCore::StepEffect::Written:
            s_hello.refreshNow();
            LOG_I("ota %s: %s durable (%s)", input, st.row, st.why ? st.why : "");
            return;
        case OtaCore::StepEffect::NotWritten:
            LOG_W("ota %s: %s not written (%s)", input, st.row, st.why ? st.why : "");
            return;
        case OtaCore::StepEffect::Inconsistent:
            LOG_E("ota %s: %s inconsistent (%s; inconsistent=%u)", input, st.row, st.why ? st.why : "",
                  (unsigned)s_core.counters().inconsistent);
            return;
        case OtaCore::StepEffect::Restart:
            s_otaRestart = true;
            LOG_E("ota %s: %s UNCERTAIN/invariant; OTA stopped, restart at idle", input, st.row);
            return;
    }
}

void hexText(const uint8_t* b, size_t n, const char* prefix, char* out) { OtaJournal::idText(prefix, b, n, out); }

// The Core's executor clock: the millis() every Core call is given.
uint32_t otaClock() { return static_cast<uint32_t>(millis()); }

// The production command-channel input (§4.5.4, §4.5.6, §4.5.9). Every
// decision is the Core's; this only supplies the evidence observed now and
// queues what the Core says to send.
void otaCommand(const OtaIngress::V1Message& m) {
    const OtaProtocol::Parsed& p = *m.parsed;
    if (!s_coreReady) {
        LOG_W("mqtt: OTA v1 %s on %s ignored (no OTA core)", OtaProtocol::kindName(p.kind), m.topic);
        return;
    }
    // §8.4 of the control-plane report: a loss can arrive inside the owner,
    // so the barrier is read again right before the decision.
    if (lossPending()) return;
    const OtaJournal::Session& s = s_session.session();
    const uint32_t now = millis();
    if (p.kind == OtaProtocol::Kind::Ota) {
        if (newWorkHeld("`ota`")) return;  // no T01, nothing sent (as Stage::Revoked)
        if (!nodeEvidence(&s_nodeEv)) {
            LOG_W("ota: evidence unavailable; `ota` not processed");
            return;
        }
        const OtaCore::Outcome o = s_core.onOta(p, s_nodeEv, s, now);
        LOG_I("ota: %s -> %s (%s)", OtaCore::stageName(o.stage), OtaCore::intentName(o.intent),
              o.reason ? o.reason : OtaCore::diagnosticName(o.diag));
        switch (o.intent) {
            case OtaCore::Intent::Reject:
            case OtaCore::Intent::AlreadyCurrent: {
                if (s_reply.due) ++s_replyDropped;
                std::memset(&s_reply, 0, sizeof s_reply);
                s_reply.due = true;
                s_reply.conn_seq = s.conn.conn_seq;
                std::memcpy(s_reply.nonce, s.conn.session_nonce, 16);
                s_reply.already_current = o.intent == OtaCore::Intent::AlreadyCurrent;
                hexText(o.echo.command_id, 8, "cmd_", s_reply.command_id);
                hexText(o.echo.node_generation, 16, "gen_", s_reply.node_generation);
                s_reply.op_seq = o.echo.op_seq;
                if (o.reason != nullptr) std::strncpy(s_reply.reason, o.reason, sizeof s_reply.reason - 1);
                const OtaJournal::Platform& pl = s_nodeEv.platform;
                if (pl.fw_version) std::strncpy(s_reply.fw_version, pl.fw_version, sizeof s_reply.fw_version - 1);
                if (pl.fw_build_hash)
                    std::strncpy(s_reply.fw_build_hash, pl.fw_build_hash, sizeof s_reply.fw_build_hash - 1);
                hexText(s_nodeEv.running.sha256, 32, "", s_reply.app_sha256);
                s_reply.image_len = s_nodeEv.running.len;
                break;
            }
            case OtaCore::Intent::Replay: s_core.replayRequested(now); break;
            case OtaCore::Intent::SendAdmissionRequest: s_hello.refreshNow(); break;  // §6.7 step 5
            case OtaCore::Intent::Restart:
                s_otaRestart = true;
                LOG_E("ota: T01 UNCERTAIN/invariant; OTA stopped, restart at idle");
                break;
            case OtaCore::Intent::None: break;
        }
        return;
    }
    if (p.error != OtaProtocol::Error::None) return;  // logged as refused; step 1 is the `ota`'s only
    if (p.kind == OtaProtocol::Kind::OtaAuthorize) {
        // An authorization starts the execution (T02): new work. Any other
        // decision ends the existing admission and is processed.
        const char* decision = nullptr;
        size_t dlen = 0;
        if (p.getString("decision", decision, dlen) && dlen == 10 && std::memcmp(decision, "authorized", 10) == 0 &&
            newWorkHeld("`ota_authorize` (authorized)"))
            return;  // no T02; the admission window ends with T03 (service())
        applyStep(s_core.onAuthorize(p, s, now), "ota_authorize");
    } else if (p.kind == OtaProtocol::Kind::OtaReceipt) {
        const OtaCore::Receipt r = s_core.onReceipt(p, s);
        if (r.kind == OtaCore::Receipt::Final && s_session.noteFinalReceipt(r.command_id, r.slot, r.protocol))
            s_hello.refreshNow();  // journal.pending changed (§4.5.1)
        LOG_I("ota_receipt: slot %u %s", (unsigned)r.slot + 1,
              r.kind == OtaCore::Receipt::Final ? "final" : r.kind == OtaCore::Receipt::Staged ? "staged" : "ignored");
    } else {
        LOG_W("mqtt: OTA v1 %s on %s ignored", OtaProtocol::kindName(p.kind), m.topic);
    }
}

// The v1 owner of this build: the session control plane and the Core.
//   * Grant channel (challenge, grant, baseline): handed to the Tracker,
//     which checks the codec verdict, the channel and the exact live
//     identity, stores a challenge, applies or refuses a grant (grant_rev,
//     C-6). An applied grant then goes to the Core (T16, §5.3); a `baseline`
//     (the Tracker's NotSession) goes to the Core (T13/T14/T15), which binds
//     it to the live connection and grant itself. An accepted challenge
//     makes a `retry` hello due at once (§4.5.13); it is sent after the pump
//     returns (serviceSession), never from here.
//   * Command channel (`ota`, `ota_authorize`, `ota_receipt`): to the Core
//     (otaCommand). Its replies, admission requests and events are sent by
//     serviceOta after the pump. In a build whose executor is `absent`
//     (ota/ota_hello.h), every `ota` ends `rejected` / executor_absent
//     (§4.5.4 step 7).
// Reached only through dispatchComplete, after its Wi-Fi-loss check. It
// keeps no pointer from `m` (the Tracker and the Core copy decoded values).
void sessionOwner(void* /*ctx*/, const OtaIngress::V1Message& m) {
    if (m.channel == OtaProtocol::Channel::Grant) {
        const OtaSession::Disposition d = s_session.onGrantChannel(m);
        s_lastDisposition = d;
        if (d == OtaSession::Disposition::ChallengeStored) s_hello.onChallenge();
        if (s_coreReady && !lossPending() &&
            (d == OtaSession::Disposition::GrantApplied ||
             (d == OtaSession::Disposition::NotSession && m.parsed->kind == OtaProtocol::Kind::Baseline))) {
            if (!nodeEvidence(&s_nodeEv)) {
                LOG_W("ota: evidence unavailable; %s not processed", OtaProtocol::kindName(m.parsed->kind));
            } else if (d == OtaSession::Disposition::GrantApplied) {
                // T16 (fence, association) is a safety row of the journal's
                // existing work: never held (R4c F2.1).
                applyStep(s_core.onGrant(s_session.session(), s_nodeEv.running, millis()), "grant");
            } else if (!newWorkHeld("`baseline`")) {
                applyStep(s_core.onBaseline(*m.parsed, s_nodeEv, s_session.session()), "baseline");
            }
        }
        switch (d) {
            case OtaSession::Disposition::ProtocolError:
            case OtaSession::Disposition::Blocked:
                LOG_W("ota session: %s on %s (C-6: authority revoked for this connection; protocol_error=%u)",
                      OtaSession::dispositionName(d), m.topic,
                      (unsigned)s_session.counters().protocol_error);
                break;
            case OtaSession::Disposition::LocalFault:
                LOG_E("ota session: local_fault on %s (local_fault=%u)", m.topic,
                      (unsigned)s_session.counters().local_fault);
                break;
            default:
                LOG_I("ota session: %s %s -> %s (conn_seq=%u)", OtaProtocol::kindName(m.parsed->kind),
                      OtaSession::dispositionName(d), OtaSession::stateName(s_session.state()),
                      (unsigned)s_session.session().conn.conn_seq);
                break;
        }
        return;
    }
    otaCommand(m);
}

// Where complete v1 messages go (ota/ota_ingress.h). Fixed at build time:
// there is no setter, so this build cannot hand them to anything else.
OtaIngress::Owner          s_v1Owner = sessionOwner;
void*                      s_v1OwnerCtx = nullptr;

// True while a library callback is being handled (reassembly, routing, the
// codec, then the legacy handler or the v1 owner). A nested callback
// arriving meanwhile is dropped and counted before it reaches s_rx.feed(),
// so it cannot rewrite NodeGarden's own scratch (the reassembly buffer and
// s_v1) under the running handler. It does not make pumping the client from
// a handler safe: by the time the library calls back, it has already read
// into its receive buffer and parsed into its topic storage, which a whole
// message's topic, payload and s_v1's slices borrow. Handlers and the v1
// owner must never drive NgMqtt::loop() (ota/ota_ingress.h, "Lifetime");
// none does today, so this never fires.
bool                       s_inCallback = false;
uint32_t                   s_reentered = 0;

// A complete message from s_rx: routed by topic (OtaInbound); a v1 message is
// validated (cap, canonical form, schema, grant node_id) and handed to the v1
// owner with its verdict, failed or not; everything legacy is handed to the
// legacy handler exactly as before. The client id is the node id (T-5).
void dispatchComplete(void* /*ctx*/, const char* topic, const uint8_t* payload,
                      size_t len) {
    const OtaInbound::Decision d =
        OtaInbound::route(topic, payload, len, s_clientId.c_str());
    if (d.route == OtaInbound::Route::Drop) {
        LOG_W("mqtt: message on %s dropped (%s)", topic, OtaInbound::dropReason(d));
        return;
    }
    if (d.route == OtaInbound::Route::V1) {
        // The authority check of every v1 input: after a Wi-Fi loss, input
        // still in the old transport's buffer is no OTA input. Legacy
        // messages keep their unchanged path below.
        if (lossPending()) {
            LOG_W("mqtt: OTA v1 message on %s dropped (Wi-Fi lost)", topic);
            return;
        }
        const OtaProtocol::Error e =
            OtaInbound::parseV1(d, payload, len, s_clientId.c_str(), s_v1);
        if (e != OtaProtocol::Error::None) {
            LOG_W("mqtt: OTA v1 message on %s refused (%s %s)", topic,
                  OtaProtocol::errorName(e), s_v1.field);
        }
        const OtaIngress::V1Message m = {d.channel, topic, payload, len, &s_v1};
        s_v1Owner(s_v1OwnerCtx, m);
        return;
    }
    if (!s_handler) return;
    String t(topic);
    String p;
    p.reserve(len);
    for (size_t i = 0; i < len; i++) p += (char)payload[i];
    s_handler(t, p);
}

// The pinned library calls this for every accepted CONNACK, also for a
// second one on a live connection, which the session treats as a new
// connection (the old identity and anything it held are dropped first).
void cbConnect(bool sessionPresent) {
    s_rx.reset();
    if (lossPending()) {
        // A CONNACK read after a Wi-Fi loss, e.g. a duplicate one still in
        // the old transport's buffer: no identity for it. disconnect(true)
        // only sets the library's state; the library stops reading this
        // buffer at once, and the next loop() retires the transport.
        s_link.onDisconnected();
        s_mqtt.disconnect(true);
        LOG_W("mqtt connected (session=%d) after a Wi-Fi loss: dropped",
              sessionPresent ? 1 : 0);
        return;
    }
    const OtaSession::LinkEvent e = s_link.onConnected();
    // Every connection subscribes the session grant topic again (clean
    // session), before its first hello; done by serviceSession, after the pump.
    s_subscribeSession = true;
    Diagnostics::onMqttConnect();
    LOG_I("mqtt connected (session=%d)", sessionPresent ? 1 : 0);
    if (e == OtaSession::LinkEvent::Connected) {
        LOG_I("ota session: conn_seq=%u", (unsigned)s_session.session().conn.conn_seq);
    } else {
        LOG_W("ota session: none for this connection (%s)%s",
              OtaSession::linkEventName(e),
              s_link.restartWanted() ? "; OTA stopped, restart at idle" : "");
    }
}

// Also called after a failed connect attempt (no cbConnect before it).
void cbDisconnect(espMqttClientTypes::DisconnectReason reason) {
    s_rx.reset();
    s_link.onDisconnected();
    LOG_W("mqtt disconnected (reason=%d)", (int)reason);
}

void cbPublish(uint16_t packetId) {
    // QoS1 PUBACK received -> the broker has the message.
    LOG_I("mqtt PUBACK id=%u", (unsigned)packetId);
}

void cbMessage(const espMqttClientTypes::MessageProperties& /*props*/,
               const char* topic, const uint8_t* payload, size_t len,
               size_t index, size_t total) {
    // The library may deliver one PUBLISH in several callbacks (T-4); only a
    // complete message ever reaches dispatchComplete.
    if (s_inCallback) {
        ++s_reentered;
        LOG_W("mqtt: fragment %u+%u/%u on %s dropped (re-entered)", (unsigned)index,
              (unsigned)len, (unsigned)total, topic ? topic : "");
        return;
    }
    s_inCallback = true;
    const uint32_t dropped = s_rx.dropped();
    s_rx.feed(topic, payload, len, index, total, dispatchComplete, nullptr);
    s_inCallback = false;
    if (s_rx.dropped() != dropped) {
        LOG_W("mqtt: fragment %u+%u/%u on %s dropped", (unsigned)index,
              (unsigned)len, (unsigned)total, topic ? topic : "");
    }
}

// See s_lossSeen. Never from a library callback (it resets s_rx, which may
// be mid-feed there): only from the public entry points below, none of
// which a callback calls.
void retireOnWifiLoss() {
    const uint32_t n = WifiManager::lossCount();
    if (n == s_lossSeen) return;
    s_lossSeen = n;
    s_rx.reset();
    s_link.onDisconnected();
    // Nothing to do when already disconnected or disconnecting; otherwise the
    // next loop() closes the socket and then calls cbDisconnect.
    const bool live = s_mqtt.disconnect(true);
    LOG_W("wifi lost: OTA session dropped%s", live ? ", mqtt reconnecting" : "");
}

// The session's outbound side (§4.5.1), after every pump, on the
// application task, never from a library callback:
//   1. the Wi-Fi-loss barrier first: a loss observed during the pump drops
//      the session before anything below reads it;
//   2. a new connection subscribes nodegarden/session/{id}/grant (QoS 1)
//      before its first hello is enqueued, so the Hub's answer is routed;
//   3. the scheduler follows the Tracker's live connection (a conn_seq it
//      has not seen starts `connect`; none stops it);
//   4. a due hello waits while kHelloInFlight hellos are unacknowledged
//      (the outbound budget, above);
//   5. a due hello is built from the Tracker's live session at this moment
//      (identity, stored challenge) and the application's evidence, and
//      checked by the codec;
//   6. right before publish(), the loss barrier and the identity are checked
//      again: a loss counted, a client no longer connected, or a session
//      other than the one the hello was built for while the evidence was
//      collected or the hello encoded, and the hello is dropped unsent (no
//      hello_seq used); the next pump retires the session. Otherwise it is
//      enqueued (QoS 1, not retained). publish() only enqueues; nothing here
//      pumps the client.
// Nothing is sent without a live session on a connected client, so no hello
// can carry a dropped connection's identity or challenge. A loss the event
// task counts after step 6 (between the last check and the enqueue, or
// later while the packet waits in the outbox) cannot be excluded by any
// check on this task: that hello is the old connection's, sessionState()
// already reads Disconnected, the next pump retires the session, and a
// resend on a later connection reaches the Hub as an older connection's
// hello (T-2), which never regains authority.
// The Core's connection- and time-bound rows, then at most one OTA status
// publication, after every pump, on the application task:
//   1. this boot's boot_id and the recovery evidence (H(R), otadata) reach
//      the Core at the first live connection (setBoot);
//   2. Core::service(): R-U / R-A1 / R-A2, then T03 / T05 / T11 and T16
//      retries (one write at most). At the first connection this runs
//      before the first hello of the boot (serviceSession sends the hello
//      only after serviceOta returns), and no grant, `ota`, ota_authorize
//      or baseline can be processed before that hello: so boot recovery
//      completes, or is decided not to run (R-U) or to retry (DEFINITE),
//      before any hello evidence, admission or association write;
//   3. outbound, only on a connected client with a live session and no
//      pending loss, within the kOtaInFlight budget, in this order: a
//      pending stateless reply of this connection, a due admission_request,
//      a due durable event. Each is built from the Core's record (or the
//      reply's copies) into s_helloBuf (s_v1 checks it), and the loss
//      barrier and the connection identity are read again right before the
//      enqueue (as for the hello); a change drops it unsent.
void serviceOta(uint32_t now) {
    if (!s_coreReady) return;
    const OtaJournal::Session& s = s_session.session();
    if (s_session.state() != OtaSession::State::Disconnected && !s_core.bootKnown()) {
        // First connection of this boot: the boot_id exists (D-13), and the
        // recovery evidence is observed once, now. Unavailable evidence is
        // reported as such (§9.3 R-U), never filled in.
        if (!nodeEvidence(&s_nodeEv)) std::memset(&s_nodeEv, 0, sizeof s_nodeEv);
        s_core.setBoot(s.conn.boot_id, s_nodeEv.running, s_nodeEv.otadata,
                       OtaJournal::resetReasonCode(s_resetReason != nullptr ? s_resetReason() : nullptr));
    }
    applyStep(s_core.service(s, now), "service");
    if (lossPending() || !s_mqtt.connected() || s_session.state() == OtaSession::State::Disconnected) return;
    if (queuedPublishes(s_mqtt, s_statusTopic.c_str(), s_statusTopic.length()) >= kOtaInFlight) return;
    const uint32_t conn = s.conn.conn_seq;
    uint8_t nonce[16];
    std::memcpy(nonce, s.conn.session_nonce, 16);
    size_t n = 0;
    enum { None, Reply, Request, Event, Progress, Health } what = None;
    int slot = -1;
    if (s_reply.due) {
        s_reply.due = false;
        if (s_reply.conn_seq == conn && std::memcmp(s_reply.nonce, nonce, 16) == 0) {
            const OtaProtocol::ReplyHead h = {s_reply.command_id, s_reply.node_generation, s_reply.op_seq};
            const OtaProtocol::ImageIdentity id = {s_reply.fw_version, s_reply.fw_build_hash, s_reply.app_sha256,
                                                   s_reply.image_len};
            n = s_reply.already_current
                    ? OtaProtocol::encodeAlreadyCurrent(h, id, s_helloBuf, sizeof s_helloBuf, s_v1)
                    : OtaProtocol::encodeRejected(h, s_reply.reason, s_helloBuf, sizeof s_helloBuf, s_v1);
            what = Reply;
        }
    }
    if (what == None && s_core.admissionRequestDue(s, now)) {
        n = s_core.admissionRequest(s_helloBuf, sizeof s_helloBuf, s_v1);
        what = Request;
    }
    if (what == None) {
        slot = s_core.eventDue(s, now);
        if (slot >= 0) {
            n = s_core.eventBytes(slot, s_helloBuf, sizeof s_helloBuf, s_v1);
            what = Event;
        }
    }
    if (what == None && s_core.progressDue(s, now)) {
        // §4.5.8: stateless, never journaled, rate-limited; lowest priority.
        n = s_core.progress(s_helloBuf, sizeof s_helloBuf, s_v1);
        what = Progress;
    }
    OtaHello::Evidence healthEv;
    if (what == None && s_core.healthObservationDue(now)) {
        // Post-boot: the H3-B health observation of this boot's confirmation
        // (OTA_IMPLEMENTATION_CONTRACT §2.4.7: the planned F1 fields boot_id,
        // uptime_s, identity and the current node_generation, on the status
        // topic without `cmd`; the Hub's ack handler counts it). Built from
        // the hello evidence observed now; without a stored configuration's
        // generation it waits. One real observation per publication: due by
        // the Core's pacing from the previous publication, and only with an
        // uptime_s strictly greater than the previous one (never a burst of
        // overdue copies after a reconnect, never an invented increment).
        OtaHello::Evidence& ev = healthEv;
        const uint8_t* boot = s_core.bootId();
        if (boot != nullptr && s_helloEvidence != nullptr && s_helloEvidence(&ev) && ev.has_cfg &&
            ev.cfg_generation != nullptr && ev.cfg_generation[0] != '\0' && ev.fw_version != nullptr &&
            ev.fw_build_hash != nullptr && s_core.healthUptimeNew(ev.uptime_s)) {
            char id[33];
            hexText(boot, 16, "", id);
            const int k = snprintf(s_helloBuf, sizeof s_helloBuf,
                                   "{\"node_generation\":\"%s\",\"fw_version\":\"%s\",\"fw_build_hash\":\"%s\","
                                   "\"boot_id\":\"%s\",\"uptime_s\":%u}",
                                   ev.cfg_generation, ev.fw_version, ev.fw_build_hash, id, (unsigned)ev.uptime_s);
            n = k > 0 && static_cast<size_t>(k) < sizeof s_helloBuf ? static_cast<size_t>(k) : 0;
            what = Health;
        }
    }
    if (what == None) return;
    if (n == 0) {
        LOG_E("ota: outbound %s not encodable, not sent",
              what == Event      ? "event"
              : what == Request  ? "request"
              : what == Progress ? "progress"
              : what == Health   ? "health observation"
                                 : "reply");
        if (what == Health) s_core.healthObservationSent(now, healthEv.uptime_s);  // never retried in a loop
        return;
    }
    if (lossPending() || !s_mqtt.connected() || s_session.state() == OtaSession::State::Disconnected ||
        s_session.session().conn.conn_seq != conn ||
        std::memcmp(s_session.session().conn.session_nonce, nonce, 16) != 0) {
        LOG_W("ota: outbound dropped before publish (connection lost or changed)");
        return;
    }
    if (s_mqtt.publish(s_statusTopic.c_str(), 1, false, reinterpret_cast<const uint8_t*>(s_helloBuf), n) == 0) {
        LOG_W("ota: outbound not enqueued");
        return;
    }
    if (what == Request) s_core.admissionRequestSent(now);
    if (what == Event) s_core.eventSent(slot, now);
    if (what == Progress) s_core.progressSent(s, now);
    if (what == Health) s_core.healthObservationSent(now, healthEv.uptime_s);
    LOG_I("ota: %s published (%u B)",
          what == Event      ? "event"
          : what == Request  ? "admission_request"
          : what == Progress ? "progress"
          : what == Health   ? "health observation"
                             : "reply",
          (unsigned)n);
}

void serviceSession() {
    retireOnWifiLoss();
    if (!s_mqtt.connected()) return;
    const uint32_t now = millis();
    if (s_subscribeSession) {
        if (s_mqtt.subscribe(s_grantTopic.c_str(), 1) == 0) return;  // outbox full: next pump
        s_subscribeSession = false;
        LOG_I("mqtt subscribe (qos1) -> %s", s_grantTopic.c_str());
    }
    serviceOta(now);
    const OtaSession::State st = s_session.state();
    s_hello.track(st == OtaSession::State::Disconnected ? 0 : s_session.session().conn.conn_seq, now);
    OtaHello::Reason reason;
    if (!s_hello.due(st, now, &reason)) return;
    if (heldHellos() == kHelloInFlight) {
        ++s_helloWaits;
        if (!s_helloWaiting) {
            s_helloWaiting = true;
            LOG_W("ota session: hello %s waits (%u hellos unacknowledged)", OtaHello::reasonName(reason),
                  (unsigned)kHelloInFlight);
        }
        return;
    }
    s_helloWaiting = false;
    uint32_t seq = 0;
    if (!s_hello.nextSeq(&seq)) return;  // exhausted: stopped below when it happened
    // The connection the hello is built for (40 B; the whole Session holds
    // the receipts and stays where it is).
    const OtaJournal::Connection built = s_session.session().conn;
    OtaHello::Evidence ev;
    if (s_helloEvidence == nullptr || !s_helloEvidence(&ev)) {
        s_hello.failed(now);
        LOG_W("ota session: hello %s deferred (evidence unavailable)", OtaHello::reasonName(reason));
        return;
    }
    if (s_coreReady) {
        // The one journal: the Core's, as last loaded or written.
        OtaJournal::RunningEvidence run;
        std::memset(&run, 0, sizeof run);
        run.slot = ev.running_slot;
        run.img_state = ev.img_state;
        run.identity_known = ev.identity_known;
        std::memcpy(run.sha256, ev.app_sha256, 32);
        run.len = ev.image_len;
        OtaHello::journalView(s_core.journal(), run, &ev.journal, &s_session.session().receipts,
                              s_core.ramFence(s_session.session()));
    }
    uint8_t challenge[16];
    const bool hasChallenge = s_session.challenge(challenge);
    const size_t n = OtaHello::encode(s_session.session(), seq, reason, hasChallenge ? challenge : nullptr, ev,
                                      s_helloBuf, sizeof s_helloBuf, s_v1);
    if (n == 0) {
        s_hello.failed(now);
        LOG_E("ota session: hello %s not encodable (%s %s), not sent", OtaHello::reasonName(reason),
              OtaProtocol::errorName(s_v1.error), s_v1.field);
        return;
    }
    if (lossPending() || !s_mqtt.connected() || s_session.state() == OtaSession::State::Disconnected ||
        s_session.session().conn.conn_seq != built.conn_seq ||
        std::memcmp(s_session.session().conn.session_nonce, built.session_nonce,
                    sizeof built.session_nonce) != 0) {
        ++s_helloStale;
        LOG_W("ota session: hello %s dropped before publish (connection lost or changed)",
              OtaHello::reasonName(reason));
        return;
    }
    if (s_mqtt.publish(s_helloTopic.c_str(), 1, false, reinterpret_cast<const uint8_t*>(s_helloBuf), n) == 0) {
        s_hello.failed(now);
        LOG_W("ota session: hello %s not enqueued", OtaHello::reasonName(reason));
        return;
    }
    s_hello.sent(reason, st, now);
    LOG_I("ota session: hello %s conn_seq=%u hello_seq=%u%s (%u B)", OtaHello::reasonName(reason),
          (unsigned)s_session.session().conn.conn_seq, (unsigned)seq, hasChallenge ? " +challenge" : "",
          (unsigned)n);
    if (s_hello.exhausted()) {
        s_link.stop();  // §4.2.4: OTA stops for the boot; the application restarts at idle
        LOG_W("ota session: hello_seq exhausted; OTA stopped, restart at idle");
    }
}
}  // namespace

void NgMqtt::begin(const char* host, uint16_t port, const char* user,
                       const char* pass, const char* clientId) {
    s_host = host; s_port = port;
    s_user = user; s_pass = pass; s_clientId = clientId;

    s_mqtt.setServer(host, port);
    s_mqtt.setCredentials(user, pass);
    s_mqtt.setClientId(clientId);
    s_mqtt.setKeepAlive(30);

    s_mqtt.onConnect(cbConnect);
    s_mqtt.onDisconnect(cbDisconnect);
    s_mqtt.onPublish(cbPublish);
    s_mqtt.onMessage(cbMessage);

    // The client id is the node id (T-5), so the session topics (§4.1) are
    // this node's. Not a valid node_id: no session in this boot (every
    // connection is refused as not_armed), so no hello is ever sent.
    s_helloTopic = String("nodegarden/session/") + clientId + "/hello";
    s_grantTopic = String("nodegarden/session/") + clientId + "/grant";
    s_statusTopic = String("nodegarden/") + clientId + "/status";
    if (!s_link.arm(clientId, &OtaSession::hardwareIdSource())) {
        LOG_W("ota session: node id '%s' not usable, no session this boot", clientId);
    }

    LOG_I("mqtt target %s:%u clientId=%s (espMqttClient, QoS1)", host,
          (unsigned)port, clientId);
}

bool NgMqtt::sessionRestartWanted() { return s_link.restartWanted() || s_otaRestart || s_activation; }

bool NgMqtt::serviceExecution() {
    if (s_coreReady && s_executor && !s_activation && !s_otaRestart) {
        // The session as of now (a lost connection reads as disconnected:
        // the transfer does not need MQTT; the generation guard sees only a
        // live applied grant). Not inside a library callback: no pump here.
        applyStep(s_core.execute(s_session.session(), millis()), "execute");
        s_activation = s_core.activationRestartDue(s_session.session(), millis());
        if (s_activation) LOG_W("ota: activation boundary reached; restarting into the selected image");
    }
    if (s_coreReady && s_bootCtl && !s_activation && !s_otaRestart && s_core.validationPending()) {
        // Post-boot: T09 / T10 / §9.4 for the pending running image, on the
        // same task, outside the pump, whatever the connectivity (the trial
        // deadline also runs while Wi-Fi is down). A loss not yet applied
        // reads as no session: health then does not hold.
        // Both branches are const lvalues: no Session copy or temporary.
        // kNoSession is immutable; the Tracker owns the live reference on
        // this task. validate() neither pumps MQTT nor retains the reference.
        static const OtaJournal::Session kNoSession = OtaJournal::Session();  // static: off the task stack
        applyStep(s_core.validate(lossPending() ? kNoSession : s_session.session(), millis()), "validate");
    }
    // PB-7: a boot of this image that ran kSettleMs without any OTA restart
    // request (or hold) has had working storage; earlier counted restarts
    // are forgotten.
    if (s_budget != nullptr && !s_budgetSettled && !s_otaRestart && !s_storageHold &&
        millis() >= OtaRestartBudget::kSettleMs) {
        s_budgetSettled = true;
        if (OtaRestartBudget::used(*s_budget) != 0) LOG_I("ota: storage restart budget cleared");
        OtaRestartBudget::clear(s_budget);
    }
    return s_otaRestart || s_activation;
}

bool NgMqtt::validationPending() { return s_coreReady && s_core.validationPending(); }
bool NgMqtt::otaReady() { return s_coreReady; }
bool NgMqtt::otaStorageHold() { return s_storageHold; }

// PB-7: decided once, at the first selection after an OTA restart request.
// The budget applies to exactly one kind of restart: the Core halted for
// journal storage alone (Core::storageRestartOnly(): never after set_boot,
// T08, T09, T10 / §9.4), on a running image that an observation taken now,
// at the decision, positively witnesses as not pending. Then at most OtaRestartBudget::kMax such restarts in a row;
// past them, no restart: OTA stays stopped for the boot (the Core is
// already halted: nothing is written, sent, marked or decided), the journal
// is left as found, the device keeps operating. Every other restart is
// performed as §7.3 / §8.1 say and never counted: a pending or
// not-positively-known image (the bootloader aborts a pending entry), any
// restart after set_boot (T06 / T07), T08 / T09 / T10 / §9.4, the
// activation boundary, the session link.
static void decideStorageRestart() {
    if (!s_otaRestart || s_budgetDecided || s_activation || s_link.restartWanted()) return;
    s_budgetDecided = true;
    if (s_budget == nullptr || !s_core.storageRestartOnly()) return;
    std::memset(&s_nodeEv, 0, sizeof s_nodeEv);
    if (!nodeEvidence(&s_nodeEv) ||
        OtaPostBoot::supervision(s_nodeEv.running, s_nodeEv.otadata) != OtaPostBoot::Supervision::NotPending)
        return;
    if (OtaRestartBudget::take(s_budget)) {
        LOG_W("ota: storage restart %u/%u on a valid source", (unsigned)OtaRestartBudget::used(*s_budget),
              (unsigned)OtaRestartBudget::kMax);
        return;
    }
    s_otaRestart = false;
    s_storageHold = true;
    LOG_E("ota: journal storage still uncertain after %u restarts on a valid source: no restart; "
          "OTA stopped this boot, journal kept as found (PB-7)", (unsigned)OtaRestartBudget::kMax);
}

NgMqtt::Restart NgMqtt::restartSelection(bool wifiConnected) {
    decideStorageRestart();
    if (!sessionRestartWanted()) return Restart::None;
    return wifiConnected ? Restart::AfterFlush : Restart::Now;
}

NgMqtt::Restart NgMqtt::restartSelection(bool wifiConnected, bool applicationRestart) {
    const Restart ota = restartSelection(wifiConnected);
    if (ota != Restart::None || !applicationRestart) return ota;
    if (validationPending()) {
        static bool s_logged = false;
        if (!s_logged) {
            s_logged = true;
            LOG_W("cfg: restart deferred: the running image is pending (%s); the OTA core decides first",
                  s_core.rollbackHeld() ? "rollback held" : "trial");
        }
        return Restart::None;
    }
    return wifiConnected ? Restart::AfterFlush : Restart::Now;
}

bool NgMqtt::beginOta(const OtaPorts& ports) {
    if (s_coreReady || ports.store == nullptr || ports.rng == nullptr || ports.evidence == nullptr) return false;
    s_store.port = ports.store;
    s_rng.port = ports.rng;
    s_otaEvidence = ports.evidence;
    s_core.bindAuthority(&s_authority);
    s_authorityHold = ports.authority_hold;
    if (ports.executor != nullptr) {
        s_core.bindExecutor(ports.executor, otaClock);
        s_executor = true;
    }
    s_resetReason = ports.reset_reason;
    s_budget = ports.restart_budget;
    OtaCore::Step boot = {OtaCore::StepEffect::None, nullptr, nullptr};
    if (!s_core.begin(&boot)) return false;
    s_coreReady = true;
    applyStep(boot, "boot");
    // Post-boot, still before MQTT (§9.1): the evidence of now, the early row.
    std::memset(&s_nodeEv, 0, sizeof s_nodeEv);
    const bool ev = nodeEvidence(&s_nodeEv);
    if (ports.boot != nullptr) {
        s_core.bindBoot(ports.boot, otaClock, s_nodeEv.platform.fw_version, s_nodeEv.platform.fw_build_hash,
                        ports.app_ready);
        s_bootCtl = true;
    }
    if (!ev) std::memset(&s_nodeEv, 0, sizeof s_nodeEv);  // unavailable: R-U, never filled in
    // PB-7: the budget is kept only across a software reset of this same
    // image (its tag: the first four bytes of H(R); 0 when unknown).
    {
        const char* rr = s_resetReason != nullptr ? s_resetReason() : nullptr;
        const uint8_t* h = s_nodeEv.running.sha256;
        OtaRestartBudget::boot(s_budget, rr != nullptr && std::strcmp(rr, "sw") == 0,
                               s_nodeEv.running.identity_known
                                   ? (uint32_t(h[0]) << 24 | uint32_t(h[1]) << 16 | uint32_t(h[2]) << 8 | h[3])
                                   : 0u);
    }
    applyStep(s_core.recoverEarly(s_nodeEv.running, s_nodeEv.otadata), "boot");
    LOG_I("ota: journal %s (rule %s)%s", OtaJournal::stateName(s_core.journal().sel.state),
          OtaJournal::ruleName(s_core.journal().sel.rule),
          s_core.validationPending() ? "; running image pending_verify" : "");
    return true;
}

const OtaJournal::Journal* NgMqtt::otaJournal() { return s_coreReady ? &s_core.journal() : nullptr; }

void NgMqtt::applyWifiLoss() { retireOnWifiLoss(); }

void NgMqtt::onHelloEvidence(HelloEvidenceFn fn) { s_helloEvidence = fn; }

OtaSession::State NgMqtt::sessionState() {
    // A loss not yet applied already ends the session for every reader.
    return lossPending() ? OtaSession::State::Disconnected : s_session.state();
}

void NgMqtt::onMessage(MessageHandler handler) { s_handler = handler; }

void NgMqtt::setServer(const char* host, uint16_t port) {
    if (s_host == host && s_port == port) return;
    s_host = host;
    s_port = port;
    // The old address is known-bad, so drop any half-open session rather than
    // waiting for the keepalive to notice.
    if (s_mqtt.connected()) s_mqtt.disconnect(true);
    s_mqtt.setServer(host, port);
    s_lastAttempt = 0;  // 0 = "no attempt yet": try the new address at once
    LOG_I("mqtt target changed -> %s:%u", host, (unsigned)port);
}

bool NgMqtt::ensureConnected() {
    if (s_mqtt.connected()) return true;
    // connect() is asynchronous; throttle initiation, connection completes
    // over subsequent loop() calls (onConnect fires; connected() flips true).
    if (s_lastAttempt != 0 && millis() - s_lastAttempt < 5000) return false;
    s_lastAttempt = millis();
    LOG_I("mqtt connecting...");
    s_mqtt.connect();
    return s_mqtt.connected();
}

void NgMqtt::loop() {
    retireOnWifiLoss();  // every pump, also the restart flush's
    s_mqtt.loop();
    serviceSession();    // after the pump: subscribe, hello
}
bool NgMqtt::connected() { return s_mqtt.connected(); }

bool NgMqtt::subscribe(const String& topic, uint8_t qos) {
    uint16_t id = s_mqtt.subscribe(topic.c_str(), qos);
    if (id) LOG_I("mqtt subscribe (qos%u) -> %s", (unsigned)qos, topic.c_str());
    else    LOG_W("mqtt subscribe FAILED -> %s", topic.c_str());
    return id != 0;
}

bool NgMqtt::unsubscribe(const String& topic) {
    uint16_t id = s_mqtt.unsubscribe(topic.c_str());
    if (id) LOG_I("mqtt unsubscribe -> %s", topic.c_str());
    return id != 0;
}

bool NgMqtt::publish(const String& topic, const String& payload) {
    // QoS1, not retained. 4-arg const char* overload (strlen — payloads are
    // null-free JSON). Returns packetId (0 = could not enqueue).
    uint16_t id = s_mqtt.publish(topic.c_str(), /*qos=*/1, /*retain=*/false,
                                 payload.c_str());
    if (!id) LOG_W("mqtt publish FAILED -> %s", topic.c_str());
    return id != 0;
}

bool NgMqtt::publishRetained(const String& topic, const String& payload) {
    // hardware_info is the only retained topic. The client keeps unacked
    // QoS 1 packets across reconnects. Bound the initial report and refresh
    // together. A full outbox for this topic uses the ordinary 5 s retry.
    // Only the application loop announces. The empty clear can run inside
    // the provisioning callback: never walk the outbox or defer it there.
    constexpr size_t kDiscoveryInFlight = 2;
    if (payload.length() != 0 &&
        queuedPublishes(s_mqtt, topic.c_str(), topic.length()) >= kDiscoveryInFlight) return false;
    uint16_t id = s_mqtt.publish(topic.c_str(), /*qos=*/1, /*retain=*/true,
                                 payload.c_str());
    if (!id) LOG_W("mqtt publish(retained) FAILED -> %s", topic.c_str());
    return id != 0;
}
