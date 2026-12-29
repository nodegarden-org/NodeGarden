// ============================================================================
//  Build identity record — the image says which build it is, in one place.
//
//  FW_VERSION and FW_BUILD_HASH are what hardware_info and the status payload
//  report. This record compiles the same two macros into one parseable string
//  so the build can read the identity back out of the final .bin and compare
//  it with what it claims (scripts/ota_slot_gate.py, scripts/export_release.py
//  via scripts/fwimage.py). A conflicting definition of either macro can then
//  no longer produce an image whose manifest names a different build.
//
//  Nothing references the array at run time; scripts/build_meta.py keeps it
//  through --gc-sections with -Wl,--undefined=ng_fw_identity. It lives in
//  flash rodata and costs a few dozen bytes. No behaviour depends on it.
//
//  NGFWID2 (OTA F1-B0 §10.3, D-8; docs/OTA_FIRMWARE_EXECUTION.md §3): the
//  same labels plus this build's firmware target, its OTA protocol sets
//  (protocol v1 only, §0.5 item 1) and whether it defers its own validation.
//  dv=1 only with NG_OTA_DEFERRED_VALIDATION (docs/OTA_POST_BOOT_RECOVERY.md):
//  that build overrides verifyRollbackLater() AND confirms only through the
//  Core's T08-T10 (ota/ota_boot_esp.cpp). The NG_OTA_BENCH builds also
//  override verifyRollbackLater(), but confirm by a bench timer, not T09:
//  they declare dv=0, so no image is a v1 target without the promised
//  confirmation behaviour. A node's executor reads it from a CANDIDATE
//  (D5/D6): an image with dv=0 is never a v1 target.
//  scripts/ota_slot_gate.py checks it against the build
//  (fwimage.check_identity_v2); build_meta.py keeps it through --gc-sections.
//  A claim about these bytes, not an attestation.
// ============================================================================
#include "config.h"

// The same default as main.cpp (the Hub store's release target).
#ifndef NG_FIRMWARE_TARGET
#define NG_FIRMWARE_TARGET "esp32"
#endif

#if defined(NG_OTA_DEFERRED_VALIDATION)
#define NG_FWID2_DV "1"
#else
#define NG_FWID2_DV "0"
#endif

extern "C" {
extern const char ng_fw_identity[];
const char ng_fw_identity[] = "NGFWID1|" FW_VERSION "|" FW_BUILD_HASH "|";
extern const char ng_fw_identity2[];
const char ng_fw_identity2[] = "NGFWID2|" FW_VERSION "|" FW_BUILD_HASH "|target=" NG_FIRMWARE_TARGET
                               "|session=1|ota=1|jr=1|jw=1|dv=" NG_FWID2_DV "|";
}
