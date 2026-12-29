#pragma once
// ============================================================================
//  Config store — two-slot NVS config persistence.
//
//  Namespace "ng_cfg" (node-internal; the hub never writes this):
//    active_slot  -> "a" | "b"   (which slot holds the live config)
//    config_a     -> blob        (header + serialized config)
//    config_b     -> blob
//
//  Blob = 11-byte header + payload:
//    schema_version (u8) | config_version (u32 LE) | payload_len (u16 LE) |
//    crc32 (u32 LE) | payload (serialized JSON config)
//  CRC covers the payload only.
//
//  Commit = write inactive slot -> read-back + CRC verify -> switch active_slot
//  (single-byte write). The active slot is never touched until the new one is
//  proven good, so power loss mid-write can't corrupt the running config.
// ============================================================================
#include <Arduino.h>

namespace ConfigStore {

// Boot path: load the active slot; on CRC/schema failure fall back to the other
// slot. Returns false if neither slot holds a valid config (unprovisioned).
bool load(String& outJson, uint32_t& outVersion);

// True if a valid config is present.
bool hasConfig();

// Version of the active config, or 0 if none (used for monotonicity checks).
uint32_t currentVersion();

// What a commit left selected, judged by reading the store back through
// load() (the boot path) after the sequence (issue #48, R4c F2.3):
//   Committed     every write reported success, active_slot names the slot
//                 just written, and load() returns exactly this payload and
//                 version: the next boot applies it;
//   NotCommitted  active_slot still reads as the slot it named before the
//                 commit AND load() still returns the configuration selected
//                 before it (or still none): nothing changed for the next
//                 boot; also when the pointer could not be read before any
//                 write, so nothing was written (R4e);
//   Uncertain     anything else (a failed write after which load() returns
//                 neither, a reported failure after which this payload is
//                 selected anyway, a pointer naming the new slot whose
//                 content cannot be read back, an unreadable pointer): the
//                 store cannot show which configuration the next boot
//                 applies. load()'s fallback to the other slot is never
//                 taken as evidence that the previous one stays selected.
enum class CommitResult : uint8_t { Committed, NotCommitted, Uncertain };

// Full commit sequence: write the inactive slot, read it back, switch
// active_slot, then judge the result as above. A failed slot write or
// read-back never touches active_slot.
CommitResult commit(const String& json, uint8_t schemaVersion, uint32_t version);

// Wipe the config namespace (dev/diagnostics — returns node to unprovisioned).
bool clear();

}  // namespace ConfigStore
