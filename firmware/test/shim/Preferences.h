#pragma once

#include <algorithm>
#include <cstring>
#include <fstream>
#include <map>
#include <string>

#include "Arduino.h"

// Minimal in-memory Preferences surface for host-testing the durable Camera
// command journal and ConfigStore (config/config_store.cpp: its slots are
// blobs). It models namespaces, read-only opens, string and byte writes;
// the store survives a modelled reboot (it is process-wide). Hardware/NVS
// behavior remains physical-acceptance pending.
class Preferences {
public:
    bool begin(const char* name, bool readOnly = false) {
        if (readFails("@begin")) return false;  // hostReadFault("@begin", ...): the open fails
        namespace_ = name ? name : "";
        readOnly_ = readOnly;
        open_ = true;
        return true;
    }

    void end() { open_ = false; }

    size_t putString(const char* key, const String& value) {
        if (!open_ || readOnly_) return 0;
        armReadFault(key);
        const Fault f = fault(key);
        if (f == Fault::FailNoWrite) return 0;
        if (f == Fault::ReportOkNoWrite) return value.length();
        values()[namespace_][key ? key : ""] = value;
        return f == Fault::WriteReportFail ? 0 : value.length();
    }

    String getString(const char* key, const String& fallback = "") const {
        if (!open_ || readFails(key)) return fallback;
        const auto ns = values().find(namespace_);
        if (ns == values().end()) return fallback;
        const auto item = ns->second.find(key ? key : "");
        return item == ns->second.end() ? fallback : item->second;
    }

    bool isKey(const char* key) const {
        if (!open_) return false;
        const auto ns = values().find(namespace_);
        return ns != values().end() && ns->second.count(key ? key : "") != 0;
    }

    size_t putBytes(const char* key, const void* data, size_t n) {
        if (!open_ || readOnly_) return 0;
        armReadFault(key);
        const Fault f = fault(key);
        if (f == Fault::FailNoWrite) return 0;
        if (f == Fault::ReportOkNoWrite) return n;
        values()[namespace_][key ? key : ""] = String(static_cast<const char*>(data), n);
        return f == Fault::WriteReportFail ? 0 : n;
    }

    // Host fault injection (issue #48, R4c F2.3): put* of `key` (any
    // namespace) fails, as NVS does when a write cannot be committed:
    //   FailNoWrite      returns 0, nothing written;
    //   WriteReportFail  the value IS written, yet 0 is returned (a commit
    //                    whose outcome the caller cannot know);
    //   ReportOkNoWrite  success is returned, nothing is written (a lost
    //                    write only a read-back can see).
    enum class Fault { None, FailNoWrite, WriteReportFail, ReportOkNoWrite };
    static void hostFault(const std::string& key, Fault f) {
        if (f == Fault::None) faults().erase(key);
        else faults()[key] = f;
    }

    // Host read fault (issue #48, R4e; Codex R4d): the next `reads` reads
    // (getString / getBytes) of `key` fail as a transient NVS read error does
    // (getString returns the fallback, getBytes 0, the value stays stored).
    // With `afterPutOf` the fault arms only once a write of that key is next
    // attempted, whatever its outcome (e.g. a slot read failing right after
    // active_slot selected it). The key "@begin" fails the namespace opens.
    static void hostReadFault(const std::string& key, int reads, const std::string& afterPutOf = "") {
        ReadFault& r = readFault();
        r.key = key;
        r.reads = reads;
        r.trigger = afterPutOf;
        r.armed = afterPutOf.empty();
    }
    static int hostReadFaultsLeft() { return readFault().reads; }

    size_t getBytesLength(const char* key) const { return isKey(key) ? getString(key).size() : 0; }

    size_t getBytes(const char* key, void* out, size_t n) const {
        if (!isKey(key) || readFails(key)) return 0;
        const String v = getString(key);
        const size_t len = std::min(n, v.size());
        std::memcpy(out, v.data(), len);
        return len;
    }

    bool clear() {
        if (!open_ || readOnly_) return false;
        values()[namespace_].clear();
        return true;
    }

    // Host E2E (test/admission_e2e_node.cpp): one process is one boot, so the
    // whole store is saved after each command and loaded at the next boot.
    // Format: per entry, namespace, key and value as length-prefixed bytes.
    static bool hostSave(const std::string& path) {
        std::ofstream f(path, std::ios::binary | std::ios::trunc);
        for (const auto& ns : values())
            for (const auto& kv : ns.second) {
                for (const std::string* s : {&ns.first, &kv.first, &kv.second}) {
                    const uint32_t n = static_cast<uint32_t>(s->size());
                    f.write(reinterpret_cast<const char*>(&n), sizeof n);
                    f.write(s->data(), n);
                }
            }
        return static_cast<bool>(f);
    }
    static void hostLoad(const std::string& path) {
        values().clear();
        std::ifstream f(path, std::ios::binary);
        std::string part[3];
        while (f) {
            for (std::string& s : part) {
                uint32_t n = 0;
                if (!f.read(reinterpret_cast<char*>(&n), sizeof n)) return;
                s.assign(n, '\0');
                if (n != 0 && !f.read(&s[0], n)) return;
            }
            values()[part[0]][part[1]] = part[2];
        }
    }

private:
    struct ReadFault {
        std::string key, trigger;
        int reads = 0;
        bool armed = false;
    };
    static ReadFault& readFault() {
        static ReadFault r;
        return r;
    }
    static void armReadFault(const char* key) {
        ReadFault& r = readFault();
        if (!r.trigger.empty() && r.trigger == (key ? key : "")) r.armed = true;
    }
    static bool readFails(const char* key) {
        ReadFault& r = readFault();
        if (!r.armed || r.reads <= 0 || r.key != (key ? key : "")) return false;
        --r.reads;
        return true;
    }

    static std::map<std::string, Fault>& faults() {
        static std::map<std::string, Fault> f;
        return f;
    }
    static Fault fault(const char* key) {
        const auto it = faults().find(key ? key : "");
        return it == faults().end() ? Fault::None : it->second;
    }

    using Store = std::map<std::string, std::map<std::string, String>>;
    static Store& values() {
        static Store store;
        return store;
    }

    std::string namespace_;
    bool readOnly_ = false;
    bool open_ = false;
};
