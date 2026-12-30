#pragma once
// ============================================================================
//  NodeGarden Node — compile-time configuration & build constants.
// ============================================================================

// ---- Firmware identity (reported to hub in hardware_info / status) ----------
// Single source of truth for the version. Bump this on releases.
// Reserved: nothing else may define it (scripts/build_meta.py refuses a
// -D FW_VERSION; this catches any route that gets past it).
#ifdef FW_VERSION
#error "FW_VERSION is reserved: include/config.h is its only definition"
#endif
#define FW_VERSION "0.2.3"

// Injected at build time by scripts/build_meta.py (git short hash). Reserved
// as well: any other definition is refused before compiling, and the value
// actually compiled is read back out of the image (src/build_identity.cpp).
// Fallback keeps the file compilable in IDE indexers / non-git builds.
#ifndef FW_BUILD_HASH
#define FW_BUILD_HASH "unknown"
#endif

// ---- Serial / logging -------------------------------------------------------
#define NG_SERIAL_BAUD 115200

// 0=off  1=error  2=warn  3=info  4=debug. Overridable via build_flags.
#ifndef NG_LOG_LEVEL
#define NG_LOG_LEVEL 3
#endif

// ---- MQTT topic namespace (contract with the hub) ---------------------------
// Discovery (unprovisioned): nodegarden/unprovisioned/{node_id}/hardware_info
// (Used starting Step 2 — defined here so the contract lives in one place.)
#define NG_TOPIC_ROOT "nodegarden"

// ---- WiFi recovery timing (Tier-1 / Tier-2) ---------------------------------
// Overridable via build_flags for faster bench testing, e.g.
//   build_flags = -D NG_WIFI_TIER1_WINDOW_MS=20000
#ifndef NG_WIFI_TIER1_RETRY_MS
#define NG_WIFI_TIER1_RETRY_MS 5000      // Tier-1: retry every 5s
#endif
#ifndef NG_WIFI_TIER2_RETRY_MS
#define NG_WIFI_TIER2_RETRY_MS 30000     // Tier-2: retry every 30s
#endif
#ifndef NG_WIFI_TIER1_WINDOW_MS
#define NG_WIFI_TIER1_WINDOW_MS 120000   // escalate to Tier-2 after 2 min
#endif

// ---- Hub endpoint recovery (stale address self-healing) ---------------------
// The provisioned Hub address is always tried first. Only after MQTT has been
// down this long on a *working* WiFi link is the address treated as suspect
// and `nodegarden.local` resolved over mDNS. Long enough that an ordinary
// broker restart or a slow Hub boot never triggers discovery.
#ifndef NG_HUB_STALE_MS
#define NG_HUB_STALE_MS 30000
#endif
// Minimum spacing between mDNS lookups. Without it a Hub that is simply
// switched off becomes a tight query loop for as long as it stays off.
#ifndef NG_HUB_MDNS_RETRY_MS
#define NG_HUB_MDNS_RETRY_MS 60000
#endif
// How long a single mDNS query may block the loop.
#ifndef NG_HUB_MDNS_QUERY_MS
#define NG_HUB_MDNS_QUERY_MS 1500
#endif

// ---- Config schema ----------------------------------------------------------
// Version of the config blob format the firmware writes/reads in NVS.
// Bump only when the on-flash blob layout changes (not for content changes).
#ifndef NG_CONFIG_SCHEMA_VERSION
#define NG_CONFIG_SCHEMA_VERSION 1
#endif

// ---- Publish buffer (wired RAM buffer) --------------------------------------
// Readings taken while MQTT is down are buffered here and flushed on reconnect.
// Ring buffer: oldest dropped at capacity (newest data takes priority).
// ~each payload 250-400B, so 150 ≈ 40-60 KB of heap worst case.
#ifndef NG_PUBLISH_BUFFER_MAX
#define NG_PUBLISH_BUFFER_MAX 150
#endif

// ---- ADC reference ----------------------------------------------------------
// Nominal full-scale voltage for 12-bit ADC1 reads at 11dB attenuation. The
// ESP32 ADC is non-linear; config-parametrised drivers map raw->voltage with
// this, and the user tunes v_min/v_max to their actual readings.
#ifndef NG_ADC_VREF
#define NG_ADC_VREF 3.3f
#endif

// ---- I2C read plausibility (jump guard) -------------------------------------
// A stationary hub's climate changes slowly, so a large step between two
// consecutive reads is an I2C glitch that passed the range guard (e.g. a value
// still inside spec but wildly off). Absolute deltas per quantity — percentage
// is meaningless for °C (interval scale). After MAX_CONSECUTIVE jumps in a row
// we re-baseline, so a genuine step change isn't rejected forever.
#ifndef NG_JUMP_MAX_TEMP_C
#define NG_JUMP_MAX_TEMP_C 10.0f
#endif
#ifndef NG_JUMP_MAX_HUM_PCT
#define NG_JUMP_MAX_HUM_PCT 40.0f
#endif
#ifndef NG_JUMP_MAX_PRESS_HPA
#define NG_JUMP_MAX_PRESS_HPA 40.0f
#endif
#ifndef NG_JUMP_MAX_CONSECUTIVE
#define NG_JUMP_MAX_CONSECUTIVE 3
#endif
