#!/usr/bin/env python3
"""Issue #48 (Q1) mutation controls: undo one fix at a time in a scratch
mirror and require the regression that guards it to FAIL on an assertion.

    test/q1_mutations.py <mirror dir> <ArduinoJson src> <espMqttClient src> <hub python>
        [--node <node binary> --node-modules <frontend node_modules dir>] [--only <substring>]

The mirror is a fresh copy of this tree's firmware/, hub/ and frontend/
(libdeps and node_modules are linked, never copied or modified); the tree
itself is never touched.

Controls are mandatory: every target is first run on the unmutated mirror
and must pass, or the runner stops (exit 3) before any mutant. Each mutant's
result is classified from the target's own exit status AND its completed
assertion evidence (R4c: an exception, an import failure or a harness that
did not finish is never a kill):

    KILLED       the target ran to its end and reported failed assertions:
                 a harness's final "<n> checks, <m> failed" line with m > 0
                 and exit 1, no traceback; pytest exit 1 whose JUnit XML has
                 no <error> and at least one <failure> with an assertion
                 message (assert / AssertionError / pytest's Failed:); node exit != 0
                 on an AssertionError [ERR_ASSERTION]
    SURVIVED     the target passed with the mutant in place (its own summary
                 says 0 failed)
    INCONCLUSIVE the target ran but ended without that evidence: an uncaught
                 exception, an import failure, a fixture or collection error,
                 a missing or contradictory summary
    SETUP        the target could not be built or extracted (exit 2)
    NOT_APPLIED  the mutant's pattern is not exactly once in its file

Exit 0 only when every control is green and every mutant is KILLED.
`--self-test --hub-python <python> --node <node>` runs the classifier over synthetic targets that end in each
of those ways (the R4b false kills among them) and exits 1 on any
misclassification.

The Hub flash regressions of issue #48 need mosquitto_passwd (they skip
without it, and a skipped regression lets its mutants survive): put the
host's, or a test-only stand-in, on PATH.
"""

from __future__ import annotations

import argparse
import os
import pathlib
import re
import shutil
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[1]

EXEC_SRC = ("src/ota/ota_core.cpp src/ota/journal_txn.cpp src/ota/journal_persist.cpp src/ota/journal_build.cpp "
            "src/ota/journal_authorize.cpp src/ota/ota_exec.cpp src/ota/candidate_image.cpp src/ota/ota_switch.cpp "
            "src/ota/post_boot.cpp src/ota/restart_budget.cpp src/ota/image_identity.cpp src/ota/http_get.cpp "
            "src/ota/ota_exec_esp.cpp test/idf_shim/idf_shim.cpp src/ota/ota_inbound.cpp src/ota/ota_session.cpp "
            "src/ota/journal_state.cpp src/ota/journal_write.cpp src/ota/journal_select.cpp src/ota/journal_record.cpp "
            "src/ota/protocol_v1.cpp src/ota/canonical_json.cpp src/ota/sha256.cpp src/ota/ota_boot_esp.cpp").split()


SUMMARY = re.compile(r"(\d+) checks, (\d+) failed\s*$")
PYTEST_SUMMARY = re.compile(r"\d+ (passed|failed|error|errors|skipped|deselected)")


def classify_harness(returncode: int, out: str, err: str = "") -> tuple[str, list[str]]:
    """A harness of this repository: the LAST line of its stdout is "<n>
    checks, <m> failed" when it ran to the end (stderr carries logs, e.g.
    the Hub's, and is only searched for a traceback); exit 2 is its build /
    extraction error."""
    lines = [l for l in out.strip().splitlines() if l.strip()]
    tail = lines[-1:]
    if returncode == 2:
        return "setup", tail
    m = SUMMARY.search(lines[-1]) if lines else None
    if m is None or "Traceback (most recent call last)" in out + err:
        return "error", tail
    checks, failed = int(m.group(1)), int(m.group(2))
    if returncode == 0 and failed == 0 and checks > 0:
        return "pass", tail
    if returncode == 1 and failed > 0:
        return "fail", tail
    return "error", tail


ASSERTION_MESSAGE = ("assert ", "AssertionError", "Failed: ")


def classify_pytest(returncode: int, out: str, junit: str | None = None) -> tuple[str, list[str]]:
    """pytest, judged from its JUnit XML (the short summary drops the
    exception text of long test ids): KILLED only with no <error> (fixture,
    collection) at all and at least one <failure> whose message is an
    assertion (assert / AssertionError / pytest's Failed:), i.e. a test that
    ran to its assertion and found the mutant. Failures that are only
    exceptions (RuntimeError, ImportError, ...) are INCONCLUSIVE; exceptions
    beside an assertion failure are counted in the tail (the unmutated
    control passed, so they come from the mutant)."""
    import xml.etree.ElementTree as ET
    lines = out.splitlines()
    tail = [l for l in lines if PYTEST_SUMMARY.search(l)][-1:] or lines[-1:]
    try:
        root = ET.parse(junit).getroot() if junit else None
    except (OSError, ET.ParseError):
        root = None
    if root is None:
        return ("setup" if returncode in (3, 4) else "error"), tail
    cases = root.iter("testcase")
    failures, errors, ran = [], 0, 0
    for case in cases:
        ran += 1
        errors += len(case.findall("error"))
        failures += [f.get("message", "") for f in case.findall("failure")]
    if returncode == 0 and ran > 0 and not failures and not errors:
        return "pass", tail
    asserted = [m for m in failures if m.lstrip().startswith(ASSERTION_MESSAGE)]
    if returncode == 1 and asserted and not errors:
        other = len(failures) - len(asserted)
        return "fail", tail + ([f"({len(asserted)} assertion, {other} exception failures)"] if other else [])
    return ("setup" if returncode in (3, 4) else "error"), tail


def classify_node(returncode: int, out: str) -> tuple[str, list[str]]:
    lines = out.strip().splitlines()
    if returncode == 0 and lines and re.search(r"\d+ checks OK$", lines[-1]):
        return "pass", lines[-1:]
    if returncode != 0 and "AssertionError [ERR_ASSERTION]" in out:
        return "fail", [l for l in lines if "AssertionError" in l][:1]
    return "error", lines[-2:]


class Targets:
    def __init__(self, m: pathlib.Path, a) -> None:
        self.m, self.a = m, a
        self.env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": str(m / "hub")}

    def _harness(self, *args, cwd="firmware", py=None):
        r = subprocess.run([py or sys.executable, *args], cwd=self.m / cwd, capture_output=True, text=True,
                           env=self.env)
        return classify_harness(r.returncode, r.stdout, r.stderr)

    def regid(self):
        return self._harness("test/registration_identity_extract.py", str(self.m / "w/regid"), self.a.ajson)

    def transition(self):
        return self._harness("test/config_transition_extract.py", str(self.m / "w/transition"), self.a.ajson)

    def appready(self):
        return self._harness("test/app_ready_extract.py", str(self.m / "w/appready"), self.a.ajson, *EXEC_SRC)

    def e2e(self):
        return self._harness("test/baseline_e2e.py", str(self.m / "w/e2e"), self.a.ajson, self.a.emc,
                             py=self.a.hub_python)

    def e2er4e(self):
        return self._harness("test/baseline_e2e.py", str(self.m / "w/e2er4e"), self.a.ajson, self.a.emc,
                             "--only-r4e", py=self.a.hub_python)

    def hubsession(self):
        return self._pytest("tests/test_ota_session.py")

    def e2esafety(self):
        return self._harness("test/baseline_e2e.py", str(self.m / "w/e2esafety"), self.a.ajson, self.a.emc,
                             "--only-safety", py=self.a.hub_python)

    def _pytest(self, test: str):
        # The mirror carries no .env.example (credential-file policy), which
        # this one test reads; no mutant depends on it.
        junit = self.m / "w/pytest.xml"
        junit.unlink(missing_ok=True)
        r = subprocess.run([self.a.hub_python, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                            "--basetemp", str(self.m / "w/pytest"), f"--junitxml={junit}", "--deselect",
                            "tests/test_factory_flash_bundle.py::test_hub_address_is_overridable_and_documented",
                            test],
                           cwd=self.m / "hub", capture_output=True, text=True, env=self.env)
        return classify_pytest(r.returncode, r.stdout, str(junit))

    def hubflash(self):
        return self._pytest("tests/test_factory_flash_bundle.py")

    def hubbundle(self):
        return self._pytest("tests/test_factory_flash_bundle.py::"
                            "test_the_shipped_bundle_loads_with_the_erased_otadata")

    def hubprov(self):
        return self._pytest("tests/test_firmware_build_provenance.py")

    def hubpreflight(self):
        return self._pytest("tests/test_flash_preflight.py")

    def frontend(self):
        if not self.a.node:
            return "setup", ["no node binary given (--node)"]
        r = subprocess.run([self.a.node, "scripts/test-flash-artifact-verification.mjs"], cwd=self.m / "frontend",
                           capture_output=True, text=True, env=self.env)
        return classify_node(r.returncode, r.stdout + r.stderr)


SEED = "hub/tests/fixtures/otadata/boot_app0-seq1-undefined.bin"

# (name, file, old, new, target). Each `old` must occur exactly once.
MUTANTS = [
    # ── R1 (commit A) ──
    ("R1 hub: skip the erased-otadata check", "hub/nodegarden/flash/targets.py",
     "    _require_erased_otadata(target)\n", "", "hubflash"),
    ("R1 hub: otadata role optional", "hub/nodegarden/flash/targets.py",
     "REQUIRED_ROLES = (ROLE_BOOTLOADER, ROLE_PARTITION_TABLE, ROLE_OTA_DATA,\n                  ROLE_APPLICATION)",
     "REQUIRED_ROLES = (ROLE_BOOTLOADER, ROLE_PARTITION_TABLE, ROLE_APPLICATION)", "hubflash"),
    ("R1 exporter: copy PlatformIO's boot_app0 bytes", "firmware/scripts/fwimage.py",
     "    return part[\"offset\"], b\"\\xff\" * part[\"size\"]",
     "    return part[\"offset\"], open(%r, 'rb').read()", "hubprov"),
    ("R1 exporter: trust PlatformIO's otadata offset", "firmware/scripts/export_release.py",
     "    if plan_offset is not None and plan_offset != offset:", "    if False:", "hubprov"),
    ("R1 package: old filename", "hub/nodegarden/flash/plan.py",
     "\"ota_data_initial\": \"ota_data_initial.bin\",", "\"ota_data_initial\": \"boot_app0.bin\",", "hubflash"),
    # ── R4 F1 (commit A) ──
    ("F1 hub: static plan URLs not digest-bound", "hub/nodegarden/flash/api.py",
     "                urls[step.role] += f\"?sha256={step.sha256}\"\n", "                pass\n", "hubflash"),
    ("F1 hub: a digest-bound URL serves other bytes", "hub/nodegarden/flash/api.py",
     "    if requested is not None and requested != artifact.sha256:", "    if False:", "hubflash"),
    ("F1 hub: no serve-time verification", "hub/nodegarden/flash/api.py",
     "    if len(data) != artifact.size or hashlib.sha256(data).hexdigest() != artifact.sha256:",
     "    if False:", "hubflash"),
    ("F1 hub: role-only URL stays cacheable", "hub/nodegarden/flash/api.py",
     "    headers = dict(_DIGEST_CACHE if requested else _REVALIDATE)\n    headers[\"ETag\"] = f'\"{artifact.sha256}\"'",
     "    headers = dict(_DIGEST_CACHE)\n    headers[\"ETag\"] = f'\"{artifact.sha256}\"'", "hubflash"),
    ("F1 hub: executors read replaced bundle bytes", "hub/nodegarden/flash/plan.py",
     "                and hashlib.sha256(data).hexdigest() != self.sha256):", "                and False):",
     "hubflash"),
    ("F1 web serial: checksum not compared", "frontend/src/features/firmware/flashArtifacts.ts",
     "  if (actual !== expected) {", "  if (false) {", "frontend"),
    ("F1 web serial: length not compared", "frontend/src/features/firmware/flashArtifacts.ts",
     "  if (data.length !== step.size) {", "  if (false) {", "frontend"),
    ("F1 web serial: URL digest binding not required", "frontend/src/features/firmware/flashArtifacts.ts",
     "  if (bound !== digest) {", "  if (false) {", "frontend"),
    # ── R4 F6 (commit A) ──
    ("F6 hub: binary partition table not consulted", "hub/nodegarden/flash/targets.py",
     "    _require_binary_layout(target)\n", "", "hubflash"),
    ("F6 hub: manifest partitions may contradict the binary", "hub/nodegarden/flash/targets.py",
     "        described == binary,", "        True,", "hubflash"),
    ("F6 hub: application at any app partition", "hub/nodegarden/flash/targets.py",
     "        application.offset == boot[\"offset\"],", "        True,", "hubflash"),
    ("F6 hub: partition table MD5 unchecked", "hub/nodegarden/flash/partition_table.py",
     "            if raw[16:] != hashlib.md5(blob[:index * ENTRY]).digest():", "            if False:", "hubflash"),
    # ── R2 (commit B) ──
    ("R2 identity: accept any generation", "firmware/src/config/config_identity.cpp",
     "    if (!wellFormedGenerationValue(doc[\"node_generation\"])) return id;\n",
     "    if (!doc[\"node_generation\"].is<const char*>()) return id;\n", "regid"),
    ("R2 identity: ignore stored/document version mismatch", "firmware/src/config/config_identity.cpp",
     "        doc[\"config_version\"].as<uint32_t>() != storedVersion)", "        false)", "regid"),
    ("R2 hello: send without a known identity", "firmware/src/main.cpp",
     "    if (provisioned && !cfg.known) return false;\n", "", "regid"),
    ("R2 runtime_status: publish without identity", "firmware/src/main.cpp",
     "    if (!cfg.known || ip.isEmpty()", "    if (ip.isEmpty()", "regid"),
    # Since R4 F3 a load without a known identity is not applied, so this
    # term now guards the superseded configuration (R4 F2): judged there.
    ("R2/F2 appReady: ready without the effective identity", "firmware/src/main.cpp",
     "           ConfigIdentity::effective().known && Scheduler::built();", "           Scheduler::built();",
     "transition"),
    ("R2 camera command: tie authorization to camera config", "firmware/src/config/config_handler.cpp",
     "!ConfigIdentity::authorizes(doc[\"node_generation\"])) {",
     "!ConfigIdentity::authorizes(doc[\"node_generation\"]) || !CameraRuntime::service().config().present) {",
     "regid"),
    ("R2 camera command: skip generation check", "firmware/src/config/config_handler.cpp",
     "if (!fromProvisioned || !ConfigIdentity::authorizes(doc[\"node_generation\"])) {", "if (!fromProvisioned) {",
     "regid"),
    ("R2 camera event: drop attribution", "firmware/src/camera/camera_runtime.cpp",
     "facts.nodeGeneration = cfg.known ? cfg.nodeGeneration : String(\"\");", "facts.nodeGeneration = \"\";",
     "regid"),
    ("R2 load: adopt nothing", "firmware/src/main.cpp",
     "    ConfigIdentity::adopt(ConfigIdentity::fromCommitted(doc, cfgVer));\n", "", "regid"),
    # ── R4 F2 (commit B) ──
    ("F2 handler: commit does not supersede", "firmware/src/config/config_handler.cpp",
     "        ConfigIdentity::supersede();\n        ackApplied(", "        ackApplied(", "transition"),
    ("F2 identity: superseded identity still effective", "firmware/src/config/config_identity.cpp",
     "    return s_superseded ? kNone : s_effective;", "    return s_effective;", "transition"),
    ("F2 handler: late initial-topic commit not a transition", "firmware/src/config/config_handler.cpp",
     "    if (fromProvisioned || ConfigIdentity::applied()) {", "    if (fromProvisioned) {", "transition"),
    ("F2 OTA owner: superseded `ota` admitted", "firmware/src/net/mqtt_client.cpp",
     "        if (newWorkHeld(\"`ota`\")) return;", "", "e2e"),
    # ── R4 F3 (commit B) ──
    ("F3 appReady: partial application ready", "firmware/src/main.cpp",
     "s_configLoaded && s_configApplied &&", "s_configLoaded &&", "appready"),
    ("F3 apply: camera result ignored", "firmware/src/main.cpp",
     "    return scheduled && camera && known;", "    return scheduled && known;", "appready"),
    ("F3 camera: a non-object camera member is no camera", "firmware/src/camera/camera_config.cpp",
     "    if (!doc[\"camera\"].is<JsonObject>()) {", "    if (false) {", "appready"),
    ("F3 camera runtime: parse failure reported as applied", "firmware/src/camera/camera_runtime.cpp",
     "        s_service.clearConfig();\n        return false;", "        s_service.clearConfig();\n        return true;",
     "appready"),
    # ── R4 F5 (commit B) ──
    ("F5 identity: committed value judged after C-string truncation", "firmware/src/config/config_identity.cpp",
     "    if (!wellFormedGenerationValue(doc[\"node_generation\"])) return id;\n",
     "    if (!doc[\"node_generation\"].is<const char*>() ||\n"
     "        !wellFormedGeneration(String(doc[\"node_generation\"].as<const char*>()))) return id;\n", "regid"),
    ("F5 identity: command generation compared as a C string", "firmware/src/config/config_identity.cpp",
     "    return g.size() == id.nodeGeneration.length() &&\n"
     "           std::memcmp(g.c_str(), id.nodeGeneration.c_str(), g.size()) == 0;",
     "    return String(g.c_str()) == id.nodeGeneration;", "regid"),
    ("F5 handler: malformed committed generation accepted", "firmware/src/config/config_handler.cpp",
     "    if (ConfigIdentity::generationPresent(doc[\"node_generation\"]) &&\n"
     "        !ConfigIdentity::wellFormedGenerationValue(doc[\"node_generation\"])) {", "    if (false) {",
     "transition"),
    # ── R4c F1 (commit A) ──
    ("R4c F1 hub: application read from its path after verification", "hub/nodegarden/flash/api.py",
     "            data = b\"\".join(stream_fd(fd, 0, os.fstat(fd).st_size))",
     "            data = open(artifact.binary_path, \"rb\").read()", "hubpreflight"),
    ("R4c F1 package: length not checked", "hub/nodegarden/flash/package.py",
     "        if len(data) != step[\"size\"]:", "        if False:", "hubpreflight"),
    ("R4c F1 package: digest not checked", "hub/nodegarden/flash/package.py",
     "            if len(digest) != 64 or hashlib.sha256(data).hexdigest() != digest:", "            if False:",
     "hubpreflight"),
    ("R4c F1 package: roles not checked", "hub/nodegarden/flash/package.py",
     "    if sorted(roles) != sorted(REQUIRED_ROLES):", "    if False:", "hubpreflight"),
    ("R4c F1 package: esptool reads the package files", "hub/nodegarden/flash/package.py",
     "            staged.append((step, path))", "            staged.append((step, os.path.join(HERE, step[\"file\"])))",
     "hubpreflight"),
    ("R4c F1 direct: no pre-erase verification", "hub/nodegarden/flash/esptool_runner.py",
     "        if hashlib.sha256(data).hexdigest() != s.get(\"sha256\"):", "        if False:", "hubpreflight"),
    ("R4c F1 direct: esptool reopens the staged paths", "hub/nodegarden/flash/esptool_runner.py",
     "        addr_data = images  #", "        addr_data = [(int(s[\"offset\"]), s[\"path\"]) for s in steps]  #",
     "hubpreflight"),
    # Equivalent, so not listed: the job's size taken from the staged file
    # (written from the verified bytes a line earlier) and the runner's length
    # check (its SHA-256 check refuses every length change too).
    ("R4c F1 web serial: plan roles not checked", "frontend/src/features/firmware/flashArtifacts.ts",
     "  requireCompletePlan(plan);\n", "", "frontend"),
    ("R4c F1 web serial: duplicate roles allowed", "frontend/src/features/firmware/flashArtifacts.ts",
     "    if (count !== 1) {", "    if (count === 0) {", "frontend"),
    # ── R4c F6 (commit A) ──
    ("R4c F6 hub: nvs partition type unchecked", "hub/nodegarden/flash/targets.py",
     "        (nvs.type, nvs.subtype) == NVS_PARTITION_TYPE,", "        True,", "hubflash"),
    ("R4c F6 hub: role source unchecked at load", "hub/nodegarden/flash/targets.py",
     "            source == ROLE_SOURCES[role],", "            True,", "hubflash"),
    ("R4c F6 plan: application source not enforced", "hub/nodegarden/flash/plan.py",
     "        if ROLE_SOURCES.get(artifact.role) != artifact.source:", "        if False:", "hubflash"),
    # ── R4c F2 / F3 / F5 (commit B) ──
    ("R4c F2.1 OTA owner: T16 held under the configuration barrier", "firmware/src/net/mqtt_client.cpp",
     "                applyStep(s_core.onGrant(s_session.session(), s_nodeEv.running, millis()), \"grant\");",
     "                if (!newWorkHeld(\"grant\"))\n"
     "                applyStep(s_core.onGrant(s_session.session(), s_nodeEv.running, millis()), \"grant\");",
     "e2esafety"),
    ("R4c F2.2 main: configuration restart overrides the OTA supervision", "firmware/src/main.cpp",
     "        if (NgMqtt::restartSelection(true, ConfigHandler::restartPending()) == NgMqtt::Restart::AfterFlush) {",
     "        if (ConfigHandler::restartPending() || NgMqtt::restartSelection(true) == NgMqtt::Restart::AfterFlush) {",
     "e2esafety"),
    ("R4c F2.2 OTA owner: pending image does not defer", "firmware/src/net/mqtt_client.cpp",
     "    if (validationPending()) {\n        static bool s_logged", "    if (false) {\n        static bool s_logged",
     "e2esafety"),
    ("R4c F2.3 store: active_slot write result ignored", "firmware/src/config/config_store.cpp",
     "    const CommitResult r = judge(before, active, pw != 0, targetName, json, version);",
     "    const CommitResult r = judge(before, active, true, targetName, json, version);", "transition"),
    ("R4c F2.3 store: selection not read back", "firmware/src/config/config_store.cpp",
     "    if (writesOk && nowActive == targetName && now.has && now.version == version && now.json == json)",
     "    if (writesOk)", "transition"),
    # ── R4e: positive evidence for NotCommitted (Codex R4d) ──
    ("R4e store: NotCommitted from load() alone", "firmware/src/config/config_store.cpp",
     "    if (nowActive == beforeActive && now.has == before.has &&",
     "    if (now.has == before.has &&", "transition"),
    ("R4e store: unreadable pointer before the commit", "firmware/src/config/config_store.cpp",
     "    if (!readActiveSlot(active) || (before.has && active.length() == 0)) {",
     "    if (false) {", "transition"),
    ("R4e store: unreadable pointer after the switch", "firmware/src/config/config_store.cpp",
     "    if (!readActiveSlot(nowActive)) return ConfigStore::CommitResult::Uncertain;",
     "    readActiveSlot(nowActive);", "e2er4e"),
    ("R4c F2.3 handler: NotCommitted ACKed applied", "firmware/src/config/config_handler.cpp",
     "    if (committed == ConfigStore::CommitResult::NotCommitted) {", "    if (false) {", "transition"),
    ("R4c F2.4 calibration: no transition guard", "firmware/src/config/calibration_handler.cpp",
     "    if (ConfigIdentity::superseded()) {", "    if (false) {", "transition"),
    ("R4c F3 scheduler: skipped device reported applied", "firmware/src/runtime/scheduler.cpp",
     "    if (skipped != 0) {", "    if (false) {", "appready"),
    ("R4c F5 handler: explicit null is an absent member", "firmware/src/config/config_handler.cpp",
     "    if (ConfigIdentity::generationPresent(doc[\"node_generation\"]) &&",
     "    if (!doc[\"node_generation\"].isNull() &&", "transition"),
    ("R4c F5 echo: malformed generation echoed", "firmware/src/config/config_identity.cpp",
     "    return wellFormedGenerationValue(v) ? String(v.as<const char*>()) : String();",
     "    return v.is<const char*>() ? String(v.as<const char*>()) : String();", "transition"),
    # ── R4 F4 / F7 (commit C): production code the integrated path relies on ──
    ("F7 handler: no in-place provisioning", "firmware/src/config/config_handler.cpp",
     "        s_provisioned = true;\n", "", "e2e"),
    ("F7 hub: onboarding ACK not confirmed", "hub/nodegarden/commands/ack_handler.py",
     "            sync_status = \"in_sync\" if is_current_desired else state[\"sync_status\"]",
     "            sync_status = state[\"sync_status\"]", "e2e"),
    # ── R4e: ordinary onboarding after an uncertain first commit (Codex R4d) ──
    ("R4e hub: no confirmation from the live hello", "hub/nodegarden/ota/session.py",
     "        if confirm_config_observed(conn, node_id, hello, _iso(now)):",
     "        if False:", "e2er4e"),
    ("R4e hub: confirmation ignores the generation", "hub/nodegarden/commands/finalize.py",
     "    if generation is None or generation != row[\"registration_generation\"] \\",
     "    if generation is None \\", "hubsession"),
    ("R4e hub: confirmation of a version never sent", "hub/nodegarden/commands/finalize.py",
     "    if sent is None:\n        return False", "    if False:\n        return False", "hubsession"),
    ("R4e hub: in-flight duplicate not superseded", "hub/nodegarden/commands/finalize.py",
     "          AND config_version <= ? AND delivery_status IN ('pending', 'sent')",
     "          AND config_version <= ? AND 0", "hubsession"),
    ("R4e delivery: unprovisioned topic after the confirmation", "hub/nodegarden/commands/delivery.py",
     "                               and _config_confirmed(conn, node_id))", "                               and False)",
     "e2er4e"),
    ("R4e delivery: another lifecycle's confirmation counts", "hub/nodegarden/commands/delivery.py",
     "            WHERE ncs.node_id = ? AND ncs.generation_id = n.registration_generation",
     "            WHERE ncs.node_id = ?", "hubsession"),
]


VERDICT = {"fail": "KILLED", "pass": "SURVIVED", "error": "INCONCLUSIVE", "setup": "SETUP"}

# ── classifier regression (R4c): synthetic targets ending each way ─────────
SELF_TEST_HARNESS = [
    # Codex R4b's false kills: an uncaught fixture exception, an import failure.
    ("fixture RuntimeError", "raise RuntimeError('fixture unavailable')\n", "error"),
    ("import failure", "import absent_test_fixture_for_r4b\n", "error"),
    ("failed assertions, completed", "print('x: 5 checks, 2 failed'); raise SystemExit(1)\n", "fail"),
    ("passed, completed", "print('x: 5 checks, 0 failed')\n", "pass"),
    ("exit 1 without a summary", "raise SystemExit(1)\n", "error"),
    ("summary says 0 failed but exit 1", "print('x: 5 checks, 0 failed'); raise SystemExit(1)\n", "error"),
    ("failures, then a traceback", "print('x: 5 checks, 2 failed')\nraise RuntimeError('late')\n", "error"),
    ("an earlier summary line only", "print('x: 5 checks, 2 failed'); print('more'); raise SystemExit(1)\n",
     "error"),
    ("build error (exit 2)", "print('build failed'); raise SystemExit(2)\n", "setup"),
    ("failed, then log lines on stderr", "import sys\nprint('x: 5 checks, 2 failed')\n"
     "print('WARNING some log', file=sys.stderr); raise SystemExit(1)\n", "fail"),
    ("a traceback on stderr only", "import sys, traceback\nprint('x: 5 checks, 2 failed', flush=True)\n"
     "raise RuntimeError('late')\n", "error"),
]
SELF_TEST_PYTEST = [
    ("assert", "def test_a():\n    assert 1 == 2\n", "fail"),
    ("assert with a message", "def test_a():\n    assert False, 'message'\n", "fail"),
    ("did not raise", "import pytest\ndef test_a():\n    with pytest.raises(ValueError):\n        pass\n", "fail"),
    ("RuntimeError in the test", "def test_a():\n    raise RuntimeError('fixture unavailable')\n", "error"),
    ("ImportError in the test", "def test_a():\n    import absent_test_fixture_for_r4b\n", "error"),
    ("fixture error", "import pytest\n@pytest.fixture\ndef f():\n    raise RuntimeError('x')\n"
     "def test_a(f):\n    assert True\n", "error"),
    ("collection import error", "import absent_test_fixture_for_r4b\ndef test_a():\n    pass\n", "error"),
    ("an assertion and an exception", "def test_a():\n    assert 1 == 2\ndef test_b():\n    raise KeyError(1)\n",
     "fail"),
    ("only exceptions", "def test_a():\n    raise KeyError(1)\ndef test_b():\n    raise SystemExit('x')\n",
     "error"),
    ("an assertion and a fixture error", "import pytest\n@pytest.fixture\ndef f():\n    raise RuntimeError('x')\n"
     "def test_a(f):\n    assert True\ndef test_b():\n    assert 1 == 2\n", "error"),
    ("passed", "def test_a():\n    assert True\n", "pass"),
    # A long parametrized id: pytest's short summary then omits the message.
    ("assert, long test id", "import pytest\n@pytest.mark.parametrize('v', ['x' * 300])\n"
     "def test_a_rather_long_name_for_a_test_of_the_short_summary(v):\n    assert v == ''\n", "fail"),
    ("RuntimeError, long test id", "import pytest\n@pytest.mark.parametrize('v', ['x' * 300])\n"
     "def test_a_rather_long_name_for_a_test_of_the_short_summary(v):\n    raise RuntimeError(v)\n", "error"),
]
SELF_TEST_NODE = [
    ("assertion", "import assert from 'node:assert/strict';\nassert.equal(1, 2);\n", "fail"),
    ("TypeError", "null.x;\n", "error"),
    ("import failure", "import './absent-module-for-r4b.mjs';\n", "error"),
    ("passed", "console.log('x: 3 checks OK');\n", "pass"),
]


def self_test(hub_python: str | None, node: str | None, require=("pytest", "node")) -> int:
    import tempfile
    bad = 0
    with tempfile.TemporaryDirectory(prefix="q1-classify-") as d:
        cases = [("harness", n, s, e) for n, s, e in SELF_TEST_HARNESS]
        cases += [("pytest", n, s, e) for n, s, e in SELF_TEST_PYTEST] if hub_python else []
        cases += [("node", n, s, e) for n, s, e in SELF_TEST_NODE] if node else []
        for i, (kind, name, source, expect) in enumerate(cases):
            if kind == "harness":
                f = pathlib.Path(d, f"h{i}.py")
                f.write_text(source)
                r = subprocess.run([sys.executable, str(f)], capture_output=True, text=True, cwd=d)
                got, _ = classify_harness(r.returncode, r.stdout, r.stderr)
            elif kind == "pytest":
                f = pathlib.Path(d, f"test_p{i}.py")
                f.write_text(source)
                x = pathlib.Path(d, f"junit{i}.xml")
                r = subprocess.run([hub_python, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--junitxml={x}",
                                    str(f)], capture_output=True, text=True, cwd=d)
                got, _ = classify_pytest(r.returncode, r.stdout, str(x))
            else:
                f = pathlib.Path(d, f"n{i}.mjs")
                f.write_text(source)
                r = subprocess.run([node, str(f)], capture_output=True, text=True, cwd=d)
                got, _ = classify_node(r.returncode, r.stdout + r.stderr)
            ok = got == expect
            bad += not ok
            print(f"{'ok' if ok else 'MISCLASSIFIED'} [{kind}] {name}: {VERDICT[got]} (expected {VERDICT[expect]})")
    missing = [k for k, v in (("pytest", hub_python), ("node", node)) if not v]
    print(f"classifier self-test: {len(cases)} cases, {bad} misclassified"
          + (f" (not run: {', '.join(missing)})" if missing else ""))
    return 0 if bad == 0 and not set(missing) & set(require) else 1


def copy_mirror(m: pathlib.Path, node_modules: str | None) -> None:
    if m.exists():
        shutil.rmtree(m)
    m.mkdir(parents=True)
    ignore = shutil.ignore_patterns(".pio", "__pycache__", ".pytest_cache", "node_modules", "dist", "*.pyc")
    for sub in ("firmware", "hub", "frontend", "scripts", ".github"):
        shutil.copytree(REPO / sub, m / sub, ignore=ignore, symlinks=True)
    for name in ("docker-compose.yml", "docker-compose.override.yml"):
        if (REPO / name).exists():
            shutil.copyfile(REPO / name, m / name)
    (m / "firmware/.pio").mkdir()
    (m / "firmware/.pio/libdeps").symlink_to((REPO / "firmware/.pio/libdeps").resolve())
    if node_modules:
        (m / "frontend/node_modules").symlink_to(pathlib.Path(node_modules).resolve())
    (m / "w").mkdir()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("mirror", nargs="?")
    ap.add_argument("ajson", nargs="?")
    ap.add_argument("emc", nargs="?")
    ap.add_argument("hub_python", nargs="?")
    ap.add_argument("--node")
    ap.add_argument("--node-modules")
    ap.add_argument("--only")
    ap.add_argument("--self-test", action="store_true", help="classifier regression only (--hub-python, --node)")
    ap.add_argument("--hub-python", dest="hub_python_opt", help="with --self-test: the Hub's python (pytest)")
    ap.add_argument("--require", default="pytest,node",
                    help="with --self-test: runners whose cases must run (default: pytest,node)")
    a = ap.parse_args()
    if a.self_test:
        return self_test(a.hub_python_opt, a.node, tuple(x for x in a.require.split(",") if x))
    if not all((a.mirror, a.ajson, a.emc, a.hub_python)):
        ap.error("mirror, ajson, emc and hub_python are required")
    m = pathlib.Path(a.mirror).resolve()
    copy_mirror(m, a.node_modules)
    t = Targets(m, a)
    mutants = [x for x in MUTANTS if not a.only or a.only in x[0]]
    needed = sorted({x[4] for x in mutants} | {"hubflash", "hubbundle"})
    if self_test(a.hub_python, a.node) != 0:
        print("CLASSIFIER SELF-TEST FAILED -- no mutant was run")
        return 3

    print("controls (unmutated mirror):", flush=True)
    red = []
    for name in needed:
        kind, tail = getattr(t, name)()
        print(f"  {name}: {kind.upper()} {' '.join(tail)}", flush=True)
        if kind != "pass":
            red.append(name)
    if red:
        print(f"CONTROL RED: {', '.join(red)} -- no mutant was run")
        return 3

    counts = {"KILLED": 0, "SURVIVED": 0, "INCONCLUSIVE": 0, "SETUP": 0, "NOT_APPLIED": 0}
    for name, rel, old, new, target in mutants:
        path = m / rel
        text = path.read_text()
        if "%r" in new:
            new = new % str(m / SEED)
        if text.count(old) != 1:
            counts["NOT_APPLIED"] += 1
            print(f"NOT_APPLIED {name}: pattern count {text.count(old)}")
            continue
        path.write_text(text.replace(old, new))
        try:
            kind, tail = getattr(t, target)()
        finally:
            path.write_text(text)
        verdict = VERDICT[kind]
        counts[verdict] += 1
        print(f"{verdict} [{target}] {name} -- {' '.join(tail)}", flush=True)

    # The bundle itself: the shipped seed restored as ota_data_initial.bin.
    if not a.only or a.only in "R1 bundle":
        bundle = m / "hub/firmware_targets/esp32/ota_data_initial.bin"
        saved = bundle.read_bytes()
        shutil.copyfile(m / SEED, bundle)
        try:
            kind, tail = t.hubbundle()
        finally:
            bundle.write_bytes(saved)
        verdict = VERDICT[kind]
        counts[verdict] += 1
        print(f"{verdict} [hubbundle] R1 bundle: shipped seed restored as the artifact -- {' '.join(tail)}")

    total = sum(counts.values())
    print(f"mutants: {counts['KILLED']}/{total} killed, {counts['SURVIVED']} survived, "
          f"{counts['INCONCLUSIVE']} inconclusive, {counts['SETUP']} setup failures, "
          f"{counts['NOT_APPLIED']} not applied")
    return 0 if counts["KILLED"] == total else 1


if __name__ == "__main__":
    sys.exit(main())
