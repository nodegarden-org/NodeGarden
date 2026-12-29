#!/usr/bin/env python3
"""The configuration transition barrier (issue #48, R4 F2) and full-length
generation validation of incoming commands (R4 F5), through the PRODUCTION
configuration path.

The real config_handler.cpp (whole: handleMessage's command routing, the
config validation and commit, its ACKs and the camera_capture branch), the
real ConfigStore (A/B slots, CRC, over test/shim/Preferences.h), the real
ConfigValidate and BoardProfile, and the main.cpp / camera_runtime.cpp /
scheduler.cpp code extracted verbatim by test/registration_identity_extract.py
(applyStoredConfig, appReady, helloEvidence, publishRuntimeStatus, the
stored-config load block, the camera runtime) run in one process over the
REAL ConfigIdentity, camera config parsing, CameraService (fake camera
driver), manual capture journal, camera event builder, ProvisionedStatus and
V1 hello encoder, and (R4c) the real calibration_handler.cpp and
calibration_store.cpp with the scheduler's calibration state over its
production driver selection. Stubbed: the broker (publications are
recorded), Wi-Fi, the clock, OTA platform evidence and the sensor driver
classes. ConfigStore runs over test/shim/Preferences.h, whose fault knobs
(Preferences::hostFault) fail a slot or active_slot write.

Scenario (test/config_transition_driver.cpp): initial provisioning under G1
on the unprovisioned topic, then the Hub's G2 configuration on the
provisioned topic (commit, ACK applied restart=true, restart pending), then
the MQTT flush window before the restart: stale G1 and premature G2 camera
commands, hello, health observation, runtime_status, appReady, the load
block and the OTA authority hold; then the reboot under G2. Also: a late
initial-topic configuration after the boot applied one; F5 command and
commit validation; the validator's view of camera:null without a sensor.
R4c: commit durability under slot / active_slot write faults (F2.3),
calibration in the restart flush window (F2.4), explicit null and
JSON-unsafe generations in ACKs (F5), a validated generic_i2c device
without a runtime entry (F3).

    test/config_transition_extract.py <work dir> <ArduinoJson src dir>
        [--tree <firmware dir>]

Exit status: 0 all checks passed, 1 a check failed, 2 extraction/build error.
"""

import argparse
import os
import pathlib
import re
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
FW = HERE.parent
sys.path.insert(0, str(HERE))
import registration_identity_extract as R  # noqa: E402

# The extracted unit's ConfigHandler / ConfigStore stand-ins are replaced by
# forwards to the real ones (linked from the tree).
REAL_FORWARDS = '''namespace XConfigHandler { bool isProvisioned() { return ConfigHandler::isProvisioned(); } }
namespace XConfigStore {
bool load(String& j, uint32_t& v) { return ConfigStore::load(j, v); }
}  // namespace XConfigStore
'''


def unit(tree: pathlib.Path) -> str:
    code = R.extract(tree)
    i = code.index("static bool g_provisioned = false;")
    j = code.index("// ── scheduler.cpp", i)
    code = code[:i] + REAL_FORWARDS + code[j:]
    code = code.replace("  g_provisioned = false;\n", "")
    code = code.replace("void xProvision(bool p) { g_provisioned = p; }\n", "")
    i = code.index("void xStore(")
    code = code[:i] + code[code.index("void xLoop()", i):]
    return '#include "config/config_handler.h"\n#include "config/config_store.h"\n' + code


def handler(tree: pathlib.Path) -> str:
    """config_handler.cpp, whole, with the broker and hardware_info as stand-ins."""
    h = (tree / "src/config/config_handler.cpp").read_text()
    h = h.replace('#include "net/mqtt_client.h"', '''namespace XMqtt {
bool publish(const String&, const String&);
bool publishRetained(const String&, const String&);
bool subscribe(const String&, int);
}  // namespace XMqtt
namespace XMqtt { inline void unsubscribe(const String&) {} }''')
    h = h.replace('#include "hardware/hardware_info.h"', "namespace XHardwareInfo { String topic(); }")
    h = re.sub(r"\bNgMqtt::", "XMqtt::", h)
    h = re.sub(r"\bHardwareInfo::", "XHardwareInfo::", h)
    # The shim's String is std::string.
    h = h.replace(".isEmpty()", ".empty()").replace("topic.equals(provCmd())", "topic == provCmd()")
    h = h.replace("String(version)", "std::to_string(version)")
    return h


def calibration(tree: pathlib.Path) -> str:
    """calibration_handler.cpp and calibration_store.cpp, whole (R4c F2.4):
    the broker and the clock as the extracted unit's stand-ins; the scheduler's
    calibration state is the extracted scheduler.cpp's (over its production
    driver selection)."""
    h = (tree / "src/config/calibration_handler.cpp").read_text()
    h = h.replace('#include "net/mqtt_client.h"',
                  "namespace XMqtt {\nbool publish(const String&, const String&);\n}  // namespace XMqtt")
    h = re.sub(r"\bNgMqtt::", "XMqtt::", h)
    s = (tree / "src/config/calibration_store.cpp").read_text()
    s = s.replace('#include "runtime/time_sync.h"',
                  "namespace XTimeSync {\nbool synced();\nuint32_t nowEpoch();\n}  // namespace XTimeSync")
    s = re.sub(r"\bTimeSync::", "XTimeSync::", s)
    # Both define an anonymous-namespace Entry-free state; one unit each.
    return (h + "\n").replace(".isEmpty()", ".empty()"), s.replace(".isEmpty()", ".empty()")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("work")
    ap.add_argument("ajson")
    ap.add_argument("--tree", default=str(FW))
    a = ap.parse_args()
    work, tree = pathlib.Path(a.work), pathlib.Path(a.tree).resolve()
    work.mkdir(parents=True, exist_ok=True)
    try:
        (work / "transition_unit.cpp").write_text(unit(tree))
        (work / "transition_handler.cpp").write_text(handler(tree))
        cal, store = calibration(tree)
        (work / "transition_calibration.cpp").write_text(cal)
        (work / "transition_calibration_store.cpp").write_text(store)
    except ValueError as e:
        print(f"extraction failed: {e}")
        return 2
    sources = [str(work / "transition_unit.cpp"), str(work / "transition_handler.cpp"),
               str(work / "transition_calibration.cpp"), str(work / "transition_calibration_store.cpp"),
               *[str(tree / s) for s in ("src/config/config_store.cpp", "src/config/config_validate.cpp",
                                         "src/ota/legacy_ota.cpp", "src/core/board_profile.cpp")],
               *R.config_sources(tree), *[str(tree / s) for s in R.HELLO_SOURCES]]
    exe = work / "config_transition"
    barrier = "void supersede();" in (tree / "src/config/config_identity.h").read_text()
    cc = ["g++", "-std=c++17", *os.environ.get("NG_HOST_CXXFLAGS", "").split(), *([] if barrier else ["-DCT_NO_BARRIER"]), "-Wall", "-Wno-unused-function", "-include", "vector",
          "-I", str(FW / "test/shim"), "-I", str(FW / "test"), "-I", str(tree / "include"), "-I", str(tree / "src"),
          "-isystem", a.ajson, str(FW / "test/config_transition_driver.cpp"), *sources, "-o", str(exe)]
    b = subprocess.run(cc, capture_output=True, text=True)
    if b.returncode != 0:
        print(b.stderr[-4000:])
        return 2
    r = subprocess.run([str(exe)], capture_output=True, text=True)
    sys.stdout.write(r.stdout)
    return r.returncode


if __name__ == "__main__":
    sys.exit(main())
