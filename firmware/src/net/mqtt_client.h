#pragma once
// ============================================================================
//  MQTT client — thin, library-agnostic wrapper (espMqttClient backend).
//
//  Backend: bertmelis/espMqttClient. Publishes use QoS1 with PUBACK; inbound
//  subscriptions are QoS1 too. The wrapper API is unchanged from the
//  PubSubClient era so callers didn't move — only this module did.
// ============================================================================
#include <Arduino.h>
#include <functional>

#include "ota/ota_core.h"
#include "ota/ota_hello.h"
#include "ota/restart_budget.h"
#include "ota/ota_session.h"

namespace NgMqtt {

// Durable OTA admission (docs/OTA_DURABLE_ADMISSION.md): the ports of the
// one OtaCore::Core this module owns. `evidence` observes this boot's
// platform now (running image and H(R), raw otadata, NVS stats, RNG); it
// never fills a value from the journal. The executor is the build's
// (OtaHello::kBuildExecutor), whatever `evidence` says.
using AdmissionEvidenceFn = bool (*)(OtaJournal::NodeEvidence* out);
struct OtaPorts {
  OtaJournal::JournalStore* store;
  OtaCore::NonceSource* rng;
  AdmissionEvidenceFn evidence;
  // Firmware Execution (docs/OTA_FIRMWARE_EXECUTION.md): the executor, only
  // in a build that has one (the qualification environment, or a host
  // harness); null in production and release builds. Binding it does not
  // make the build's executor value anything but OtaHello::kBuildExecutor.
  OtaExec::Transfer* executor = nullptr;
  // Post-boot (docs/OTA_POST_BOOT_RECOVERY.md): the running image's trial
  // controls, only in a build that defers its own validation
  // (NG_OTA_DEFERRED_VALIDATION, ota/ota_boot_esp.h, or a host harness);
  // null elsewhere: such a build never sees its own image pending (Arduino
  // confirms it before setup()), so T09 / T10 / §9.4 never arise there.
  OtaCore::BootControl* boot = nullptr;
  // This boot's reset reason as a §4.2.3 token (a `confirmed` event names
  // it); null: "unknown".
  const char* (*reset_reason)() = nullptr;
  // Post-boot trial health (PB-2): the application is locally ready, i.e.
  // the configuration a configured node had at T01 is stored, loaded this
  // boot and its runtime started. Read at the T09 decision boundary. Null:
  // never ready (nothing confirms).
  bool (*app_ready)() = nullptr;
  // PB-7: the cross-boot storage-restart budget (ota/restart_budget.h), in
  // RTC no-init memory on the device. Null: §7.3 restarts unbounded.
  OtaRestartBudget::Cell* restart_budget = nullptr;
  // R4 F2: the application holds new OTA work. While it returns true (a
  // newer configuration is committed and the restart that applies it is
  // pending: the hello's cfg is superseded), the owner hands the Core no new
  // identity-bound work: an `ota` is not processed (no T01, nothing sent),
  // an `ota_authorize` that authorizes is not processed (no T02; the window
  // ends with T03), a `baseline` is not processed (no T13-T15). R4c F2.1:
  // it is NOT an authority failure. Every safety row of work already in the
  // journal still runs with the session's own authority: a grant's T16
  // (fence, association), T03, receipts, recovery, T10 / §9.4; T09 stays
  // closed by app_ready (false while superseded). Null: never held.
  bool (*authority_hold)() = nullptr;
};
// Once, in setup(), before begin(): Core::begin() (load, R-I, R-D1), then
// Core::recoverEarly() on the evidence observed now (the post-boot rows that
// write UNRESOLVED run here, before MQTT). False on a second call or a
// missing port; then no OTA input is processed and the hello reports the
// evidence callback's journal view (host harnesses of the session control
// plane only; production always calls it).
bool beginOta(const OtaPorts& ports);
// The Core's journal (the boot's one copy), or null before beginOta().
const OtaJournal::Journal* otaJournal();
// Firmware Execution: one bounded executor unit (Core::execute) on the
// application task, outside the MQTT pump, whatever the Wi-Fi / MQTT state;
// call every loop iteration. No unit runs once an OTA restart is pending.
// Post-boot: with a BootControl bound, one Core::validate() decision for a
// pending running image (T09 / T10 / §9.4), likewise whatever the
// connectivity. True while an OTA restart disposition is pending: the
// activation boundary (Core::activationRestartDue), a §7.3 UNCERTAIN /
// invariant step, a T09 without its positive observation, or a rollback the
// host model recorded. Without an executor or BootControl nothing runs.
bool serviceExecution();
// Post-boot: the running image is pending_verify (or not yet positively
// known not to be) and still awaits its confirmation or rollback this boot,
// a hold included (Core::validationPending).
bool validationPending();
// The OTA core started (beginOta returned true).
bool otaReady();
// PB-7: OTA stopped this boot after the storage-restart budget was spent on
// a positively safe source; no restart is selected for it.
bool otaStorageHold();

// The application's restart selection for one loop pass (acceptance F2).
// main.cpp acts on it, and the host harnesses drive the same function. Any
// OTA restart disposition (sessionRestartWanted: §7.3 UNCERTAIN /
// invariant, the activation boundary, conn_seq exhaustion) restarts,
// whatever the connectivity:
//   Now        Wi-Fi down: restart at once; nothing can be flushed, and no
//              receipt or reconnection is waited for (recovery decides from
//              the journal after the reboot);
//   AfterFlush connected: flush MQTT (what is in flight), then restart.
// None otherwise. Restarting never repeats a boot selection: the next boot
// meets the journal (prior-boot VERIFIED / SELECTED stay quiescent) and a
// fresh Core.
enum class Restart : uint8_t { None, Now, AfterFlush };
Restart restartSelection(bool wifiConnected);
// The same selection with the application's restart request joined
// (main.cpp: a committed configuration, ConfigHandler::restartPending;
// R4c F2.2). Any OTA restart disposition is returned as above. The
// application's request is honoured only while the Core does not supervise a
// pending running image (validationPending(): TRIAL, a rollback HOLD, an
// unresolved supervision, R-P2 / §9.4 recovery): restarting a pending image
// makes the bootloader abort it whatever the Core decided (a HOLD exists
// because the alternate must not boot). It then waits for the Core's own
// T10 / §9.4 restart, its confirmation, or the end of the supervision.
Restart restartSelection(bool wifiConnected, bool applicationRestart);

using MessageHandler = std::function<void(const String& topic, const String& payload)>;

void begin(const char* host, uint16_t port, const char* user, const char* pass,
           const char* clientId);

void onMessage(MessageHandler handler);

// Re-point at a different broker address, keeping credentials and client id.
// Used by Hub endpoint recovery when the provisioned address went stale; the
// next ensureConnected() attempts the new one immediately rather than
// waiting out the throttle against an address already known to be dead.
void setServer(const char* host, uint16_t port);

bool ensureConnected();   // initiates an async connect if needed; returns connected state
void loop();
bool connected();

bool subscribe(const String& topic, uint8_t qos = 1);
bool unsubscribe(const String& topic);

// §4.2.4: the OTA session ran out of conn_seq. OTA is stopped for this
// boot; the application restarts at its next idle point. Sticky. Also true
// after an OTA UNCERTAIN / invariant disposition (§7.3) and once the
// Firmware Execution activation boundary is reached.
bool sessionRestartWanted();

// The Wi-Fi-loss barrier: if the Wi-Fi driver reported a link loss since
// the last call, drop the OTA session at once and force-disconnect, so that
// only a new connection (new CONNACK, new nonce and conn_seq) can carry a
// session again. loop() does this first itself, so no pump ever reads the
// old transport; the application also calls it every iteration, whatever
// the Wi-Fi state, so the session is dropped while Wi-Fi is down and not
// only once it is back. Never from a message, connect or disconnect handler.
void applyWifiLoss();

// The OTA session control plane (docs/OTA_SESSION_CONTROL_PLANE.md): the
// node subscribes nodegarden/session/{id}/grant on every connection and
// sends `hello` (connect / retry / refresh, §4.5.1) from loop(), after the
// pump. The hello's platform evidence comes from this function, called on
// the application task when a hello is due; false (or no function) means
// the evidence is not available now: no hello, the next attempt in 15 s.
// The strings it sets must stay valid until the next call (static storage
// or literals).
using HelloEvidenceFn = bool (*)(OtaHello::Evidence* out);
void onHelloEvidence(HelloEvidenceFn fn);

// The session's §5.9 state for any reader outside the MQTT pump: a Wi-Fi
// loss not yet applied already reads Disconnected. Diagnostics only; it
// authorizes nothing (the Core re-derives every decision itself).
OtaSession::State sessionState();

bool publish(const String& topic, const String& payload);          // QoS1, not retained
bool publishRetained(const String& topic, const String& payload);  // QoS1, retained

}  // namespace NgMqtt
