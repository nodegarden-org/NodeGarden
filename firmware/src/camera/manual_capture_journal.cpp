#include "camera/manual_capture_journal.h"

#include <Preferences.h>
#include <stdio.h>
#include <stdlib.h>

namespace {
constexpr const char* NS = "ng_camcmd";
constexpr const char* KEY = "last";

uint32_t checksum(const String& value) {
    uint32_t hash = 2166136261u;
    for (size_t i = 0; i < value.length(); ++i) {
        hash ^= static_cast<uint8_t>(value[i]);
        hash *= 16777619u;
    }
    return hash;
}

String encode(const String& generation, const String& commandId,
              bool executing, Camera::ManualCaptureStatus status,
              const String& captureId) {
    char statusText[4];
    snprintf(statusText, sizeof(statusText), "%u", static_cast<unsigned>(status));
    String body = generation + "\n" + commandId + "\n" +
                  String(executing ? "1" : "0") + "\n" +
                  String(statusText) + "\n" + captureId;
    char prefix[9];
    snprintf(prefix, sizeof(prefix), "%08lx", (unsigned long)checksum(body));
    return String(prefix) + "\n" + body;
}

bool field(const String& value, size_t& offset, String& out) {
#ifdef NG_HOST_BUILD
    const size_t end = value.find('\n', offset);
    if (end == String::npos) return false;
    out = value.substr(offset, end - offset);
#else
    const int found = value.indexOf('\n', offset);
    if (found < 0) return false;
    const size_t end = static_cast<size_t>(found);
    out = value.substring(offset, end);
#endif
    offset = end + 1;
    return true;
}

String tail(const String& value, size_t offset) {
#ifdef NG_HOST_BUILD
    return value.substr(offset);
#else
    return value.substring(offset);
#endif
}

bool writeRecord(const String& value) {
    Preferences prefs;
    if (!prefs.begin(NS, false)) return false;
    const size_t written = prefs.putString(KEY, value);
    prefs.end();
    if (written != value.length()) return false;

    if (!prefs.begin(NS, true)) return false;
    const String readback = prefs.getString(KEY, "");
    prefs.end();
    return readback == value;
}
}  // namespace

bool Camera::ManualCaptureJournal::begin(
    const String& generation, const String& commandId) {
    if (generation.length() == 0 || commandId.length() == 0) return false;
    return writeRecord(encode(
        generation, commandId, true, ManualCaptureStatus::CaptureFailed, ""));
}

bool Camera::ManualCaptureJournal::finish(
    const String& generation, const String& commandId,
    const ManualCaptureResult& result) {
    if (generation.length() == 0 || commandId.length() == 0) return false;
    return writeRecord(encode(
        generation, commandId, false, result.status, result.event.captureId));
}

bool Camera::ManualCaptureJournal::load(
    const String& generation, const String& commandId,
    ManualCaptureRecord& out) {
    Preferences prefs;
    if (!prefs.begin(NS, true)) return false;
    const String value = prefs.getString(KEY, "");
    prefs.end();
    if (value.length() == 0) return false;

    size_t offset = 0;
    String storedChecksum, storedGeneration, storedCommand, executing, status;
    if (!field(value, offset, storedChecksum) ||
        !field(value, offset, storedGeneration) ||
        !field(value, offset, storedCommand) ||
        !field(value, offset, executing) ||
        !field(value, offset, status)) return false;
    const String body = tail(value, storedChecksum.length() + 1);
    char expected[9];
    snprintf(expected, sizeof(expected), "%08lx", (unsigned long)checksum(body));
    if (storedChecksum != expected || storedGeneration != generation ||
        storedCommand != commandId) return false;

    const int rawStatus = atoi(status.c_str());
    if (rawStatus < static_cast<int>(ManualCaptureStatus::Captured) ||
        rawStatus > static_cast<int>(ManualCaptureStatus::InvalidCommand)) return false;
    out.status = static_cast<ManualCaptureStatus>(rawStatus);
    out.captureId = tail(value, offset);
    out.executing = executing == "1";
    return executing == "0" || executing == "1";
}
