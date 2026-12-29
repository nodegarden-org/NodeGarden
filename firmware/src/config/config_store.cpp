#include "config/config_store.h"

#include <Preferences.h>
#include <vector>

#include "config.h"
#include "core/logging.h"

namespace {
constexpr const char* NS  = "ng_cfg";
constexpr size_t      HDR = 11;  // 1 + 4 + 2 + 4
Preferences p;

uint32_t crc32(const uint8_t* d, size_t n) {
    uint32_t crc = 0xFFFFFFFFu;
    for (size_t i = 0; i < n; i++) {
        crc ^= d[i];
        for (int k = 0; k < 8; k++)
            crc = (crc >> 1) ^ (0xEDB88320u & (uint32_t)(-(int32_t)(crc & 1)));
    }
    return crc ^ 0xFFFFFFFFu;
}

void putU16(std::vector<uint8_t>& v, uint16_t x) {
    v.push_back(x & 0xff);
    v.push_back((x >> 8) & 0xff);
}
void putU32(std::vector<uint8_t>& v, uint32_t x) {
    v.push_back(x & 0xff);
    v.push_back((x >> 8) & 0xff);
    v.push_back((x >> 16) & 0xff);
    v.push_back((x >> 24) & 0xff);
}
uint16_t getU16(const uint8_t* d) { return (uint16_t)(d[0] | (d[1] << 8)); }
uint32_t getU32(const uint8_t* d) {
    return (uint32_t)d[0] | ((uint32_t)d[1] << 8) | ((uint32_t)d[2] << 16) |
           ((uint32_t)d[3] << 24);
}

// The stored active_slot pointer: "a", "b", or "" when no pointer is stored.
// False when it cannot be read (the namespace does not open, or a stored
// value is neither slot): an absent key is a reading, a failed read is not
// (issue #48, R4e).
bool readActiveSlot(String& out) {
    out = "";
    if (!p.begin(NS, /*readOnly=*/false)) return false;  // RW: no spurious NOT_FOUND
    bool ok = true;
    if (p.isKey("active_slot")) {  // avoid key-miss error log
        out = p.getString("active_slot", "");
        ok = out == "a" || out == "b";
    }
    p.end();
    return ok;
}

String activeSlot() {
    String s;
    return readActiveSlot(s) ? s : String("");
}

// Read + verify a slot. Returns true with payload/version/schema on success.
bool readSlot(const char* key, String& outJson, uint8_t& schema,
              uint32_t& version) {
    if (!p.begin(NS, /*readOnly=*/false)) return false;
    if (!p.isKey(key)) { p.end(); return false; }  // never-written slot, no error log
    size_t len = p.getBytesLength(key);
    if (len < HDR) { p.end(); return false; }
    std::vector<uint8_t> buf(len);
    const size_t got = p.getBytes(key, buf.data(), len);
    p.end();
    if (got != len) return false;  // a failed read is not this slot's content

    schema           = buf[0];
    version          = getU32(&buf[1]);
    uint16_t plen    = getU16(&buf[5]);
    uint32_t storedC = getU32(&buf[7]);
    if ((size_t)plen != len - HDR) return false;
    if (crc32(&buf[HDR], plen) != storedC) return false;

    std::vector<char> s(plen + 1);
    memcpy(s.data(), &buf[HDR], plen);
    s[plen] = '\0';
    outJson = String(s.data());
    return true;
}
}  // namespace

namespace {
// The selection the boot path sees now (load(): active slot, then the other).
struct Selection {
    bool     has = false;
    String   json;
    uint32_t version = 0;
};
Selection selection() {
    Selection s;
    s.has = ConfigStore::load(s.json, s.version);
    return s;
}

// R4c F2.3: what the commit left selected, by read-back, never by the write
// results alone. Each definite result needs its own positive evidence (R4e):
//   Committed     the pointer reads as the slot just written and the boot
//                 path returns exactly this payload and version;
//   NotCommitted  the pointer reads as the slot it named before the commit
//                 AND the boot path returns the previous selection. load()
//                 alone cannot show this: when the newly selected slot
//                 cannot be read it falls back to the other slot, i.e. to
//                 the previous configuration, although the pointer already
//                 selects the new one (Codex R4d).
// A pointer that cannot be read, or any other combination, is Uncertain.
ConfigStore::CommitResult judge(const Selection& before, const String& beforeActive, bool writesOk,
                                const char* targetName, const String& json, uint32_t version) {
    const Selection now = selection();
    String nowActive;
    if (!readActiveSlot(nowActive)) return ConfigStore::CommitResult::Uncertain;
    if (writesOk && nowActive == targetName && now.has && now.version == version && now.json == json)
        return ConfigStore::CommitResult::Committed;
    if (nowActive == beforeActive && now.has == before.has &&
        (!now.has || (now.version == before.version && now.json == before.json)))
        return ConfigStore::CommitResult::NotCommitted;
    return ConfigStore::CommitResult::Uncertain;
}
}  // namespace

ConfigStore::CommitResult ConfigStore::commit(const String& json, uint8_t schemaVersion,
                                              uint32_t version) {
    const uint16_t plen = (uint16_t)json.length();
    const uint32_t crc  = crc32((const uint8_t*)json.c_str(), plen);

    std::vector<uint8_t> blob;
    blob.reserve(HDR + plen);
    blob.push_back(schemaVersion);
    putU32(blob, version);
    putU16(blob, plen);
    putU32(blob, crc);
    blob.insert(blob.end(), json.c_str(), json.c_str() + plen);

    const Selection before = selection();
    String active;
    // The target is chosen from the pointer: if it cannot be read, or reads
    // as none while the boot path returned a configuration (which needs a
    // pointer), the inactive slot is unknown and the write could overwrite
    // the live one. Nothing has been written: definitely not committed (R4e).
    if (!readActiveSlot(active) || (before.has && active.length() == 0)) {
        LOG_E("cfg: active_slot unreadable; nothing written");
        return CommitResult::NotCommitted;
    }
    const char*  targetKey = (active == "a") ? "config_b" : "config_a";
    const char*  targetName = (active == "a") ? "b" : "a";

    // ③ write inactive slot
    if (!p.begin(NS, false)) {
        LOG_E("cfg: open(rw) failed");
        return judge(before, active, false, targetName, json, version);
    }
    size_t w = p.putBytes(targetKey, blob.data(), blob.size());
    p.end();
    if (w != blob.size()) {
        LOG_E("cfg: short write (%u/%u)", (unsigned)w, (unsigned)blob.size());
        return judge(before, active, false, targetName, json, version);
    }

    // ④ read back + verify
    String rbJson; uint8_t rbSchema; uint32_t rbVer;
    if (!readSlot(targetKey, rbJson, rbSchema, rbVer) ||
        rbVer != version || rbSchema != schemaVersion) {
        LOG_E("cfg: read-back verify failed");
        return judge(before, active, false, targetName, json, version);  // active slot untouched
    }

    // ⑤ switch pointer (single write — shortest critical window); its result
    // counts (R4c F2.3: it was ignored, so a failed switch was ACKed applied).
    if (!p.begin(NS, false)) {
        LOG_E("cfg: open(rw) for the slot switch failed");
        return judge(before, active, false, targetName, json, version);
    }
    const size_t pw = p.putString("active_slot", targetName);
    p.end();
    if (pw == 0) LOG_E("cfg: active_slot write failed");

    // ⑥ the boot path's view: this configuration, selected through its slot.
    const CommitResult r = judge(before, active, pw != 0, targetName, json, version);
    if (r == CommitResult::Committed)
        LOG_I("cfg: committed v=%u slot=%s payload=%u bytes",
              (unsigned)version, targetName, (unsigned)plen);
    else
        LOG_E("cfg: commit v=%u %s", (unsigned)version,
              r == CommitResult::NotCommitted ? "not selected; previous configuration kept"
                                              : "uncertain; the stored selection is unknown");
    return r;
}

bool ConfigStore::load(String& outJson, uint32_t& outVersion) {
    const String active = activeSlot();
    if (active != "a" && active != "b") return false;

    const char* primary   = (active == "a") ? "config_a" : "config_b";
    const char* secondary = (active == "a") ? "config_b" : "config_a";
    uint8_t schema = 0;

    if (readSlot(primary, outJson, schema, outVersion) &&
        schema == NG_CONFIG_SCHEMA_VERSION) {
        return true;
    }
    LOG_W("cfg: active slot invalid -> trying other slot");
    if (readSlot(secondary, outJson, schema, outVersion) &&
        schema == NG_CONFIG_SCHEMA_VERSION) {
        return true;
    }
    LOG_W("cfg: both slots invalid -> unprovisioned");
    return false;
}

bool     ConfigStore::hasConfig()      { String j; uint32_t v; return load(j, v); }
uint32_t ConfigStore::currentVersion() { String j; uint32_t v; return load(j, v) ? v : 0; }

bool ConfigStore::clear() {
    if (!p.begin(NS, false)) return false;
    bool ok = p.clear();
    p.end();
    LOG_W("cfg: config namespace cleared (ok=%d)", ok ? 1 : 0);
    return ok;
}
