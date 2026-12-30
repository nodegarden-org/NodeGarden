#!/usr/bin/env python3
"""Cross-language Post-Boot Validation, Confirmation and Recovery
(docs/OTA_POST_BOOT_RECOVERY.md): the firmware's production v1 owner, OTA
core, REAL executor adapter and REAL trial controls, across several node
boots, against the PRODUCTION Hub ledger, H3-B lifecycle and health
verification.

    $HUB_PYTHON test/post_boot_e2e.py <admission_e2e_node binary built with
        -DNG_OTA_EXECUTOR_ESP -DNG_OTA_DEFERRED_VALIDATION and test/idf_shim>

Node side: test/admission_e2e_node.cpp started with an artifact file AND a
device file. Each node process is one boot of the same device: the journal
(file-backed fake NVS) and the shim's flash / otadata persist; at start the
pinned bootloader model runs (PENDING_VERIFY -> ABORTED, NEW ->
PENDING_VERIFY, the load fallback); the production owner then runs the
post-boot rows (recoverEarly before MQTT, the first service at CONNACK
before the hello), T09 / T10 / §9.4 through src/ota/ota_boot_esp.cpp over the
shim's app_update model, and the H3-B health observations.

Hub side: the admission / execution E2E Hub (SQLite migrated to head,
SessionHandler, discovery, create_operation(protocol_v=1), FirmwareStore,
DeliveryEngine, AckHandler -> AdmissionService ledger + H3-B,
operations.observe_telemetry for health, reconcile_deadlines), behind the
injected TEST gate accepting only `test_fake`. Its clock is continuous across
node reboots. A Hub restart rebuilds its services over the same database.

Exit status: 0 all checks passed, 1 a check failed.
"""

from __future__ import annotations

import hashlib
import json
import os
import struct
import sys
import tempfile
import zlib
from datetime import timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import admission_e2e as A  # noqa: E402
import execution_e2e as X  # noqa: E402
from admission_e2e import CMD, GRANT, STATUS, check, kinds, pump  # noqa: E402


class Node(X.Node):
    def __init__(self, binary: str, store: str, seed: int, artifact: str, device: str) -> None:
        import subprocess
        self.p = subprocess.Popen([binary, store, str(seed), artifact, device], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1)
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
            elif out.split(" ", 1)[0] in ("JOURNAL", "STATE", "COUNTERS", "EXEC", "BOOT", "BUDGET"):
                self.info[out.split()[0]] = out.split()[1:]
            elif out.startswith("ERROR"):
                raise RuntimeError(out)

    def budget(self) -> dict:
        """PB-7: storage restarts counted in the RTC cell; OTA held without a restart."""
        self.cmd("budget")
        return dict(zip(("used", "hold"), (int(v) for v in self.info["BUDGET"])))

    def boot_info(self) -> dict:
        self.cmd("boot")
        k = ("running", "seq0", "state0", "seq1", "state1", "pending", "mark_valids", "mark_invalids", "restart")
        return dict(zip(k, (int(v) for v in self.info["BOOT"])))


class Hub(X.Hub):
    """The execution E2E Hub with a clock that continues across node boots."""

    def __init__(self, node, workdir: str, image: bytes) -> None:
        self.base_ms = 0
        super().__init__(node, workdir, image)

    def now(self):
        return A.EPOCH + timedelta(milliseconds=self.base_ms + self.node.now_ms)

    def restart_services(self) -> None:
        """A Hub restart: every handler rebuilt over the same database."""
        from nodegarden.commands.ack_handler import AckHandler
        from nodegarden.ota import admission, session
        publish = lambda t, p, qos=1, retain=False: self.out.append((t, p))  # noqa: E731
        self.sessions = session.SessionHandler(self.db, publish, clock=self.now)
        self.admission = admission.AdmissionService(self.db, publish, firmware_store=self.store,
                                                    gate=self.gate, clock=self.now)
        self.acks = AckHandler(self.db, None, None, ota_admission=self.admission)
        self.discovery.__init__(self.db, None, ota_sessions=self.sessions)


class Run:
    """One device: install the candidate (boot 1), then reboot as told."""

    def __init__(self, binary: str, wd: str) -> None:
        self.binary, self.wd = binary, wd
        self.img = X.candidate()
        self.store = os.path.join(wd, "nvs.txt")
        self.art = os.path.join(wd, "artifact.bin")
        self.device = os.path.join(wd, "device.bin")
        from types import SimpleNamespace
        self.hub = Hub(SimpleNamespace(now_ms=0), wd, self.img)
        with open(self.art, "wb") as f:
            f.write(self.hub.served())
        self.seed = 1
        self.node = Node(binary, self.store, self.seed, self.art, self.device)
        self.hub.node = self.node
        self.hub.discover_and_finalize()
        self.node.cmd(f"cfg {self.hub.generation()}")
        pump(self.node, self.hub, self.node.cmd("establish"))
        self.op_id = None

    def install(self, drop=None) -> list:
        self.op_id, _ = X.dispatch(self.node, self.hub)
        return X.run(self.node, self.hub, drop=drop)

    def reboot(self, establish: bool = True, drop=None) -> list:
        """A power cut / restart: a new process over the same journal and device."""
        self.hub.base_ms += self.node.now_ms
        self.node.close()
        self.seed += 1
        self.node = Node(self.binary, self.store, self.seed, self.art, self.device)
        self.hub.node = self.node
        self.node.cmd(f"cfg {self.hub.generation()}")
        if not establish:
            return []
        return pump(self.node, self.hub, self.node.cmd("establish"), drop=drop)

    def advance(self, ms: int, step: int = 5000, drop=None, seen=None) -> list:
        seen = seen if seen is not None else []
        for _ in range(ms // step):
            pump(self.node, self.hub, self.node.cmd(f"advance {step}"), drop=drop, seen=seen)
        return seen

    def op(self):
        return self.hub.op(self.op_id)

    def receipts(self, seq: int):
        return self.hub.one("SELECT final, disposition FROM ota_event_receipts WHERE event_seq = ? "
                            "AND command_id = ?", seq, self.op()["command_id"])


# PB-7's RTC cell (ota/restart_budget.h) as the node keeps it in <store>.rtc:
# slot, length, and the complete H(R) for the stand-in source.
SOURCE_IMAGE = (0, 1055952, bytes(range(0xA0, 0xC0)))


def candidate_image(r) -> tuple:
    with open(r.art, "rb") as f:
        data = f.read()
    return (1, len(data), hashlib.sha256(data).digest())


def write_cell(r, used: int, image: tuple, check_xor: int = 0) -> None:
    payload = struct.pack("=IIII32s", 0x4E475232, used, *image)
    with open(r.store + ".rtc", "wb") as f:
        f.write(payload + struct.pack("=I", zlib.crc32(payload) ^ check_xor))


def events(seen, kind: str) -> list[dict]:
    return [json.loads(p) for s, t, p in seen if s == "node" and t == STATUS and A.status_kind(p) == kind]


def health_obs(seen) -> list[dict]:
    out = []
    for s, t, p in seen:
        if s == "node" and t == STATUS:
            d = json.loads(p)
            if "cmd" not in d and "uptime_s" in d and "boot_id" in d:
                out.append(d)
    return out


def no_grants(direction, topic, payload) -> bool:
    return direction == "hub" and topic == GRANT


# ── A: success ──────────────────────────────────────────────────────────────

def success(binary: str) -> None:
    with tempfile.TemporaryDirectory(prefix="pb_e2e_") as wd:
        r = Run(binary, wd)
        seen = r.install()
        check(r.op()["state"] == "installed" and r.node.exec()["activation"] == 1, "PA-1",
              f"installed; restart wanted ({r.op()['state']})")
        check(r.op()["state"] not in ("verifying", "succeeded"), "PA-2", "`installed` alone is no success")
        installed_boot = r.op()["installed_boot_id"]
        seen = r.reboot()
        b = r.node.boot_info()
        check(b["running"] == 1, "PA-3", f"the bootloader started the candidate ({b})")
        conf = events(seen, "confirmed")
        check(len(conf) >= 1 and b["state1"] == 2 and b["mark_valids"] == 1 and b["pending"] == 0, "PA-4",
              f"T09: confirmed published after mark-valid; otadata {{2, VALID}} ({b})")
        c = conf[0] if conf else {}
        check(c.get("boot_id") != installed_boot and c.get("app_sha256") == r.hub.sha
              and c.get("image_len") == len(r.img) and c.get("fw_version") == X.VERSION, "PA-5",
              "confirmed: a distinct boot, the bound identity")
        op = r.op()
        check(op["state"] == "verifying" and op["confirmed_app_sha256"] == r.hub.sha
              and op["confirmed_image_len"] == len(r.img) and op["confirmed_boot_id"] == c.get("boot_id"), "PA-6",
              f"H3-B verifying with the confirmed pair (M4) ({op['state']})")
        check(r.receipts(3)["final"] == 1 and r.receipts(3)["disposition"] == "applied", "PA-7",
              "ledger: confirmed final / applied")
        check(r.node.journal()[0] == "idle", "PA-8", f"T11 retired after the final receipts ({r.node.journal()})")
        seen = r.advance(60000)
        check(r.op()["state"] == "verifying", "PA-9", "not yet: health needs >= 60 s and 2 observations")
        seen = r.advance(120000, seen=seen)
        obs = health_obs(seen)
        check(len(obs) >= 2 and all(o["boot_id"] == c.get("boot_id") and o["uptime_s"] >= 60 for o in obs), "PA-10",
              f"health observations from the confirmed boot ({len(obs)})")
        op = r.op()
        check(op["state"] == "succeeded" and op["health_observations"] >= 2, "PA-11",
              f"H3-B succeeded after the confirmed identity and health ({op['state']})")
        # The observations are distinct, paced and bounded by the window.
        seen = r.advance(600000, seen=seen)
        ups = [o["uptime_s"] for o in health_obs(seen)]
        check(r.op()["state"] == "succeeded" and len(ups) <= 18 and ups == sorted(set(ups))
              and all(b - a >= 30 for a, b in zip(ups, ups[1:])), "PA-12",
              f"terminal; strictly increasing uptimes >= 30 s apart, bounded ({ups})")
        quiet = r.advance(120000)
        check(not health_obs(quiet), "PA-12b", "none after the window")
        r.reboot()
        b = r.node.boot_info()
        check(b["running"] == 1 and b["pending"] == 0 and b["mark_valids"] == 0 and r.node.journal()[0] == "idle",
              "PA-13", f"an ordinary next boot: idle, nothing marked ({b}, {r.node.journal()})")
        r.node.close()


# ── B / C / N: rollback paths ───────────────────────────────────────────────

def rollbacks(binary: str) -> None:
    cases = [
        # id, how the candidate boot goes, expected reason, dest_img_state
        ("PB-health", "no_grant_deadline", "trial_rejected", "invalid"),
        ("PB-crash", "crash_in_trial", "trial_reset", "aborted"),
        ("PB-early", "crash_before_mqtt", "not_confirmed", "aborted"),
        ("PB-never", "unbootable", "fallback_boot", "pending_verify"),
    ]
    for cid, how, reason, dest in cases:
        with tempfile.TemporaryDirectory(prefix="pb_e2e_") as wd:
            r = Run(binary, wd)
            r.install()
            if how == "unbootable":
                r.node.cmd("shim unbootable_1 1")
                seen = r.reboot()
                b = r.node.boot_info()
                check(b["running"] == 0 and b["state1"] == 1, cid + "-1",
                      f"the candidate never started: the source runs, the entry PENDING_VERIFY ({b})")
            elif how == "crash_before_mqtt":
                r.reboot(establish=False)
                check(r.node.boot_info()["running"] == 1, cid + "-1", "the candidate started")
                seen = r.reboot()
            elif how == "crash_in_trial":
                r.reboot(drop=no_grants)
                check(r.node.journal()[1] == "5", cid + "-1", f"TRIAL durable ({r.node.journal()})")
                check(r.op()["state"] == "installed", cid + "-1b", "nothing confirmed at the Hub")
                seen = r.reboot()
            else:  # the Hub never answers: the trial deadline (300 s) rolls back
                r.reboot(drop=no_grants)
                check(r.node.journal()[1] == "5", cid + "-1", f"TRIAL durable ({r.node.journal()})")
                r.advance(290000, drop=no_grants)
                check(r.node.boot_info()["mark_invalids"] == 0, cid + "-1b", "before the deadline: waits")
                r.advance(15000, drop=no_grants)
                b = r.node.boot_info()
                check(b["mark_invalids"] == 1 and b["restart"] == 1 and b["state1"] == 3, cid + "-1c",
                      f"T10 at the deadline: marked invalid, restarting ({b})")
                seen = r.reboot()
            b = r.node.boot_info()
            rb = events(seen, "rolled_back")
            check(b["running"] == 0 and len(rb) >= 1, cid + "-2", f"the source runs and reports ({b})")
            e = rb[0] if rb else {}
            check(e.get("reason") == reason and e.get("dest_img_state") == dest and e.get("fw_version") == "0.1.0"
                  and e.get("fw_build_hash") == "859c94d", cid + "-3", f"rolled_back / {reason} / {dest} ({e})")
            op = r.op()
            check(op["state"] == "rolled_back", cid + "-4", f"H3-B rolled_back ({op['state']}, {op['outcome_reason']})")
            check(op["confirmed_app_sha256"] is None, cid + "-5", "never a confirmed pair")
            check(r.node.journal()[0] == "idle", cid + "-6", f"retired after the final receipts ({r.node.journal()})")
            check(b["mark_valids"] == 0, cid + "-7", "nothing ever marked valid")
            r.node.close()


# ── E / L: lost receipts, duplicates, Hub restart, old-boot messages ─────────

def receipts_and_restart(binary: str) -> None:
    with tempfile.TemporaryDirectory(prefix="pb_e2e_") as wd:
        r = Run(binary, wd)
        seen_install = r.install()
        installed_payload = [p for s, t, p in seen_install if s == "node" and t == STATUS
                             and A.status_kind(p) == "installed"][0]
        lost = {"n": 0}

        def drop(direction, topic, payload):
            if direction == "hub" and topic == CMD and '"ota_receipt"' in payload \
                    and json.loads(payload).get("event_seq") == 3 and lost["n"] < 3:
                lost["n"] += 1
                return True
            return False
        seen = r.reboot(drop=drop)
        check(lost["n"] >= 1 and r.op()["state"] == "verifying", "PE-1",
              f"confirmed applied; its receipt lost ({lost['n']})")
        check(r.node.journal()[1] == "6", "PE-2", f"CONFIRMED kept until the final receipt ({r.node.journal()})")
        rows = r.hub.one("SELECT COUNT(*) FROM ota_event_receipts")[0]
        r.hub.restart_services()  # Hub restart between the commit and the publish
        seen = r.advance(20000, seen=seen)
        confs = [p for s, t, p in seen if s == "node" and t == STATUS and A.status_kind(p) == "confirmed"]
        check(len(confs) >= 2 and len(set(confs)) == 1, "PE-3", "confirmed republished byte for byte")
        check(r.hub.one("SELECT COUNT(*) FROM ota_event_receipts")[0] == rows, "PE-4",
              "the ledger replays the stored final receipt (no second row) after the Hub restart")
        check(r.node.journal()[0] == "idle", "PE-5", f"retired on the replayed final receipt ({r.node.journal()})")
        # A late duplicate of the installing boot's `installed`: the stored receipt, no change.
        r.hub.receive(STATUS, installed_payload)
        out = r.hub.take()
        check(any('"event_seq":2' in p and '"final":true' in p for _, p in out) and r.op()["state"] == "verifying",
              "PL-1", "an old boot's duplicate gets its stored final receipt; H3-B unchanged")
        # A health observation naming the installing boot is stale.
        stale = {"node_generation": r.hub.generation(), "fw_version": X.VERSION, "fw_build_hash": X.BUILD,
                 "boot_id": r.op()["installed_boot_id"], "uptime_s": 500}
        r.hub.receive(STATUS, json.dumps(stale))
        check(r.op()["state"] == "verifying" and r.op()["health_observations"] == 0, "PL-2",
              "a message of the pre-install boot is stale: not counted")
        seen = r.advance(180000)
        check(r.op()["state"] == "succeeded", "PL-3", f"then succeeded ({r.op()['state']})")
        r.node.close()


# ── M: no evidence, no success ───────────────────────────────────────────────

def silence_is_unknown(binary: str) -> None:
    with tempfile.TemporaryDirectory(prefix="pb_e2e_") as wd:
        r = Run(binary, wd)
        r.install()
        # The node never comes back (a dead device): installed + deadline -> unknown.
        later = r.hub.now() + timedelta(minutes=11)
        changes = r.hub.ops.reconcile_deadlines(r.hub.db, now=later, hub_started_at=r.hub.now() - timedelta(hours=1))
        check(r.op()["state"] == "unknown" and any(c["to_state"] == "unknown" for c in changes), "PM-1",
              f"installed alone ends unknown at the deadline, never succeeded ({r.op()['state']})")
        r.node.close()
    with tempfile.TemporaryDirectory(prefix="pb_e2e_") as wd:
        r = Run(binary, wd)
        r.install()
        # Confirmed, but the health observations are lost: unknown, never success.
        drop = lambda d, t, p: d == "node" and t == STATUS and "uptime_s" in p and '"cmd"' not in p  # noqa: E731
        r.reboot(drop=drop)
        r.advance(240000, drop=drop)
        check(r.op()["state"] == "verifying", "PM-2", "confirmed without health stays verifying")
        later = r.hub.now() + timedelta(minutes=11)
        r.hub.ops.reconcile_deadlines(r.hub.db, now=later, hub_started_at=r.hub.now() - timedelta(hours=1))
        check(r.op()["state"] == "unknown" and r.op()["unknown_reason"] == "health_unconfirmed", "PM-3",
              f"no health evidence: unknown ({r.op()['state']}, {r.op()['unknown_reason']})")
        r.node.close()


# ── G: the candidate fails a T09 guard (wrong identity bytes) ─────────────────

def confirm_faults(binary: str) -> None:
    for cid, knob, expect in (("PI-error", "error", "trial_reset"), ("PI-after", "after", "confirmed"),
                              ("PI-erase", "erase", "rollback_unspecified")):
        with tempfile.TemporaryDirectory(prefix="pb_e2e_") as wd:
            r = Run(binary, wd)
            r.install()
            r.reboot(establish=False)
            r.node.cmd(f"shim mark_valid {knob}")
            pump(r.node, r.hub, r.node.cmd("establish"))
            b = r.node.boot_info()
            check(b["mark_valids"] == 1 and r.node.exec()["activation"] == 1 and r.node.journal()[1] == "5", cid + "-1",
                  f"no positive observation after mark-valid: no write, restart ({b}, {r.node.journal()})")
            check(r.op()["state"] == "installed", cid + "-2", "nothing confirmed at the Hub")
            seen = r.reboot()
            if expect == "confirmed":
                conf = events(seen, "confirmed")
                check(len(conf) >= 1 and r.op()["state"] == "verifying", cid + "-3",
                      f"R-P3: the next boot observes VALID and confirms ({r.op()['state']})")
            else:
                rb = events(seen, "rolled_back")
                check(len(rb) >= 1 and rb[0]["reason"] == expect and r.op()["state"] == "rolled_back", cid + "-3",
                      f"rolled_back / {expect} ({rb[:1]}, {r.op()['state']})")
            r.node.close()


def main(binary: str) -> int:
    success(binary)
    rollbacks(binary)
    receipts_and_restart(binary)
    silence_is_unknown(binary)
    confirm_faults(binary)
    failed_trial_write(binary)
    pending_loss_barrier(binary)
    ineligible_health(binary)
    loss_at_boundary(binary)
    inconclusive_reads(binary)
    storage_storm(binary)
    pb7_boundary(binary)
    late_connack(binary)
    rollback_retry(binary)
    health_after_reconnect(binary)
    sqlite_abort_replay(binary)
    print(f"post-boot e2e: {A.checks} checks, {A.failures} failed")
    return 0 if A.failures == 0 else 1


def failed_trial_write(binary: str) -> None:
    for fault in ("fail", "torn"):
        with tempfile.TemporaryDirectory(prefix="pb_e2e_") as wd:
            r = Run(binary, wd)
            r.install()
            r.reboot(establish=False)
            r.node.cmd(f"fault {fault}")
            pump(r.node, r.hub, r.node.cmd("establish"))
            b = r.node.boot_info()
            check(r.node.exec()["activation"] == 1 and b["mark_valids"] == 0,
                  f"PT08-{fault}-stop", "owner requests restart after non-durable TRIAL, without mark-valid")
            r.advance(60000)
            check(r.op()["state"] == "installed" and r.node.boot_info()["mark_valids"] == 0,
                  f"PT08-{fault}-no-success", "later loop passes cannot retry into confirmation")
            seen = r.reboot()
            check(r.node.boot_info()["running"] == 0 and not events(seen, "confirmed"),
                  f"PT08-{fault}-source", "next boot runs source without a false confirmation")
            if fault == "fail":
                check(r.op()["state"] == "rolled_back", "PT08-final", "positive rollback reaches H3-B")
            else:
                check(r.op()["state"] not in ("verifying", "succeeded", "rolled_back"),
                      "PT08-uncertain", "torn journal never invents an outcome")
            r.node.close()


def pending_loss_barrier(binary: str) -> None:
    with tempfile.TemporaryDirectory(prefix="pb_e2e_") as wd:
        r = Run(binary, wd)
        r.install()
        seen = r.reboot(drop=lambda side, topic, payload:
                        side == "hub" and topic == GRANT and json.loads(payload).get("msg") == "grant")
        grants = [(t, p) for side, t, p in seen if side == "hub" and t == GRANT
                  and json.loads(p).get("msg") == "grant"]
        check(bool(grants), "PLOSS-grant", "the Hub answered the trial boot's hello")
        if not grants:
            r.node.close()
            return
        for topic, payload in grants:
            r.node.cmd(f"deliver {topic} {payload}")
        r.node.cmd("pump_only")
        check(r.node.state() == "granted" and r.node.boot_info()["mark_valids"] == 0,
              "PLOSS-before", "grant applied, validation unit has not run")
        r.node.cmd("wifi_down")
        for _ in range(3):
            r.node.cmd("service_only")
        check(r.node.boot_info()["mark_valids"] == 0 and r.node.journal()[1] == "5",
              "PLOSS-blocked", "pending loss uses the immutable empty Session; stale grant cannot confirm")
        r.node.cmd("one")  # retire the connection
        r.node.cmd("wifi_up")
        seen = pump(r.node, r.hub, r.node.cmd("establish"))
        check(r.node.boot_info()["mark_valids"] == 1 and r.op()["state"] == "verifying"
              and bool(events(seen, "confirmed")), "PLOSS-reconnect",
              "a fresh live Session after reconnect confirms once; the empty Session retains no state")
        r.node.close()


# ── Acceptance remediation (docs/OTA_POST_BOOT_RECOVERY.md §15) ─────────────

def grants(seen) -> list[dict]:
    return [json.loads(p) for s, t, p in seen if s == "hub" and t == GRANT and json.loads(p).get("msg") == "grant"]


def ineligible_health(binary: str) -> None:
    """Finding A1: an answered hello is not health (reviewer logs/unconfigured.log)."""
    for mode in ("uncfg", "app_fail"):
        with tempfile.TemporaryDirectory(prefix="pb_e2e_") as wd:
            r = Run(binary, wd)
            r.install()
            r.reboot(establish=False)
            r.node.cmd("uncfg" if mode == "uncfg" else "app_fail 1")
            seen = pump(r.node, r.hub, r.node.cmd("establish"))
            g = grants(seen)
            reg = "recovery_pending" if mode == "uncfg" else "active"
            check(any(x.get("registration") == reg for x in g), f"PH-{mode}-grant",
                  f"the Hub answered the trial hello with a genuine {reg} grant ({[x.get('registration') for x in g]})")
            b = r.node.boot_info()
            check(b["running"] == 1 and b["mark_valids"] == 0 and r.node.journal()[1] == "5"
                  and r.op()["state"] == "installed", f"PH-{mode}-1",
                  f"TRIAL durable, never marked valid, Hub stays installed ({b}, {r.op()['state']})")
            seen = r.advance(310000, seen=seen)
            b = r.node.boot_info()
            check(b["mark_valids"] == 0 and b["mark_invalids"] == 1 and b["restart"] == 1, f"PH-{mode}-2",
                  f"the trial deadline rolls back (T10) ({b})")
            seen = r.reboot()
            rb = events(seen, "rolled_back")
            check(r.node.boot_info()["running"] == 0 and rb and rb[0].get("reason") == "trial_rejected"
                  and r.op()["state"] == "rolled_back", f"PH-{mode}-3",
                  f"the source observes and reports the rollback ({r.op()['state']})")
            r.node.close()


def loss_at_boundary(binary: str) -> None:
    """Wi-Fi loss counted while the T09 guards read the hardware (logs/wifi-during-observation.log)."""
    with tempfile.TemporaryDirectory(prefix="pb_e2e_") as wd:
        r = Run(binary, wd)
        r.install()
        withheld = lambda side, topic, m: side == "hub" and topic == GRANT and json.loads(m).get("msg") == "grant"  # noqa: E731
        seen = r.reboot(drop=withheld)
        for side, t, m in seen:
            if withheld(side, t, m):
                r.node.cmd(f"deliver {t} {m}")
        r.node.cmd("pump_only")
        check(r.node.state() == "granted" and r.node.boot_info()["mark_valids"] == 0, "PW-1",
              "granted; the validation unit has not run")
        r.node.cmd("readloss")
        b = r.node.boot_info()
        check(b["mark_valids"] == 0 and r.node.journal()[1] == "5", "PW-2",
              f"a loss counted during the guard read is seen at the decision boundary: no mark ({b})")
        r.node.cmd("one")
        r.node.cmd("wifi_up")
        seen = pump(r.node, r.hub, r.node.cmd("establish"))
        check(r.node.boot_info()["mark_valids"] == 1 and r.op()["state"] == "verifying"
              and bool(events(seen, "confirmed")), "PW-3", "a fresh GRANTED connection confirms once")
        r.node.close()


def inconclusive_reads(binary: str) -> None:
    """Finding A2: a transient state read never strands the trial; a permanent one fails closed."""
    with tempfile.TemporaryDirectory(prefix="pb_e2e_") as wd:
        r = Run(binary, wd)
        r.install()
        os.environ["NG_E2E_STATE_READ_FAIL"] = "1"
        try:
            seen = r.reboot()
        finally:
            del os.environ["NG_E2E_STATE_READ_FAIL"]
        b = r.node.boot_info()
        check(b["running"] == 1 and b["mark_valids"] == 1 and events(seen, "confirmed")
              and r.op()["state"] == "verifying", "PU-1",
              f"one NOT_FOUND at boot (raw pending): T08, T09, Hub verifying ({b}, {r.op()['state']})")
        r.node.close()
    with tempfile.TemporaryDirectory(prefix="pb_e2e_") as wd:
        r = Run(binary, wd)
        r.install()
        os.environ["NG_E2E_STATE_READ_FAIL"] = "-1"
        os.environ["NG_E2E_OTADATA_READ_FAIL"] = "1"
        try:
            seen = r.reboot()
            seen = r.advance(400000, seen=seen)
            b = r.node.boot_info()
            x = r.node.exec()
        finally:
            del os.environ["NG_E2E_STATE_READ_FAIL"], os.environ["NG_E2E_OTADATA_READ_FAIL"]
        check(b["running"] == 1 and b["mark_valids"] == 0 and b["mark_invalids"] == 0 and b["pending"] == 1
              and r.node.journal()[1] == "4" and x["activation"] == 0, "PU-2",
              f"permanently unreadable: R-U (no T08), no mark either way, still supervised ({b}, {x})")
        check(r.op()["state"] == "installed" and not events(seen, "confirmed") and not events(seen, "rolled_back"),
              "PU-3", "nothing confirmed or rolled back is invented")
        seen = r.reboot()
        rb = events(seen, "rolled_back")
        check(r.node.boot_info()["running"] == 0 and rb and rb[0].get("reason") == "not_confirmed"
              and r.op()["state"] == "rolled_back", "PU-4",
              "an independent reset: the bootloader aborts the pending entry; R-P4 not_confirmed")
        r.node.close()


def storage_storm(binary: str) -> None:
    """Finding B1 / PB-7: permanent UNCERTAIN writes on a valid source (logs/pb7.log), 12 boots."""
    with tempfile.TemporaryDirectory(prefix="pb_e2e_") as wd:
        r = Run(binary, wd)
        r.install()
        r.reboot(drop=no_grants)
        check(r.node.journal()[1] == "5", "PS-0", f"TRIAL durable, no grant ({r.node.journal()})")
        with open(r.store) as f:
            trial_keys = f.read().splitlines()
        os.environ["NG_E2E_STORE_UNCERTAIN"] = "1"
        rows = []
        try:
            for i in range(12):
                r.reboot(establish=False)
                if i == 0:
                    pump(r.node, r.hub, r.node.cmd("establish"))
                r.node.cmd("one")
                x, b, u = r.node.exec(), r.node.boot_info(), r.node.budget()
                with open(r.store) as f:
                    keys = f.read().splitlines()
                rows.append((x["activation"], x["halted"], u["used"], u["hold"], b["running"], b["state0"], keys))
        finally:
            del os.environ["NG_E2E_STORE_UNCERTAIN"]
        restarts = [row[0] for row in rows]
        check(restarts == [1, 1, 1] + [0] * 9, "PS-1",
              f"three storage restarts, then none in nine further boots ({restarts})")
        check(all(row[1] == 1 for row in rows) and [row[3] for row in rows] == [0, 0, 0] + [1] * 9, "PS-2",
              "OTA stopped (Core halted) every boot; held without restart after the budget")
        check(all(row[4] == 0 and row[5] == 2 for row in rows), "PS-3",
              "the valid source keeps running from ota_0 VALID (no reselection, no mark)")
        survivor = [k for k in range(2) if all(row[6][k] == trial_keys[k] for row in rows)]
        check(len(survivor) == 1, "PS-4", "the survivor key (the TRIAL record) is byte-identical in every boot")
        check(r.op()["state"] == "installed", "PS-5", "no confirmation or rollback reported from uncertain storage")
        # Storage healthy again: the next boot recovers (R-D1 durable) without a restart.
        seen = r.reboot()
        x, u = r.node.exec(), r.node.budget()
        # R-D1 writes UNRESOLVED (journal_degraded) durably; the Hub's
        # automatic baseline (T13: unresolved, pending empty) then re-anchors.
        bl = [p for s_, t, p in seen if s_ == "hub" and t == GRANT and '"baseline"' in p]
        check(x["activation"] == 0 and x["halted"] == 0 and u["hold"] == 0 and r.node.journal()[0] == "idle"
              and bool(bl), "PS-6", f"healthy storage: R-D1 durable, then the automatic baseline; no restart, "
              f"OTA running ({x}, {u}, {r.node.journal()})")
        r.advance(600000)
        check(r.node.budget()["used"] == 0, "PS-7", "the budget clears after a settled boot")
        # A power-on (RTC lost) also grants a fresh budget.
        with open(r.store + ".rtc", "w") as f:
            f.write("garbage\n")
        r.reboot()
        check(r.node.budget()["used"] == 0, "PS-8", "a garbled RTC cell reads as nothing used")
        r.node.close()
    with tempfile.TemporaryDirectory(prefix="pb_e2e_") as wd:
        # A pending candidate is never held: its restart is the recovery
        # (the bootloader aborts the entry), even with the budget spent.
        r = Run(binary, wd)
        r.install()
        write_cell(r, 3, candidate_image(r))
        r.reboot(establish=False)
        check(r.node.budget()["used"] == 3, "PS-9a", "the budget is spent before the candidate boot")
        r.node.cmd("fault torn")
        pump(r.node, r.hub, r.node.cmd("establish"))
        x, u = r.node.exec(), r.node.budget()
        check(r.node.boot_info()["running"] == 1 and x["activation"] == 1 and u["hold"] == 0, "PS-9",
              f"T08 UNCERTAIN on the pending candidate restarts regardless of the budget ({x}, {u})")
        r.node.close()


def pb7_boundary(binary: str) -> None:
    """Re-acceptance PB-7: the budget never suppresses a mandatory restart.

    Each case has a spent budget (three counted restarts) for the image that
    runs, and a journal fault; only a storage restart on a positively
    witnessed valid source may be held.
    """
    with tempfile.TemporaryDirectory(prefix="pb_e2e_") as wd:
        # The reviewer's pending-budget.log: the running candidate is
        # PENDING_VERIFY, the owner's evidence reads erased otadata +
        # NOT_FOUND, every journal write is UNCERTAIN.
        r = Run(binary, wd)
        r.install()
        write_cell(r, 3, candidate_image(r))
        os.environ["NG_E2E_BLANK_EVIDENCE"] = "1"
        os.environ["NG_E2E_STORE_UNCERTAIN"] = "1"
        try:
            r.reboot(establish=False)
            pump(r.node, r.hub, r.node.cmd("establish"))
            r.node.cmd("one")
            x, u, b = r.node.exec(), r.node.budget(), r.node.boot_info()
        finally:
            del os.environ["NG_E2E_BLANK_EVIDENCE"], os.environ["NG_E2E_STORE_UNCERTAIN"]
        check(b["running"] == 1 and b["state1"] == 1 and x["halted"] == 1 and
              x["activation"] == 1 and u["hold"] == 0 and u["used"] == 3, "PE-1",
              f"pending candidate, blank+NOT_FOUND evidence, spent budget: restart, not held ({x}, {u}, {b})")
        r.node.close()
    for fault in ("fail", "torn"):
        with tempfile.TemporaryDirectory(prefix="pb_e2e_") as wd:
            # The reviewer's post-switch.log: set_boot succeeds, the T06
            # write is not durable, on a VALID source with a spent budget.
            r = Run(binary, wd)
            write_cell(r, 3, SOURCE_IMAGE)
            r.reboot()
            check(r.node.budget()["used"] == 3, f"PE-2{fault}-0", "the source boot honours its spent budget")
            r.op_id, _ = X.dispatch(r.node, r.hub)
            hit = False
            for _ in range(200):
                if r.node.journal()[1] == "3" and not hit:
                    r.node.cmd(f"fault {fault}")
                    hit = True
                pubs = r.node.cmd("one")
                for topic, msg in pubs:
                    r.hub.receive(topic, msg)
                for topic, msg in r.hub.take():
                    r.node.cmd(f"deliver {topic} {msg}")
                if hit and r.node.exec()["set_boots"] == 1:
                    break
            r.node.cmd("one")
            x, u, b = r.node.exec(), r.node.budget(), r.node.boot_info()
            check(hit and x["set_boots"] == 1 and b["state1"] == 0 and x["halted"] == 1 and x["activation"] == 1
                  and u["hold"] == 0 and u["used"] == 3, f"PE-2{fault}",
                  f"set_boot OK + T06 {fault}: restart regardless of the budget ({x}, {u}, {b})")
            r.node.close()
    with tempfile.TemporaryDirectory(prefix="pb_e2e_") as wd:
        # Unknown otadata on the source: no positive witness, so §7.3 as
        # written (restart), budget spent or not.
        r = Run(binary, wd)
        r.install()
        r.reboot(drop=no_grants)
        write_cell(r, 3, SOURCE_IMAGE)
        os.environ["NG_E2E_STORE_UNCERTAIN"] = "1"
        try:
            # Control: the witnessed valid source's R-P4 is UNCERTAIN: held.
            r.reboot(establish=False)
            pump(r.node, r.hub, r.node.cmd("establish"))
            r.node.cmd("one")
            x0, u0 = r.node.exec(), r.node.budget()
            # The same storage fault (R-D1 in begin()) with the otadata unread.
            os.environ["NG_E2E_OTADATA_READ_FAIL"] = "1"
            r.reboot(establish=False)
            r.node.cmd("one")
            x, u, b = r.node.exec(), r.node.budget(), r.node.boot_info()
        finally:
            os.environ.pop("NG_E2E_OTADATA_READ_FAIL", None)
            del os.environ["NG_E2E_STORE_UNCERTAIN"]
        check(x0["halted"] == 1 and x0["activation"] == 0 and u0["hold"] == 1, "PE-3a",
              f"control: witnessed valid source, spent budget: held ({x0}, {u0})")
        check(b["running"] == 0 and x["halted"] == 1 and x["activation"] == 1 and u["hold"] == 0, "PE-3",
              f"same fault with the otadata unread (Unknown): restart, never held ({x}, {u})")
        r.node.close()
    with tempfile.TemporaryDirectory(prefix="pb_e2e_") as wd:
        # The boot's evidence witnessed a valid source, but at the restart
        # decision the otadata no longer reads: no fresh witness, restart.
        r = Run(binary, wd)
        r.install()
        r.reboot(drop=no_grants)
        os.environ["NG_E2E_STORE_UNCERTAIN"] = "1"
        try:
            r.reboot()  # R-P4 UNCERTAIN: the journal is degraded from here on
            got = []
            for late in (False, True):
                write_cell(r, 3, SOURCE_IMAGE)
                r.reboot(establish=False)  # R-D1 UNCERTAIN in begin(), decided at the first loop pass
                if late:
                    r.node.cmd("shim otadata_read_fail 1")
                r.node.cmd("one")
                x, u = r.node.exec(), r.node.budget()
                got.append((x["halted"], x["activation"], u["hold"]))
            for mode in ("invalid", "duplicate", "different", "unknown"):
                for count in (1, 3):
                    write_cell(r, count, SOURCE_IMAGE)
                    r.reboot(establish=False)
                    r.node.cmd(f"budget_evidence {mode}")
                    r.node.cmd("one")
                    x, u = r.node.exec(), r.node.budget()
                    check((x["halted"], x["activation"], u["hold"], u["used"]) == (1, 1, 0, count),
                          f"PE-7-{mode}-{count}", f"restart without charging or holding ({x}, {u})")
            # No fixture between boots. Unknown identities must never share a count.
            os.environ["NG_E2E_UNKNOWN_IMAGE"] = "1"
            try:
                missing = []
                for _ in range(5):
                    r.reboot(establish=False)
                    r.node.cmd("one")
                    x, u = r.node.exec(), r.node.budget()
                    missing.append((x["activation"], u["hold"], u["used"]))
                check(missing == [(1, 0, 0)] * 5, "PE-8", f"unknown image on each boot: restart ({missing})")
            finally:
                del os.environ["NG_E2E_UNKNOWN_IMAGE"]
        finally:
            del os.environ["NG_E2E_STORE_UNCERTAIN"]
        check(got == [(1, 0, 1), (1, 1, 0)], "PE-6",
              f"boot evidence valid, decision-time otadata unread: restart; readable control: held ({got})")
        r.node.close()
    with tempfile.TemporaryDirectory(prefix="pb_e2e_") as wd:
        # Stale / foreign / corrupt RTC cells (rtc-control.log).
        r = Run(binary, wd)
        slot, length, digest = SOURCE_IMAGE
        other = (slot, length, digest[:-1] + b"\x00")
        cases = [("poweron", 3, SOURCE_IMAGE, 0, 0), ("sw", 3, other, 0, 0), ("sw", 3, SOURCE_IMAGE, 1, 0),
                 ("sw", 4, SOURCE_IMAGE, 0, 0), ("sw", 3, SOURCE_IMAGE, 0, 3)]
        got = []
        for reset, used, image, xor, _ in cases:
            write_cell(r, used, image, xor)
            os.environ["NG_E2E_RESET"] = reset
            try:
                r.reboot()
            finally:
                del os.environ["NG_E2E_RESET"]
            got.append(r.node.budget()["used"])
        check(got == [c[4] for c in cases], "PE-4",
              f"power-on, another image, a bad check, an out-of-range count: zero; sw + same image: kept ({got})")
        r.node.cmd(f"advance {599999 - r.node.now_ms}")
        before = r.node.budget()["used"]
        r.node.cmd("advance 1")
        check(before == 3 and r.node.budget()["used"] == 0, "PE-5", "a settled boot (600 s, no restart) clears it")
        r.node.close()


def late_connack(binary: str) -> None:
    """Re-acceptance PB-1: no TRIAL once the deadline passed (counterexamples.log)."""
    for at in (299000, 300000, 300001):
        with tempfile.TemporaryDirectory(prefix="pb_e2e_") as wd:
            r = Run(binary, wd)
            r.install()
            r.reboot(establish=False)
            hold = at == 300001
            if hold:
                r.node.cmd("shim unbootable0 1")  # the reviewer's case: no feasible alternate, offline hold
            r.node.cmd(f"advance {at - r.node.now_ms}")
            seen = pump(r.node, r.hub, r.node.cmd("establish"), drop=no_grants)
            j, b = r.node.journal(), r.node.boot_info()
            if at < 300000:
                check(j[1] == "5", f"PL-{at}", f"CONNACK before the deadline: TRIAL ({j})")
                r.advance(5000, drop=no_grants)
                check(r.node.boot_info()["mark_invalids"] == 1 and r.node.boot_info()["mark_valids"] == 0,
                      f"PL-{at}-b", "then T10 at the deadline (no grant), never confirmed")
            else:
                check(j[1] == "4" and b["mark_valids"] == 0 and not events(seen, "confirmed"), f"PL-{at}",
                      f"CONNACK at {at} ms: no TRIAL written, record stays SELECTED ({j}, {b})")
                if hold:
                    seen = r.advance(30000)  # grants allowed now: a reconnect's hello and grant
                    check(r.node.journal()[1] == "4" and r.node.boot_info()["mark_valids"] == 0, "PL-hold",
                          "held offline, then online with grants: still no TRIAL, no confirmation")
                else:
                    r.reboot()
                    check(r.node.journal()[0] in ("idle", "active") and r.op()["state"] == "rolled_back", "PL-next",
                          f"local safety rolled back; the next boot reports it ({r.node.journal()}, {r.op()['state']})")
            r.node.close()


def rollback_retry(binary: str) -> None:
    """Finding B2 / PB-5: failed invalidation is retried, bounded, then recovered by reset."""
    for mode in ("transient", "persistent"):
        with tempfile.TemporaryDirectory(prefix="pb_e2e_") as wd:
            r = Run(binary, wd)
            r.install()
            r.reboot(drop=no_grants)
            r.node.cmd("shim mark_invalid error")
            r.advance(305000, drop=no_grants)
            b = r.node.boot_info()
            check(b["mark_invalids"] == 1 and b["restart"] == 0 and r.node.exec()["activation"] == 0,
                  f"PR-{mode}-1", f"the first call failed definitely: no restart yet, retry pending ({b})")
            if mode == "transient":
                r.node.cmd("shim mark_invalid normal")
                r.advance(20000, drop=no_grants)
                b = r.node.boot_info()
                check(b["mark_invalids"] == 2 and b["restart"] == 1, "PR-transient-2",
                      f"retried after the wait: lands, the device restarts ({b})")
                expect = "trial_rejected"
            else:
                r.advance(60000, drop=no_grants)
                b = r.node.boot_info()
                check(b["mark_invalids"] == 3 and b["restart"] == 0 and r.node.exec()["activation"] == 1,
                      "PR-persistent-2", f"three calls, then a plain restart (no call loop) ({b})")
                r.node.cmd("shim mark_invalid normal")
                expect = "trial_reset"
            seen = r.reboot()
            rb = events(seen, "rolled_back")
            check(r.node.boot_info()["running"] == 0 and rb and rb[0].get("reason") == expect
                  and r.op()["state"] == "rolled_back", f"PR-{mode}-3",
                  f"the source observes it: {expect} ({[x.get('reason') for x in rb]})")
            r.node.close()


def health_after_reconnect(binary: str) -> None:
    """Finding C: reconnect late in the window (logs/receipts.log), lost/duplicate/reordered/delayed."""
    with tempfile.TemporaryDirectory(prefix="pb_e2e_") as wd:
        r = Run(binary, wd)
        r.install()
        r.reboot()
        check(r.op()["state"] == "verifying", "PC-0", "confirmed: verifying")
        r.node.cmd("wifi_down")
        r.node.cmd("advance 548000")
        seen = pump(r.node, r.hub, r.node.cmd("establish"), rounds=32)
        seen = pump(r.node, r.hub, r.node.cmd("iter 40"), seen=seen)
        obs = health_obs(seen)
        check(len(obs) == 1 and r.op()["health_observations"] == 1, "PC-1",
              f"after the reconnect one observation, not a burst ({[o['uptime_s'] for o in obs]})")
        seen = r.advance(30000, seen=seen)
        ups = [o["uptime_s"] for o in health_obs(seen)]
        check(len(ups) == 2 and ups[1] > ups[0] and r.op()["health_observations"] == 2, "PC-2",
              f"the next one 30 s later, a strictly greater uptime: the Hub counts 2 ({ups})")
        r.advance(30000)
        r.hub.ops.reconcile_deadlines(r.hub.db, now=r.hub.now() + timedelta(seconds=60),
                                      hub_started_at=A.EPOCH - timedelta(hours=1))
        check(r.op()["state"] == "succeeded", "PC-3", f"final Hub reconciliation: succeeded ({r.op()['state']})")
        r.node.close()
    with tempfile.TemporaryDirectory(prefix="pb_e2e_") as wd:
        r = Run(binary, wd)
        r.install()
        r.reboot()
        held = []

        def keep(direction, topic, payload):  # every observation lost on the way
            d = json.loads(payload) if direction == "node" and topic == STATUS else {}
            if "uptime_s" in d and "cmd" not in d:
                held.append(payload)
                return True
            return False
        r.advance(160000, drop=keep)
        check(len(held) >= 3 and r.op()["health_observations"] == 0, "PC-4",
              f"lost observations count nothing ({len(held)} sent)")
        r.hub.receive(STATUS, held[1])
        r.hub.receive(STATUS, held[1])  # duplicate (a retransmission)
        r.hub.receive(STATUS, held[0])  # reordered: an older uptime after a newer one
        check(r.op()["health_observations"] == 1, "PC-5", "a duplicate or reordered observation is not counted")
        r.hub.receive(STATUS, held[2])
        check(r.op()["health_observations"] == 2, "PC-6", "a later distinct observation counts")
        r.node.close()
    with tempfile.TemporaryDirectory(prefix="pb_e2e_") as wd:
        r = Run(binary, wd)
        r.install()
        r.reboot()
        held = []

        def lose(direction, topic, payload):
            d = json.loads(payload) if direction == "node" and topic == STATUS else {}
            if "uptime_s" in d and "cmd" not in d:
                held.append(payload)
                return True
            return False
        r.advance(100000, drop=lose)
        r.advance(560000, drop=lambda *a: lose(*a))
        r.hub.receive(STATUS, held[-1])  # delayed past the window
        r.hub.ops.reconcile_deadlines(r.hub.db, now=r.hub.now(), hub_started_at=A.EPOCH - timedelta(hours=1))
        check(r.op()["state"] == "unknown" and r.op()["unknown_reason"] == "health_unconfirmed", "PC-7",
              f"delayed beyond the window: never success; unknown ({r.op()['state']})")
        r.node.close()


def sqlite_abort_replay(binary: str) -> None:
    """Hub transaction abort at the confirmed receipt, then replay (reviewer logs/dbfault.log)."""
    with tempfile.TemporaryDirectory(prefix="pb_e2e_") as wd:
        r = Run(binary, wd)
        r.install()

        def withheld(d, t, m):
            return d == "node" and t == STATUS and A.status_kind(m) == "confirmed"
        seen = r.reboot(drop=withheld)
        payload = next(m for d, t, m in seen if withheld(d, t, m))
        conn = r.hub.db.get_connection()
        conn.execute("CREATE TEMP TRIGGER e2e_fail BEFORE INSERT ON main.ota_event_receipts WHEN NEW.event_seq=3 "
                     "BEGIN SELECT RAISE(ABORT,'e2e_fault'); END")
        try:
            r.hub.admission.on_status(A.NODE, payload.encode())
        except Exception:  # noqa: BLE001 - the injected abort
            pass
        check(r.op()["state"] == "installed" and r.receipts(3) is None and r.op()["confirmed_app_sha256"] is None,
              "PD-1", "the aborted transaction left nothing: installed, no receipt, no confirmed pair")
        conn.execute("DROP TRIGGER e2e_fail")
        r.hub.restart_services()
        r.hub.receive(STATUS, payload)
        pump(r.node, r.hub)
        check(r.op()["state"] == "verifying" and r.receipts(3)["final"] == 1
              and r.op()["confirmed_app_sha256"] == r.hub.sha, "PD-2",
              "replay after the Hub restart: one applied final receipt, verifying with the bound hash")
        r.node.close()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
