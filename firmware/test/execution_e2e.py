#!/usr/bin/env python3
"""Cross-language Firmware Execution: the firmware's production v1 owner,
OTA core and the REAL ESP32 executor adapter against the PRODUCTION Hub.

    $HUB_PYTHON test/execution_e2e.py <admission_e2e_node binary built with
                                       -DNG_OTA_EXECUTOR_ESP and test/idf_shim>

Node side: test/admission_e2e_node.cpp started with an artifact file: the
production mqtt_client.cpp owner binds src/ota/ota_exec_esp.cpp over the IDF
host shim (test/idf_shim: in-memory flash with the partitions.csv layout and
B-5 otadata, esp_ota_*, an lwIP socket and resolver with timing knobs). Its
artifact server serves exactly the
bytes the Hub's FirmwareStore serves for the artifact (open_artifact, the
descriptor the /api/ota/artifacts/<sha>.bin route streams from).

Hub side: the admission E2E's production Hub (test/admission_e2e.py: SQLite
migrated to head, SessionHandler, discovery, create_operation(protocol_v=1)
with a real FirmwareStore holding a v1 candidate, DeliveryEngine,
AckHandler -> AdmissionService ledger and H3-B), behind an injected TEST
gate accepting only `test_fake`.

The shared candidate fixture uses the same layout rules fwimage.py enforces
and is checked by fwimage.inspect_app_image before use; its NGFWID2 record
declares the bound labels, session/ota/jr/jw 1 and dv=1. No broker, no
network, no device, no flash.

Exit status: 0 all checks passed, 1 a check failed.
"""

from __future__ import annotations

import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))
import admission_e2e as A  # noqa: E402
import fwimage  # noqa: E402
from admission_e2e import BUILD, CMD, STATUS, VERSION, candidate, check, kinds, pump  # noqa: E402


class Node(A.Node):
    def __init__(self, binary: str, store: str, seed: int, artifact: str) -> None:
        import subprocess
        self.p = subprocess.Popen([binary, store, str(seed), artifact], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1)
        self.now_ms = 0
        self.info = {}

    def cmd(self, line: str):
        # EXEC lines are this harness's; everything else as the admission node.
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
            elif out.split(" ", 1)[0] in ("JOURNAL", "STATE", "COUNTERS", "EXEC"):
                self.info[out.split()[0]] = out.split()[1:]
            elif out.startswith("ERROR"):
                raise RuntimeError(out)

    def exec(self) -> dict:
        # activation: sessionRestartWanted(); restart: the loop's selection
        # (0 none, 1 now / offline, 2 after flush / connected).
        self.cmd("exec")
        k = ("begins", "set_boots", "otadata_writes", "running_programmed", "dest_matches", "activation",
             "restart", "passes", "blocking", "halted", "wifi")
        return dict(zip(k, (int(v) for v in self.info["EXEC"])))


class Hub(A.Hub):
    def served(self) -> bytes:
        """The bytes the artifact route streams (FirmwareStore.open_artifact)."""
        artifact, fd = self.store.open_artifact(self.sha)
        try:
            chunks = []
            while True:
                b = os.read(fd, 65536)
                if not b:
                    return b"".join(chunks)
                chunks.append(b)
        finally:
            os.close(fd)


def ready(binary: str, wd: str, image: bytes, served: bytes | None = None, seed: int = 1):
    store = os.path.join(wd, "nvs.txt")
    art = os.path.join(wd, "artifact.bin")
    from types import SimpleNamespace
    hub = Hub(SimpleNamespace(now_ms=0), wd, image)  # the node starts once the served bytes exist
    with open(art, "wb") as f:
        f.write(served if served is not None else hub.served())
    node = Node(binary, store, seed, art)
    hub.node = node
    hub.discover_and_finalize()
    node.cmd(f"cfg {hub.generation()}")
    pump(node, hub, node.cmd("establish"))
    return node, hub, store, art


def dispatch(node, hub):
    created = hub.create()
    op_id = created.operation["operation_id"]
    hub.deliver()
    (_, ota), = hub.take()
    node.cmd(f"deliver {CMD} {ota}")
    return op_id, ota


def run(node, hub, rounds: int = 8, drop=None, step_ms: int = 0):
    """Loop passes; with step_ms each round first moves the clock (the
    download's timers run on it, as on the device)."""
    seen = []
    for _ in range(rounds):
        if step_ms:
            pump(node, hub, node.cmd(f"advance {step_ms}"), drop=drop, seen=seen)
        pump(node, hub, node.cmd("iter 10"), drop=drop, seen=seen)
    return seen


def failed_fields(seen) -> dict:
    import json
    for s, t, p in seen:
        if s == "node" and t == STATUS and A.status_kind(p) == "failed":
            return json.loads(p)
    return {}


# ── Scenarios ────────────────────────────────────────────────────────────────

def candidate_profile() -> None:
    img = candidate()
    info = fwimage.inspect_app_image(img)
    check(info["image_length"] == len(img), "IMG-1", "fwimage accepts the E2E candidate (L = size)")
    check(img.count(b"NGFWID2|") == 1, "IMG-2", "exactly one NGFWID2 record")


def install(binary: str) -> None:
    with tempfile.TemporaryDirectory(prefix="exe_e2e_") as wd:
        img = candidate()
        node, hub, store, art = ready(binary, wd, img)
        check(hub.served() == img, "X-0", "the Hub serves exactly the stored candidate")
        check(node.journal()[0] == "idle", "X-1", f"baseline: idle ({node.journal()})")
        op_id, _ = dispatch(node, hub)
        seen = run(node, hub)
        statuses = kinds(seen, "node", STATUS)
        check(statuses[:2] == ["admission_request", "accepted"], "X-2", f"admitted ({statuses[:3]})")
        check("progress" in statuses, "X-3", "a progress message while downloading (Hub ignores it)")
        check(hub.admission.counters["progress_ignored"] >= 1, "X-3b", "the Hub accepted and ignored progress")
        check("installed" in statuses and "failed" not in statuses, "X-4", f"installed, no failure ({statuses})")
        check(node.journal()[1] == "4", "X-5", f"node SELECTED ({node.journal()})")
        ex = node.exec()
        check(ex["begins"] == 1 and ex["set_boots"] == 1 and ex["otadata_writes"] == 1, "X-6",
              f"one esp_ota_begin, one set_boot, one otadata write ({ex})")
        check(ex["dest_matches"] == 1 and ex["running_programmed"] == 0, "X-7",
              "the inactive slot holds the artifact; the running slot was never programmed")
        op = hub.op(op_id)
        check(op["state"] == "installed", "X-8", f"H3-B installed ({op['state']})")
        check(op["installed_app_sha256"] == hub.sha and op["installed_image_len"] == len(img), "X-9",
              "the reported installed pair is the bound artifact (M4)")
        rec = hub.one("SELECT final, disposition FROM ota_event_receipts WHERE event_seq = 2")
        check(rec is not None and rec["final"] == 1 and rec["disposition"] == "applied", "X-10",
              "ledger: installed final / applied")
        check(ex["activation"] == 1, "X-11", "the final receipt reaches the activation boundary: restart wanted")
        check(op["state"] not in ("verifying", "succeeded"), "X-12", "no confirmation is claimed (Post-Boot)")
        node.close()


def receipt_replay(binary: str) -> None:
    """The installed receipt is lost: the node republishes; the ledger replays."""
    with tempfile.TemporaryDirectory(prefix="exe_e2e_") as wd:
        node, hub, store, art = ready(binary, wd, candidate())
        op_id, _ = dispatch(node, hub)
        lost = {"n": 0}

        def drop(direction, topic, payload):
            import json
            if direction == "hub" and topic == CMD and '"ota_receipt"' in payload \
                    and json.loads(payload).get("event_seq") == 2 and lost["n"] == 0:
                lost["n"] += 1
                return True
            return False
        run(node, hub, drop=drop)
        check(lost["n"] == 1 and node.journal()[1] == "4", "RP-1", "installed receipt lost; SELECTED")
        rows = hub.one("SELECT COUNT(*) FROM ota_event_receipts")[0]
        seen = pump(node, hub, node.cmd("advance 5000"))
        check(node.exec()["activation"] == 0, "RP-2", "no restart before the receipt or 10 s")
        seen = pump(node, hub, node.cmd("advance 11000"), seen=seen)
        check(kinds(seen, "node", STATUS).count("installed") >= 1, "RP-3", "installed republished")
        check(hub.one("SELECT COUNT(*) FROM ota_event_receipts")[0] == rows, "RP-4",
              "the ledger replays the stored final receipt (no second row)")
        check(hub.op(op_id)["state"] == "installed", "RP-5", "H3-B unchanged by the replay")
        check(node.exec()["activation"] == 1, "RP-6", "activation after the replayed final receipt / 10 s")
        node.close()


def check_hub_refusal(binary: str, image: bytes, cid: str, reason: str) -> None:
    with tempfile.TemporaryDirectory(prefix="exe_e2e_") as wd:
        node, hub, _, _ = ready(binary, wd, image)
        try:
            hub.create(gate=hub.ops.PRODUCTION_GATE)
            refused = None
        except hub.ops.OtaRefused as exc:
            refused = exc.code
        check(refused == reason, cid + "-bind", f"expected {reason}, got {refused}")
        check(hub.one("SELECT COUNT(*) FROM ota_operations")[0] == 0, cid + "-create", "no operation created")
        node.close()


def failures(binary: str) -> None:
    incompatible = {
        "label": (f"NGFWID2|0.5.0-other|{BUILD}|target=esp32|session=1|ota=1|jr=1|jw=1|dv=1|",
                  "artifact_identity_mismatch"),
        "dv0": (f"NGFWID2|{VERSION}|{BUILD}|target=esp32|session=1|ota=1|jr=1|jw=1|dv=0|",
                "artifact_dv_missing"),
    }
    cases = [
        ("FD", "drop_at 3000", None, "download", "http_error", 3000),
        ("FE", "eof_at 2048", None, "download", "short_body", 2048),
        ("FW", "write_fail_at 2500", None, "download", "write_failed", None),
        ("FV", "end_fail 1", None, "verify", "image_invalid", "size"),
        ("FT", None, "tamper", "verify", "checksum_mismatch", "size"),
        ("FL", None, "label", "verify", "checksum_mismatch", "size"),
        ("FC", None, "dv0", "verify", "checksum_mismatch", "size"),
    ]
    for cid, knob, variant, phase, reason, nbytes in cases:
        with tempfile.TemporaryDirectory(prefix="exe_e2e_") as wd:
            img = candidate()
            served = None
            if variant == "tamper":
                served = bytearray(img)
                served[700] ^= 0x10
                served = bytes(served)
            elif variant in incompatible:
                record, refusal = incompatible[variant]
                served = candidate(record)
                check_hub_refusal(binary, served, cid, refusal)
                # Dispatch the valid image below. Substituted bytes fail SHA-256
                # before D5/D6. test_ota_execution.cpp's D5-label and D6-dv0
                # bind the fixture digest and reach those checks on the device.
            node, hub, store, art = ready(binary, wd, img, served)
            if knob:
                node.cmd(f"shim {knob}")
            op_id, _ = dispatch(node, hub)
            # A stalled body fails after OtaHttp::kStallMs on the clock.
            seen = run(node, hub, step_ms=1000 if knob and knob.startswith("drop_at") else 0)
            f = failed_fields(seen)
            want = len(img) if nbytes == "size" else nbytes
            check(f.get("phase") == phase and f.get("reason") == reason and f.get("bytes") == want, cid + "-1",
                  f"failed / {phase} / {reason} / bytes {want} ({f})")
            op = hub.op(op_id)
            check(op["state"] == "failed" and op["outcome_reason"] == reason, cid + "-2",
                  f"H3-B failed / {reason} ({op['state']}, {op['outcome_reason']})")
            ex = node.exec()
            check(ex["set_boots"] == 0 and ex["otadata_writes"] == 0 and ex["running_programmed"] == 0
                  and ex["activation"] == 0, cid + "-3", f"no switch, no restart, running untouched ({ex})")
            check(node.journal()[0] == "idle", cid + "-4", f"retired after the final receipts ({node.journal()})")
            node.close()


def switch_refused(binary: str) -> None:
    """set_boot fails on a first-USB otadata (blank sector 1): AMBIG -> UNRESOLVED."""
    with tempfile.TemporaryDirectory(prefix="exe_e2e_") as wd:
        node, hub, store, art = ready(binary, wd, candidate())
        node.cmd("shim set_boot error")
        op_id, _ = dispatch(node, hub)
        seen = run(node, hub)
        statuses = kinds(seen, "node", STATUS)
        check("installed" not in statuses and "failed" not in statuses, "SR-1",
              f"no outcome event without a witness ({statuses})")
        # T07 wrote UNRESOLVED (switch_ambiguous); every present slot (1) is
        # final, so the Hub decides an automatic baseline from `unresolved`
        # (§5.5.1/§5.5.2) on the node's refresh hello: never an outcome.
        row = hub.one("SELECT expect_journal, kind FROM ota_baselines ORDER BY decided_at DESC, rowid DESC LIMIT 1")
        check(row is not None and row["expect_journal"] == "unresolved" and row["kind"] == "automatic", "SR-2",
              f"the node reported UNRESOLVED; automatic baseline from it ({tuple(row) if row else None})")
        check(node.exec()["activation"] == 1, "SR-3", "restart at once (recovery decides)")
        check(hub.op(op_id)["state"] in ("downloading", "dispatched"), "SR-4",
              f"the Hub waits for its deadline: never installed / success ({hub.op(op_id)['state']})")
        node.close()


def power_cut(binary: str) -> None:
    """A reboot mid-download: R-A2 (interrupted, bytes unknown); nothing selected."""
    with tempfile.TemporaryDirectory(prefix="exe_e2e_") as wd:
        node, hub, store, art = ready(binary, wd, candidate())
        op_id, ota = dispatch(node, hub)
        pump(node, hub, node.cmd("iter 1"))  # admission
        check(node.journal()[1] == "2", "PC-1", f"AUTHORIZED ({node.journal()})")
        node.cmd("iter 2")  # begin + a few blocks
        node.close()
        node = Node(binary, store, 2, art)
        hub.node = node
        node.cmd(f"cfg {hub.generation()}")
        seen = pump(node, hub, node.cmd("establish"))
        seen += run(node, hub, rounds=2)
        f = failed_fields(seen)
        check(f.get("phase") == "download" and f.get("reason") == "interrupted" and "bytes" not in f, "PC-2",
              f"R-A2 failed / download / interrupted / bytes omitted ({f})")
        op = hub.op(op_id)
        check(op["state"] == "failed" and op["outcome_reason"] == "interrupted", "PC-3",
              f"H3-B failed / interrupted ({op['state']})")
        check(node.exec()["set_boots"] == 0, "PC-4", "nothing selected")
        node.close()


def to_verified(node, hub):
    """Dispatch, then single loop passes until T04 VERIFIED is durable."""
    op_id, _ = dispatch(node, hub)
    pump(node, hub, node.cmd("iter 1"))  # admission: T01, request, T02
    for _ in range(400):
        if node.journal()[1] == "3":
            break
        node.cmd("one")
    return op_id


def offline_restart(binary: str) -> None:
    """Acceptance F2: every OTA restart disposition is honoured with Wi-Fi
    down, by the loop's own selection, without a receipt or a reconnection;
    never a second boot selection."""
    # The independent review's probe: boot selection succeeds, the T06
    # write fails DEFINITELY, Wi-Fi is down.
    with tempfile.TemporaryDirectory(prefix="exe_e2e_") as wd:
        node, hub, store, art = ready(binary, wd, candidate(seg1_len=50000))
        to_verified(node, hub)
        check(node.journal()[1] == "3", "OR-0", f"VERIFIED ({node.journal()})")
        node.cmd("wifi_down")
        node.cmd("fault fail")
        node.cmd("one")
        ex = node.exec()
        check(ex["set_boots"] == 1 and ex["halted"] == 1 and ex["wifi"] == 0, "OR-1",
              f"selected, T06 not durable, Core halted, Wi-Fi down ({ex})")
        check(ex["restart"] == 1, "OR-2", f"the same loop pass selects an immediate restart ({ex})")
        for _ in range(20):
            node.cmd("advance 1000")
        ex = node.exec()
        check(ex["set_boots"] == 1 and ex["otadata_writes"] == 1 and ex["running_programmed"] == 0, "OR-3",
              f"never a second selection, running image untouched ({ex})")
        node.close()
    # UNCERTAIN execution-journal writes, offline: T04 (torn) and T05 (torn).
    for cid, knob in (("OR-T04", None), ("OR-T05", "drop_at 3000")):
        with tempfile.TemporaryDirectory(prefix="exe_e2e_") as wd:
            node, hub, store, art = ready(binary, wd, candidate())
            if knob:
                node.cmd(f"shim {knob}")
            dispatch(node, hub)
            pump(node, hub, node.cmd("iter 1"))
            check(node.journal()[1] == "2", cid + "-0", f"AUTHORIZED ({node.journal()})")
            node.cmd("wifi_down")
            node.cmd("fault torn")
            for _ in range(40):
                node.cmd("advance 1000")
                if node.exec()["restart"]:
                    break
            ex = node.exec()
            check(ex["restart"] == 1 and ex["halted"] == 1 and ex["set_boots"] == 0 and ex["wifi"] == 0, cid,
                  f"UNCERTAIN execution write offline: restart now, nothing selected ({ex})")
            node.close()
    # Selection with an UNRESOLVED witness (no event): restart at once, offline.
    with tempfile.TemporaryDirectory(prefix="exe_e2e_") as wd:
        node, hub, store, art = ready(binary, wd, candidate(seg1_len=50000))
        node.cmd("shim set_boot error")
        to_verified(node, hub)
        node.cmd("wifi_down")
        node.cmd("one")
        ex = node.exec()
        check(ex["restart"] == 1 and ex["set_boots"] == 1, "OR-U", f"UNRESOLVED offline: restart now ({ex})")
        node.close()
    # Ordinary selection offline: `installed` cannot be sent; restart 10 s
    # after T06 without a receipt (the activation boundary).
    with tempfile.TemporaryDirectory(prefix="exe_e2e_") as wd:
        node, hub, store, art = ready(binary, wd, candidate(seg1_len=50000))
        to_verified(node, hub)
        node.cmd("wifi_down")
        node.cmd("one")
        ex = node.exec()
        check(ex["set_boots"] == 1 and ex["restart"] == 0 and node.journal()[1] == "4", "OR-A1",
              f"SELECTED, waiting for the receipt ({ex}, {node.journal()})")
        node.cmd("advance 9000")
        check(node.exec()["restart"] == 0, "OR-A2", "not before 10 s")
        node.cmd("advance 1000")
        ex = node.exec()
        check(ex["restart"] == 1 and ex["set_boots"] == 1, "OR-A3", f"offline restart at 10 s ({ex})")
        node.close()
    # Connected: the same dispositions restart after flushing MQTT.
    with tempfile.TemporaryDirectory(prefix="exe_e2e_") as wd:
        node, hub, store, art = ready(binary, wd, candidate(seg1_len=50000))
        to_verified(node, hub)
        node.cmd("fault fail")
        node.cmd("one")
        ex = node.exec()
        check(ex["restart"] == 2 and ex["wifi"] == 1 and ex["halted"] == 1, "OR-C",
              f"connected: restart after the flush ({ex})")
        node.close()


def slow_acquisition(binary: str) -> None:
    """Acceptance F1 end to end: a dribbled response head fails at the
    acquisition deadline while the loop keeps running; slow name resolution
    and connect within it still install."""
    with tempfile.TemporaryDirectory(prefix="exe_e2e_") as wd:
        node, hub, store, art = ready(binary, wd, candidate())
        node.cmd("shim gap_ms 4999")
        op_id, _ = dispatch(node, hub)
        seen = run(node, hub, rounds=14, step_ms=1000)
        f = failed_fields(seen)
        check(f.get("phase") == "download" and f.get("reason") == "http_error" and f.get("bytes") == 0, "SA-1",
              f"failed / download / http_error / 0 ({f})")
        check(hub.op(op_id)["state"] == "failed", "SA-2", f"H3-B failed ({hub.op(op_id)['state']})")
        ex = node.exec()
        check(ex["blocking"] == 0 and ex["begins"] == 1 and ex["set_boots"] == 0, "SA-3",
              f"no call that could wait; nothing selected ({ex})")
        node.close()
    with tempfile.TemporaryDirectory(prefix="exe_e2e_") as wd:
        node, hub, store, art = ready(binary, wd, candidate())
        node.cmd("shim dns_ms 3000")
        node.cmd("shim connect_ms 3000")
        op_id, _ = dispatch(node, hub)
        seen = run(node, hub, rounds=10, step_ms=1000)
        statuses = kinds(seen, "node", STATUS)
        check("installed" in statuses, "SA-4", f"slow DNS + connect: installed ({statuses})")
        check(node.exec()["blocking"] == 0, "SA-5", "no call that could wait")
        node.close()


def production_gate() -> None:
    from nodegarden.ota.operations import PRODUCTION_GATE
    check(PRODUCTION_GATE.accepts_executor("ready") and not PRODUCTION_GATE.accepts_executor("test_fake"),
          "PG-1", "the production gate accepts the ready executor and refuses the test executor")


def main(binary: str) -> int:
    candidate_profile()
    install(binary)
    receipt_replay(binary)
    failures(binary)
    switch_refused(binary)
    power_cut(binary)
    offline_restart(binary)
    slow_acquisition(binary)
    production_gate()
    print(f"execution e2e: {A.checks} checks, {A.failures} failed")
    return 0 if A.failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
