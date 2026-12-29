"""OTA Firmware Execution, Hub and tooling side (docs/OTA_FIRMWARE_EXECUTION.md).

Contract: docs/OTA_F1_B0_GENERATION_JOURNAL_ARCHITECTURE.md §4.4 (creation
readiness, executor values), §6.6 (v1 creation), §10.3 (NGFWID2, D5/D6),
§10.7 (Approval A: the gate accepts no executor unless told), §4.5.8
(`progress`). The node side and the cross-language run are
firmware/test/test_ota_execution.cpp and firmware/test/execution_e2e.py.

Covered here:
  * the product API's protocol selection (admission.select_protocol, used by
    POST /api/ota/update): test_fake requires an explicitly injected gate;
  * the NGFWID2 build record (src/build_identity.cpp) and its tooling
    (fwimage.embedded_identity_v2 / check_identity_v2, ota_slot_gate);
  * `progress` is accepted, counted and ignored by the Hub.
"""

from __future__ import annotations

import hashlib
import struct
import sys
from pathlib import Path

import pytest

from nodegarden.ota import admission as A
from nodegarden.ota import api
from nodegarden.ota import operations as ops
from nodegarden.ota import protocol
from nodegarden.ota.firmware_store import FirmwareStore

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_ota_admission import NODE, TEST_GATE, World, count  # noqa: E402
from ota_operation_fixtures import database  # noqa: E402

FIRMWARE_DIR = Path(__file__).resolve().parents[2] / "firmware"
sys.path.insert(0, str(FIRMWARE_DIR / "scripts"))
import fwimage  # noqa: E402

VERSION, BUILD = "0.5.0-qual.1", "fe1b2c3"
REC = f"NGFWID2|{VERSION}|{BUILD}|target=esp32|session=1|ota=1|jr=1|jw=1|dv=1|"


def candidate(record: str = REC) -> bytes:
    """The same profile as firmware/test/execution_e2e.py."""
    head = bytearray(24)
    head[0], head[1], head[2], head[3] = 0xE9, 2, 2, 0x20
    struct.pack_into("<I", head, 4, 0x40080400)
    head[8], head[23] = 0xEE, 1
    seg0 = bytearray(512)
    struct.pack_into("<I", seg0, 0, 0xABCD5432)
    seg0[48:48 + len(record) + 1] = record.encode() + b"\0"
    seg1 = bytes(((i * 7 + 3) & 0xFF) for i in range(5000))
    body = bytearray(head)
    checksum = 0xEF
    for addr, data in ((0x3F400020, bytes(seg0)), (0x40080000, seg1)):
        body += struct.pack("<II", addr, len(data)) + data
        for b in data:
            checksum ^= b
    end = (len(body) + 1 + 15) & ~15
    body += bytes(end - len(body))
    body[end - 1] = checksum
    body += hashlib.sha256(body).digest()
    return bytes(body)


@pytest.fixture
def db(tmp_path):
    return database(tmp_path)


# ── product API: protocol selection ─────────────────────────────────────────

def test_production_protocol_selection_refuses_test_fake(db):
    World(db)  # a live, v1-compatible session reporting test_fake
    conn = db.get_connection()
    assert A.select_protocol(conn, NODE, ops.PRODUCTION_GATE) is None
    assert A.select_protocol(conn, NODE, TEST_GATE) == 1
    # A gate open for everything but executors (Approval A default) is legacy too.
    assert A.select_protocol(conn, NODE, ops.OtaGate(lambda: True, lambda c, n: True)) is None
    assert A.select_protocol(conn, "abcdef", TEST_GATE) is None  # no session: legacy


def test_select_protocol_requires_the_session_executor(db):
    World(db, executor="absent")
    assert A.select_protocol(db.get_connection(), NODE, TEST_GATE) is None


def _api(db, store, gate, sha):
    body = api.UpdateRequest(node_ids=[NODE], artifact_sha256=sha)
    return api.trigger_update(body, db=db, store=store, gate=gate, ota_events=None)


def test_the_api_accepts_test_fake_only_under_an_injected_gate(db, tmp_path):
    from datetime import datetime, timezone
    w = World(db)
    w.clock.t = datetime.now(timezone.utc).replace(microsecond=0)  # the API creates at the real time
    w.refresh()
    store = FirmwareStore(str(tmp_path / "fw"))
    sha = store.store(candidate(), VERSION, BUILD)["sha256"]
    # Production refuses the fake executor.
    out = _api(db, store, ops.PRODUCTION_GATE, sha)
    assert out["results"][0]["status"] == "rejected"
    assert out["results"][0]["reason_code"] == "node_ota_unsupported"
    assert count(db, "ota_operations") == 0
    # The default executor predicate also refuses it.
    opened = ops.OtaGate(lambda: True, ops.PRODUCTION_GATE.node_capable)
    out = _api(db, store, opened, sha)
    assert out["results"][0]["status"] == "rejected"
    assert count(db, "ota_operations") == 0
    # An injected test gate: the v1 path (§6.6).
    out = _api(db, store, TEST_GATE, sha)
    assert out["results"][0]["status"] == "created", out
    row = db.get_connection().execute("SELECT protocol_v, op_seq, fingerprint FROM ota_operations").fetchone()
    assert row["protocol_v"] == 1 and row["op_seq"] == 1 and len(row["fingerprint"]) == 64


def test_a_node_without_a_session_stays_legacy_under_the_test_gate(db, tmp_path):
    from ota_operation_fixtures import add_node
    add_node(db, "abcdef")
    store = FirmwareStore(str(tmp_path / "fw"))
    sha = store.store(candidate(), VERSION, BUILD)["sha256"]
    body = api.UpdateRequest(node_ids=["abcdef"], artifact_sha256=sha)
    out = api.trigger_update(body, db=db, store=store, gate=TEST_GATE, ota_events=None)
    assert out["results"][0]["status"] == "rejected"  # legacy node_capable: false
    assert count(db, "ota_operations") == 0


def test_the_route_dependency_is_the_production_gate():
    assert api.get_ota_gate() is ops.PRODUCTION_GATE


# ── progress (§4.5.8) ──────────────────────────────────────────────────────

def test_progress_is_counted_and_ignored(db):
    w = World(db)
    op = w.dispatched()
    msg = protocol.encode("status", {"cmd": "ota", "status": "progress", "ota_v": 1,
                                     "command_id": op["command_id"], "node_generation": op["node_generation"],
                                     "op_seq": op["op_seq"], "bytes": 4096, "total": 1084704})
    before = w.op(op["operation_id"])["state"]
    r = w.svc.on_status(NODE, msg)
    assert r.outcome == "progress_ignored" and not r.publish
    assert w.svc.counters["progress_ignored"] == 1
    assert w.op(op["operation_id"])["state"] == before
    assert count(db, "ota_event_receipts") == 0


# ── NGFWID2 (D-8) ───────────────────────────────────────────────────────────

def test_the_build_record_compiles_ngfwid2():
    source = (FIRMWARE_DIR / "src" / "build_identity.cpp").read_text(encoding="utf-8")
    assert 'const char ng_fw_identity[] = "NGFWID1|" FW_VERSION "|" FW_BUILD_HASH "|";' in source
    assert '"NGFWID2|" FW_VERSION "|" FW_BUILD_HASH "|target=" NG_FIRMWARE_TARGET' in source
    assert '"|session=1|ota=1|jr=1|jw=1|dv=" NG_FWID2_DV "|"' in source
    # dv=1 only where the image confirms through T08-T10
    # (NG_OTA_DEFERRED_VALIDATION, docs/OTA_POST_BOOT_RECOVERY.md); the bench
    # builds override verifyRollbackLater() too but confirm by a timer: dv=0.
    assert "#if defined(NG_OTA_DEFERRED_VALIDATION)\n#define NG_FWID2_DV \"1\"" in source
    assert "#if defined(NG_OTA_BENCH)\n#define NG_FWID2_DV" not in source
    meta = (FIRMWARE_DIR / "scripts" / "build_meta.py").read_text(encoding="utf-8")
    assert 'IDENTITY2_SYMBOL = "ng_fw_identity2"' in meta


def _env_defines():
    """Each env's effective -D names: its build_flags (the base env's
    substituted) minus its build_unflags. PlatformIO's own handling of
    build_unflags is proven by the build itself: ota_slot_gate.py checks the
    linked image's NGFWID2 dv against the defines, and ota_boot_esp.h refuses
    a bench build that still defines NG_OTA_DEFERRED_VALIDATION."""
    import configparser
    import re
    ini = configparser.ConfigParser(interpolation=None)
    ini.read(FIRMWARE_DIR / "platformio.ini", encoding="utf-8")
    base = ini["env:esp32-node"]["build_flags"]

    def names(text):
        return set(re.findall(r"-D\s*([A-Za-z_][A-Za-z0-9_]*)", text))

    out = {}
    for section in ini.sections():
        if not section.startswith("env:"):
            continue
        flags = ini[section].get("build_flags", "").replace("${env:esp32-node.build_flags}", base)
        out[section[4:]] = names(flags) - names(ini[section].get("build_unflags", ""))
    return ini, out


# Package 5 (docs/OTA_RELEASE_ENABLEMENT.md): (executor linked, dv=1) per env.
# Every env must be listed: a new env is a reviewed OTA role decision.
OTA_ROLE = {
    "esp32-node": (True, True),
    "esp32-node-release": (True, True),
    "esp32-node-debug": (True, True),
    "esp32-node-ota-bench-withhold": (False, False),
    "esp32-node-ota-bench-confirm": (False, False),
    "esp32-node-ota-qual": (True, False),
    "esp32-node-ota-qual-dv": (True, True),
}


def test_the_regular_firmware_is_the_ota_role():
    """Executor and deferred validation are the base env's flags, so the
    development, debug and release envs are one universal OTA role; the
    bench envs and the executor-only qualification env remove them."""
    ini, defines = _env_defines()
    assert ini["platformio"]["default_envs"].strip() == "esp32-node"
    assert set(defines) == set(OTA_ROLE)
    for env, (executor, dv) in OTA_ROLE.items():
        assert ("NG_OTA_EXECUTOR_ESP" in defines[env]) is executor, env
        assert ("NG_OTA_DEFERRED_VALIDATION" in defines[env]) is dv, env
    # Exactly one release env, and it carries the regular role.
    assert [e for e, d in defines.items() if "NG_RELEASE_BUILD" in d] == ["esp32-node-release"]
    # The two verifyRollbackLater() overrides never meet.
    for env, d in defines.items():
        assert not {"NG_OTA_BENCH", "NG_OTA_DEFERRED_VALIDATION"} <= d, env
        assert ("NG_OTA_BENCH" in d) is env.startswith("esp32-node-ota-bench-"), env


def test_deferred_validation_is_a_guarded_build():
    """The second verifyRollbackLater() override (Post-Boot) is C-linkage,
    guarded by NG_OTA_DEFERRED_VALIDATION and refused with a bench build. The
    former release #error is superseded by Package 5 (owner decision)."""
    import re
    src = FIRMWARE_DIR / "src" / "ota"
    body = (src / "ota_boot_esp.cpp").read_text(encoding="utf-8")
    guard = body.index("#if defined(NG_OTA_DEFERRED_VALIDATION)")
    assert guard < body.index('extern "C" bool verifyRollbackLater() { return true; }')
    assert len(re.findall(r"bool\s+verifyRollbackLater\s*\(", body)) == 1
    head = (src / "ota_boot_esp.h").read_text(encoding="utf-8")
    assert "#if defined(NG_OTA_BENCH)\n#error" in head
    assert "NG_RELEASE_BUILD" not in head
    assert "NG_RELEASE_BUILD" not in (src / "ota_exec_esp.h").read_text(encoding="utf-8")


def test_credential_source_is_independent_of_the_ota_role():
    """main.cpp picks the credential header by its own flags only: release,
    bench and qualification images take the placeholders, the development
    and debug envs keep dev_secrets.h although they carry the OTA role."""
    main = (FIRMWARE_DIR / "src" / "main.cpp").read_text(encoding="utf-8")
    start = main.index("#if defined(NG_RELEASE_BUILD)")
    chain = main[start:main.index('#include "config.h"', start)]
    directives = [line.strip() for line in chain.splitlines() if line.strip().startswith("#")]
    assert not [d for d in directives if "NG_OTA_EXECUTOR_ESP" in d or "NG_OTA_DEFERRED_VALIDATION" in d]
    placeholders = chain.index("#elif defined(NG_PLACEHOLDER_SECRETS)")
    assert '#include "dev_secrets.example.h"' in chain[placeholders:chain.index("#else", placeholders)]
    _, defines = _env_defines()
    for env, d in defines.items():
        example = bool({"NG_RELEASE_BUILD", "NG_OTA_BENCH", "NG_PLACEHOLDER_SECRETS"} & d)
        assert example is (env not in ("esp32-node", "esp32-node-debug")), env


def test_embedded_identity_v2_parses_and_checks():
    img = candidate()
    rec = fwimage.embedded_identity_v2(img)
    assert rec == {"version": VERSION, "build_hash": BUILD, "target": "esp32", "session": (1,), "ota": (1,),
                   "jr": (1,), "jw": (1,), "dv": 1}
    assert fwimage.check_identity_v2(img, VERSION, BUILD, "esp32", 1) == rec
    with pytest.raises(fwimage.ImageError, match="dv is 1"):
        fwimage.check_identity_v2(img, VERSION, BUILD, "esp32", 0)
    with pytest.raises(fwimage.ImageError, match="version"):
        fwimage.check_identity_v2(img, "0.5.1", BUILD, "esp32", 1)
    with pytest.raises(fwimage.ImageError, match="target"):
        fwimage.check_identity_v2(img, VERSION, BUILD, "esp32s3", 1)


@pytest.mark.parametrize("record,match", [
    (REC.replace("session=1", "session=01"), "malformed"),
    (REC.replace("ota=1", "ota=2,1"), "ascending"),
    (REC.replace("jr=1", "jr=1,2,3,4,5"), "malformed"),
    (REC.replace("jw=1", "jw=256"), "1..255"),
    (REC.replace("dv=1", "dv=2"), "malformed"),
    (REC.replace("target=esp32", "target=ESP32"), "malformed"),
    (REC[:-1], "malformed"),
])
def test_malformed_ngfwid2_is_refused(record, match):
    with pytest.raises(fwimage.ImageError, match=match):
        fwimage.embedded_identity_v2(candidate(record))


def test_ngfwid2_must_be_unique_and_present():
    img = candidate()
    with pytest.raises(fwimage.ImageError, match="2 NGFWID2"):
        fwimage.embedded_identity_v2(img + img)
    with pytest.raises(fwimage.ImageError, match="0 NGFWID2"):
        fwimage.embedded_identity_v2(candidate(record=""))


def test_the_candidate_profile_is_one_fwimage_accepts():
    img = candidate()
    assert fwimage.inspect_app_image(img)["image_length"] == len(img)


def test_the_slot_gate_reads_target_and_dv_from_the_build():
    import importlib.util
    spec = importlib.util.spec_from_file_location("ota_slot_gate_src", FIRMWARE_DIR / "scripts" / "ota_slot_gate.py")
    text = spec.loader.get_source("ota_slot_gate_src")
    # The module runs as a SCons script; its pure helper is checked by source.
    assert "def build_identity2(env):" in text
    assert "check_identity_v2(payload, version, build_hash," in text
    assert 'build_identity2(env))' in text


# ── gating (§0.5 item 9) ──────────────────────────────────────────────────

def test_the_build_advertises_ready_only_with_executor_and_deferred_validation():
    """Package 5: `ready` iff the real executor is linked AND the image
    confirms through T08-T10 (dv=1); the test executor wins in host builds;
    every other build stays `absent`. The token is a build constant."""
    hello = (FIRMWARE_DIR / "src" / "ota" / "ota_hello.h").read_text(encoding="utf-8")
    test_guard = hello.index("#if defined(NG_OTA_TEST_EXECUTOR)")
    fake = hello.index('const char* const kExecutorToken = "test_fake";')
    ready_guard = hello.index("#elif defined(NG_OTA_EXECUTOR_ESP) && defined(NG_OTA_DEFERRED_VALIDATION)")
    ready = hello.index('const char* const kExecutorToken = "ready";')
    other = hello.index("#else", ready)
    absent = hello.index('const char* const kExecutorToken = "absent";')
    assert test_guard < fake < ready_guard < ready < other < absent
    assert hello.count("kExecutorToken = ") == 3
    assert "OtaJournal::Executor::Ready;" in hello[ready_guard:other]
    # Which envs that makes `ready` (the regular firmware) and `absent`.
    _, defines = _env_defines()
    ready_envs = sorted(e for e, d in defines.items()
                        if {"NG_OTA_EXECUTOR_ESP", "NG_OTA_DEFERRED_VALIDATION"} <= d)
    assert ready_envs == ["esp32-node", "esp32-node-debug", "esp32-node-ota-qual-dv", "esp32-node-release"]
    assert all("NG_OTA_TEST_EXECUTOR" not in d for d in defines.values())
