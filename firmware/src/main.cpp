// ============================================================================
//  NodeGarden Node Firmware — entry point.
//
//  Step 5 (Config push): the node receives its device config over MQTT,
//  validates it, commits it to a two-slot NVS store, acks on the status topic,
//  and transitions unprovisioned -> provisioned. On boot it loads any stored
//  config and subscribes to the matching command topic.
//
//  Reading devices / publishing measurements is the next step (drivers).
// ============================================================================
#include <Arduino.h>
#include <ESPmDNS.h>     // Hub address recovery via nodegarden.local
#include <esp_system.h>  // esp_restart()
#include <esp_attr.h>    // RTC_NOINIT_ATTR

// ── Compile-time credential source ──────────────────────────────────────────
//  Which header supplies the DEV_* bring-up credentials is an EXPLICIT
//  decision, never an implicit "whatever happens to be on disk".
//
//  A distributable release (-DNG_RELEASE_BUILD=1, env:esp32-node-release) is
//  hard-wired to the tracked example placeholders. It names that header
//  directly, so include/dev_secrets.h is not merely deprioritised — it is
//  never textually included and therefore cannot reach the binary.
//
//  This is the structural half of the fix for the credential incident, where
//  a developer build carrying real WiFi/MQTT passwords was exported as the
//  tracked release seed. The other halves are the release-env split in
//  platformio.ini and the post-link scan in scripts/export_release.py.
//
//  See docs/RELEASE_SECURITY_CONTRACT.md.
#if defined(NG_RELEASE_BUILD)
  #if defined(NG_ALLOW_DEV_SECRETS_IN_RELEASE)
    #error "NG_ALLOW_DEV_SECRETS_IN_RELEASE must never be set on a distributable release build. A release must not be able to consume include/dev_secrets.h. Build a development artifact instead."
  #endif
  #include "dev_secrets.example.h"
  #define NG_SECRET_SOURCE "example"
#elif defined(NG_OTA_BENCH)
  // OTA rollback bench images (env:esp32-node-ota-bench-*) run on a dedicated
  // bench board without any network, and their bytes are archived as
  // evidence. They are hard-wired to the placeholders too, so a developer's
  // dev_secrets.h can never end up in them — that must not depend on the
  // env name or on what happens to be on disk.
  #include "dev_secrets.example.h"
  #define NG_SECRET_SOURCE "example"
#elif defined(NG_PLACEHOLDER_SECRETS)
  // Firmware Execution / Post-Boot qualification images
  // (env:esp32-node-ota-qual, env:esp32-node-ota-qual-dv) are
  // archived as evidence like the bench images: placeholders only; a
  // qualification board takes its credentials from provisioned NVS. Named by
  // its own flag, independent of the OTA role: the regular firmware defines
  // NG_OTA_EXECUTOR_ESP and NG_OTA_DEFERRED_VALIDATION in every env (Package
  // 5), and the development env must keep its dev_secrets.h.
  #include "dev_secrets.example.h"
  #define NG_SECRET_SOURCE "example"
#else
  #if __has_include("dev_secrets.h")
    #include "dev_secrets.h"
    #define NG_SECRET_SOURCE "development"
  #else
    #error "Missing include/dev_secrets.h — copy include/dev_secrets.example.h to include/dev_secrets.h and fill in your WiFi + MQTT credentials."
  #endif
#endif

#include "config.h"
#include "core/logging.h"
#include "core/node_identity.h"
#include "core/board_profile.h"
#include "config/calibration_store.h"
#include "storage/nvs_store.h"
#include "net/wifi_manager.h"
#include "net/captive_portal.h"
#include "net/mqtt_client.h"
#include "net/hub_endpoint.h"
#include "camera/camera_runtime.h"
#include "hardware/hardware_info.h"
#include "config/config_store.h"
#include "config/config_handler.h"
#include "config/config_identity.h"
#include "runtime/scheduler.h"
#include "runtime/time_sync.h"
#include "runtime/diagnostics.h"
#include "runtime/publish_buffer.h"
#include "runtime/provisioned_status.h"
#include "ota/ota_evidence.h"
#include "ota/ota_exec_esp.h"     // empty unless NG_OTA_EXECUTOR_ESP (regular firmware)
#include "ota/ota_boot_esp.h"     // empty unless NG_OTA_DEFERRED_VALIDATION (regular firmware)
#include "ota/restart_budget.h"
#include "ota/ota_hello.h"
#if defined(NG_OTA_BENCH)
#include "ota/boot_validation.h"  // bench-only trial-boot qualification
#endif

static NvsStore::Provisioning s_prov;
static HubEndpoint::Recovery s_hubEndpoint;
static bool s_mdnsStarted = false;
static bool s_mqttUp = false;
// The stored configuration was loaded this boot (once, whatever the result:
// nothing below retries it), and whether it was applied (R4 F3).
static bool s_configLoaded = false;
static bool s_configApplied = false;

// PB-7 (ota/restart_budget.h): the cross-boot storage-restart budget. RTC
// memory the startup code does not initialise: it survives esp_restart(),
// the watchdogs and a panic; power-on garbles it, which reads as "nothing
// used". A restart budget only, never OTA evidence.
RTC_NOINIT_ATTR static OtaRestartBudget::Cell s_otaRestartBudget;

static bool s_ntpStarted = false;
static bool s_forceRuntimeStatus = true;
static String s_lastRuntimeStatus;

// The stored configuration's identity (§4.5.1 cfg) is ConfigIdentity's,
// adopted where the stored config is applied (applyStoredConfig), from that
// same document (config/config_identity.h, issue #48).

// Apply the committed configuration, once per boot (at boot, or in place
// after the initial provisioning): ONE parse of the stored document, which
// every required step reads and reports on (R4 F3): the scheduler builds
// from it, the camera takes its camera block (or its absence: camera:null
// and an omitted block are no camera, not a failure) and the registration
// identity is read from it. Applied only when the document parsed and every
// step succeeded; a failed step is logged and not retried this boot, and
// the node is then not ready (appReady()) whatever the Hub answers.
static bool applyStoredConfig(const String& cfgJson, uint32_t cfgVer) {
    JsonDocument doc;
    if (deserializeJson(doc, cfgJson)) {
        LOG_E("cfg: stored config v=%u could not be parsed; nothing applied",
              (unsigned)cfgVer);
        ConfigIdentity::adopt(ConfigIdentity::Identity());
        return false;
    }
    const bool scheduled = Scheduler::begin(doc);
    const bool camera    = CameraRuntime::applyConfig(doc);
    // The same stored config is the hello's cfg (§4.5.1): its own
    // node_generation and the version stored with it — never the camera
    // block's copy, which a camera:null config clears.
    ConfigIdentity::adopt(ConfigIdentity::fromCommitted(doc, cfgVer));
    const bool known = ConfigIdentity::effective().known;
    if (!scheduled) LOG_E("cfg: stored config v=%u: not every configured device runs", (unsigned)cfgVer);
    if (!camera) LOG_E("cfg: stored config v=%u: camera block not applied", (unsigned)cfgVer);
    if (!known)
        LOG_E("cfg: stored config v=%u has no usable node_generation; "
              "identity-bound functions withheld", (unsigned)cfgVer);
    return scheduled && camera && known;
}

#if defined(NG_OTA_DEFERRED_VALIDATION)
// Post-boot trial health (PB-2, docs/OTA_POST_BOOT_RECOVERY.md): the minimum
// local readiness of a previously configured node. A v1 `ota` reaches T01
// only on the provisioned command topic, so every trial image comes from a
// configured source; it is ready when its configuration is stored, was
// loaded this boot and the configured runtime (scheduler, camera config)
// started from it. "Started" is the scheduler's own result
// (Scheduler::built(): its tick runs nothing otherwise), never the fact
// that loop() called it. A node that lost its configuration, never got past
// loading it, or whose scheduler did not build is not healthy whatever the
// Hub answers. Nor is one whose stored configuration carries no usable
// registration identity: it could never send the health observation. Nor
// one whose configuration was only partly applied (applyStoredConfig, R4
// F3; a configured device without a runtime entry, R4c F3), nor one whose configuration a newer commit superseded this boot
// (ConfigIdentity::superseded(), R4 F2: effective() is then unknown).
static bool appReady() {
    return ConfigHandler::isProvisioned() && s_configLoaded && s_configApplied &&
           ConfigIdentity::effective().known && Scheduler::built();
}
#endif

// The session hello's platform evidence (NgMqtt::onHelloEvidence), read when
// a hello is due. Every value is observed now or read once this boot; none
// is defaulted. A provisioned node whose stored config has not been read yet,
// or carries no well-formed identity, sends no hello (false), rather than one
// without (or with an invented) `cfg`.
static bool helloEvidence(OtaHello::Evidence* e) {
    const bool provisioned = ConfigHandler::isProvisioned();
    const ConfigIdentity::Identity& cfg = ConfigIdentity::effective();
    if (provisioned && !cfg.known) return false;
    *e = OtaHello::Evidence();
    e->reset_reason   = OtaEvidence::resetReasonToken();
    e->uptime_s       = OtaEvidence::uptimeS();
    e->provisioned    = provisioned;
    e->has_cfg        = provisioned;  // cfg iff a configuration is stored
    e->cfg_generation = cfg.nodeGeneration.c_str();
    e->cfg_version    = cfg.configVersion;
    const OtaJournal::RunningEvidence run = OtaEvidence::running();
    e->running_slot   = run.slot;
    e->img_state      = run.img_state;
    e->fw_version     = FW_VERSION;
    e->fw_build_hash  = FW_BUILD_HASH;
    e->identity_known = run.identity_known;
    memcpy(e->app_sha256, run.sha256, sizeof e->app_sha256);
    e->image_len      = run.len;
    // e->journal is filled by NgMqtt from the OTA core's one journal.
    return true;
}

// This build's firmware target (§4.5.4 step 7): the release line the Hub's
// store holds (OtaPolicy.store_release_target).
#ifndef NG_FIRMWARE_TARGET
#define NG_FIRMWARE_TARGET "esp32"
#endif

// Admission evidence (NgMqtt::beginOta, §4.5.4 steps 7-9, §5.5.3): every
// value observed now or measured once this boot; nothing from the journal.
// The executor is the build's (NgMqtt forces OtaHello::kBuildExecutor).
static bool admissionEvidence(OtaJournal::NodeEvidence* ev) {
    memset(ev, 0, sizeof *ev);
    ev->running = OtaEvidence::running();
    OtaEvidence::otadata(&ev->otadata);
    ev->platform.firmware_target    = NG_FIRMWARE_TARGET;
    ev->platform.inactive_slot_size = OtaEvidence::inactiveSlotSize();
    ev->platform.nvs_free_entries   = OtaEvidence::nvsFreeEntries();
    ev->platform.rng = OtaEvidence::rfBacked() ? OtaJournal::Rng::RfBacked : OtaJournal::Rng::NotRfBacked;
    ev->platform.executor      = OtaJournal::Executor::Absent;
    ev->platform.fw_version    = FW_VERSION;
    ev->platform.fw_build_hash = FW_BUILD_HASH;
    return true;
}

// The journal store (NVS ng_ota, jrnl_a / jrnl_b): the one writer port.
static OtaJournal::EspNvsJournalStore s_journalStore;

static void publishRuntimeStatus() {
    if (!ConfigHandler::isProvisioned() || !NgMqtt::connected()) return;
    const String ip = WifiManager::ip();
    // Bound to the registration, not to the camera: a node without a camera
    // block publishes it too (issue #48).
    const ConfigIdentity::Identity& cfg = ConfigIdentity::effective();
    if (!cfg.known || ip.isEmpty() || ip == "0.0.0.0") return;
    const String& generation = cfg.nodeGeneration;

    const String payload = ProvisionedStatus::build(
        generation, ip, CameraRuntime::service());
    if (!s_forceRuntimeStatus && payload == s_lastRuntimeStatus) return;
    if (NgMqtt::publish(
            ProvisionedStatus::topic(NodeIdentity::nodeId()), payload)) {
        s_lastRuntimeStatus = payload;
        s_forceRuntimeStatus = false;
        LOG_I("runtime_status: published ip=%s camera=%s", ip.c_str(),
              Camera::stateName(CameraRuntime::service().state()));
    }
}

static void seedProvisioningFromDevSecrets() {
    NvsStore::Provisioning p;
    p.wifiSsid     = DEV_WIFI_SSID;
    p.wifiPass     = DEV_WIFI_PASSWORD;
    p.hubHost      = DEV_MQTT_HOST;
    p.mqttPort     = DEV_MQTT_PORT;
    p.mqttUser     = DEV_MQTT_USERNAME;
    p.mqttPass     = DEV_MQTT_PASSWORD;
    p.boardProfile = "bp_devkit30";
    NvsStore::save(p);
}

// Hub endpoint recovery — the documented "stored address -> nodegarden.local
// -> reconnect -> persist" contract.
//
// The policy lives in HubEndpoint::Recovery and decides *whether* and *when*.
// This is the half that touches the radio: it performs the lookup the policy
// asks for, re-points the clients, and writes the confirmed address to NVS.
//
// nodegarden.local is a recovery path, never the primary one. A node with a
// working provisioned address never gets here at all.
static void serviceHubDiscovery() {
    const bool     wifiUp = WifiManager::connected();
    const uint32_t now    = millis();

    // mDNS is only ever started on a live link. Bringing it up on a down
    // interface achieves nothing and logs an error for every attempt.
    if (wifiUp && !s_mdnsStarted) {
        s_mdnsStarted = MDNS.begin(NodeIdentity::nodeId().c_str());
        if (!s_mdnsStarted) {
            LOG_W("mdns: begin failed — hub address recovery unavailable");
        }
    }

    if (s_hubEndpoint.tick(wifiUp, NgMqtt::connected(), now) ==
        HubEndpoint::Action::ResolveFallback) {
        if (s_mdnsStarted) {
            LOG_W("hub: %s unreachable -> resolving %s",
                  s_hubEndpoint.activeHost().c_str(),
                  HubEndpoint::fallbackName());
            const IPAddress found = MDNS.queryHost(
                HubEndpoint::fallbackQueryName(), NG_HUB_MDNS_QUERY_MS);
            // A failed query yields 0.0.0.0, which is not an address.
            if (static_cast<uint32_t>(found) != 0) {
                s_hubEndpoint.onResolved(found.toString(), millis());
            } else {
                LOG_W("hub: %s did not resolve", HubEndpoint::fallbackName());
                s_hubEndpoint.onResolveFailed(millis());
            }
        } else {
            // Counted as an attempt so the backoff still applies and this
            // cannot become a per-loop retry.
            s_hubEndpoint.onResolveFailed(now);
        }
    }

    String host;
    if (s_hubEndpoint.takeEndpointChange(host)) {
        LOG_I("hub: recovered address %s -> reconnecting", host.c_str());
        NgMqtt::setServer(host.c_str(), s_prov.mqttPort);
        // The Hub is also the node's NTP server, so it moves with it.
        TimeSync::begin(host);
        s_mqttUp = false;
    }
    if (s_hubEndpoint.takePersistRequest(host)) {
        // Only reached once the recovered address has actually carried a
        // successful connection.
        s_prov.hubHost = host;
        NvsStore::updateHubHost(host);
        LOG_I("hub: confirmed address %s stored for future boots", host.c_str());
    }
}

// QoS 1 protects delivery to the broker, not a failed enqueue or a Hub
// handler that could not commit discovery. Refresh only while awaiting setup.
// Reuse this connection's scan so a refresh never polls the I2C bus.
static void serviceDiscovery(bool fresh) {
    static String payload;
    static bool subscribed = false;
    static uint32_t last = 0;
    static uint32_t waitMs = 0;
    if (ConfigHandler::isProvisioned()) {
        if (!payload.isEmpty()) payload = String();
        return;
    }

    const uint32_t now = millis();
    if (!fresh && now - last < waitMs) return;
    last = now;
    waitMs = 5000;  // local queue or payload failure
    if (fresh) subscribed = false;
    if (fresh || payload.isEmpty()) payload = HardwareInfo::buildJson();
    if (!subscribed) {
        subscribed = NgMqtt::subscribe(
            "nodegarden/unprovisioned/" + NodeIdentity::nodeId() + "/cmd", 1);
    }
    // Empty retained payloads are reserved for successful provisioning.
    if (subscribed && !payload.isEmpty() &&
        NgMqtt::publishRetained(HardwareInfo::topic(), payload)) {
        waitMs = 60000;
        if (fresh) LOG_I("unprovisioned: announcing hardware_info");
    }
}

// Runs once per fresh MQTT connection.
static void onMqttConnected() {
    const String nodeId = NodeIdentity::nodeId();
    if (ConfigHandler::isProvisioned()) {
        NgMqtt::subscribe("nodegarden/" + nodeId + "/cmd", 1);
        LOG_I("provisioned: listening on permanent cmd topic");
        // Status is published before this loop can announce another capture.
        s_forceRuntimeStatus = true;
        publishRuntimeStatus();
    } else {
        serviceDiscovery(true);
    }
}

void setup() {
#if defined(NG_OTA_DEFERRED_VALIDATION)
    // A pending candidate that cannot get through startup (provisioning
    // halt, a hang in a driver, ...) must still reach recovery: armed unless
    // the running image is positively witnessed not pending, the backstop
    // restarts it at the trial deadline unless loop() took over the
    // supervision first (the bootloader then aborts the pending entry).
    OtaBootEsp::armStartupBackstop(OtaCore::Core::kTrialDeadlineMs);
#endif
    Serial.begin(NG_SERIAL_BAUD);
    delay(200);
#if defined(NG_OTA_BENCH)
    BootValidation::begin();
#endif
    NodeIdentity::begin();
    Diagnostics::begin();  // reads reset reason -> watchdog counter

    Serial.println();
    LOG_I("================================================");
    LOG_I(" NodeGarden Node Firmware (Step 10e: analog raw-anchor scaling)");
    LOG_I("   fw_version : %s", FW_VERSION);
    LOG_I("   build_hash : %s", FW_BUILD_HASH);
    LOG_I("   node_id    : %s", NodeIdentity::nodeId().c_str());
    LOG_I("================================================");

    // --- Provisioning credentials (seed-if-empty, then NVS) ---
    if (!NvsStore::isProvisioned()) {
        LOG_W("nvs: no provisioning -> seeding from %s secrets (dev bridge)",
              NG_SECRET_SOURCE);
        seedProvisioningFromDevSecrets();
    } else {
        LOG_I("nvs: provisioning present -> loading from NVS (no seed)");
    }
    if (!NvsStore::load(s_prov)) {
        LOG_E("nvs: provisioning load FAILED -> halting");
        while (true) {
            delay(1000);
#if defined(NG_OTA_DEFERRED_VALIDATION)
            // Bounded for an image not witnessed not pending, also without
            // the backstop's timer: restart at the trial deadline.
            OtaBootEsp::startupHalted();
#endif
        }
    }
    LOG_I("provisioning: ssid=%s hub=%s:%u board=%s",
          s_prov.wifiSsid.c_str(), s_prov.hubHost.c_str(),
          (unsigned)s_prov.mqttPort, s_prov.boardProfile.c_str());

    // Resolve board-specific behaviour (I2C pins, camera) before any config
    // validation runs — the validator checks pins against this profile.
    BoardProfile::begin(s_prov.boardProfile);

    // Load stored pH/EC calibration coefficients (applied on every analog read).
    CalibrationStore::begin();

    // Camera hardware, before any camera config exists. Whether an OV2640
    // answers is a hardware fact the hub needs in the FIRST hardware_info, so
    // onboarding can tell a working camera node from a broken one before
    // asking anyone to configure it. A board whose profile declares no camera
    // returns immediately without touching a driver, a pin or a byte of PSRAM.
    CameraRuntime::begin();

    // --- Device config state (provisioned?) ---
    ConfigHandler::begin(NodeIdentity::nodeId());
    {
        String cfgJson; uint32_t cfgVer;
        if (ConfigStore::load(cfgJson, cfgVer)) {
            LOG_I("boot: PROVISIONED (config v=%u, %u bytes)",
                  (unsigned)cfgVer, (unsigned)cfgJson.length());
        } else {
            LOG_I("boot: UNPROVISIONED (no stored config)");
        }
    }

    // This boot's running identity H(R) (§10.3), then the OTA core: the one
    // journal of the boot, loaded once, with the boot rows R-I and R-D1
    // (docs/OTA_DURABLE_ADMISSION.md). The hello reports the core's journal.
    OtaEvidence::begin();
    {
        NgMqtt::OtaPorts ports;
        ports.store = &s_journalStore;
        ports.rng = &OtaEvidence::nonceSource();
        ports.evidence = admissionEvidence;
#if defined(NG_OTA_EXECUTOR_ESP)
        // The real executor (docs/OTA_FIRMWARE_EXECUTION.md §2), bound in the
        // regular firmware (Package 5). The build's executor value is `ready`
        // only together with deferred validation (ota/ota_hello.h); the
        // executor-only qualification build stays `absent`, so §4.5.4 step 7
        // refuses every `ota` there.
        ports.executor = &OtaExecEsp::transfer(NG_FIRMWARE_TARGET);
#endif
        ports.reset_reason = OtaEvidence::resetReasonToken;
#if defined(NG_OTA_DEFERRED_VALIDATION)
        // Deferred validation, regular firmware (Package 5,
        // docs/OTA_POST_BOOT_RECOVERY.md): initArduino() did not confirm a
        // pending image (verifyRollbackLater), so the Core's T09 / T10 / §9.4
        // decide it, with this boot's H(R).
        ports.boot = &OtaBootEsp::control(OtaEvidence::running());
        ports.app_ready = appReady;
#endif
        ports.restart_budget = &s_otaRestartBudget;
        // R4 F2: a committed successor configuration supersedes the hello's
        // cfg until the restart; no new identity-bound OTA work under it
        // (R4c F2.1: the safety rows of existing work still run).
        ports.authority_hold = ConfigIdentity::superseded;
        if (!NgMqtt::beginOta(ports)) LOG_E("ota: core not started; no OTA input this boot");
    }

    WifiManager::begin(s_prov.wifiSsid, s_prov.wifiPass);

    NgMqtt::onMessage([](const String& t, const String& p) {
        ConfigHandler::handleMessage(t, p);
    });
    NgMqtt::onHelloEvidence(helloEvidence);
    NgMqtt::begin(s_prov.hubHost.c_str(), s_prov.mqttPort,
                      s_prov.mqttUser.c_str(), s_prov.mqttPass.c_str(),
                      NodeIdentity::nodeId().c_str());

    // The provisioned address is the primary and is always tried first.
    HubEndpoint::Timing hubTiming;
    hubTiming.staleAfterMs    = NG_HUB_STALE_MS;
    hubTiming.retryIntervalMs = NG_HUB_MDNS_RETRY_MS;
    s_hubEndpoint.begin(s_prov.hubHost, millis(), hubTiming);
}

void loop() {
#if defined(NG_OTA_BENCH)
    BootValidation::tick();
#endif
    WifiManager::tick();
    // A Wi-Fi loss drops the OTA session now, also while Wi-Fi is down
    // (WifiManager::lossCount(), net/mqtt_client.h).
    NgMqtt::applyWifiLoss();

    // Start NTP (against the hub) once WiFi is up; tick keeps checking for sync.
    if (WifiManager::connected() && !s_ntpStarted) {
        TimeSync::begin(s_prov.hubHost);
        s_ntpStarted = true;
    }
    TimeSync::tick();

    // Stale Hub address self-healing. Runs unconditionally: it needs to see
    // the WiFi-down case in order to hold the outage window open correctly.
    serviceHubDiscovery();

    // Apply the stored configuration once the node is provisioned (boot or
    // mid-session).
    if (ConfigHandler::isProvisioned() && !s_configLoaded) {
        String cfgJson; uint32_t cfgVer;
        if (ConfigStore::load(cfgJson, cfgVer)) {
            s_configLoaded = true;
            s_configApplied = applyStoredConfig(cfgJson, cfgVer);
        }
    }

    // Firmware Execution: one bounded executor unit, whatever the
    // connectivity (no executor bound, e.g. a bench build: nothing happens). Then the
    // OTA restart selection: any OTA restart disposition (the activation
    // boundary, §7.3 UNCERTAIN / invariant) restarts here at once while
    // Wi-Fi is down, and below after the pump (flushing MQTT) when connected.
#if defined(NG_OTA_DEFERRED_VALIDATION)
    {
        // First pass: the supervision is the Core's now. A pending image that
        // hangs must reset (and so roll back): pending is a state, not a
        // timer, and Arduino leaves the loop task off the task watchdog
        // (5 s, panic), so it is armed here, after setup() (whose length the
        // watchdog must not judge), and released once nothing is pending.
        // Normal handoff requires a started Core and verified loop watchdog
        // enrollment (enableLoopWDT() can fail silently), or no pending image
        // under the started Core. A live Core entering rollback HOLD disarms
        // the startup timer itself, even if enrollment failed. A subscribed
        // watchdog still covers a loop hang. Without a Core the timer stays armed.
        static bool s_firstPass = true;
        if (s_firstPass) {
            s_firstPass = false;
            if (NgMqtt::validationPending()) enableLoopWDT();
        }
        OtaBootEsp::loopHandoff(NgMqtt::otaReady(), NgMqtt::validationPending());
    }
#endif
    NgMqtt::serviceExecution();
#if defined(NG_OTA_DEFERRED_VALIDATION)
    {
        static bool s_wdtReleased = false;
        if (!s_wdtReleased && !NgMqtt::validationPending()) {
            s_wdtReleased = true;
            disableLoopWDT();  // no-op when it was never armed
        }
    }
#endif
    if (NgMqtt::restartSelection(WifiManager::connected()) == NgMqtt::Restart::Now) {
        LOG_W("ota: restart (offline)");
        esp_restart();
    }

    if (WifiManager::connected()) {
        bool up = NgMqtt::ensureConnected();
        if (up && !s_mqttUp) { s_mqttUp = true; onMqttConnected(); }
        else if (up) serviceDiscovery(false);
        else s_mqttUp = false;
        NgMqtt::loop();

        // Live-reconfig requested a restart: flush the ack, then reboot.
        // The OTA session's conn_seq ran out (§4.2.4, unreachable in
        // practice): OTA already stopped for the boot; restart here too, as
        // for any other OTA restart disposition. The configuration's restart
        // never overrides OTA post-boot supervision (R4c F2.2): it waits
        // while the running image is pending (TRIAL, a rollback HOLD);
        // the Core's own T10 / §9.4 restart, or its confirmation, ends that.
        if (NgMqtt::restartSelection(true, ConfigHandler::restartPending()) == NgMqtt::Restart::AfterFlush) {
            LOG_W("%s: flushing MQTT then restarting",
                  ConfigHandler::restartPending() ? "cfg" : "ota session");
            for (int i = 0; i < 10; i++) { NgMqtt::loop(); delay(50); }
            esp_restart();
        }

        // Drain the offline buffer in small batches to keep the loop responsive.
        if (NgMqtt::connected()) PublishBuffer::flush(5);
    } else {
        s_mqttUp = false;
    }

    // The scheduler reads on schedule regardless of connectivity: when MQTT is
    // up it publishes, otherwise it buffers (flushed on reconnect above).
    if (s_configLoaded) Scheduler::tick();

    // Publish before Camera tick so a DHCP change cannot race a new event.
    publishRuntimeStatus();

    // Camera: port-80 ownership, the snapshot schedule and the capture
    // announcement. Called unconditionally so a node dropping into recovery
    // releases the port before the captive portal wants it.
    CameraRuntime::tick(NodeIdentity::nodeId(), WifiManager::connected(),
                        CaptivePortal::active(), NgMqtt::connected());

    // A capture failure can normalize Camera ready -> failed during tick.
    publishRuntimeStatus();

    static uint32_t last = 0;
    if (millis() - last >= 5000) {
        last = millis();
        const char* wstate = WifiManager::connected()  ? "online"
                           : WifiManager::inRecovery()  ? "recovery"
                                                        : "connecting";
        LOG_I("alive  node_id=%s  wifi=%s  ip=%s  hub=%s  mqtt=%d  ota_session=%s  prov=%d  ntp=%d  buf=%u  heap=%u",
              NodeIdentity::nodeId().c_str(), wstate,
              WifiManager::ip().c_str(),
              s_hubEndpoint.activeHost().c_str(),
              NgMqtt::connected() ? 1 : 0,
              OtaSession::stateName(NgMqtt::sessionState()),
              ConfigHandler::isProvisioned() ? 1 : 0,
              TimeSync::synced() ? 1 : 0,
              (unsigned)PublishBuffer::size(),
              (unsigned)ESP.getFreeHeap());
    }
}
