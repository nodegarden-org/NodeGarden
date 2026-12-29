#!/usr/bin/env python3
"""Cross-language session negotiation: the firmware's production control plane
against the PRODUCTION Hub session handler.

    $HUB_PYTHON test/session_e2e.py <session_e2e_node binary>
    python3 test/session_e2e.py --corpus <file>   # hellos from test_ota_hello

Node side: test/session_e2e_node.cpp (real mqtt_client.cpp, wifi_manager.cpp,
Tracker, Link, hello module and pinned espMqttClient over an offline
transport; the production V1 owner decides every grant-channel input).

Hub side, all production code over an isolated SQLite database migrated to
019 and seeded like a fresh Hub:
  * nodegarden.ota.session.SessionHandler — entered through handle_message,
    its MQTT entry point; it parses with the real codec, runs the §5.2
    transaction and publishes after the commit;
  * nodegarden.onboarding.discovery_handler.DiscoveryHandler — discovery and
    reassociation (hardware_info), which create the authority row and
    recompute the grant in their own transactions;
  * nodegarden.api.nodes.patch_node — onboarding finalization (garden
    assigned with the configuration applied → try_finalize_onboarding);
  * nodegarden.api.nodes.delete_node — node removal;
  * nodegarden.ota.session.quarantine_all — the restore quarantine.
The transport between them is this script: every PUBLISH the node writes on
the hello topic goes to the Hub's handler, every PUBLISH the Hub makes goes
to the node, unless a step drops or delays it on purpose. No broker, no
network, no device. The Hub needs its runtime dependencies (FastAPI), so the
runner starts this with the Hub test interpreter ($HUB_PYTHON).

Exit status: 0 all checks passed, 1 a check failed.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from collections import Counter
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "hub"))
from nodegarden.ota import protocol  # noqa: E402  (the real Hub codec)

NODE = "3c71bf"
HELLO_TOPIC = f"nodegarden/session/{NODE}/hello"
GRANT_TOPIC = f"nodegarden/session/{NODE}/grant"
DISCOVERY_TOPIC = f"nodegarden/unprovisioned/{NODE}/hardware_info"
HARDWARE = {"chip_model": "ESP32-D0WD-V3", "psram_size": 0, "flash_size": 4194304,
            "camera_module": False, "microsd": False}
EPOCH = datetime(2026, 11, 12, 8, 0, 0, tzinfo=timezone.utc)

checks = 0
failures = 0
ALL_HELLOS: list[str] = []  # every hello the node published


def check(ok: bool, cid: str, what: str) -> None:
    global checks, failures
    checks += 1
    if not ok:
        failures += 1
        print(f"FAIL {cid}: {what}")


def fields(channel: str, payload: str) -> dict:
    r = protocol.parse(channel, payload.encode())
    return r.message if r.ok else {}


class Node:
    def __init__(self, binary: str) -> None:
        self.p = subprocess.Popen([binary], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, text=True, bufsize=1)
        self.now_ms = 0
        self.last_state: list[str] = []
        self.dec: list[str] = []

    def cmd(self, line: str) -> list[tuple[str, str]]:
        assert self.p.stdin and self.p.stdout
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
                if topic == HELLO_TOPIC:
                    ALL_HELLOS.append(payload)
            elif out.startswith("STATE "):
                self.last_state = out.split()[1:]
            elif out.startswith("CLOCK "):
                self.now_ms = int(out.split()[1])
            elif out.startswith("DEC "):
                self.dec.append(out.split()[1])
            elif out.startswith("BUDGET "):
                self.last_budget = [int(v) for v in out.split()[1:]]
            elif out.startswith("ERROR"):
                raise RuntimeError(out)
            # anything else: the pinned library's host debug output

    def state(self) -> tuple[str, int]:
        self.cmd("state")
        return self.last_state[0], int(self.last_state[1])

    def decisions(self) -> list[str]:
        self.dec = []
        self.cmd("decisions")
        return self.dec

    def budget(self) -> tuple[int, int, int]:
        """(hellos held unacknowledged, packets in the client's outbox, waits)."""
        self.cmd("budget")
        held, queued, waits = self.last_budget
        return held, queued, waits

    def close(self) -> None:
        assert self.p.stdin
        self.p.stdin.close()
        self.p.wait(timeout=10)


class Msg:  # the attributes paho's MQTTMessage gives a handler
    def __init__(self, topic: str, payload: bytes) -> None:
        self.topic, self.payload = topic, payload


class Hub:
    """The production Hub handlers over an isolated, freshly migrated database."""

    def __init__(self, node: Node) -> None:
        from nodegarden.db.sqlite import SQLiteManager
        from nodegarden.init import migrate, seed
        from nodegarden.onboarding.discovery_handler import DiscoveryHandler
        from nodegarden.ota import session

        self.session_mod = session
        path = os.path.join(tempfile.mkdtemp(prefix="session_e2e_"), "hub.db")
        migrate.run_migrations(path)
        seed.run_seed(path)
        self.db = SQLiteManager(path)
        self.outbox: list[str] = []
        self.outcomes: list[str] = []
        self.sessions = session.SessionHandler(
            self.db, self._publish, clock=lambda: EPOCH + timedelta(milliseconds=node.now_ms))
        self.discovery = DiscoveryHandler(self.db, None, ota_sessions=self.sessions)

    def _publish(self, topic: str, payload: str, qos: int = 1, retain: bool = False) -> None:
        check(topic == GRANT_TOPIC and qos == 1 and retain is False, "hub/publish",
              f"QoS 1, not retained, on the grant topic ({topic}, {qos}, {retain})")
        r = protocol.parse("grant", payload.encode())
        check(r.ok, "hub/encoded", f"every Hub message passes the codec ({r.error} {r.field})")
        self.outbox.append(payload)

    def _drain(self) -> list[str]:
        out, self.outbox = self.outbox, []
        return out

    def hello(self, payload: str) -> list[str]:
        before = Counter(self.sessions.counters)
        self.sessions.handle_message(None, None, Msg(HELLO_TOPIC, payload.encode()))
        diff = self.sessions.counters - before
        self.outcomes.append(next(iter(diff)) if diff else "exception")
        return self._drain()

    def discover(self) -> list[str]:
        self.discovery.handle_message(None, None, Msg(DISCOVERY_TOPIC, json.dumps(HARDWARE).encode()))
        return self._drain()

    def finalize(self) -> list[str]:
        """The real PATCH /api/nodes/{id} (garden assigned) once the node's
        configuration is applied: try_finalize_onboarding promotes it."""
        from nodegarden.api.nodes import PatchNodeRequest, patch_node
        conn = self.db.get_connection()
        now = "2026-11-12T08:00:00Z"
        conn.execute("INSERT OR IGNORE INTO gardens (garden_id, name, display_order, created_at, "
                     "updated_at) VALUES ('g1', 'Garden', 0, ?, ?)", (now, now))
        conn.execute("INSERT INTO node_config_revisions (node_id, config_version, payload_json, "
                     "origin, created_at) VALUES (?, 1, '{}', 'onboarding', ?)", (NODE, now))
        conn.execute("UPDATE node_config_state SET sync_status = 'in_sync', desired_config_version = 1, "
                     "last_applied_config_version = 1, confirmation_source = 'cmd_ack', updated_at = ? "
                     "WHERE node_id = ?", (now, NODE))  # the row discovery created
        request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(ota_sessions=self.sessions)))
        patch_node(NODE, PatchNodeRequest(garden_id="g1"), request, self.db)
        return self._drain()

    def remove(self) -> list[str]:
        from nodegarden.api.nodes import delete_node
        request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(ota_sessions=self.sessions)))
        delete_node(NODE, request, self.db)
        return self._drain()

    def quarantine(self) -> list[str]:
        with self.db.transaction() as conn:
            self.session_mod.quarantine_all(conn)
        self.sessions.publish_live_grant(NODE)
        return self._drain()

    def push(self) -> list[str]:
        self.sessions.publish_live_grant(NODE)
        return self._drain()

    def one(self, sql: str, *args):
        return self.db.get_connection().execute(sql, args).fetchone()

    def count(self, table: str) -> int:
        return self.one(f"SELECT COUNT(*) FROM {table}")[0]

    def authority(self):
        return self.one("SELECT * FROM ota_node_authority WHERE node_id = ?", NODE)

    def live(self):
        return self.one("SELECT * FROM node_sessions WHERE node_id = ? AND state = 'live'", NODE)

    def row(self, conn_seq: int):
        return self.one("SELECT * FROM node_sessions WHERE node_id = ? AND conn_seq = ?", NODE, conn_seq)

    def generation(self) -> str:
        return self.one("SELECT registration_generation FROM nodes WHERE node_id = ?", NODE)[0]


def exchange(node: Node, hub: Hub, line: str, rounds: int = 8) -> list[tuple[str, str]]:
    """Runs `line` on the node, then lets Hub and node answer each other until quiet."""
    seen = []
    pubs = node.cmd(line)
    for _ in range(rounds):
        replies = []
        for topic, payload in pubs:
            seen.append((topic, payload))
            check(topic == HELLO_TOPIC, "wire/topic", f"the node publishes only hellos here, got {topic}")
            replies += hub.hello(payload)
        if not replies:
            return seen
        for msg in replies:
            node.cmd(f"deliver {GRANT_TOPIC} {msg}")
        pubs = node.cmd("iter 1")
    return seen


def deliver(node: Node, msgs: list[str]) -> None:
    for msg in msgs:
        node.cmd(f"deliver {GRANT_TOPIC} {msg}")
    node.cmd("iter 1")


def granted_on_live(node: Node, hub: Hub, cid: str) -> None:
    """GRANTED only on the Hub's live session: same boot, conn_seq and nonce."""
    st, seq = node.state()
    live = hub.live()
    last = fields("hello", ALL_HELLOS[-1]) if ALL_HELLOS else {}
    check(st == "granted" and live is not None and live["conn_seq"] == seq
          and live["boot_id"] == last.get("boot_id") and live["session_nonce"] == last.get("session_nonce"),
          cid, f"GRANTED on the Hub's live session ({st}, node conn {seq}, "
               f"live {live['conn_seq'] if live else None})")


def reasons(pubs: list[tuple[str, str]]) -> list:
    return [fields("hello", p).get("reason") for _, p in pubs]


def reconnect(node: Node) -> None:
    node.cmd("mqtt_drop")
    node.cmd("iter 3")


def run(binary: str) -> None:
    node = Node(binary)
    hub = Hub(node)
    try:
        node.cmd("unprovision")  # a fresh node: no configuration yet

        # 1. Pre-discovery: `unknown`, stateless, no row of any kind.
        pubs = exchange(node, hub, "establish")
        check(reasons(pubs) == ["connect"], "pre/connect", "one connect hello")
        check(hub.outcomes == ["unknown"], "pre/unknown", f"Hub answered unknown ({hub.outcomes})")
        check(hub.count("node_sessions") == 0 and hub.count("ota_node_authority") == 0
              and hub.count("ota_protocol_conflicts") == 0, "pre/no_rows", "pre-discovery writes nothing")
        st, seq = node.state()
        check(st == "not_associated" and seq == 1, "pre/state", f"unknown registration: not_associated ({st})")
        pubs = exchange(node, hub, "advance 15000")
        check(reasons(pubs) == ["retry"], "pre/retry", "retry at 15 s")

        # 2. Discovery (real DiscoveryHandler): the authority row is created
        #    with the nodes row; nothing is granted until a session is live.
        check(hub.discover() == [], "disc/no_publish", "discovery publishes no grant without a live session")
        a = hub.authority()
        check(a is not None and a["grant_rev"] == 0 and a["grant_body_json"] is None and a["live_session_id"] is None,
              "disc/authority", "authority row created by discovery, empty")

        # 3. Negotiation: the next retry creates a candidate; challenge; the
        #    node echoes at once; promotion; grant; GRANTED.
        node.decisions()
        hub.outcomes.clear()
        pubs = exchange(node, hub, "advance 30000")
        check(reasons(pubs) == ["retry", "retry"], "neg/sequence", f"retry, then retry with the echo ({reasons(pubs)})")
        check(hub.outcomes == ["candidate", "promoted"], "neg/hub", f"candidate, then promoted ({hub.outcomes})")
        live = hub.live()
        check(live is not None and len(pubs) == 2 and fields("hello", pubs[1][1]).get("challenge") == live["challenge"],
              "neg/echo", "the echo is the Hub's stored challenge")
        a = hub.authority()
        body = json.loads(a["grant_body_json"])
        gen1 = hub.generation()
        check(a["grant_rev"] == 1 and a["live_session_id"] == live["session_id"]
              and body == {"registration": "active", "node_generation": gen1, "generation_ordinal": 1,
                           "authority": "ok", "ota_v": 1}, "neg/grant", f"grant rev 1, active/ok ({body})")
        check(node.decisions() == ["challenge_stored", "grant_applied"], "neg/decisions",
              "the node stored the challenge, then applied the grant")
        granted_on_live(node, hub, "neg/granted")
        first_grant = hub.push()  # connection 1's grant, kept for the stale-connection step

        # 4. Refresh after 300 s: snapshot updated, same grant_rev.
        pubs = exchange(node, hub, "advance 298000")
        check(not pubs, "refresh/early", "nothing before 300 s")
        hub.outcomes.clear()
        seq_before = hub.live()["hello_seq_last"]
        pubs = exchange(node, hub, "advance 3000")
        check(reasons(pubs) == ["refresh"] and hub.outcomes == ["refresh"], "refresh/sent",
              f"refresh → REFRESH ({hub.outcomes})")
        check(hub.live()["hello_seq_last"] > seq_before and hub.authority()["grant_rev"] == 1,
              "refresh/snapshot", "snapshot advanced, grant_rev unchanged")
        granted_on_live(node, hub, "refresh/granted")

        # 5. Duplicates and delays: a duplicated hello is answered with the
        #    current grant and changes nothing; duplicated grants change
        #    nothing on the node.
        node.decisions()
        hub.outcomes.clear()
        seq_before = hub.live()["hello_seq_last"]
        dup = hub.hello(pubs[-1][1])
        check(hub.outcomes == ["grant"] and len(dup) == 1 and hub.live()["hello_seq_last"] == seq_before,
              "dup/hello", f"duplicate hello: current grant, no update ({hub.outcomes})")
        deliver(node, dup + dup)
        check(node.decisions() == ["duplicate", "duplicate"], "dup/grant", "duplicate grants change nothing")
        granted_on_live(node, hub, "dup/granted")

        # 5a. Onboarding finalization (real PATCH /api/nodes/{id} →
        #     try_finalize_onboarding): the configuration is applied and a
        #     garden assigned, so the node becomes `provisioned`. The grant is
        #     recomputed in the PATCH transaction and published after its
        #     commit; the live hello still says unprovisioned: recovery_pending.
        node.decisions()
        out = hub.finalize()
        a = hub.authority()
        check(hub.one("SELECT provisioning_state FROM nodes WHERE node_id = ?", NODE)[0] == "provisioned"
              and a["grant_rev"] == 2
              and json.loads(a["grant_body_json"]) == {"registration": "recovery_pending", "ota_v": 1}
              and len(out) == 1 and fields("grant", out[0]).get("grant_rev") == 2, "final/grant",
              f"finalization: recovery_pending, rev 2, published once ({a['grant_body_json']})")
        deliver(node, out)
        check(node.decisions() == ["grant_applied"] and node.state()[0] == "not_associated", "final/node",
              "the node applies it: no authority")
        hub.outcomes.clear()
        dup = hub.hello(ALL_HELLOS[-1])  # the node's last hello again, delayed
        check(hub.outcomes == ["grant"] and len(dup) == 1
              and fields("grant", dup[0]).get("registration") == "recovery_pending"
              and fields("grant", dup[0]).get("grant_rev") == 2, "final/duplicate",
              "a duplicate hello is answered with the recomputed grant, never the stale `active`")
        deliver(node, dup)
        check(node.decisions() == ["duplicate"], "final/duplicate_node", "and it changes nothing on the node")

        # 6. Provisioning: the node now holds this registration's configuration;
        #    its refresh makes the registration active again (rev + 1), no fence.
        node.cmd(f"cfg {gen1}")
        hub.outcomes.clear()
        exchange(node, hub, "advance 301000")
        body = json.loads(hub.authority()["grant_body_json"])
        check(hub.outcomes == ["refresh"] and hub.authority()["fence"] is None and hub.authority()["grant_rev"] == 3
              and body["registration"] == "active" and body["authority"] == "ok", "cfg/no_fence",
              f"this registration's configuration: active, no fence, rev 3 ({hub.outcomes})")
        granted_on_live(node, hub, "cfg/granted")

        # 7. Reconnect, with the first hello of the next connection lost:
        #    connection 2's hello never reaches the Hub; connection 3 is
        #    negotiated; connection 1's live row is superseded.
        reconnect(node)
        check(node.state()[0] == "disconnected", "reconnect/dropped", "MQTT down: no authority")
        lost = [p for t, p in node.cmd("establish") if t == HELLO_TOPIC]
        check(len(lost) == 1 and fields("hello", lost[0]).get("conn_seq") == 2, "reconnect/lost",
              "connection 2's connect hello (dropped on purpose)")
        reconnect(node)
        exchange(node, hub, "establish")
        old1 = hub.row(1)
        check(old1["state"] == "superseded" and hub.live()["conn_seq"] == 3, "reconnect/superseded",
              f"connection 3 live, connection 1 superseded ({old1['state']})")
        granted_on_live(node, hub, "reconnect/granted")
        check(hub.authority()["grant_rev"] == 3, "reconnect/rev", "same body on promotion: grant_rev unchanged")

        # 8. T-2: the delayed hello of connection 2 (an older connection) and a
        #    replayed hello of connection 1 change nothing; the live session stays.
        live_id = hub.live()["session_id"]
        node.decisions()
        hub.outcomes.clear()
        out2 = hub.hello(lost[0])
        row2 = hub.row(2)
        if row2 is None:
            check(hub.outcomes == ["older_connection"] and out2 == [], "t2/older",
                  f"older connection ignored ({hub.outcomes})")
        else:  # the pinned library replayed it during connection 3's negotiation (T-2)
            check(row2["state"] == "candidate" and hub.outcomes == ["challenge"], "t2/older",
                  f"older connection only a candidate ({row2['state']}, {hub.outcomes})")
            deliver(node, out2)
            check(node.decisions() == ["session_mismatch"], "t2/dead_context",
                  "its challenge is addressed to a dead connection: ignored")
        old_hello = [p for p in ALL_HELLOS if fields("hello", p).get("conn_seq") == 1][-1]
        hub.outcomes.clear()
        check(hub.hello(old_hello) == [] and hub.outcomes == ["ignored_state"], "t2/superseded",
              f"connection 1's hello replayed: ignored ({hub.outcomes})")
        check(hub.live()["session_id"] == live_id, "t2/live_kept", "the live session is unchanged")
        granted_on_live(node, hub, "t2/granted")

        # 9. Wrong identities.
        current = fields("hello", ALL_HELLOS[-1])
        forged = dict(current, session_nonce="ab" * 16)  # same boot/conn, other nonce
        hub.outcomes.clear()
        check(hub.hello(protocol.encode("hello", forged).decode()) == [] and hub.outcomes == ["conflict"]
              and hub.count("ota_protocol_conflicts") == 1, "wrong/nonce",
              f"another nonce for the live correlation: conflict recorded, no answer ({hub.outcomes})")
        other_boot = dict(current, boot_id="cd" * 16, session_nonce="ef" * 16, hello_seq=1, reason="connect")
        other_boot.pop("challenge", None)
        node.decisions()
        hub.outcomes.clear()
        out = hub.hello(protocol.encode("hello", other_boot).decode())
        check(hub.outcomes == ["candidate"] and hub.live()["session_id"] == live_id, "wrong/boot",
              "another boot only becomes a candidate")
        deliver(node, out)
        check(node.decisions() == ["session_mismatch"], "wrong/boot_challenge", "its challenge is ignored by the node")
        deliver(node, first_grant)  # connection 1's grant, delayed
        check(node.decisions() == ["session_mismatch"], "wrong/conn_grant", "an old connection's grant is ignored")
        granted_on_live(node, hub, "wrong/granted")

        # 10. Removal (real delete_node): grant_rev + 1 to the live session;
        #     the node is NOT_ASSOCIATED. Re-discovery (reassociation): a new
        #     generation, grant_rev + 1, GRANTED again on the same connection.
        out = hub.remove()
        a = hub.authority()
        check(a["grant_rev"] == 4 and json.loads(a["grant_body_json"]) == {"registration": "removed", "ota_v": 1}
              and len(out) == 1, "remove/grant", f"removed grant published ({a['grant_body_json']})")
        deliver(node, out)
        check(node.state()[0] == "not_associated", "remove/node", "removed: not associated")
        out = hub.discover()
        gen2 = hub.generation()
        body = json.loads(hub.authority()["grant_body_json"])
        check(gen2 != gen1 and hub.authority()["grant_rev"] == 5 and body["generation_ordinal"] == 2
              and body["node_generation"] == gen2 and len(out) == 1, "reassoc/grant",
              f"reassociation: new generation, rev 5 ({body})")
        deliver(node, out)
        granted_on_live(node, hub, "reassoc/granted")

        # 11. Wi-Fi flap with a grant buffered on the old transport: dropped
        #     at once; nothing consumed; only a fresh negotiation grants.
        node.decisions()
        for msg in hub.push():
            node.cmd(f"deliver {GRANT_TOPIC} {msg}")
        node.cmd("flap")
        node.cmd("iter 1")
        check(node.state()[0] == "disconnected" and node.decisions() == [], "flap/dropped",
              "authority dropped; the buffered grant never reached the Tracker")
        flap_live = hub.live()["session_id"]
        exchange(node, hub, "establish")
        granted_on_live(node, hub, "flap/renegotiated")
        check(hub.one("SELECT state FROM node_sessions WHERE session_id = ?", flap_live)[0] == "superseded",
              "flap/superseded", "the pre-flap session is superseded")

        # 12. Wi-Fi loss DURING the library pump that reads a buffered grant.
        node.decisions()
        buffered = hub.push()
        node.cmd("loss_on_read")
        for msg in buffered:
            node.cmd(f"deliver {GRANT_TOPIC} {msg}")
        node.cmd("iter 1")
        check(node.state()[0] == "disconnected" and node.decisions() == [], "midpump/dropped",
              "loss inside the read: the grant is not consumed")
        exchange(node, hub, "establish")
        granted_on_live(node, hub, "midpump/renegotiated")

        # 13. C-6: a same-revision grant with another body (forged from the
        #     Hub's own grant): BLOCKED until a new connection; the Hub's
        #     answers in between are ignored.
        bad = fields("grant", hub.push()[0])
        bad["authority"] = "fenced_conflict"
        node.decisions()
        deliver(node, [protocol.encode("grant", bad).decode()])
        check(node.state()[0] == "blocked" and node.decisions() == ["protocol_error"], "c6/blocked",
              "conflicting body: BLOCKED")
        exchange(node, hub, "advance 15000")
        check(node.state()[0] == "blocked" and node.decisions() == ["blocked"], "c6/stays",
              "the Hub's answer to the retry is ignored: still BLOCKED")
        reconnect(node)
        exchange(node, hub, "establish")
        granted_on_live(node, hub, "c6/recovered")

        # 14. Challenge lost, then expired: the retry gets a NEW challenge.
        reconnect(node)
        lost_reply = []
        for _, p in node.cmd("establish"):
            lost_reply += hub.hello(p)  # the challenge is "lost": not delivered
        lost_challenge = fields("grant", lost_reply[0]).get("challenge") if lost_reply else None
        hub.outcomes.clear()
        exchange(node, hub, "advance 61000")
        check(hub.outcomes == ["challenge", "promoted"], "expiry/hub", f"fresh challenge, then promotion ({hub.outcomes})")
        check(lost_challenge is not None and hub.live()["challenge"] != lost_challenge, "expiry/new",
              "the expired challenge was replaced")
        granted_on_live(node, hub, "expiry/granted")

        # 14a. A broker that stops acknowledging (no PUBACK): at most two
        #      hellos stay unacknowledged; later refreshes wait; GRANTED stays.
        node.cmd("acks 0")
        hub.outcomes.clear()
        sent = []
        for _ in range(5):
            sent += exchange(node, hub, "advance 301000")
        held, queued, _ = node.budget()
        old_conn = node.state()[1]
        check(reasons(sent) == ["refresh", "refresh"] and hub.outcomes == ["refresh", "refresh"]
              and held == 2 and queued == 2 and node.state()[0] == "granted", "budget/bounded",
              f"5 refresh intervals, no PUBACK: 2 refreshes, then waiting; outbox {queued}; GRANTED")
        #      Reconnect with both unacknowledged: the library resends them on
        #      the new connection; the Hub answers the old connection's replays
        #      with its current grant (not newer: no update), which the node
        #      ignores; the new connection's connect hello waits for a slot.
        reconnect(node)
        node.decisions()
        hub.outcomes.clear()
        rev = hub.authority()["grant_rev"]
        replays = exchange(node, hub, "establish")
        check(len(replays) == 2 and all(fields("hello", p).get("conn_seq") == old_conn for _, p in replays)
              and hub.outcomes == ["grant", "grant"] and hub.authority()["grant_rev"] == rev
              and node.decisions() == ["session_mismatch", "session_mismatch"]
              and node.state()[0] == "hello_wait" and node.budget()[0] == 2, "budget/replayed",
              f"old connection's two hellos replayed: answered, ignored by the new connection ({hub.outcomes})")
        #      The PUBACKs arrive (late): the connect hello goes out and the
        #      ordinary negotiation follows.
        hub.outcomes.clear()
        exchange(node, hub, "ackall")
        check(hub.outcomes == ["candidate", "promoted"] and node.budget()[0] == 0, "budget/recovered",
              f"late PUBACKs free the slots: connect, challenge, echo, promotion ({hub.outcomes})")
        granted_on_live(node, hub, "budget/granted")

        # 15. Fence from the node's own report: an association ordinal above
        #     every Hub generation → fenced_regressed (grant_rev + 1); sticky.
        rev = hub.authority()["grant_rev"]
        node.cmd(f"degraded 9 {gen2} 0")
        exchange(node, hub, "advance 301000")
        a = hub.authority()
        check(a["fence"] == "regressed" and a["grant_rev"] == rev + 1
              and json.loads(a["grant_body_json"])["authority"] == "fenced_regressed", "fence/regressed",
              f"fenced from the reported ordinal ({a['fence']}, {a['grant_body_json']})")
        check(node.state()[0] == "fenced", "fence/node", "the node is FENCED")
        node.cmd(f"degraded 2 {gen2} 0")
        exchange(node, hub, "advance 301000")
        check(hub.authority()["fence"] == "regressed" and node.state()[0] == "fenced", "fence/sticky",
              "a later hello never clears a fence")

        # 16. Restore quarantine (real quarantine_all): grant_rev + 1, pushed.
        rev = hub.authority()["grant_rev"]
        out = hub.quarantine()
        a = hub.authority()
        check(a["fence"] == "quarantined" and a["grant_rev"] == rev + 1 and len(out) == 1
              and json.loads(a["fence_evidence_json"])["previous_fence"] == "regressed", "quarantine/hub",
              "quarantined, previous fence kept as evidence")
        deliver(node, out)
        check(node.state()[0] == "fenced", "quarantine/node", "quarantined: FENCED")

        # 17. Whole-run invariants.
        bad_outcomes = [o for o in hub.outcomes if o in ("invalid", "topic_mismatch", "no_session_version",
                                                         "ungrantable", "exception")]
        check(not bad_outcomes and all(protocol.parse("hello", h.encode()).ok for h in ALL_HELLOS),
              "wire/hello_valid", "every node hello passes the Hub codec and handler")
        check(not any(o in hub.sessions.counters for o in ("invalid", "topic_mismatch", "no_session_version",
                                                           "ungrantable", "no_authority")),
              "wire/handler_clean", f"no refused hello in the whole run ({dict(hub.sessions.counters)})")
        check(hub.one("SELECT COUNT(*) FROM node_sessions WHERE state = 'live'")[0] == 1, "inv/one_live",
              "exactly one live session")
        check(all(hub.count(t) == 0 for t in ("ota_operations", "node_commands", "ota_baselines",
                                              "ota_admissions", "ota_event_receipts")),
              "inv/inert", "no operation, command, baseline, admission or receipt was created")
        print(f"hub outcomes: {dict(sorted(hub.sessions.counters.items()))}; "
              f"T-2 path: {'replayed candidate' if row2 is not None else 'older_connection'}; "
              f"hellos: {len(ALL_HELLOS)}; final grant_rev {hub.authority()['grant_rev']}")
    finally:
        node.close()


def corpus(path: str) -> None:
    n = 0
    with open(path, "rb") as f:
        for line in f:
            n += 1
            r = protocol.parse("hello", line.rstrip(b"\n"))
            check(r.ok, f"corpus/{n}", f"firmware hello accepted by the Hub codec ({r.error} {r.field})")
    check(n > 0, "corpus/nonempty", "hellos present")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--corpus":
        corpus(sys.argv[2])
    elif len(sys.argv) == 2:
        run(sys.argv[1])
    else:
        print(__doc__)
        sys.exit(2)
    print(f"session e2e: {checks} checks, {failures} failed")
    sys.exit(0 if failures == 0 else 1)
