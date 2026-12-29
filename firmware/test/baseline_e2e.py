#!/usr/bin/env python3
"""Integrated USB baseline (issue #48, R3; R4 F4 / F7): the USB otadata image
x the registration-identity handling x the camera configuration, from the
first power-up through the ordinary onboarding to an OTA-eligible node,
against the PRODUCTION Hub.

    $HUB_PYTHON test/baseline_e2e.py <work dir> <ArduinoJson src> <espMqttClient src>
        [--baseline-tree <firmware dir of 8f2bdf1>] [--r4a-tree <R4a firmware dir>] [--only-safety]

Node side: test/admission_e2e_node.cpp in its Post-Boot form (real
mqtt_client.cpp session control plane and OTA core, real executor adapter
and trial controls over the IDF shim's persistent device), built with
NG_E2E_CFG_PIPELINE: the tree's PRODUCTION ConfigHandler (whole), ConfigStore,
ConfigValidate and BoardProfile, and main.cpp's load block, helloEvidence(),
appReady(), onMqttConnected() and publishRuntimeStatus() extracted verbatim
(test/config_transition_extract.py) over its real camera config and
CameraService, run in main.cpp's loop order and connected to the node's MQTT
client. At first power-up the shim's flash holds what the USB install wrote:

    otadata     NG_E2E_USB_OTADATA, then the pinned bootloader model
                (IdfShim::bootloaderBoot) runs over it:
                  undefined  the shipped boot_app0.bin (hub/tests/fixtures/otadata/)
                  erased     the corrected bundle's ota_data_initial.bin
    ota_0       NG_E2E_SOURCE_IMAGE: a SOURCE application (0.2.2, its own
                NGFWID2 record and length), distinct from the SUCCESSOR the
                Hub's firmware store holds (R4 F4). The node MEASURES its
                running identity from those flash bytes (OtaImage::measure,
                as ota_evidence_esp.cpp does); nothing is a fixed stand-in.

Hub side: the admission / execution E2E Hub (SQLite migrated to head,
DiscoveryHandler, SessionHandler with the automatic baseline, AckHandler ->
AdmissionService, DeliveryEngine), RuntimeStatusHandler, the onboarding API
(patch_node, push_config) and operations.assess_node for OTA eligibility,
behind the TEST gate accepting only `test_fake`.

Lifecycle per row (R4 F7), every message over the node's MQTT client:
  1. first power-up: unprovisioned subscription, hardware_info -> discovery,
     unprovisioned hello;
  2. onboarding through the production API: garden assignment, then
     push_config with a production-valid configuration (a supported
     ds18b20 sensor; camera:null or a camera block). The DeliveryEngine
     sends the config command; the node validates (ConfigValidate), commits
     (ConfigStore), ACKs on the unprovisioned status topic; AckHandler
     confirms it (no SQL marks anything in sync); the node provisions in place;
  3. on that ORIGINAL connection (same conn_seq, no reboot): the next hello
     the node's own scheduler sends carries cfg; the Hub's automatic
     baseline binds the measured running identity; journal idle;
  4. reconnect (same boot, new connection), then
  5. cold boot (new process from the persisted ConfigStore and device).

Simulated boundaries, named: the broker (messages are handed across by
pump()), hardware_info's body (reduced hardware facts, NG_E2E_HARDWARE_JSON),
the sensor drivers (no measurement is read, so node_runtime_state's
power_policy, which only measurement ingestion writes, is set by this
harness before the eligibility assessment), the bootloader (IdfShim model),
the clock, and the TEST executor gate. Without --baseline-tree only the
corrected tree runs (CI). This is a host simulation: it does not qualify
hardware.

R4c, the configuration barrier at the OTA safety boundary (every tree; with
--r4a-tree the reviewed R4a tree too, where the defects must reproduce;
--only-safety runs these alone). The node's OTA owner (mqtt_client.cpp),
Core and main.cpp's restart condition (extracted verbatim) are the tree's
own:
  F2.1  the automatic baseline's association, a live reconfiguration
        (superseded, restart pending), then a grant contradicting the
        association (regression and conflict): T16 must record the fence and
        it must survive the restart. Simulated: the contradicting grant is
        the Hub's stored grant rewritten in SQL (a Hub restored from another
        backup; for the regression the registration's generation number is
        set to 2 in SQL after discovery), published by the production
        SessionHandler.publish_live_grant;
  F2.2  the successor installed and booted pending (TRIAL, grants withheld)
        with an unbootable alternate, then a configuration: no restart while
        pending; at the deadline the Core HOLDs; once the alternate boots
        again T10 rolls back and the Core restarts; the source then runs the
        committed configuration. Simulated: the configuration is published
        by the DeliveryEngine's own _deliver_one past its OTA hold (a
        publication already in flight); the alternate's bootability is the
        shim's unbootable_0.

Exit status: 0 every row as expected, 1 a check failed, 2 build error.
"""

from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
from types import SimpleNamespace

HERE = pathlib.Path(__file__).resolve().parent
FW = HERE.parent
REPO = FW.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(FW / "scripts"))
import admission_e2e as A  # noqa: E402
import config_transition_extract as T  # noqa: E402
import execution_e2e as X  # noqa: E402
import fwimage  # noqa: E402
import post_boot_e2e as P  # noqa: E402
import registration_identity_extract as R  # noqa: E402
from admission_e2e import HELLO, NODE, check, pump  # noqa: E402

SEEDS = {
    "undefined": REPO / "hub/tests/fixtures/otadata/boot_app0-seq1-undefined.bin",
    "erased": REPO / "hub/firmware_targets/esp32/ota_data_initial.bin",
}
CAMERA = {"camnull": None, "camconf": {"snapshot_interval": 900, "snapshot_resolution": "svga"}}
# A supported sensor per board, as the Hub's validator and pin map accept it:
# a 1-Wire ds18b20 on the DevKit; on the ESP32-CAM every free GPIO is the
# camera's, microSD's, I2C's or PSRAM's, so an I2C bh1750 on the shared bus.
SENSORS = {
    False: ({"soil": {"type": "ds18b20", "pin": 13}}, {"soil": 60}),
    True: ({"light": {"type": "bh1750", "pin": None}}, {"light": 60}),
}

# R4 F4: the source application installed over USB and the successor the
# Hub's store holds are different images (version, build, length, digest).
SOURCE_VERSION, SOURCE_BUILD = "0.2.2", "a1b2c3d"
SOURCE = A.candidate(
    f"NGFWID2|{SOURCE_VERSION}|{SOURCE_BUILD}|target=esp32|session=1|ota=1|jr=1|jw=1|dv=1|", seg1_len=7000)
SUCCESSOR = X.candidate()


def identity(image: bytes) -> tuple[str, int]:
    """H(R) and L of an image as fwimage (the exporter's rules) reads it."""
    length = fwimage.inspect_app_image(image)["image_length"]
    return hashlib.sha256(image[:length]).hexdigest(), length


def identity_matches(run: dict, image: bytes) -> bool:
    """The reported running identity is exactly the installed image's."""
    sha, length = identity(image)
    return run.get("app_sha256") == sha and run.get("image_len") == length


HARDWARE = {
    False: {"board_profile_id": "bp_devkit30", "chip_model": "ESP32-D0WD-V3", "psram_size": 0,
            "flash_size": 4194304, "camera_module": False, "microsd": False},
    True: {"board_profile_id": "bp_esp32cam", "chip_model": "ESP32-D0WD-V3", "psram_size": 4194304,
           "flash_size": 4194304, "camera_module": True, "microsd": False},
}

HELLO_SRC = ["src/ota/ota_hello.cpp", "src/ota/journal_state.cpp", "src/ota/journal_write.cpp",
             "src/ota/journal_select.cpp", "src/ota/journal_record.cpp"]
CORE_SRC = ["src/ota/ota_core.cpp", "src/ota/journal_txn.cpp", "src/ota/journal_persist.cpp",
            "src/ota/journal_build.cpp", "src/ota/journal_authorize.cpp", "src/ota/ota_exec.cpp",
            "src/ota/candidate_image.cpp", "src/ota/ota_switch.cpp", "src/ota/post_boot.cpp",
            "src/ota/restart_budget.cpp"]

# The extracted unit's broker and hardware_info stand-ins, rewired to this
# node's MQTT client (publications still recorded for xPubs()).
BROKER = '''#include "net/mqtt_client.h"
#include <cstdlib>
namespace XMqtt {
bool connected() { return NgMqtt::connected(); }
bool publish(const String& t, const String& p) { g_pubs.push_back({t, p}); return NgMqtt::publish(t, p); }
bool publishRetained(const String& t, const String& p) {
  g_pubs.push_back({t, p});
  return NgMqtt::publishRetained(t, p);
}
bool subscribe(const String& t, int q) { return NgMqtt::subscribe(t, static_cast<uint8_t>(q)); }
}  // namespace XMqtt
'''


def pipeline_unit(tree: pathlib.Path) -> str:
    code = T.unit(tree)
    barrier = "void supersede();" in (tree / "src/config/config_identity.h").read_text() \
        if (tree / "src/config/config_identity.h").exists() else False
    code += ("bool xSuperseded() { return ConfigIdentity::superseded(); }\n" if barrier
             else "bool xSuperseded() { return false; }  // this tree has no R4 F2 barrier\n")
    stand_in = re.search(r"namespace XMqtt \{\nbool connected\(\).*?\n\}  // namespace \w+\n", code, re.S)
    if stand_in is None:
        raise RuntimeError("the extracted unit has no broker stand-in")
    code = code[:stand_in.start()] + BROKER + code[stand_in.end():]
    code = code.replace('String buildJson() { return "{}"; }',
                        'String buildJson() { const char* h = std::getenv("NG_E2E_HARDWARE_JSON"); '
                        'return h ? String(h) : String("{}"); }')
    # main.cpp's connected restart condition, verbatim (R4c F2.2), against
    # the real ConfigHandler and the node's real MQTT client.
    return code + f"bool xRestartAfterFlush() {{ return {restart_condition(tree)}; }}\n"


def restart_condition(tree: pathlib.Path) -> str:
    """loop()'s `if (...)` that flushes MQTT and restarts when connected."""
    m = (tree / "src/main.cpp").read_text()
    log = m.find('LOG_W("%s: flushing MQTT then restarting"')
    if log < 0:
        raise RuntimeError("main.cpp has no connected restart condition")
    start = m.rindex("if (", 0, log) + len("if (")
    return " ".join(m[start:m.rindex(") {", start, log)].split())


def handler_unit(tree: pathlib.Path) -> str:
    """config_handler.cpp, whole and on the real client: only the shim's
    String (std::string) spellings change."""
    h = (tree / "src/config/config_handler.cpp").read_text()
    h = h.replace(".isEmpty()", ".empty()").replace("topic.equals(provCmd())", "topic == provCmd()")
    return h.replace("String(version)", "std::to_string(version)")


def build(tree: pathlib.Path, work: pathlib.Path, ajson: str, emc: str) -> pathlib.Path:
    """The E2E node with the tree's configuration lifecycle (scripts/ci's
    admission_e2e_node line, plus NG_E2E_CFG_PIPELINE and the objects)."""
    work.mkdir(parents=True, exist_ok=True)
    unit = work / "pipeline.cpp"
    unit.write_text(pipeline_unit(tree))
    handler = work / "config_handler_e2e.cpp"
    handler.write_text(handler_unit(tree))
    objects = []
    srcs = [str(unit), str(handler)] + R.config_sources(tree) + [
        str(tree / s) for s in ("src/config/config_store.cpp", "src/config/config_validate.cpp",
                                "src/ota/legacy_ota.cpp", "src/core/board_profile.cpp")]
    for i, src in enumerate(srcs):
        obj = work / f"pipeline{i}.o"
        cc = ["g++", "-std=c++17", "-w", "-include", "vector", "-I", str(FW / "test/pinned_mqtt"),
              "-I", str(FW / "test/shim"), "-I", str(FW / "test"), "-I", str(tree / "include"), "-I", str(tree / "src"),
              "-isystem", ajson, "-isystem", emc, "-c", src, "-o", str(obj)]
        b = subprocess.run(cc, capture_output=True, text=True)
        if b.returncode != 0:
            raise RuntimeError(f"{src}:\n{b.stderr[-3000:]}")
        objects.append(str(obj))
    session = (["src/net/wifi_manager.cpp", "src/ota/ota_session.cpp", "src/ota/ota_session_link.cpp"]
               + HELLO_SRC + CORE_SRC
               + ["src/net/mqtt_reassembly.cpp", "src/ota/ota_inbound.cpp", "src/ota/protocol_v1.cpp",
                  "src/ota/canonical_json.cpp", "src/ota/sha256.cpp", f"{emc}/MqttClient.cpp", f"{emc}/TypeDefs.cpp"]
               + sorted(glob.glob(f"{emc}/Packets/*.cpp")) + [f"{emc}/Transport/ClientPosixIPAddress.cpp"])
    exe = work / "node"
    # The tree's own OTA owner and Core (src/), the harness from this test
    # directory: a reproduction against an earlier tree runs that tree's
    # mqtt_client.cpp (R4c F2.1) and main.cpp's restart condition (F2.2).
    hold = "authority_hold" in (tree / "src/net/mqtt_client.h").read_text()
    session = [s if s.startswith(emc) else str(tree / s) for s in session]
    cc = (["g++", "-std=c++17", "-Wall", "-Wextra", "-DNG_OTA_TEST_EXECUTOR", "-DNG_OTA_EXECUTOR_ESP",
           "-DNG_OTA_DEFERRED_VALIDATION", "-DNG_E2E_CFG_PIPELINE", *([] if hold else ["-DNG_E2E_NO_AUTHORITY_HOLD"]),
           "-I", str(FW / "test/pinned_mqtt"), "-I", str(FW / "test/shim"),
           "-I", str(FW / "test/idf_shim"), "-I", str(tree / "include"), "-I", str(tree / "src"),
           "-isystem", ajson, "-isystem", emc, str(FW / "test/admission_e2e_node.cpp")] + session
          + [str(tree / s) for s in ("src/ota/image_identity.cpp", "src/ota/http_get.cpp",
                                     "src/ota/ota_exec_esp.cpp", "src/ota/ota_boot_esp.cpp")]
          + [str(FW / "test/idf_shim/idf_shim.cpp")] + objects + ["-o", str(exe)])
    b = subprocess.run(cc, cwd=FW, capture_output=True, text=True)
    if b.returncode != 0:
        raise RuntimeError(b.stderr[-4000:])
    return exe


class Node(P.Node):
    def __init__(self, binary, store, seed, artifact, device, env) -> None:
        self.p = subprocess.Popen([str(binary), store, str(seed), artifact, device], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1,
                                  env={**os.environ, **env})
        self.now_ms = 0
        self.info = {}

    def cmd(self, line: str):
        self.p.stdin.write(line + "\n")
        self.p.stdin.flush()
        pubs = []
        while True:
            out = self.p.stdout.readline()
            if not out:
                raise RuntimeError("node exited")
            out = out.rstrip("\n")
            if out == "END":
                return pubs
            if out.startswith("PUB "):
                _, topic, payload = out.split(" ", 2)
                pubs.append((topic, payload))
            elif out.startswith("CLOCK "):
                self.now_ms = int(out.split()[1])
            elif out.split(" ", 1)[0] in ("JOURNAL", "STATE", "BOOT", "EXEC", "FENCE", "SUBS"):
                self.info[out.split()[0]] = out.split()[1:]
            elif out.startswith("ERROR"):
                raise RuntimeError(out)

    def conn_seq(self) -> int:
        self.cmd("state")
        return int(self.info["STATE"][1])

    def subs(self) -> list[str]:
        """The broker's subscriptions of the node's current connection."""
        self.cmd("filters")
        return self.info["SUBS"]

    def fence(self) -> tuple[int, int]:
        """(RAM fence verdict, the association record's durable fence flags; -1: no record)."""
        self.cmd("fence")
        return int(self.info["FENCE"][0]), int(self.info["FENCE"][1])


class Hub(P.Hub):
    """The E2E Hub, with the production routes this lifecycle uses
    (ingestion/router.py): discovery, onboarding / provisioned ACKs and
    runtime_status, beside the session and OTA status routes."""

    def __init__(self, node, workdir: str, image: bytes) -> None:
        super().__init__(node, workdir, image)
        from nodegarden.ingestion.runtime_status_handler import RuntimeStatusHandler
        self.runtime = RuntimeStatusHandler(self.db)
        self.received: list[str] = []

    def receive(self, topic: str, payload: str) -> None:
        self.received.append(topic)
        msg = A.Msg(topic, payload.encode())
        if topic == f"nodegarden/unprovisioned/{NODE}/hardware_info":
            if payload:  # the retained clear after provisioning is not a discovery
                self.discovery.handle_message(None, None, msg)
        elif topic == f"nodegarden/unprovisioned/{NODE}/status":
            self.acks.handle_message(None, None, msg)
        elif topic.endswith("/runtime_status"):
            self.runtime.handle_message(None, None, msg)
        else:
            super().receive(topic, payload)

    def reconfigure(self, camera, factor: int = 2) -> dict:
        """A later configuration change through the production API (a live
        reconfiguration: the node commits, ACKs restart=true, restarts)."""
        from nodegarden.onboarding.api import ConfigBody, push_config
        devices, intervals = SENSORS[camera is not None]
        body = ConfigBody(power_policy="wired", devices=devices,
                          intervals={k: v * factor for k, v in intervals.items()}, camera=camera)
        return json.loads(push_config(NODE, body, self.db).body)

    def retry(self) -> dict:
        """The operator's retry of the latest configuration command through
        the production API (POST /commands/{id}/retry: the same version)."""
        from nodegarden.api.commands import retry_command
        cid = self.one("SELECT command_id FROM node_commands WHERE node_id = ? AND cmd_type = 'config' "
                       "ORDER BY rowid DESC LIMIT 1", NODE)[0]
        return retry_command(NODE, cid, self.db)

    def onboard(self, camera) -> dict:
        """The operator's onboarding through the production API."""
        from nodegarden.api.nodes import PatchNodeRequest, patch_node
        from nodegarden.onboarding.api import ConfigBody, push_config
        conn = self.db.get_connection()
        stamp = "2026-11-13T08:00:00Z"
        conn.execute("INSERT OR IGNORE INTO gardens (garden_id, name, display_order, created_at, "
                     "updated_at) VALUES ('g1', 'Garden', 0, ?, ?)", (stamp, stamp))
        request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(ota_sessions=self.sessions)))
        patch_node(NODE, PatchNodeRequest(garden_id="g1"), request, self.db)
        devices, intervals = SENSORS[camera is not None]
        body = ConfigBody(power_policy="wired", devices=devices, intervals=intervals, camera=camera)
        resp = push_config(NODE, body, self.db)
        return json.loads(resp.body)

    def config_state(self):
        return self.one("SELECT sync_status, desired_config_version, last_applied_config_version, "
                        "confirmation_source FROM node_config_state WHERE node_id = ?", NODE)


def snapshot(hub) -> dict | None:
    live = hub.one("SELECT snapshot_json FROM node_sessions WHERE state = 'live'")
    return json.loads(live[0]) if live else None


def phase(hub, node) -> dict:
    snap = snapshot(hub)
    auth = hub.one("SELECT grant_body_json, fence FROM ota_node_authority WHERE node_id = ?", NODE)
    gen = hub.generation()
    ordinal = hub.one("SELECT generation_number FROM node_lifecycle_history WHERE generation_id = ?", gen)
    rows = hub.db.get_connection().execute(
        "SELECT expect_app_sha256, expect_image_len, expect_slot, node_generation, generation_ordinal "
        "FROM ota_baselines ORDER BY decided_at").fetchall()
    return {
        "session": snap is not None,
        "cfg": snap.get("cfg") if snap else None,
        "provisioned": snap.get("provisioned") if snap else None,
        "running": snap.get("running") if snap else None,
        "assoc": snap.get("assoc") if snap else None,
        "baselines": [tuple(r) for r in rows],
        "journal": node.journal()[0],
        "node_state": node.state(),
        "conn_seq": node.conn_seq(),
        "grant": json.loads(auth[0]) if auth and auth[0] else None,
        "fence": auth[1] if auth else None,
        "generation": gen,
        "ordinal": ordinal[0] if ordinal else None,
    }


def settle(node, hub, seen, until, limit_ms: int = 330000, step_ms: int = 15000) -> int:
    """Advance the node's clock in steps (its own hello scheduler decides
    when to send) until `until()` holds or limit_ms passed. Returns the ms."""
    waited = 0
    while not until() and waited < limit_ms:
        pump(node, hub, node.cmd(f"advance {step_ms}"), seen=seen)
        waited += step_ms
    return waited


def observe(binary, seed: str, camera: str, wd: str, source: bytes | None = SOURCE,
            transition: bool = True) -> dict:
    """One device from the USB install through onboarding, the original
    connection, a reconnect and a cold boot."""
    from nodegarden.ota import operations
    hub = Hub(SimpleNamespace(now_ms=0), wd, SUCCESSOR)
    art, store, device, src = (os.path.join(wd, n) for n in ("artifact.bin", "nvs.txt", "device.bin", "source.bin"))
    with open(art, "wb") as f:
        f.write(hub.served())
    with open(src, "wb") as f:
        f.write(source or b"")
    cam_board = CAMERA[camera] is not None
    env = {"NG_E2E_USB_OTADATA": str(SEEDS[seed]),
           "NG_E2E_HARDWARE_JSON": json.dumps(HARDWARE[cam_board], separators=(",", ":"))}
    if source is not None:
        env["NG_E2E_SOURCE_IMAGE"] = src  # else: the pre-R4 fixture (negative control)
    if cam_board:
        env["NG_E2E_CAMERA_BOARD"] = "1"
    out: dict = {"seen": []}
    seen = out["seen"]

    # 1. first power-up, unprovisioned
    node = Node(binary, store, 1, art, device, env)
    hub.node = node
    b = node.boot_info()
    out["otadata_after_first_boot"] = (b["seq0"], b["state0"])
    pump(node, hub, node.cmd("establish"), seen=seen)
    out["discovered"] = hub.one("SELECT provisioning_state FROM nodes WHERE node_id = ?", NODE)
    out["unprov_hello"] = sum(1 for s, t, _ in seen if s == "node" and t == HELLO)

    # 2. onboarding through the production API and the node's MQTT path
    out["push"] = hub.onboard(CAMERA[camera])
    hub.deliver()
    pump(node, hub, [], seen=seen)
    out["config_state"] = hub.config_state()
    out["provisioning_state"] = hub.one("SELECT provisioning_state FROM nodes WHERE node_id = ?", NODE)[0]
    acks = [json.loads(p) for s, t, p in seen
            if s == "node" and t == f"nodegarden/unprovisioned/{NODE}/status"]
    out["ack"] = acks[-1] if acks else None
    conn0 = node.conn_seq()

    # 3. the original connection: the node's next hello carries cfg
    out["waited_ms"] = settle(node, hub, seen, lambda: bool(phase(hub, node)["baselines"]))
    out["initial"] = phase(hub, node)
    out["initial"]["same_connection"] = out["initial"]["conn_seq"] == conn0
    out["runtime_status_accepted"] = bool(hub.one(
        "SELECT runtime_status_observed_at FROM node_runtime_state WHERE node_id = ?", NODE)[0])
    out["runtime_status_sent"] = any(t.endswith("/runtime_status") for s, t, _ in seen if s == "node")

    # 4. reconnect: same boot, new connection
    node.cmd("mqtt_drop")
    pump(node, hub, node.cmd("establish"), seen=seen)
    settle(node, hub, seen, lambda: phase(hub, node)["node_state"] == "granted", limit_ms=60000)
    out["reconnect"] = phase(hub, node)
    hub.base_ms += node.now_ms
    node.close()

    # 5. cold boot from the persisted ConfigStore and device
    node = Node(binary, store, 2, art, device, env)
    hub.node = node
    pump(node, hub, node.cmd("establish"), seen=seen)
    settle(node, hub, seen, lambda: phase(hub, node)["node_state"] == "granted", limit_ms=60000)
    out["cold_boot"] = phase(hub, node)

    # Eligibility. Simulated boundary: power_policy, which only measurement
    # ingestion records (no sensor is read here).
    hub.db.get_connection().execute(
        "UPDATE node_runtime_state SET power_policy = 'wired' WHERE node_id = ?", (NODE,))
    a = operations.assess_node(hub.db.get_connection(), NODE, gate=hub.gate, now=hub.now())
    out["eligible"], out["reasons"] = a["eligibility"]["eligible"], a["eligibility"]["reason_codes"]
    if out["eligible"] and transition:
        out["transition"] = transition_phase(node, hub, camera, binary, store, art, device, env)
        node = out["transition"].pop("node")
    node.close()
    return out


def transition_phase(node, hub, camera, binary, store, art, device, env) -> dict:
    """R4 F2 in the integrated path. A live reconfiguration is committed and
    ACKed (restart pending: the node has not restarted yet); the Hub then
    dispatches an OTA. The superseded runtime must send no hello and write no
    T01 (no admission_request); after the restart the new configuration runs."""
    t: dict = {"seen": []}
    seen = t["seen"]
    t["push"] = hub.reconfigure(CAMERA[camera])
    hub.deliver()
    pump(node, hub, [], seen=seen)
    acks = [json.loads(p) for s, tp, p in seen if s == "node" and tp == A.STATUS]
    t["ack"] = next((a for a in acks if a.get("cmd") == "config"), None)
    before = len(seen)
    created = hub.create()
    t["operation"] = created.operation["operation_id"] if created.operation else None
    hub.deliver()
    sent = hub.take()
    t["ota_delivered"] = [p for tp, p in sent if tp == A.CMD]
    for tp, p in sent:
        seen.append(("hub", tp, p))
        node.cmd(f"deliver {tp} {p}")
    pump(node, hub, node.cmd("iter 2"), seen=seen)
    settle(node, hub, seen, lambda: False, limit_ms=60000)  # 60 s: retries / refreshes would be due
    window = seen[before:]
    t["hellos"] = sum(1 for s, tp, _ in window if s == "node" and tp == HELLO)
    t["admission_requests"] = sum(1 for s, tp, p in window if s == "node" and tp == A.STATUS
                                  and '"admission_request"' in p)
    t["journal"] = node.journal()[0]
    t["admissions"] = hub.one("SELECT COUNT(*) FROM ota_admissions")[0]
    hub.base_ms += node.now_ms
    node.close()
    # The controlled restart: a cold boot under the committed configuration.
    node = Node(binary, store, 3, art, device, env)
    hub.node = node
    pump(node, hub, node.cmd("establish"), seen=seen)
    settle(node, hub, seen, lambda: phase(hub, node)["node_state"] == "granted", limit_ms=60000)
    t["after"] = phase(hub, node)
    hub.node, t["node"] = node, node
    return t


# ── R4c F2.1 / F2.2: the configuration barrier at the OTA safety boundary ──

def onboarded(binary, wd: str, camera: str = "camnull", ordinal: int | None = None):
    """A corrected-seed device through the USB install, production
    onboarding and its automatic baseline on the original connection (as
    observe() steps 1-3), eligible for an OTA. `ordinal`: the Hub's
    generation number for this registration (simulated: set in SQL right
    after discovery, a Hub whose node history is already that long)."""
    c = installed(binary, wd, camera)
    hub = c.hub
    pump(c.node, hub, c.node.cmd("establish"), seen=c.seen)
    if ordinal is not None:
        with hub.db.transaction() as conn:
            conn.execute("UPDATE node_lifecycle_history SET generation_number = ? WHERE node_id = ?",
                         (ordinal, NODE))
    hub.onboard(CAMERA[camera])
    hub.deliver()
    pump(c.node, hub, [], seen=c.seen)
    settle(c.node, hub, c.seen, lambda: bool(phase(hub, c.node)["baselines"]))
    # The precondition of every R4c scenario, asserted (a broken onboarding
    # fails here instead of crashing the scenario).
    c.ok = bool(phase(hub, c.node)["baselines"]) and hub.config_state()[0] == "in_sync"
    hub.db.get_connection().execute(  # simulated boundary, as in observe()
        "UPDATE node_runtime_state SET power_policy = 'wired' WHERE node_id = ?", (NODE,))
    return c


def installed(binary, wd: str, camera: str = "camnull"):
    """A corrected-seed device after the USB install, powered up (not yet
    connected), and its Hub."""
    hub = Hub(SimpleNamespace(now_ms=0), wd, SUCCESSOR)
    c = SimpleNamespace(hub=hub, seen=[], env=None, camera=camera,
                        **{k: os.path.join(wd, n) for k, n in
                           (("art", "artifact.bin"), ("store", "nvs.txt"), ("device", "device.bin"),
                            ("src", "source.bin"))})
    with open(c.art, "wb") as f:
        f.write(hub.served())
    with open(c.src, "wb") as f:
        f.write(SOURCE)
    c.env = {"NG_E2E_USB_OTADATA": str(SEEDS["erased"]), "NG_E2E_SOURCE_IMAGE": c.src,
             "NG_E2E_HARDWARE_JSON": json.dumps(HARDWARE[False], separators=(",", ":"))}
    c.binary, c.boots = binary, 1
    c.node = Node(binary, c.store, c.boots, c.art, c.device, c.env)
    hub.node = c.node
    return c


def reboot(c, establish: bool = True, drop=None) -> list:
    """The restart the loop selected (or a power cycle): a new node process over
    the same ConfigStore, journal and device; the Hub's clock continues."""
    c.hub.base_ms += c.node.now_ms
    c.node.close()
    c.boots += 1
    c.node = Node(c.binary, c.store, c.boots, c.art, c.device, c.env)
    c.hub.node = c.node
    return pump(c.node, c.hub, c.node.cmd("establish"), drop=drop, seen=c.seen) if establish else []


def reconfigure(c, drop=None) -> dict | None:
    """A live reconfiguration through the production API, delivered: the ACK."""
    before = len(c.seen)
    c.hub.reconfigure(CAMERA[c.camera])
    c.hub.deliver()
    pump(c.node, c.hub, c.node.cmd("iter 2"), drop=drop, seen=c.seen)
    acks = [json.loads(p) for s, tp, p in c.seen[before:] if s == "node" and tp == A.STATUS]
    return next((a for a in acks if a.get("cmd") == "config"), None)


def fence_phase(binary, wd: str, kind: str) -> dict:
    """R4c F2.1: a fence for work already in the journal, while a committed
    configuration is pending its restart. The automatic baseline wrote the
    association (T13); the live reconfiguration supersedes the running cfg;
    then the Hub's stored grant contradicts that association. Simulated
    boundary: the contradicting grant is the Hub's own stored grant rewritten
    in SQL (a Hub restored from a divergent / older backup) and published by
    the production SessionHandler.publish_live_grant. T16 must record the
    fence durably; it must survive the restart."""
    c = onboarded(binary, wd, ordinal=2 if kind == "regression" else None)
    o: dict = {"onboarded": c.ok, "assoc": phase(c.hub, c.node)["assoc"]}
    if not c.ok:
        c.node.close()
        return o
    o["ack"] = reconfigure(c)
    o["restart_after_commit"] = c.node.exec()["restart"]
    with c.hub.db.transaction() as conn:
        rev, body = conn.execute("SELECT grant_rev, grant_body_json FROM ota_node_authority WHERE node_id = ?",
                                 (NODE,)).fetchone()
        body = json.loads(body)
        o["grant_before"] = dict(body)
        if kind == "conflict":  # the same ordinal under another generation
            body["node_generation"] = "gen_" + "5d" * 16
        else:  # regression: an ordinal below the association's
            body["generation_ordinal"] = body["generation_ordinal"] - 1
        conn.execute("UPDATE ota_node_authority SET grant_rev = ?, grant_body_json = ? WHERE node_id = ?",
                     (rev + 1, json.dumps(body), NODE))
    o["grant"] = body
    c.hub.sessions.publish_live_grant(NODE)
    sent = c.hub.take()
    o["grant_delivered"] = sum(1 for tp, _ in sent if tp == A.GRANT)
    for tp, p in sent:
        c.seen.append(("hub", tp, p))
        c.node.cmd(f"deliver {tp} {p}")
    pump(c.node, c.hub, c.node.cmd("iter 2"), seen=c.seen)
    o["state"] = c.node.state()
    o["fence"] = c.node.fence()
    o["journal"] = c.node.journal()
    reboot(c, establish=False)
    o["fence_after_reboot"] = c.node.fence()
    o["journal_after_reboot"] = c.node.journal()
    c.node.close()
    return o


def hold_phase(binary, wd: str) -> dict:
    """R4c F2.2: a configuration committed while the installed successor is in
    its TRIAL and the alternate (the source in ota_0) cannot boot, so a
    rollback is unsafe. Grants are withheld from the trial (no T09). The
    configuration's restart must not be taken while the Core supervises the
    pending image: at the deadline the Core HOLDs; once the alternate can boot
    again it rolls back (T10) and restarts itself, and the source then runs
    the newly committed configuration. Simulated: the bootloader and flash
    (test/idf_shim), the alternate's bootability (the shim's unbootable_0)."""
    c = onboarded(binary, wd)
    o: dict = {"onboarded": c.ok}
    if not c.ok:
        c.node.close()
        return o
    X.dispatch(c.node, c.hub)
    X.run(c.node, c.hub)
    o["activation"] = c.node.exec()["activation"]
    reboot(c, establish=False)
    c.node.cmd("shim unbootable_0 1")
    pump(c.node, c.hub, c.node.cmd("establish"), drop=P.no_grants, seen=c.seen)
    o["trial_boot"] = c.node.boot_info()
    o["trial_journal"] = c.node.journal()
    # The Hub's DeliveryEngine holds a configuration while an OTA operation is
    # unresolved; the node must stay safe when one arrives anyway (a
    # publication already in flight, an older Hub). Simulated boundary: the
    # engine's own _deliver_one publishes the queued configuration past that
    # hold.
    before = len(c.seen)
    c.hub.reconfigure(CAMERA[c.camera])
    conn = c.hub.db.get_connection()
    row = conn.execute(
        "SELECT nc.*, n.provisioning_state, COALESCE(nrs.power_policy, 'wired') AS power_policy, "
        "COALESCE(nrs.connectivity_status, 'unknown') AS connectivity_status FROM node_commands nc "
        "JOIN nodes n ON nc.node_id = n.node_id LEFT JOIN node_runtime_state nrs ON nc.node_id = nrs.node_id "
        "WHERE nc.cmd_type = 'config' AND nc.delivery_status = 'pending' ORDER BY nc.created_at DESC").fetchone()
    o["held_by_hub"] = row is not None
    if row is not None:
        c.hub.delivery._deliver_one(conn, row)
    pump(c.node, c.hub, c.node.cmd("iter 2"), drop=P.no_grants, seen=c.seen)
    acks = [json.loads(p) for s, tp, p in c.seen[before:] if s == "node" and tp == A.STATUS]
    o["ack"] = next((a for a in acks if a.get("cmd") == "config"), None)
    o["cfg_version"] = (o["ack"] or {}).get("config_version")
    o["restart_in_trial"] = c.node.exec()["restart"]
    if o["restart_in_trial"]:
        # The tree selected the configuration's restart in the trial: take it,
        # as main.cpp does (esp_restart after the flush).
        reboot(c, establish=False)
        o["after_restart_boot"] = c.node.boot_info()
        o["after_restart_journal"] = c.node.journal()
        c.node.close()
        return o
    for _ in range((Core_deadline_ms() + 5000 - c.node.now_ms) // 5000 + 1):
        pump(c.node, c.hub, c.node.cmd("advance 5000"), drop=P.no_grants, seen=c.seen)
    o["held_boot"] = c.node.boot_info()
    o["held_journal"] = c.node.journal()
    o["held_restart"] = c.node.exec()["restart"]
    for _ in range(12):  # another minute held
        pump(c.node, c.hub, c.node.cmd("advance 5000"), drop=P.no_grants, seen=c.seen)
    o["still_held_restart"] = c.node.exec()["restart"]
    o["still_held_boot"] = c.node.boot_info()
    c.node.cmd("shim unbootable_0 0")  # the alternate can boot again: rollback is safe
    waited = 0
    while c.node.exec()["restart"] == 0 and waited < 600000:
        pump(c.node, c.hub, c.node.cmd("advance 5000"), drop=P.no_grants, seen=c.seen)
        waited += 5000
    o["rollback_after_ms"] = waited
    o["rollback_boot"] = c.node.boot_info()
    o["rollback_restart"] = c.node.exec()["restart"]
    reboot(c)
    settle(c.node, c.hub, c.seen, lambda: phase(c.hub, c.node)["node_state"] == "granted", limit_ms=60000)
    o["after"] = phase(c.hub, c.node)
    o["after_boot"] = c.node.boot_info()
    o["op_state"] = c.hub.one("SELECT state FROM ota_operations ORDER BY created_at DESC LIMIT 1")[0]
    c.node.close()
    return o


# ── R4e: ConfigStore uncertainty at the trial, uncertain first commit ──

def grants_withheld(side, topic, payload) -> bool:
    """The Hub's grants are lost, its challenges arrive: the session promotes,
    the node holds no grant (the grant is then delivered by the row)."""
    return side == "hub" and topic == A.GRANT and json.loads(payload).get("msg") == "grant"


def deliver_config_in_trial(c, drop) -> dict | None:
    """A live reconfiguration published past the DeliveryEngine's OTA hold
    (as hold_phase: a publication already in flight), delivered: the ACK."""
    before = len(c.seen)
    c.hub.reconfigure(CAMERA[c.camera])
    conn = c.hub.db.get_connection()
    row = conn.execute(
        "SELECT nc.*, n.provisioning_state, COALESCE(nrs.power_policy, 'wired') AS power_policy, "
        "COALESCE(nrs.connectivity_status, 'unknown') AS connectivity_status FROM node_commands nc "
        "JOIN nodes n ON nc.node_id = n.node_id LEFT JOIN node_runtime_state nrs ON nc.node_id = nrs.node_id "
        "WHERE nc.cmd_type = 'config' AND nc.delivery_status = 'pending' ORDER BY nc.created_at DESC").fetchone()
    if row is not None:
        c.hub.delivery._deliver_one(conn, row)
    pump(c.node, c.hub, c.node.cmd("iter 2"), drop=drop, seen=c.seen)
    acks = [json.loads(p) for s, tp, p in c.seen[before:] if s == "node" and tp == A.STATUS]
    return next((a for a in acks if a.get("cmd") == "config"), None)


def readback_phase(binary, wd: str, fault: str) -> dict:
    """R4e (Codex R4d): the installed successor booted pending (TRIAL, its
    alternate bootable), the session live and the Hub's genuine active grant
    withheld; then a configuration whose commit cannot be judged:
      readback   active_slot selects the new slot, whose first read-back
                 fails (load() falls back to the previous configuration);
      uncertain  active_slot written, its write reported failed.
    Then the withheld genuine grant arrives. The trial must not confirm (no
    T09) under a configuration the next boot does not apply; at the deadline
    the Core rolls back (T10); the source then runs what the store selected.
    Simulated: the NVS faults (Preferences shim), the bootloader (idf_shim)."""
    c = onboarded(binary, wd)
    o: dict = {"onboarded": c.ok}
    if not c.ok:
        c.node.close()
        return o
    X.dispatch(c.node, c.hub)
    X.run(c.node, c.hub)
    o["activation"] = c.node.exec()["activation"]
    reboot(c, establish=False)
    before = len(c.seen)
    pump(c.node, c.hub, c.node.cmd("establish"), drop=grants_withheld, seen=c.seen)
    grants = [(tp, p) for s, tp, p in c.seen[before:] if s == "hub" and grants_withheld(s, tp, p)
              and json.loads(p).get("registration") == "active"]
    o["trial_boot"], o["trial_journal"] = c.node.boot_info(), c.node.journal()
    o["grant_withheld"] = bool(grants)
    c.node.cmd("cfgreadfault" if fault == "readback" else "cfgfault uncertain")
    o["ack"] = deliver_config_in_trial(c, grants_withheld)
    o["cfg_version"] = c.hub.config_state()[1]
    if grants:  # the genuine grant of this live session, now
        tp, p = grants[-1]
        c.seen.append(("hub", tp, p))
        c.node.cmd(f"deliver {tp} {p}")
        pump(c.node, c.hub, c.node.cmd("iter 4"), drop=grants_withheld, seen=c.seen)
    o["granted_state"] = c.node.state()
    o["granted_boot"], o["granted_journal"] = c.node.boot_info(), c.node.journal()
    o["granted_restart"] = c.node.exec()["restart"]
    waited = 0
    while c.node.exec()["restart"] == 0 and waited < Core_deadline_ms() + 60000:
        pump(c.node, c.hub, c.node.cmd("advance 5000"), drop=grants_withheld, seen=c.seen)
        waited += 5000
    o["deadline_ms"], o["deadline_boot"] = waited, c.node.boot_info()
    o["deadline_restart"] = c.node.exec()["restart"]
    reboot(c)
    settle(c.node, c.hub, c.seen, lambda: phase(c.hub, c.node)["node_state"] == "granted", limit_ms=60000)
    o["after"], o["after_boot"] = phase(c.hub, c.node), c.node.boot_info()
    o["op_state"] = c.hub.one("SELECT state FROM ota_operations ORDER BY created_at DESC LIMIT 1")[0]
    c.node.close()
    return o


# The first configuration's commit (cfgfault on the node's active_slot write):
#   committed       no fault;
#   failed          not written: NotCommitted, the node stays unprovisioned;
#   uncertain_new   written, reported failed: Uncertain, the reboot loads it;
#   uncertain_old   not written, and the pointer cannot be read back: Uncertain,
#                   the reboot finds no configuration (still unprovisioned);
#   uncertain_retry as uncertain_new, and the operator retries before the
#                   rebooted node's first hello (the retry is published to
#                   the unprovisioned topic, which no broker routes any more);
#   uncertain_edit  as uncertain_retry, but the operator changes the
#                   configuration instead (a newer version v2).
INITIAL = {"committed": None, "failed": "failed", "uncertain_new": "uncertain",
           "uncertain_old": "uncertain_old", "uncertain_retry": "uncertain", "uncertain_edit": "uncertain"}


def operator(call) -> dict:
    """An operator action through the production API; a refusal (e.g. 409
    config_pending / already_active: a configuration stuck in flight) is
    recorded as the result instead of raised."""
    from fastapi import HTTPException
    try:
        return call()
    except HTTPException as e:
        return {"error": e.status_code, "detail": e.detail}


def initial_phase(binary, wd: str, kind: str) -> dict:
    """R4e (Codex R4d): ordinary onboarding when the first configuration's
    commit is not definite. Every Hub publication reaches the node only on a
    topic its current connection subscribes to (the broker's routing; the
    harness' g_subActive). Node and Hub must converge (Hub provisioned, in
    sync, the automatic baseline, OTA eligible) without SQL, manual MQTT or a
    reflash, and with no ACK invented; then an ordinary reconfiguration must
    reach the node."""
    from nodegarden.ota import operations
    c = installed(binary, wd)
    hub = c.hub
    routed = lambda side, t, p: side == "hub" and t not in c.node.subs()  # noqa: E731
    state = lambda: hub.one("SELECT provisioning_state FROM nodes WHERE node_id = ?", NODE)[0]  # noqa: E731
    o: dict = {}

    def converge(until, limit_ms: int = 330000) -> int:
        waited = 0
        while not until() and waited < limit_ms:
            hub.deliver()
            pump(c.node, hub, c.node.cmd("advance 15000"), drop=routed, seen=c.seen)
            if c.node.exec()["restart"]:
                reboot(c, drop=routed)
            waited += 15000
        return waited

    pump(c.node, hub, c.node.cmd("establish"), drop=routed, seen=c.seen)
    o["boot1_subs"] = c.node.subs()
    if INITIAL[kind]:
        c.node.cmd(f"cfgfault {INITIAL[kind]}")
    o["push"] = hub.onboard(None)
    hub.deliver()
    before = len(c.seen)
    pump(c.node, hub, [], drop=routed, seen=c.seen)
    acks = [json.loads(p) for s, t, p in c.seen[before:]
            if s == "node" and t == f"nodegarden/unprovisioned/{NODE}/status"]
    o["ack"] = acks[-1] if acks else None
    o["hub_after_ack"] = (tuple(hub.config_state()), state())
    o["restart"] = c.node.exec()["restart"]
    if o["restart"]:
        reboot(c, establish=False)
        if kind in ("uncertain_retry", "uncertain_edit"):
            o["retry"] = operator(hub.retry if kind == "uncertain_retry" else lambda: hub.reconfigure(None))
            hub.deliver()
            out = hub.take()
            c.seen.extend(("hub", t, p) for t, p in out)  # published; no subscriber (not delivered)
            o["retry_topics"] = [t for t, _ in out if t.endswith("/cmd")]
            o["retry_routed"] = [t for t in o["retry_topics"] if t in c.node.subs()]
        pump(c.node, hub, c.node.cmd("establish"), drop=routed, seen=c.seen)
        o["hub_after_hello"] = (tuple(hub.config_state()), state())
    else:
        c.node.cmd("cfgfault none")
    o["boot2_subs"] = c.node.subs()
    converge(lambda: state() == "provisioned", limit_ms=60000)
    o["after_boot"] = phase(hub, c.node)
    o["hub_after_boot"] = (tuple(hub.config_state()), state())
    if state() != "provisioned":
        before = len(c.seen)
        o["retry"] = operator(hub.retry)  # the operator's retry
        hub.deliver()
        pump(c.node, hub, [], drop=routed, seen=c.seen)
        o.setdefault("retry_topics", [t for s, t, _ in c.seen[before:] if s == "hub" and t.endswith("/cmd")])
    def converged() -> bool:  # the Hub provisioned and the node's live hello reports that configuration
        ph = phase(hub, c.node)
        return (state() == "provisioned" and ph["node_state"] == "granted"
                and (ph["cfg"] or {}).get("config_version") == hub.config_state()[2])
    o["waited_ms"] = converge(converged)
    o["final"] = phase(hub, c.node)
    o["cmd_topics"] = [(t, json.loads(p).get("config_version")) for sd, t, p in c.seen
                       if sd == "hub" and t.endswith("/cmd") and json.loads(p).get("cmd") == "config"]
    o["hub_final"] = (tuple(hub.config_state()), state())
    o["commands"] = [tuple(r) for r in hub.db.get_connection().execute(
        "SELECT config_version, delivery_status, ack_status, ack_reason FROM node_commands "
        "WHERE node_id = ? AND cmd_type = 'config' ORDER BY rowid", (NODE,)).fetchall()]
    hub.db.get_connection().execute(  # simulated boundary, as in observe()
        "UPDATE node_runtime_state SET power_policy = 'wired' WHERE node_id = ?", (NODE,))
    a = operations.assess_node(hub.db.get_connection(), NODE, gate=hub.gate, now=hub.now())
    o["eligible"], o["reasons"] = a["eligibility"]["eligible"], a["eligibility"]["reason_codes"]
    # An ordinary reconfiguration afterwards: on a topic the node subscribes to.
    before = len(c.seen)
    o["next"] = operator(lambda: hub.reconfigure(None, factor=3))
    hub.deliver()
    out = [(t, p) for t, p in hub.take()]
    o["next_topics"] = [t for t, _ in out if t.endswith("/cmd")]
    o["next_routed"] = [t for t in o["next_topics"] if t in c.node.subs()]
    for t, p in out:
        c.seen.append(("hub", t, p))
        if t in c.node.subs():
            c.node.cmd(f"deliver {t} {p}")
    pump(c.node, hub, c.node.cmd("iter 2"), drop=routed, seen=c.seen)
    acks = [json.loads(p) for s, t, p in c.seen[before:] if s == "node" and t.endswith("/status")]
    o["next_ack"] = next((a for a in acks if a.get("cmd") == "config"), None)
    c.node.close()
    return o


def Core_deadline_ms() -> int:
    return 300000  # OtaCore::Core::kTrialDeadlineMs


def expect_fence(tree: str, kind: str, o: dict) -> None:
    rid = f"{tree}/F2.1-{kind}"
    check(o["onboarded"], f"{rid}/onboarded", "onboarding reached in_sync and the automatic baseline")
    if not o["onboarded"]:
        return
    check(o["ack"] is not None and o["ack"].get("status") == "applied" and o["ack"].get("restart") is True
          and o["grant_delivered"] == 1, f"{rid}/setup",
          f"reconfiguration committed and ACKed restart=true; the contradicting grant delivered ({o['ack']})")
    flag = 2 if kind == "regression" else 4  # kLifeFenceRegression / kLifeFenceConflict
    durable = o["fence"][1] >= 0 and o["fence"][1] & flag
    after = o["fence_after_reboot"][1] >= 0 and o["fence_after_reboot"][1] & flag
    if tree == "corrected":
        check(bool(durable), f"{rid}/T16",
              f"T16 wrote the {kind} fence under the superseded configuration ({o['fence']}, {o['state']})")
        check(bool(after), f"{rid}/reboot", f"the fence survived the restart ({o['fence_after_reboot']})")
    else:
        check(not durable and not after, f"{rid}/defect",
              f"R4a: the authority hold dropped the {kind} fence (fence {o['fence']}, after reboot "
              f"{o['fence_after_reboot']})")


def expect_hold(tree: str, o: dict) -> None:
    rid = f"{tree}/F2.2"
    check(o["onboarded"], f"{rid}/onboarded", "onboarding reached in_sync and the automatic baseline")
    if not o["onboarded"]:
        return
    tb = o["trial_boot"]
    check(o["activation"] == 1 and tb["running"] == 1 and tb["pending"] == 1 and o["trial_journal"][1] == "5",
          f"{rid}/trial", f"successor installed, booted pending, TRIAL ({tb}, {o['trial_journal']})")
    check(o["ack"] is not None and o["ack"].get("status") == "applied" and o["ack"].get("restart") is True,
          f"{rid}/ack", f"configuration committed during the trial, ACK applied restart=true ({o['ack']})")
    if tree != "corrected":
        ab = o.get("after_restart_boot", {})
        check(o["restart_in_trial"] != 0, f"{rid}/defect",
              f"R4a: the configuration restart was selected in the TRIAL; after it: {ab}, "
              f"journal {o.get('after_restart_journal')}")
        return
    check(o["restart_in_trial"] == 0, f"{rid}/deferred",
          f"no restart selected while the trial is pending (selected {o['restart_in_trial']}; after it: "
          f"{o.get('after_restart_boot')}, journal {o.get('after_restart_journal')})")
    if o["restart_in_trial"] != 0:
        return
    hb = o["held_boot"]
    check(o["held_restart"] == 0 and hb["pending"] == 1 and hb["mark_invalids"] == 0 and hb["mark_valids"] == 0
          and hb["running"] == 1 and o["held_journal"][1] == "5", f"{rid}/hold",
          f"past the deadline: no T09, no T10 (alternate unsafe), no restart: HOLD ({hb}, {o['held_journal']})")
    check(o["still_held_restart"] == 0 and o["still_held_boot"]["pending"] == 1, f"{rid}/held",
          "a minute later: still held, still no restart")
    rb = o["rollback_boot"]
    check(rb["mark_invalids"] == 1 and rb["mark_valids"] == 0 and o["rollback_restart"] != 0, f"{rid}/T10",
          f"alternate bootable again: T10 rollback by the Core, its restart selected after "
          f"{o['rollback_after_ms']} ms ({rb})")
    ab, a = o["after_boot"], o["after"]
    check(ab["running"] == 0 and ab["pending"] == 0 and a["node_state"] == "granted"
          and (a["cfg"] or {}).get("config_version") == o["cfg_version"]
          and identity_matches(a["running"] or {}, SOURCE), f"{rid}/after",
          f"the source runs the configuration committed in the trial ({ab}, cfg {a['cfg']})")
    check(o["op_state"] in ("rolled_back", "failed"), f"{rid}/hub", f"the Hub records the rollback ({o['op_state']})")


def expect_readback(tree: str, fault: str, o: dict) -> None:
    rid = f"{tree}/R4e-{fault}"
    check(o["onboarded"], f"{rid}/onboarded", "onboarding reached in_sync and the automatic baseline")
    if not o["onboarded"]:
        return
    tb = o["trial_boot"]
    check(o["activation"] == 1 and tb["running"] == 1 and tb["pending"] == 1 and o["trial_journal"][1] == "5"
          and o["grant_withheld"], f"{rid}/trial",
          f"successor booted pending, TRIAL, a genuine active grant withheld ({tb}, {o['trial_journal']})")
    ack = o["ack"] or {}
    gb = o["granted_boot"]
    if tree == "r4c" and fault == "readback":
        check(ack.get("reason") == "nvs_write_failed" and gb["mark_valids"] == 1, f"{rid}/defect",
              f"R4c: the read-back failure is judged not committed ({ack.get('reason')}) and the genuine grant "
              f"confirms the trial (T09: {gb})")
        return
    check(ack.get("status") == "rejected" and ack.get("reason") == "nvs_write_uncertain", f"{rid}/ack",
          f"the commit is uncertain, never nvs_write_failed or applied ({ack})")
    check(o["granted_state"] == "granted" and gb["mark_valids"] == 0 and gb["pending"] == 1
          and o["granted_journal"][1] == "5" and o["granted_restart"] == 0, f"{rid}/no_T09",
          f"the genuine grant arrived: no T09, still pending, TRIAL, no restart ({o['granted_state']}, {gb}, "
          f"{o['granted_journal']})")
    db = o["deadline_boot"]
    check(db["mark_valids"] == 0 and db["mark_invalids"] == 1 and o["deadline_restart"] != 0, f"{rid}/T10",
          f"at the deadline: T10 rollback (alternate bootable), restart after {o['deadline_ms']} ms ({db})")
    ab, a = o["after_boot"], o["after"]
    check(ab["running"] == 0 and ab["pending"] == 0 and a["node_state"] == "granted"
          and (a["cfg"] or {}).get("config_version") == o["cfg_version"]
          and identity_matches(a["running"] or {}, SOURCE), f"{rid}/after",
          f"the source runs the configuration the store selected ({ab}, cfg {a['cfg']})")
    check(o["op_state"] in ("rolled_back", "failed"), f"{rid}/hub", f"the Hub records the rollback ({o['op_state']})")


def expect_initial(tree: str, kind: str, o: dict) -> None:
    rid = f"{tree}/R4e-initial-{kind}"
    unprov = f"nodegarden/unprovisioned/{NODE}/cmd"
    prov = f"nodegarden/{NODE}/cmd"
    ack = o["ack"] or {}
    want = {"committed": ("applied", None), "failed": ("rejected", "nvs_write_failed")}.get(
        kind, ("rejected", "nvs_write_uncertain"))
    check(unprov in o["boot1_subs"] and (ack.get("status"), ack.get("reason")) == want, f"{rid}/ack",
          f"first configuration ACK {want} on the unprovisioned topic ({ack})")
    restart = kind not in ("committed", "failed")
    check((o["restart"] != 0) == restart, f"{rid}/restart",
          f"restart selected iff the commit is uncertain ({o['restart']})")
    new_selected = kind in ("committed", "uncertain_new", "uncertain_retry", "uncertain_edit")
    ab = o["after_boot"]
    if kind in ("uncertain_retry", "uncertain_edit"):
        check(o["retry_topics"] == [unprov] and not o["retry_routed"], f"{rid}/retry_unrouted",
              f"the early retry went to {o['retry_topics']}, routed to nobody ({o['retry_routed']})")
    if restart:
        check((prov in o["boot2_subs"]) == new_selected and (unprov in o["boot2_subs"]) != new_selected
              and bool(ab["provisioned"]) == new_selected, f"{rid}/reboot",
              f"after the reboot: provisioned={ab['provisioned']}, subscribed {o['boot2_subs']}")
    if kind in ("uncertain_new", "uncertain_retry"):
        cs, st = o["hub_after_boot"]
        check(st == "provisioned" and cs[0] == "in_sync" and cs[2] == o["push"]["desired_version"]
              and cs[3] == "traffic_observed" and (kind == "uncertain_retry") == ("retry" in o),
              f"{rid}/confirmed",
              f"the rebooted node's live hello confirms its configuration: provisioned, in_sync, "
              f"traffic_observed, no further retry needed ({cs}, {st})")
    if kind == "uncertain_edit":
        cs, st = o["hub_after_hello"]
        v1, v2 = o["push"]["desired_version"], o["retry"].get("desired_version")
        sends = [t for t, v in o["cmd_topics"] if v == v2]
        check(st == "onboarding" and cs[1] == v2 and cs[2] == v1 and cs[3] == "traffic_observed"
              and cs[0] != "in_sync", f"{rid}/observed",
              f"the live hello confirms v1 (traffic_observed) while v2 is desired: not in sync, not promoted "
              f"({cs}, {st})")
        check(sends[:1] == [unprov] and prov in sends[1:] and unprov not in sends[1:]
              and [r[:3] for r in o["commands"]] == [(v1, "failed", "rejected"), (v2, "completed", "applied")],
              f"{rid}/redelivered", f"v2 first went to the unprovisioned topic (unrouted), its redelivery to "
              f"{prov} once v1 was confirmed; applied ({sends}, {o['commands']})")
    if kind == "uncertain_retry":
        check([r[1] for r in o["commands"]][:2] == ["failed", "superseded"] and o["commands"][1][2] is None,
              f"{rid}/superseded", f"the unrouted retry is superseded by the confirmation, no ACK recorded "
              f"for it ({o['commands']})")
    if kind in ("failed", "uncertain_old"):
        check(o["hub_after_boot"][1] == "onboarding" and o["hub_after_boot"][0][2] is None
              and o.get("retry_topics") == [unprov], f"{rid}/retry",
              f"nothing confirmed; the operator's retry goes to the unprovisioned topic the node still "
              f"subscribes to ({o['hub_after_boot']}, {o.get('retry_topics')})")
    f, (cs, st) = o["final"], o["hub_final"]
    check(st == "provisioned" and cs[0] == "in_sync" and f["cfg"] == {"node_generation": f["generation"],
                                                                      "config_version": cs[2]}
          and f["provisioned"] is True, f"{rid}/converged",
          f"converged: Hub provisioned, in_sync at the node's cfg ({cs}, {st}, cfg {f['cfg']}, "
          f"after {o['waited_ms']} ms)")
    failed_acks = [r for r in o["commands"] if r[2] == "rejected"]
    check(all(r[1] == "failed" for r in failed_acks) and (kind == "committed") == (not failed_acks),
          f"{rid}/history", f"the rejected first command stays failed; no ACK invented ({o['commands']})")
    check(f["baselines"] and f["baselines"][-1][3] == f["generation"] and f["journal"] == "idle"
          and f["grant"] and f["grant"].get("registration") == "active" and o["eligible"], f"{rid}/baseline",
          f"automatic baseline, active grant, OTA eligible ({f['baselines']}, {o['eligible']}, {o['reasons']})")
    na = o["next_ack"] or {}
    check(o["next_topics"] == [prov] and o["next_routed"] == [prov] and na.get("status") == "applied"
          and na.get("restart") is True, f"{rid}/next",
          f"an ordinary reconfiguration reaches the node on {o['next_topics']} and is applied ({na})")


SOURCE_SHA, SOURCE_LEN = identity(SOURCE)
SUCCESSOR_SHA, SUCCESSOR_LEN = identity(SUCCESSOR)


def expect_onboarding(rid: str, o: dict) -> None:
    check(o["discovered"] is not None and o["unprov_hello"] >= 1, f"{rid}/discovery",
          f"hardware_info -> discovered, unprovisioned hello ({o['discovered']}, {o['unprov_hello']})")
    push = o["push"]
    version = push["desired_version"]
    check(push["command"]["delivery_status"] == "pending" and push["origin"] == "onboarding",
          f"{rid}/push_config", f"push_config created an onboarding config command ({push['command']})")
    ack = o["ack"] or {}
    check(ack.get("status") == "applied" and ack.get("config_version") == version and not ack.get("restart")
          and ack.get("node_generation") == o["initial"]["generation"], f"{rid}/ack",
          f"node ACK applied in place on the unprovisioned topic ({ack})")
    cs = o["config_state"]
    check(cs is not None and cs[0] == "in_sync" and cs[2] == version and cs[3] == "cmd_ack", f"{rid}/in_sync",
          f"AckHandler confirmed the configuration ({tuple(cs) if cs else None})")


def expect(tree: str, seed: str, camera: str, o: dict) -> None:
    rid = f"{tree}/{seed}/{camera}"
    valid = seed == "erased"
    check(o["otadata_after_first_boot"] == ((1, 2) if valid else (1, 0xFFFFFFFF)), f"{rid}/otadata",
          f"first boot otadata {o['otadata_after_first_boot']}: erased -> {{1, VALID}} by the bootloader, "
          "the shipped seed stays {1, UNDEFINED}")
    expect_onboarding(rid, o)
    version = o["push"]["desired_version"]
    hello_fails = tree == "defective" and camera == "camnull"
    for name in ("initial", "reconnect", "cold_boot"):
        p = o[name]
        pid = f"{rid}/{name}"
        if hello_fails:
            check(p["cfg"] is None and not p["baselines"] and p["journal"] == "absent", f"{pid}/blocked",
                  f"no provisioned hello is encodable: no cfg, no baseline ({p['cfg']}, {p['journal']})")
            continue
        check(p["session"] and p["provisioned"] is True, f"{pid}/hello", "a provisioned V1 hello, live session")
        check(p["cfg"] == {"node_generation": p["generation"], "config_version": version}, f"{pid}/cfg",
              f"cfg = the committed configuration's identity ({p['cfg']})")
        run = p["running"] or {}
        check(identity_matches(run, SOURCE) and run.get("fw_version") == SOURCE_VERSION and run.get("fw_build_hash") == SOURCE_BUILD
              and run.get("slot") == "ota_0", f"{pid}/identity",
              f"the running identity is the INSTALLED source image's ({run})")
        check(p["grant"] is not None and p["grant"].get("registration") == "active"
              and p["grant"].get("authority") == "ok" and p["fence"] is None
              and p["grant"].get("node_generation") == p["generation"]
              and p["grant"].get("generation_ordinal") == p["ordinal"], f"{pid}/grant",
              f"active, unfenced grant for the registration ({p['grant']}, fence {p['fence']})")
        if not valid:
            check(run.get("img_state") == "undefined" and not p["baselines"] and p["journal"] == "absent",
                  f"{pid}/no_baseline", f"baseline blocked on UNDEFINED ({run.get('img_state')}, {p['journal']})")
            continue
        check(run.get("img_state") == "valid", f"{pid}/img_state", f"VALID ({run.get('img_state')})")
        check(p["baselines"] == [(SOURCE_SHA, SOURCE_LEN, "ota_0", p["generation"], p["ordinal"])]
              and p["journal"] == "idle" and p["node_state"] == "granted", f"{pid}/baseline",
              f"exactly one automatic baseline binding the installed source identity and the "
              f"registration ({p['baselines']}, journal {p['journal']}, {p['node_state']})")
        assoc = p["assoc"] or {}
        check(assoc.get("node_generation") == p["generation"] and assoc.get("generation_ordinal") == p["ordinal"]
              and "fence" not in assoc, f"{pid}/assoc", f"association = registration ({assoc})")
    if not hello_fails:
        check(o["initial"]["same_connection"], f"{rid}/initial/same_connection",
              f"cfg hello and baseline on the ORIGINAL connection, no reboot (after {o['waited_ms']} ms)")
        check(o["reconnect"]["conn_seq"] == o["initial"]["conn_seq"] + 1, f"{rid}/reconnect/conn",
              "the reconnect is a new connection of the same boot")
    check(o["runtime_status_sent"] == (not hello_fails) and o["runtime_status_accepted"] == (not hello_fails),
          f"{rid}/runtime_status", "runtime_status published over MQTT and accepted iff an identity exists")
    check(o["eligible"] == (valid and not hello_fails), f"{rid}/eligibility",
          f"OTA eligible iff VALID with a baseline ({o['eligible']}, {o['reasons']})")
    if "transition" in o:
        expect_transition(tree, rid, o)


def expect_transition(tree: str, rid: str, o: dict) -> None:
    tr = o["transition"]
    v2 = tr["push"]["desired_version"]
    ack = tr["ack"] or {}
    check(ack.get("status") == "applied" and ack.get("restart") is True and ack.get("config_version") == v2,
          f"{rid}/transition/ack", f"reconfiguration committed, ACK applied restart=true delivered ({ack})")
    check(bool(tr["ota_delivered"]), f"{rid}/transition/ota_sent",
          f"the Hub dispatched an ota while the restart was pending ({tr['operation']})")
    barrier = tree == "corrected"
    if barrier:
        check(tr["hellos"] == 0, f"{rid}/transition/no_hello",
              f"no hello under the superseded configuration ({tr['hellos']} in the window)")
        check(tr["admission_requests"] == 0 and tr["admissions"] == 0 and tr["journal"] == "idle",
              f"{rid}/transition/no_t01",
              f"OTA authority held: no T01, no admission_request ({tr['admission_requests']}, journal "
              f"{tr['journal']}, {tr['admissions']} admissions)")
    else:
        check(tr["admission_requests"] >= 1 or tr["journal"] != "idle", f"{rid}/transition/reproduced",
              f"without the barrier the superseded runtime admits the ota ({tr['admission_requests']}, "
              f"journal {tr['journal']})")
    after = tr["after"]
    check(after["cfg"] == {"node_generation": after["generation"], "config_version": v2}
          and after["node_state"] == "granted", f"{rid}/transition/after_restart",
          f"after the restart the committed configuration is the identity ({after['cfg']})")


def expect_contradiction(o: dict) -> None:
    """Negative control (R4 F4): the pre-R4 fixture, the successor's bytes in
    ota_0 while the node claims a fixed stand-in identity. The identity
    predicate of the positive rows must reject it, so a positive row cannot
    pass on a contradictory fixture."""
    rid = "corrected/erased/camnull/stand_in_identity"
    run = o["cold_boot"]["running"] or {}
    check(not identity_matches(run, SUCCESSOR) and not identity_matches(run, SOURCE), f"{rid}/rejected",
          f"a claimed identity that is not the installed bytes' is rejected ({run.get('app_sha256')}, "
          f"{run.get('image_len')} vs installed {SUCCESSOR_SHA[:12]}…/{SUCCESSOR_LEN})")
    rows = o["cold_boot"]["baselines"]
    check(bool(rows) and rows[0][0] == run.get("app_sha256") and rows[0][0] != SUCCESSOR_SHA, f"{rid}/bound",
          "the Hub binds whatever the node reports: only the node can measure, so the fixture must be honest")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("work")
    ap.add_argument("ajson")
    ap.add_argument("emc")
    ap.add_argument("--baseline-tree")
    ap.add_argument("--r4a-tree", help="the reviewed R4a firmware tree: reproduce R4c F2.1 / F2.2 there")
    ap.add_argument("--r4c-tree", help="the reviewed R4c firmware tree: reproduce the R4e rows there")
    ap.add_argument("--only-safety", action="store_true", help="only the R4c F2.1 / F2.2 and R4e scenarios")
    ap.add_argument("--only-r4e", action="store_true", help="only the R4e scenarios")
    a = ap.parse_args()
    work = pathlib.Path(a.work)
    check(SOURCE_SHA != SUCCESSOR_SHA and SOURCE_LEN != SUCCESSOR_LEN, "fixtures/distinct",
          f"source {SOURCE_SHA[:12]}…/{SOURCE_LEN} and successor {SUCCESSOR_SHA[:12]}…/{SUCCESSOR_LEN} differ")
    trees = {"corrected": FW}
    if a.baseline_tree and not a.only_safety:
        trees["defective"] = pathlib.Path(a.baseline_tree).resolve()
    if a.r4a_tree:
        trees["r4a"] = pathlib.Path(a.r4a_tree).resolve()
    if a.r4c_tree:
        trees["r4c"] = pathlib.Path(a.r4c_tree).resolve()
    try:
        binaries = {name: build(tree, work / name, a.ajson, a.emc) for name, tree in trees.items()}
    except RuntimeError as e:
        print(f"build failed: {e}")
        return 2
    for name, binary in binaries.items():
        if name in ("defective", "r4a"):
            continue
        for fault in ("readback", "uncertain"):
            with tempfile.TemporaryDirectory(prefix="baseline_e2e_", dir=work) as wd:
                o = readback_phase(binary, wd, fault)
            before = A.failures
            expect_readback(name, fault, o)
            print(f"ROW {name} R4e trial {fault}: ack={(o.get('ack') or {}).get('reason')} "
                  f"granted={o.get('granted_boot')} deadline={o.get('deadline_boot')} "
                  f"after_cfg={((o.get('after') or {}).get('cfg') or {}).get('config_version')} "
                  f"op={o.get('op_state')} {'OK' if A.failures == before else 'FAIL'}")
        for kind in INITIAL if name != "r4c" else ():  # a Hub defect: the R4c tree's firmware alone cannot show it
            with tempfile.TemporaryDirectory(prefix="baseline_e2e_", dir=work) as wd:
                o = initial_phase(binary, wd, kind)
            before = A.failures
            expect_initial(name, kind, o)
            print(f"ROW {name} R4e initial {kind}: ack={(o['ack'] or {}).get('reason') or (o['ack'] or {}).get('status')} "
                  f"after_boot={o['hub_after_boot']} final={o['hub_final']} retry={o.get('retry_topics')} "
                  f"next={o['next_topics']} eligible={o['eligible']} {'OK' if A.failures == before else 'FAIL'}")
    if a.only_r4e:
        print(f"baseline-e2e: {A.checks} checks, {A.failures} failed")
        return 0 if A.failures == 0 else 1
    for name, binary in binaries.items():
        if name in ("defective", "r4c"):
            continue  # the pre-R4 tree has no barrier to judge here; R4c: the R4e rows only
        for kind in ("regression", "conflict"):
            with tempfile.TemporaryDirectory(prefix="baseline_e2e_", dir=work) as wd:
                o = fence_phase(binary, wd, kind)
            before = A.failures
            expect_fence(name, kind, o)
            print(f"ROW {name} F2.1 {kind}: assoc={o['assoc']} state={o.get('state')} fence={o.get('fence')} "
                  f"after_reboot={o.get('fence_after_reboot')} {'OK' if A.failures == before else 'FAIL'}")
        with tempfile.TemporaryDirectory(prefix="baseline_e2e_", dir=work) as wd:
            o = hold_phase(binary, wd)
        before = A.failures
        expect_hold(name, o)
        print(f"ROW {name} F2.2 trial+hold: restart_in_trial={o.get('restart_in_trial')} "
              f"held={o.get('held_boot')} rollback_after={o.get('rollback_after_ms')} "
              f"after={o.get('after_boot') or o.get('after_restart_boot')} "
              f"journal={o.get('held_journal') or o.get('after_restart_journal')} "
              f"{'OK' if A.failures == before else 'FAIL'}")
    for name, binary in binaries.items():
        if name in ("r4a", "r4c") or a.only_safety:
            continue
        for seed in SEEDS:
            for camera in CAMERA:
                with tempfile.TemporaryDirectory(prefix="baseline_e2e_", dir=work) as wd:
                    o = observe(binary, seed, camera, wd)
                before = A.failures
                expect(name, seed, camera, o)
                p = o["cold_boot"]
                print(f"ROW {name} {seed} {camera}: ack={(o['ack'] or {}).get('status')} "
                      f"sync={(o['config_state'] or [None])[0]} img_state={(p['running'] or {}).get('img_state')} "
                      f"baseline_initial={len(o['initial']['baselines'])} "
                      f"same_conn={o['initial'].get('same_connection')} after={o['waited_ms']}ms "
                      f"journal={p['journal']} eligible={o['eligible']} reasons={','.join(o['reasons']) or '-'} "
                      f"runtime_status={'accepted' if o['runtime_status_accepted'] else 'none'} "
                      f"{'OK' if A.failures == before else 'FAIL'}")
                if "transition" in o:
                    tr = o["transition"]
                    print(f"   TRANSITION ack_restart={(tr['ack'] or {}).get('restart')} "
                          f"ota_delivered={len(tr['ota_delivered'])} hellos={tr['hellos']} "
                          f"admission_requests={tr['admission_requests']} journal={tr['journal']} "
                          f"after_cfg={(tr['after']['cfg'] or {}).get('config_version')}")
    if a.only_safety:
        print(f"baseline-e2e: {A.checks} checks, {A.failures} failed")
        return 0 if A.failures == 0 else 1
    with tempfile.TemporaryDirectory(prefix="baseline_e2e_", dir=work) as wd:
        o = observe(binaries["corrected"], "erased", "camnull", wd, source=None, transition=False)
    before = A.failures
    expect_contradiction(o)
    print(f"ROW corrected erased camnull stand_in_identity: claimed="
          f"{(o['cold_boot']['running'] or {}).get('app_sha256', '')[:12]} installed={SUCCESSOR_SHA[:12]} "
          f"rejected {'OK' if A.failures == before else 'FAIL'}")
    print(f"baseline-e2e: {A.checks} checks, {A.failures} failed")
    return 0 if A.failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
