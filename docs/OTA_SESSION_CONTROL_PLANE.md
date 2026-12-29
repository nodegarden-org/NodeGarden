# OTA Session & Control Plane: integration report

Status: implemented and host-validated on `feature/alpha-ota`, on top of
`7911f8c` (step 2A, DCO). The independent review of 2026-11-12
(`~/review-reports/session-control-20261112/ACCEPTANCE_REVIEW.md`) returned
CHANGES REQUIRED with three P2 findings, one P3 finding and an M7 wording
conflict. All five are fixed in this same package (§R). The final review of
2026-11-13 (`~/review-reports/session-control-final-20261113/ACCEPTANCE_REVIEW.md`)
closed those and demonstrated one remaining P2: MQTT packet-id reuse let a
legacy PUBACK free a hello budget slot. That was corrected in this same
package (§P) with an ordinal count of acknowledgements. An independent
review of that correction
(`~/review-reports/session-control-ordinal-20261113/`) showed it safe but not
live: hellos the library removes without a callback stayed counted for good
under continuous traffic. §L replaces the count with a read of the library's
outbox and supersedes §P.2–§P.4 and §P.10. Uncommitted, for independent
acceptance.

This package now covers both ends: the firmware control plane (§2–§5) and the
production Hub session handler with migration 019 (§6–§7). A real Hub and a
real node negotiate a contract-valid session up to GRANTED. Production OTA
stays disabled on both sides: nothing is admitted, created, dispatched,
downloaded or executed (§10). The interim Wi-Fi-loss barrier report is §3.

Contract: `OTA_F1_B0_GENERATION_JOURNAL_ARCHITECTURE.md` (the architecture):
§4.1 topics, §4.2 encoding, §4.4 versions and refresh, §4.5.1 hello, §4.5.2
grant, §4.5.13 challenge, §5.2 Hub session table, §5.6.1 fences, §5.6.3
quarantine, §5.9 node connection state machine, §7.4 journal selection,
§10.6 migration 019, §0.5 scope freeze.

| Deliverable | Section |
|---|---|
| 1. Complete production Hub/firmware negotiation flow | §1, §6 |
| 2. Migration 019 and session/grant persistence | §7 |
| 3. Real Hub handler replaces the test model in integrated acceptance | §9 |
| 4. Reconnect, Wi-Fi loss, replay, quarantine and fence behaviour | §3, §6.4, §9 |
| 5. Test results and mutations | §11 |
| 6. Resource and build evidence | §12 |
| 7. Production OTA-disable proof | §10 |
| 8. Remaining requirements for durable admission | §8 |
| 9. Changed files and Git status | §14 |
| 10. Remaining blockers | §15 |

| Remediation deliverable (review 2026-11-12) | Section |
|---|---|
| 1. The four resolved findings | §R.1 |
| 2. Finalization transaction and grant publication order | §R.2 |
| 3. Challenge expiry and clock handling | §R.3 |
| 4. Bounded QoS 1 session traffic and recovery | §R.4 |
| 5. Wi-Fi-loss publication checks | §R.5 |
| 6. M7's later versioned migration gate | §R.6 |
| 7. Real Hub/firmware E2E results | §R.7, §9 |
| 8. Mutations, sanitizers, target builds, resource deltas | §R.8, §11, §12 |
| 9. Remaining hardware and release gates | §R.9, §13 |
| 10. Exact files changed and Git status | §R.10, §14 |

| Final correction deliverable (review 2026-11-13) | Section |
|---|---|
| 1. Root cause and chosen minimal implementation | §P.1, §P.2, §P.4 |
| 2. Changed source and dependency files | §P.4, §P.9 |
| 3. The original real-library reproduction, fixed | §P.5 |
| 4. Tests and mutations | §P.6, §P.7 |
| 5. Clean-build reproducibility | §P.4, §P.8 |
| 6. Impact on existing MQTT behaviour | §P.4 |
| 7. Production OTA-disable proof | §P.8, §10 |
| 8. Resource impact | §P.8, §12 |
| 9. Git status | §P.9, §14 |
| 10. Remaining blockers | §P.10, §15 |

| Safety and liveness deliverable (ordinal review 2026-11-13) | Section |
|---|---|
| 1. Root cause | §L.1 |
| 2. Chosen minimal solution | §L.2, §L.3 |
| 3. Safety and liveness evidence | §L.4, §L.6 |
| 4. Exact independent repro outcomes | §L.5 |
| 5. Dependency integration and reproducibility | §L.3 |
| 6. Regression results and resource impact | §L.6–§L.8 |
| 7. Git status and remaining blockers | §L.9, §14, §15 |

## L. Safety and liveness together: the budget reads the library's outbox (ordinal review of 2026-11-13)

### L.1 Root cause

§P counted acknowledgement callbacks: a slot freed when the number of
`onPublish` calls reached the hello's position among this firmware's
PUBLISHes, and an empty outbox resynchronised everything. That is safe, but a
count of callbacks cannot see a removal that has no callback, and 1.7.3 has
one on the ordinary path:

* `_onUnsuback()` (`MqttClient.cpp:695–716`) removes the first outbox packet
  **of any type** whose id equals the UNSUBACK's, and calls only
  `onUnsubscribe`;
* ids are reused while outstanding (§P.1), so an UNSUBSCRIBE (config_handler's
  provisioning unsubscribe) can carry a held hello's id;
* the library resends an unacknowledged UNSUBSCRIBE after its own 10 s
  timeout (`_checkTimeout`), and the broker answers each send.

The independent probe drives exactly that through the real library: two
hellos with one id, an UNSUBSCRIBE with the same id, the UNSUBACK removes
hello 1, the UNSUBACK of the library's retransmission removes hello 2. No
`onPublish`: the ordinal count still held 2. The fallback never fired:
valid inbound QoS 1 traffic makes the library queue an outgoing PUBACK
(`_onPublish`) that the next pump sends while the next read brings the next
PUBLISH, so the outbox is not empty at any service. Result after 1000 retry
intervals: 0 hellos in the outbox, 2 counted, 0 new hellos, MQTT connected.
With the probe's fixture corrected (no PUBLISH before the CONNACK, §L.5) a
reconnect does not help either: the stream re-creates a PUBACK right after the
CONNACK and the new connection never sends its `connect` hello.

**Claims that were wrong.** §P.3's "error direction" paragraph called a
removal without a callback "a temporary liveness reduction … until the
outbox is empty". The outbox need never be empty, so it was a permanent loss
of liveness. §R.4's "a slot can never stay held for a packet that is gone"
relied on the same fallback. §P.4's "equally reliable identity" held for
safety only. All three are marked in place.

### L.2 Correction (`firmware/src/net/mqtt_client.cpp`)

The budget no longer models the outbox; it reads it.
`heldHellos()` is the number of PUBLISH packets on the hello topic that are in
the library's outbox right now. A due hello waits while that is
`kHelloInFlight` (2), exactly as before; nothing else in the waiting rule,
`hello_seq` handling or the pre-publication loss check changes.

* **Removed:** `s_pubAccepted`, `s_pubAcked`, the slot ordinals and flags,
  `holdHello()`, `enqueue()`, the callback counting in `cbPublish`, and the
  empty-outbox resynchronisation. `cbPublish`, `NgMqtt::publish` and
  `NgMqtt::publishRetained` are byte-identical to HEAD `7911f8c` again.
* **Reading the outbox.** `MqttClient::_outbox` is private. An explicit
  instantiation may name a private member (C++11 [temp.explicit]/12: the
  usual access checks do not apply to names in it), so
  `template struct OutboxView<decltype(&MqttClient::_outbox), &MqttClient::_outbox>`
  defines the friend `queuedPublishes()`. That friend walks the outbox only
  through the public `Outbox::front()` / `Iterator` and `Packet::packetType()`
  / `data()` / `size()`. It never names the private `OutgoingPacket` type and
  never writes. The friend only forwards to a static member, because GCC 8.4
  (the target toolchain) rejects local variables in a friend defined in a
  class template. A library version that renames any of these fails to
  compile; it cannot silently misread.
* **Recognising a hello.** Its topic `nodegarden/session/{node}/hello`
  (MQTT 3.1.1 §3.3: fixed header, 1–4 byte remaining length, 2-byte topic
  length, topic; parsed from `data(0)` with every index checked against
  `size()`). `begin()` sets it once, in `setup()`, before the first
  connection. Only `serviceSession` publishes to it, so a packet on it is a
  session hello.
* **Ownership.** The application task alone drives the client
  (`UseInternalTask::NO`). `heldHellos()` runs in `serviceSession`, after
  `s_mqtt.loop()` has returned and never inside a library callback, and only
  when a hello is due. Its cost is one walk of the outbox, which is a few
  packets long. No lock, task, queue or recursive pump is added.

About 60 lines of `mqtt_client.cpp`, half of them comment, replace the §P
block. The test shim gets an always-empty outbox stub (≈ 33 lines), because
two shim-based tests compile `mqtt_client.cpp`.

### L.3 Why not the library id-uniqueness patch

That was the preferred direction, and it was considered first:

1. **It does not give liveness by itself.** With unique ids NodeGarden would
   still learn of removals only through callbacks. Every removal without
   one (an UNSUBACK or PUBREC carrying a hello's id, such as an answer to a
   retransmitted UNSUBSCRIBE arriving after its id was released and drawn
   again, or `clearQueue(true)`) would again leave a hello counted for good.
   An exact count needs the outbox either way. With the outbox read,
   uniqueness adds nothing to the hello budget.
2. **Integration cost.** It would need:
   * `_getNextPacketId` and both `publish()` bodies patched in
     `MqttClient.cpp`;
   * the `subscribe` / `unsubscribe` templates patched in `MqttClient.h`, to
     fail on exhaustion;
   * a version-controlled patch applied in two places: by a PlatformIO
     `pre:` script to `.pio/libdeps/<env>`, and separately by the host
     runner, whose libdeps come from `pio pkg install`, which runs no
     scripts.

   It would also change id allocation for every legacy packet. And this
   host has no PlatformIO, so the patched target build could not be
   qualified here.
3. **This correction changes no dependency.** `platformio.ini`, `lib_deps`
   (`bertmelis/espMqttClient @ 1.7.3`), the build scripts and the library
   are untouched. A clean checkout with an ordinary `pio pkg install`
   builds exactly what was tested. The host tests and the offline link used
   the unmodified pinned sources: `MqttClient.cpp` `3a12aaf0…`,
   `MqttClient.h` `45849952…` and `Outbox.h` `83448d54…`, the reviewer's
   hashes.

**The price.** The firmware reads one private member of a pinned
third-party class. That is documented at the code and compile-checked. A
library upgrade must re-verify `_outbox`, the iterator, the Packet accessors
and the PUBLISH header layout; the real-library tests of §L.6 pin them.

**Library behaviour left unchanged.** 1.7.3 can still give a packet an id
that is outstanding. An aliased UNSUBACK can then drop a hello, or a legacy
PUBLISH, before the broker acknowledged it. For hellos, the budget sees the
loss at once, and the next due retry carries a new `hello_seq`; no state is
fabricated. For legacy publishes this is pre-existing H3-B behaviour, not
changed here. NodeGarden's ownership of a hello can no longer diverge from
the packet: the budget's ownership *is* the packet's presence.

### L.4 Safety and liveness

**Safety (≤ 2 session hellos in the library's outbox).**
`serviceSession` reads the outbox, and if fewer than 2 hellos are there,
enqueues one. No library call runs between the read and the enqueue, and no
other task touches the client, so the count is exact at the decision. Each
service enqueues at most one hello. Nothing else changes the count upward:
the library's retransmissions and DUP resends reuse the same outbox node,
and a refused allocation adds no node. Packet ids are not used, so their
reuse, 16-bit wraparound or exhaustion cannot affect the count. The library
never refuses for lack of ids, because it reuses them.

**Liveness.** A hello leaves the count in the same service in which the
library has removed it, whatever removed it: a PUBACK, an aliased UNSUBACK
or PUBREC, or `clearQueue`. Other packets are never counted, so continuous
legacy traffic, outgoing PUBACKs, SUBSCRIBEs and UNSUBSCRIBEs cannot hold
the budget. After the hellos have been acknowledged or removed, the next due
hello (an immediate echo, the next retry, or `connect` on a new connection)
is sent. The budget waits only while 2 hellos are actually in the outbox,
that is, while the broker withholds their acknowledgements. That is the
excluded case.

### L.5 The independent probe: exact outcomes

`independent-probe.cpp` was built with the reviewer's `build-probe.sh`
against the worktree (copies under the scratch directory; the review folder
was only read).

| Run | Before (§P tree) | After (this tree) |
|---|---|---|
| `./probe` (the §P alias case) | exit 0: legacy id 3 = hello id 3; 2 / 2; 2 / 2 | exit 0, identical lines |
| `./probe liveness`, unchanged | `LIVENESS … actual_hellos=0 held=2 queue=1 new_hellos=0 legacy_inputs=2002 connected=1`, `FAIL liveness/retry`, then aborts in `establish()` (the fixture's PUBLISH before CONNACK) | aborts at its own precondition `queueSize()==2 && heldHellos()==2` (line 55): after the first UNSUBACK the fix counts 1, the one hello left |
| fixture corrected (`onRead` paused until the CONNACK, then resumed) | `FAIL liveness/retry` (same numbers) **and** `FAIL liveness/reconnect`: `conn_seq=2 new_connection_hellos=0 held=2 queue=1` | — |
| fixture corrected, the five defect-state assertions inverted (held 1 / 0 / 0 / 0; in the loop queue ≤ 3 and held ≤ 2) | — | `liveness/retry` passes: 2 new hellos (echo + one retry), then held 2 = the 2 real ones, queue 3, legacy 2002, connected. `liveness/reconnect` fails, correctly: the probe never acknowledges those 2 new hellos (`g_brokerAcks=false`), they are resent and held, and `connect` waits (the excluded case) |
| as above, plus the broker answering the 2 resent hellos after the reconnect | — | exit 0: `new_connection_hellos=2` (connect + retry), recovery `new_hellos=6 held=2 queue=2` |

The probe's text `actual_hellos=0` is a literal in its `printf`.

### L.6 Tests (`test_mqtt_session_control.cpp`, 226 checks; §14d new)

**§14d, the independent case as a permanent regression (16 checks).** Real
`mqtt_client.cpp` and the real pinned client, parser and timers. Every
acknowledgement is broker bytes; nothing private is set.

* two hellos with one id; config_handler's provisioning sequence under low
  memory: two refused status publishes, and an accepted UNSUBSCRIBE carrying
  the hellos' id;
* its UNSUBACK removes hello 1 (held 1);
* the library resends the UNSUBSCRIBE after its real 10 s timeout. The test
  waits 2 × 10.1 s of real time: the library's timers use `steady_clock`, not
  the test's clock;
* the answer removes hello 2 (held 0); both hellos' delayed PUBACKs find
  nothing;
* inbound QoS 1 traffic on every read from then on;
* the challenge's echo is sent at once, under that traffic;
* 1000 retry intervals: one retry more, then held exactly 2, maximum 2,
  queue ≤ 3, connected, more than 2000 legacy inputs delivered;
* valid delayed PUBACKs, oldest first: each frees one place, and the waiting
  or next retry goes out;
* a reconnect with a valid CONNACK sequence: the two resent hellos are held
  and `connect` waits; their PUBACKs let `connect` out while the traffic
  continues;
* GRANTED.

**§14c (packet-id aliasing) now expects the truth of the outbox:** an
UNSUBACK that removes h2 leaves held 1, the next retry takes h2's place (2,
never 3), the following retry waits, and h3's PUBACK lets it out.

| Requirement | Checks |
|---|---|
| original id-alias failure stays fixed | `alias/legacy_ack`, `alias/bounded` (100 intervals, outbox max 2); probe alias mode |
| 1000 unacknowledged hellos stay bounded | `budget/bounded` (outbox max 2, 2000 waits); `live/retry` (held max 2 under traffic) |
| UNSUBACK cannot silently destroy hello ownership | `alias/unsuback`, `live/unsuback1`, `live/unsuback2` (the count follows the packet) |
| continuous inbound QoS 1 traffic cannot mask recovery | `live/unsub_done`, `live/echo`, `live/retry`, `live/reconnect` |
| valid delayed PUBACKs make progress | `live/delayed_ack1`, `live/delayed_ack2`, `live/next_retry`, `alias/hello_ack`, `budget/late_puback` |
| reconnect with a valid CONNACK sequence recovers | `live/reconnect_held`, `live/reconnect`, `alias/reconnect*`, `budget/reconnect*` |
| retransmission | `live/unsub_resent` (the library's own timer); DUP resends on reconnect (`alias/reconnect_held`) |
| allocator refusal | `alias/refused`, `budget/fail_*`; refused publish / SUBSCRIBE / UNSUBSCRIBE in every id burn |
| packet-id wrap | `alias/wrapped` (1 turn), `alias/wrapped3` (3 more), `live/*` (2 more burns) |
| id exhaustion | not a state of this accounting: no id is held. The library reuses ids, so it never refuses for lack of one (§L.4) |
| hello → challenge → grant → GRANTED | `live/granted`, `alias/granted`, E2E 173 / 0 |
| legacy publish / subscribe / unsubscribe / status | wrappers byte-identical to HEAD; `test_mqtt_inbound` 1181 / 0, legacy, E2E; every id burn goes through the production wrappers |

### L.7 Mutants (firmware, 33 / 33 killed on assertions)

The six §P / §R slot mutants alter code that no longer exists; six new ones
replace them. Each is killed only by `FAIL` lines with rc 1.

| Mutant | Killed by |
|---|---|
| `ordinal_defect`: the reviewed §P `mqtt_client.cpp` itself (`7fbf7213…`), the exact defect | 14 checks: `alias/unsuback` (and three more §14c), `live/unsuback1` … `live/reconnect` (10). In §14d it shows the review's state: 0 new hellos, held 2, queue 1, over 2000 legacy inputs |
| `release_only_when_empty`: the defect reduced to one function: the count drops only when the outbox is empty | 21 checks, including all 10 `live/*` above |
| `count_any_publish`: every PUBLISH counts, not only hellos | `alias/same_id` and 13 more |
| `count_first_only`: at most one hello counted | `budget/two_held` and 32 more |
| `remlen_one_byte`: a one-byte remaining length assumed (hellos need two) | `budget/two_held` and 36 more |
| `wrong_topic`: another topic compared | `budget/two_held` and 36 more |

The 27 others (grant handling, the loss barrier, the hello lifecycle and
encoding, `unbounded_hellos`, `no_prepublish_loss_check`) are unchanged
and still killed. Hub code is unchanged in this correction, so the Hub
mutants (39 / 39) were not rerun.

### L.8 Validation and resources

| Check | Result |
|---|---|
| `test_mqtt_session_control`, C++11 / C++17, each ± ASan+UBSan | **226 / 0** each, 0 warnings (16 new) |
| real Hub ↔ firmware E2E (production handler), plain and ASan+UBSan node | **173 / 0** each |
| firmware runner, copy with pinned ArduinoJson 7.4.3 + espMqttClient 1.7.3 | 31 passed, 0 failed, 0 skipped |
| firmware runner, worktree (no libdeps) | 25 passed, 6 skipped (named) |
| `test_ota_hello` 117, `test_mqtt_session_link` 87 (shim outbox), Tracker 388 (C++11/17 ± sanitizers); `test_mqtt_inbound` 1181 (shim outbox, ± sanitizers); reassembly 21223; journal_state 4315; legacy; hello corpus through the Hub codec 19 | all 0 failed |
| Xtensa GCC 8.4 `gnu++11 -Wall -Wextra -Werror -fstack-usage` (recorded release flags): `mqtt_client`, `wifi_manager`, `main`, `ota_session(_link)`, `ota_hello`, `ota_evidence_esp`, `protocol_v1` | 0 warnings, 0 errors (the first attempt hit the GCC 8 friend-function bug of §L.2; fixed) |
| offline replay link `esp32-node-release` (unmodified pinned libraries) | 155 compiles, linked |
| OTA-core / journal-writer / T01 / `esp_ota_begin/write/end/set_boot_partition` symbols in the ELF | none |

Resources (offline-linked ELF; recorded flags, **not** a qualified
PlatformIO release build). Against the reviewed ordinal package: `.bss`
−24 B (the ordinals, flags and counters are gone), `.flash.text` −36 B,
`.flash.rodata` −28 B, `.data` / `.iram0.text` 0. Against HEAD: +9016 /
+17472 / +1816 B (§12). Stack: the outbox walk is inlined; `NgMqtt::loop`
stays 240 B and `cbPublish` 32 B. Heap: nothing new is allocated; the bound
is ≤ 2 hellos in the outbox (≤ 3.3 KB of hello buffers and nodes before
allocator overhead), measured on the host as maximum 2 in the
1000-interval runs with and without inbound traffic. Dependency
maintenance: none in the build; one private member read, re-verified on any
library upgrade (§L.3, §15).

Production OTA remains disabled: `executor: absent`, no capability
advertised, inert OTA commands, no Core, journal writes, download or
activation (§10); no Hub code changed.

### L.9 Files and remaining

`firmware/src/net/mqtt_client.cpp` (the budget reads the outbox; the §P
counters and `enqueue()` removed; `cbPublish` and the legacy publish
wrappers back to HEAD bytes); `firmware/test/shim/espMqttClient.h` (empty
outbox stub instead of `queueSize()`);
`firmware/test/test_mqtt_session_control.cpp` (§14d, §14c expectations);
this report. No dependency, build-script, Hub or contract file. Git: HEAD
`7911f8c`, 25 modified, 15 untracked (the same paths), nothing staged;
§14.

No demonstrated blocker remains. Open gates are §13, and §15 item 4 covers
library upgrades.

## P. Final correction: packet ids are not packet identities (review of 2026-11-13)

*§P.2–§P.4 and §P.10 are superseded by §L: the ordinal count below is
replaced by a read of the outbox. §P.1 (the id facts) and §P.5 (the alias
probe) still hold.*

### P.1 Root cause

The budget of §R.4 held the **packet ids** of up to two hellos and freed the
slot whose id `cbPublish` reported. In the pinned espMqttClient 1.7.3 an id
does not identify an outstanding packet:

* `_getNextPacketId()` (`MqttClient.cpp:348`) increments and wraps, skipping
  only 0; it never looks at the outbox;
* `publish()` (`:161`, `:187`), `subscribe()` and `unsubscribe()`
  (`MqttClient.h:40`, `:56`) draw the id **before** allocating, so a refused
  allocation (low memory) consumes an id and leaves no packet;
* `_onPuback()` (`:562`) compares only the first PUBLISH in the outbox,
  removes it on a match and reports nothing but the numeric id.

A legacy QoS 1 packet can therefore stay outstanding while the counter wraps
(65,534 refused allocations suffice), a hello receives the same id, and the
legacy packet's PUBACK, which the library correctly applies to the legacy
packet, freed the hello's slot. The next retry put a third hello into the
outbox while the budget counted two. The §R.4 argument ("an id returns only
after 65,535 later publishes … a held hello would block every later PUBACK")
was wrong: it ignored refused allocations and SUBSCRIBE/UNSUBSCRIBE, and the
in-order matching does not stop the id counter. That paragraph is corrected
in §R.4.

### P.2 Correction (`firmware/src/net/mqtt_client.cpp` only)

A slot now names the hello by its **position among this firmware's QoS 1
PUBLISHes**, never by its id:

* `enqueue()` is the only call of the library's `publish()`; the hello and
  `NgMqtt::publish` / `publishRetained` all go through it. It counts every
  PUBLISH the library accepted (`s_pubAccepted`); a refused one (id 0) is
  not counted;
* a hello's slot stores its ordinal (`s_pubAccepted` after its enqueue) and
  a held flag;
* `cbPublish` counts the callback (`s_pubAcked`) and frees the slot whose
  ordinal equals the new count. The packet id is only logged;
* `heldHellos()`: when the outbox is empty, every slot frees and the counts
  resynchronise (`s_pubAcked = s_pubAccepted`).

Nothing else changes: the waiting rule, `hello_seq` handling, the
pre-publication loss check, the 2-slot size, retransmission, legacy packets
and the library are as before. No queue, task, lock or framework is added.
The application task stays the only owner of the client and these counters
(`UseInternalTask::NO`; `cbPublish` runs inside `s_mqtt.loop()`).

### P.3 The invariant, and why a legacy PUBACK cannot free a hello slot

**Library facts relied on (1.7.3 source):**

1. PUBLISHes enter the outbox in `publish()` order: `_addPacket` appends;
   only CONNECT is put at the front (`_addPacketFront`).
2. Every PUBLISH of this firmware is QoS 1 (packet id ≠ 0), and every one
   goes through `enqueue()`: no other source file calls the client
   (`grep s_mqtt.publish` → only `enqueue`).
3. `onPublish` is called only after `_onPuback` removed the first PUBLISH
   in the outbox, or after `_onPubcomp` (QoS 2, never published here).
4. A QoS 1 PUBLISH is otherwise removed only without a callback:
   `_onUnsuback` (removes the first packet of **any** type with the id),
   `clearQueue(true)` and the destructor (neither called here). Disconnect
   (`_clearQueue(0)`) and a clean-session CONNACK (`_clearQueue(1)`) keep it.

**Invariant.** Model the outstanding PUBLISHes as the ordinals
`(s_pubAcked, s_pubAccepted]`. The library's outstanding PUBLISHes are always
a subset of that range. By (1)–(3), each callback removes the library's
oldest outstanding PUBLISH, whose ordinal is at least the model's oldest, so
dropping the model's oldest keeps the subset. By (4), a removal without a
callback only shrinks the library's set. An empty outbox makes both empty.
Hence **a slot frees only when its ordinal has left the model, i.e. when the
hello is gone from the outbox; the slots never undercount the session hellos
the library still holds.** Packet ids appear nowhere in the rule.

**The review's case.** Legacy (ordinal *k*) and hello *h1* (ordinal *k+1*)
share id 3. The legacy PUBACK removes the legacy packet; the callback count
reaches *k*, no slot has ordinal *k*, both slots stay held. *h1*'s own
PUBACK (also id 3) reaches *k+1* and frees exactly *h1*'s slot.

**Error direction.** A PUBLISH removed without a callback (the
`_onUnsuback` case: an UNSUBSCRIBE that drew a held hello's id, then its
UNSUBACK) leaves the model one behind. Slots then stay held longer, never
shorter: at worst one hello at a time is in flight until the outbox is
empty, which resynchronises. That is a temporary liveness reduction, not a
budget violation, and it is tested (§P.6). *Wrong, see §L.1: the outbox
need never be empty (continuous inbound QoS 1 traffic keeps a PUBACK
queued), and two such removals left no hello in flight at all, permanently.*

**What this does not establish.** The library may still assign an id that is
outstanding (MQTT 3.1.1 §2.3.1 asks for an unused one); that is unchanged
library behaviour, outside NodeGarden's accounting. For QoS 1 the broker
acknowledges each PUBLISH in order, so both packets are still acknowledged.
A broker that sends a duplicate PUBACK can make the library remove the next
PUBLISH that carries the same id; the counts then follow that real removal.
The rule depends on facts (1)–(4) of 1.7.3; a library upgrade must re-check
them (they are pinned by the real-library tests below).

### P.4 Chosen approach, and why not a library patch

The assignment preferred making the library skip outstanding ids, if that
was maintainable and minimal. It would need a patch to `_getNextPacketId`,
to `publish()` and the `subscribe` / `unsubscribe` templates (to fail on
exhaustion), plus a build-time mechanism to apply it: a PlatformIO
`pre:` script that rewrites `.pio/libdeps` and the same patching in
`run-firmware-host-tests.sh`, whose libdeps come from `pio pkg install`,
which runs no scripts. That is a third-party fork in two build paths. It
also changes the id sequence for all legacy traffic.

The ordinal rule gives NodeGarden an equally reliable identity of the packet
the library actually removed, using only the library's documented
in-order acknowledgement, in ~25 lines of NodeGarden code. *For safety
only: it misses removals without a callback (§L.1). §L.3 revisits the
library patch.* Consequences:

* **No dependency change.** `platformio.ini`, `lib_deps`
  (`bertmelis/espMqttClient @ 1.7.3`), the build scripts and the library
  sources are untouched. A clean checkout with an ordinary
  `pio pkg install` builds exactly this; the offline target link used the
  unmodified pinned tree (its `src/` + `library.json` file hashes are
  identical to the reviewer's, `3a888beb…`).
* **Id exhaustion is not a failure mode of the accounting:** ids are not
  used, so there is nothing to exhaust. The library never refuses for lack
  of ids (it reuses them; unchanged). The tests run the counter through
  about four turns of the id space with packets outstanding (§P.6).
* **Existing MQTT behaviour.** Wire bytes are unchanged:
  `NgMqtt::publish` / `publishRetained` now pass `strlen(payload)` to the
  byte overload, which is exactly what the library's `const char*` overload
  did. Ids, ordering, retransmission, DUP resends, subscriptions,
  acknowledgements and legacy H3-B paths are unchanged
  (`test_mqtt_inbound` 1181/0, E2E 173/0).

### P.5 The review's reproduction, fixed

The reviewer's probe (`pid-reuse.cpp`, unchanged steps) was rebuilt from a
copy against the current tree; only its two `s_helloPid[0]` reads (the
removed variable) now read the hello's id from the harness broker:

| | before (reviewed tree) | now |
|---|---|---|
| hello id = outstanding legacy id | 3 = 3 | 3 = 3 (library unchanged) |
| after the legacy PUBACK: session packets / accounted | 2 / **1** | 2 / **2** |
| after the next retry: session packets / accounted | **3** / 2 | 2 / 2 (the retry waits) |
| exit | 1 (budget violated) | its defect assertion `heldHellos()==1` now fails; with that assertion inverted it exits 0 |

### P.6 Permanent regression (`test_mqtt_session_control.cpp` §14c, 28 checks)

Real `mqtt_client.cpp`, real pinned 1.7.3 client and parser, offline
transport. Nothing private is set; no callback is called by the test. The
broker's bytes go through the parser to `cbPublish`. Ids are consumed by
refused legacy publishes, SUBSCRIBEs and UNSUBSCRIBEs through the production
wrapper (the library's own low-memory refusal, `emc_host_memory.h`). The
harness broker now records each packet's id and DUP flag, and withholds
PUBACKs per packet (not per id).

* **The exact counterexample:** a legacy packet outstanding across a full id
  wrap; a hello with the same id; a second hello; the legacy PUBACK frees no
  slot (outbox 2, held 2); 100 further retry intervals never put a third
  hello into the outbox;
* the hello's own PUBACK (same id) frees one slot and the waiting retry goes
  out;
* a duplicate PUBACK and a SUBACK carrying a held hello's id change nothing;
* an UNSUBSCRIBE that drew a held hello's id, and its UNSUBACK removing the
  **hello** without a callback: no slot frees; afterwards one hello at a
  time until the outbox empties; a reconnect drops the UNSUBSCRIBE and the
  counts resynchronise;
* across three further full turns of the id space, a refused hello takes no
  slot and counts nothing; the next retry takes the second slot;
* a reconnect resends legacy + both hellos (DUP); the legacy PUBACK on the
  new connection frees nothing; the old hello's PUBACK (same id) frees its
  slot and `connect` goes out; all PUBACKs drain the budget;
* the session then negotiates to GRANTED.

The §14a cases (1000 unacknowledged retry intervals: outbox max 2; late
PUBACK, reconnect, echo, refresh, refusal, `clearQueue(true)`) are kept and
pass unchanged.

### P.7 Mutants (firmware, 33 / 33 killed on assertions)

Four new, each killed only by `FAIL` assertion lines with rc 1:

| Mutant | Killed by |
|---|---|
| `pid_identity`: the original defect, slots hold and match packet ids | `alias/legacy_ack` (held 1, the review's number), `alias/bounded`, 2 more; every §14a check passes, so only the new regression detects it |
| `legacy_uncounted`: `NgMqtt::publish` bypasses `enqueue()` | `alias/legacy_ack` and 19 more |
| `resync_keeps_acked`: the empty-outbox reset does not resynchronise the counts | `alias/hello_ack` and 7 more |
| `refused_counted`: a refused publish is counted | `alias/hello_ack` and 8 more |

`puback_keeps_slot` and `no_empty_outbox_reset` were adapted to the new
code; the test now guards `puback(g_withheld.front())` so that a mutant that
sends no hello fails on assertions instead of crashing. Hub code is
unchanged in this correction, so the Hub mutants (39 / 39) were not rerun.

### P.8 Validation and resources

| Check | Result |
|---|---|
| `test_mqtt_session_control`, C++11 / C++17, each ± ASan+UBSan | **210 / 0** each, 0 warnings (28 new) |
| real Hub ↔ firmware E2E (production handler), plain and ASan+UBSan node | **173 / 0** each |
| firmware runner, copy with pinned ArduinoJson 7.4.3 + espMqttClient 1.7.3 | 31 passed, 0 failed, 0 skipped |
| firmware runner, worktree (no libdeps) | 25 passed, 6 skipped (named) |
| `test_ota_hello` 117, `test_mqtt_session_link` 87, Tracker 388 (C++11/17 ± sanitizers), `test_mqtt_inbound` 1181, reassembly 21223, journal_state 4315, legacy | all 0 failed |
| Xtensa `gnu++11 -Wall -Wextra -Werror` (recorded release flags): `mqtt_client`, `wifi_manager`, `main`, `ota_session(_link)`, `ota_hello`, `ota_evidence_esp`, `protocol_v1` | 0 warnings, 0 errors |
| offline replay link `esp32-node-release` (unmodified pinned libraries) | 155 compiles, linked |
| OTA-core / journal-writer / T01 / `esp_ota_begin/write/end/set_boot_partition` symbols in the ELF | none |

Resources (offline-linked ELF; recorded flags, **not** a qualified
PlatformIO release build):

| Section | vs reviewed package | vs HEAD `7911f8c` |
|---|---|---|
| `.dram0.bss` | +16 B (`s_helloPid[2]` 4 B → ordinals 8 B, held flags 2 B, two counters 8 B, alignment) | +9040 B |
| `.dram0.data` / `.iram0.text` | 0 / 0 | 0 / 0 |
| `.flash.text` | +40 B | +17508 B |
| `.flash.rodata` | +28 B | +1844 B |

Stack: `NgMqtt::loop` 240 B and `cbPublish` 32 B, unchanged; `enqueue` /
`NgMqtt::publish` 32 B each; the hello path stays ~3.2 KB (compiler
estimates, not a measured high-water mark). Heap: unchanged per packet;
the **2-hello bound now holds independently of packet ids**: at most 2
NodeGarden session hellos in the outbox, ≤ 3.3 KB of hello buffers and
outbox nodes before allocator overhead; measured on the host as outbox
maximum 2 in both the 1000-interval run and the aliasing run. Library
buffers, the session SUBSCRIBE and other users' packets are outside it.
Compile time was not measured separately (one source file, a few lines).

Production OTA remains disabled: `executor: absent`, no capability
advertised, inert OTA commands, no Core/journal writes/download/activation
(§10); Hub code is unchanged in this correction.

### P.9 Files in this correction

`firmware/src/net/mqtt_client.cpp` (budget identity, `enqueue`, comment);
`firmware/test/session_harness.h` (broker records id and DUP; per-packet
withholding); `firmware/test/test_mqtt_session_control.cpp` (§14c, guarded
helpers); this report. No dependency, build-script, Hub or contract file.
Git status: §14.

### P.10 Remaining

*Superseded:* the independent review found the liveness defect of §L.1;
see §L.9 and §15.

## R. Acceptance remediation (review of 2026-11-12)

### R.1 The four findings, resolved

| Finding | Root cause | Fix | Proof |
|---|---|---|---|
| **P2** Finalization leaves stale grant authority | `try_finalize_onboarding` changed `provisioning_state` without recomputing the grant; nothing published | the finalizer recomputes the grant in the caller's transaction; the API and config-ack callers publish after their commit; startup reconciliation recomputes before MQTT exists (§R.2) | the reviewer's probe now gives `recovery_pending`, rev 2, published once, and the duplicate hello answers `recovery_pending`; 5 Hub tests; E2E step 5a; 4 mutants |
| **P2** Challenge freshness from a pre-lock time; negative ages accepted | `now` was sampled before `BEGIN IMMEDIATE`; the age check had no lower bound | `now` is sampled inside the transaction, after the writer lock is held; freshness is `0 ≤ age ≤ 60 s` (§R.3) | the reviewer's probes now give `challenge` (no promotion) for the 61 s lock wait and the −3600 s rollback, and the clock is provably not read while the writer waits; 6 Hub tests; 2 mutants |
| **P2** Unbounded outstanding hello packets | every unacknowledged hello stayed in the library outbox until its PUBACK | at most 2 unacknowledged session hellos; later due hellos wait without using a `hello_seq` (§R.4) | the reviewer's queue probe fails its `≥ 1000` assertion; 1000 retry intervals without PUBACK leave 2 packets; 24 control checks; E2E step 14a; 3 mutants |
| **P3** A loss during hello construction still queued the hello | the loss barrier ran before the evidence callback, not after it | a final check right before `publish()`: loss count, client connected, session identity unchanged (§R.5) | the reviewer's late-loss probe fails its `+1` assertion; 13 control checks; 1 mutant |

The M7 wording conflict is corrected in the contract itself (§R.6).

### R.2 Finalization: one transaction, publication after commit

`try_finalize_onboarding` (`hub/nodegarden/commands/finalize.py`) is the one
place a node becomes `provisioned`. Its promotion changes the grant body: a
provisioned node whose live hello says `provisioned: false` or has no `cfg`
is `recovery_pending` (§6.3). It now calls `recompute_grant(conn, node_id)`
right after its `UPDATE`, on the caller's connection, so the state change
and the grant (body, `grant_rev` + 1) commit or roll back together. It still
returns True only when it promoted.

| Caller (production) | Transaction | Publication |
|---|---|---|
| `PATCH /api/nodes/{id}` (`api/nodes.py::patch_node`) | the PATCH transaction | after the `with` block closes (commit), only if promoted: `ota_sessions.publish_live_grant` |
| config ack (`commands/ack_handler.py::_handle_ack` → `_handle_config_ack`) | the ack transaction | after its commit, only if this ack finalized: `publish_live_grant`. `AckHandler` takes `ota_sessions`; `main.py` now creates the session handler first (step 7) and passes it |
| startup reconciliation (`startup.py::_reconcile_stuck_onboarding`) | the reconciliation transaction | none: it runs before the MQTT client exists (`main.py` step 3 vs 10). The durable grant is already correct before the first hello is handled, so every later answer (duplicate, refresh, new promotion) carries it; the node's 300 s refresh is the bound |

`publish_live_grant` reads the **committed** row, so it never publishes what a
rolled-back transaction computed; it now never raises (a failed read or
encode is logged and the next hello gets the same stored grant). `grant_rev`
stays monotonic (the 019 trigger: body change ⇔ rev + 1), and the fence rules
are untouched: the recomputation reads the stored fence and never sets or
clears one. A later duplicate hello answers the stored grant, which is now
the recomputed one. A finalization that does not promote, and every non-OTA
effect of the three callers (WebSocket events, recovery resolution, config
sync), are unchanged.

Tests (`hub/tests/test_ota_session.py`, real callers over a migrated database):
`test_api_patch_finalization_recomputes_and_publishes_after_commit`,
`test_config_ack_finalization_recomputes_and_publishes_after_commit` (the
real `AckHandler.handle_message` on the real status topic),
`test_startup_reconciliation_finalization_recomputes_without_publishing`,
`test_a_rolled_back_config_ack_leaves_authority_and_publishes_nothing` (a
failure after the finalizer inside the ack transaction: node, rev and body
unchanged, nothing published) and
`test_api_patch_without_finalization_changes_no_grant`. Each publication is
observed through a **second** SQLite connection at the moment of publishing:
the promotion and the new grant are already committed. Each test then sends a
duplicate hello and checks that it answers `recovery_pending`, rev 2.

### R.3 Challenge expiry and clocks

* **Where time is taken.** `SessionHandler._on_hello` reads its clock as the
  first statement inside `with self._db.transaction()`, after
  `BEGIN IMMEDIATE` returned, so after the writer lock is held. Every time
  decision of the hello (challenge age, issue stamps, promotion and refresh
  times) uses that instant. No decision is made from a time read before a
  wait for another writer.
* **Boundary (§5.2).** Promote iff the echo is the row's stored challenge and
  it was "issued ≤ 60 s ago": `challenge_fresh()` is
  `timedelta(0) <= now − challenge_issued_at <= 60 s`. Exactly 60 s
  promotes; 60.001 s does not. Issue times are stored truncated to
  milliseconds, so rounding can only make an age look longer (fail closed).
* **Clock discontinuities.** The persistence model is Hub UTC wall time in
  the row (`challenge_issued_at`). That survives a Hub restart; a monotonic
  clock would not. A **negative** age means the wall clock stepped back
  behind a time this row recorded. That is treated like expiry: the
  fresh-challenge path stores a new challenge stamped with the current
  time, and the node's next retry (≤ 60 s) echoes it and is promoted. A
  **forward** step can only make a challenge expire early, which takes the
  same path. A backward step that lands within a row's 60 s window with no
  hello in between cannot be seen in wall time alone. Its effect is limited
  to accepting that row's own unexpired-looking challenge: still one 128-bit
  value, bound to one connection and invalidated by C-1.
  No new clock service or protocol field was added.
* Promotion and challenge rows commit together or not at all.

Tests: exact boundary (`test_challenge_age_boundaries`,
`test_challenge_issued_exactly_60_s_ago_still_promotes`); an expiry crossed
while waiting for another thread's real `BEGIN IMMEDIATE` writer (outcome
`challenge`; the clock was not read during the wait); an ordinary echo behind
a writer (promoted, `promoted_at` = the post-lock time); clock steps back by
1 h and by 1 ms (fail closed, then recover); a promotion whose transaction
aborts (rows and challenge unchanged, nothing published); the existing
expired-echo and fresh-challenge tests.

### R.4 Bounded QoS 1 session traffic

**Library facts (pinned espMqttClient 1.7.3, read from its source).** A QoS 1
PUBLISH stays in the outbox until its PUBACK (`_onPuback`, which also calls
`onPublish(packetId)`). It is kept across a disconnect (`_clearQueue(0)`) and
a clean-session CONNACK (`_clearQueue(1)`), and resent with DUP on the next
connection. The only other removal is the public `clearQueue(true)` (and the
destructor), which NodeGarden never calls. *Wrong: `_onUnsuback` also
removes a PUBLISH whose id equals the UNSUBACK's, without `onPublish`
(§L.1).* PUBACKs are matched in order: only the first PUBLISH in the outbox
can be acknowledged. Packet ids are never 0.

**Budget (`firmware/src/net/mqtt_client.cpp`).** `kHelloInFlight = 2` slots
for hellos. *Corrected in §P (a slot named the hello by its ordinal, not its
packet id), and again in §L: a hello now counts exactly while its PUBLISH
is in the library's outbox; no slot, id or callback is kept. The bullets
below describe the earlier slots; the waiting rule and the bound are
unchanged.*

* a slot is taken only by a `publish()` that returned a packet id; a refused
  publish (`0`, e.g. the library's low-memory refusal) takes none and keeps
  the existing 15 s hold;
* `cbPublish` frees the slot of the PUBLISH the library has just removed
  (the oldest outstanding one, §P.3), whether on time, late or after a
  reconnect resent it;
* while both slots are held, a due hello **waits**: no `hello_seq` is used,
  nothing is counted as sent and nothing is fabricated. It goes out on the
  first service after a slot frees;
* `heldHellos()` frees every slot when the outbox is empty, since then none
  of these packets exists. A slot can never stay held for a packet that is
  gone (for example after `clearQueue(true)`); *wrong under traffic that
  keeps the outbox non-empty (§L.1); `heldHellos()` now reads the outbox;*
* the budget covers every session hello: `connect`, the echoing `retry`,
  ordinary retries and `refresh`;
* nothing else changes: legacy and other packets are neither counted nor
  removed, and the client's outgoing queue is never cleared.

Two slots let the ordinary handshake (`connect`, then the echo) proceed
without waiting for the first PUBACK. *The first version of this report
claimed here that packet-id reuse could not corrupt the count. That was
wrong: refused allocations, SUBSCRIBE and UNSUBSCRIBE advance the id counter
while a legacy packet stays outstanding, and the final review demonstrated a
legacy PUBACK freeing a hello slot. §P replaced the id with an ordinal;
§L counts the hellos present in the outbox, which also covers removals
without a callback.*

**Replayed QoS 1 hellos stay as before.** On reconnect the library resends
the held hellos with the old identity. The Hub answers a not-newer hello of
a live row with its current grant, or ignores it. The node ignores that
answer (SessionMismatch). The new connection's `connect` waits for a slot
until those PUBACKs arrive (E2E step 14a).

**Bound.** At most 2 session hellos are unacknowledged in the library
outbox, plus the one SUBSCRIBE per connection (removed at SUBACK or at the
next disconnect). Each hello costs one 48 B outbox node (Xtensa:
`sizeof(Packet)` = 40 B) plus its buffer, 590–640 B observed and
≤ 1,574 B by construction (`kHelloCap` 1536 + header and topic). That is
≤ 3.3 KB of NodeGarden session packets, before the allocator's per-block
overhead. Library overhead (its 1440 B RX buffer, retransmission timing and
other users' packets) is outside this bound and unchanged. Retransmission
work for session packets is bounded the same way: at most 2 packets.

**Measured on the host (real library).** 1000 retry intervals without any
PUBACK: 2 hellos sent, outbox maximum 2 packets, 2000 waits, still
HELLO_WAIT on the same connection. Before the fix the reviewer's probe
retained 1000. Recovery: one late PUBACK sends the waiting retry with the
next `hello_seq` (none skipped); two resent packets on a reconnect are
acknowledged and the new `connect` follows.

Tests (`test_mqtt_session_control.cpp` §14a, 24 checks): acknowledged hellos
hold nothing; no PUBACK with retries at 15 and 30 s; 1000 intervals bounded;
a late PUBACK; a reconnect with both held (resent, still held, `connect`
waits), then PUBACKs and progress; challenge echo through the second slot;
a newer challenge waits for a PUBACK; GRANTED; refresh under the budget (the
grant unchanged, no state fabricated); a library-refused publish (no slot,
15 s hold, the same `hello_seq` later); packets cleared without PUBACK (slots
freed, progress). The harness's broker can withhold PUBACKs and send them
late. `test/pinned_mqtt/emc_host_memory.h` makes the library's own low-memory
threshold a test variable, so its real refusal path runs on the host. The
pre-existing shim `test/shim/espMqttClient.h` keeps no outbox: since §L it
offers an always-empty `MqttClient::_outbox` stub instead of `queueSize()`.

### R.5 Wi-Fi loss while a hello is built

`serviceSession` used to check the barrier once, at its start. It now also
checks right before `publish()`, after the evidence callback and the
encoder. The check covers: a loss counted since (`lossPending()`), a client
no longer `connected()`, a Tracker that dropped the session, and a
connection whose `conn_seq` or `session_nonce` differs from the one the hello
was built for. Any of these drops the hello unsent: no `hello_seq` is used
and `s_helloStale` is counted. The next pump retires the session as before.
There is no new task, no lock and no pump: the check is on the application
task, and the event task still only counts.

**What this does and does not guarantee.** It prevents publication after a
stale condition has been **detected**. It cannot make a physical loss
impossible between the last check and the library's enqueue (a few
instructions), or while the packet waits in the outbox; no check on this
task can. Such a hello is the old connection's. `sessionState()` already
reads DISCONNECTED, the next pump retires the session, and a resend on a
later connection reaches the Hub as an older connection's hello (T-2), which
never regains authority (§6.4, E2E step 8).

Tests (`test_mqtt_session_control.cpp` §14b): a Wi-Fi loss, a forced client
disconnect and a replaced session identity, each injected inside the evidence
callback, after the first check and before publication. In each case nothing
is enqueued, the stale counter moves, no further hello of that connection is
ever written (also after a reconnect), and a fresh connection then reaches
GRANTED. The reviewer's late-loss probe now fails at its "queued + 1"
assertion.

### R.6 M7: a later, separately approved, versioned migration

The architecture is now explicit (`OTA_F1_B0_GENERATION_JOURNAL_ARCHITECTURE.md`):

* §10.5 M7: not part of 019; "once the M7 migration is applied" replaces
  "after migration 019"; until then legacy creation and transitions are
  exactly as today;
* §10.6: 019 installs every listed table, field and constraint and **not**
  M7; its tests now say "legacy creation and every legacy transition behave
  as under 018";
* new **§10.6.1**: M7 is
  `hub/nodegarden/init/migrations/NNN_ota_legacy_transition_gate.sql`, NNN the
  next free contiguous version when M7 is approved (020 only if nothing else
  lands first). It is applied only when the v1 creation path (§6.6) exists
  **and** M7 has its own approval. It contains only the two triggers (no
  legacy insert; transition-only guard into `verifying`/`succeeded`), with
  no rebuild and no backfill. It is **never** an edit of 019:
  `run_migrations` tracks versions only, so a trigger appended to an applied
  file would never run;
* §10.7, the phase plan (F1-B3) and decision D-6 point to §10.6.1.

The 019 SQL header says the same. No M7 migration is written in this package,
and legacy operation creation and transitions are unchanged (the H3-B suites
pass).

### R.7 Real Hub/firmware E2E

`session_e2e.py`: **173 / 0**, also with the node built with ASan+UBSan. It
was 142; it gains two steps (§9):

* **5a, finalization:** the real `patch_node` while the node is live and
  unprovisioned gives `recovery_pending`, rev 2, published once and applied
  by the node (NOT_ASSOCIATED). A duplicate hello answers `recovery_pending`,
  never the stale `active`. The node's provisioned refresh (step 6) makes it
  `active` again at rev 3.
* **14a, a broker that stops acknowledging:** over five refresh intervals,
  two refreshes go out and the rest wait, with the outbox at 2 and the node
  still GRANTED. On reconnect both are resent: the Hub answers `grant` to
  the old connection's replays and the node ignores them. Late PUBACKs then
  free the slots, and connect, challenge, echo and promotion follow to
  GRANTED.

Every earlier step passes unchanged: discovery, negotiation, refresh,
duplicates, reconnect with a lost hello, the T-2 replay, wrong identities,
removal and reassociation, flap and in-read loss, C-6, challenge expiry,
fences, quarantine and the inert-OTA invariants.

### R.8 Mutations, sanitizers, target builds, resources

* Hub mutants **39 / 39** (34 earlier, 5 new): `finalize_no_recompute`,
  `patch_no_publish`, `ack_no_publish`, `freshness_before_lock`,
  `negative_age_accepted`. Each of the 5 was rerun with its logs kept: it
  fails only on assertion lines (no exception kills), and
  `finalize_no_recompute` / `patch_no_publish` also fail the E2E.
* Firmware mutants **29 / 29** (25 earlier, 4 new): `unbounded_hellos`,
  `no_prepublish_loss_check`, `puback_keeps_slot`, `no_empty_outbox_reset`
  (now 33 / 33 with the four packet-identity mutants of §P.7).
  The runner counts a kill only for `FAIL` assertion lines with rc 1, never a
  compile error or crash.
* C++11/C++17 ± ASan+UBSan, strict, Xtensa `-Werror` and runner results:
  §11. Resources: §12.

### R.9 Remaining gates

Unchanged in kind (§13): hardware Wi-Fi timing, real broker ordering
(including PUBACK timing against the budget), RF-backed RNG, real NVS,
measured stack and heap headroom, migration 019 on a copied production
database, and a normal qualified PlatformIO release build. The offline link
below replays recorded flags and is **not** a qualified release build.

### R.10 Files and Git status

§14 (updated).

## 1. Capability achieved

A production node and the production Hub negotiate the contract's session
over MQTT:

1. **Node:** Wi-Fi up, MQTT connected (CONNACK). The accepted Link draws a
   fresh RF-backed identity: `boot_id` once per boot, then a
   `session_nonce` and the next `conn_seq` for each connection. The node
   subscribes `nodegarden/session/{id}/grant` (QoS 1) and publishes `hello`
   / `connect` on `nodegarden/session/{id}/hello` (QoS 1, not retained).
2. **Hub:** `SessionHandler` (subscribed to `nodegarden/session/+/hello`)
   parses the hello with the accepted codec and runs one `BEGIN IMMEDIATE`
   transaction:
   * no `nodes` row: a stateless `grant` / `registration: unknown`, no row
     written;
   * otherwise a `candidate` row in `node_sessions` with a fresh 128-bit
     challenge; after the commit it publishes `challenge`.
3. **Node:** the Tracker stores the matching challenge and the node sends
   `retry` with the echo at once.
4. **Hub:** the echo equals the row's stored challenge, issued ≤ 60 s ago:
   **promotion** — the row becomes `live`, the previous live row
   `superseded`, every other candidate gets a new unpublished challenge
   (C-1), `ota_node_authority.live_session_id` points to it. Then the grant
   steps: fence evaluation (§5.6.1), the grant body (registration,
   generation, ordinal, authority, `ota_v`), `grant_rev` + 1 iff the body
   changed. After the commit it publishes the `grant`, bound to that
   connection's `boot_id`, `conn_seq` and `session_nonce`.
5. **Node:** the grant arrives through the real V1 ingress and the accepted
   Tracker applies it: `registration: active` + `authority: ok` is
   GRANTED.
6. Every 300 s the node refreshes; the Hub updates the snapshot of the live
   row, re-runs the grant steps and answers the current grant.
7. A registration change on the Hub (removal, reassociation, reinstall
   recovery, onboarding finalization, restore quarantine) recomputes the grant in its own
   transaction (`grant_rev` + 1) and publishes it to the live session.
8. Authority ends on the node at MQTT disconnect, duplicate CONNACK, an
   observed Wi-Fi loss, C-6, a non-active or fenced grant, or exhaustion.
   Only a new connection and a new negotiation grant again.

GRANTED is session state only. Command-channel messages (`ota`,
`ota_authorize`, `ota_receipt`) are still logged and dropped by the node, and
the Hub creates and dispatches nothing new (§10).

## 2. Firmware production wiring

| Where | What |
|---|---|
| `src/net/wifi_manager.cpp` | `onStaEvent` (Arduino event task) counts STA losses in one atomic. It is registered before the first `WiFi.mode()`. |
| `src/net/mqtt_client.cpp` | The one `OtaSession::Tracker` and `Link`. The Wi-Fi-loss barrier (`lossPending`, `retireOnWifiLoss`). The production v1 owner `sessionOwner`. `serviceSession` (subscribe and hello, after the pump). `NgMqtt::sessionState()`. |
| `src/ota/ota_hello.{h,cpp}` (new, pure) | `journalView`, the canonical `encode` (verified by the accepted v1 codec) and the connect/retry/refresh `Scheduler`. |
| `src/ota/ota_evidence{.h,_esp.cpp}` (new, ESP32 only) | Platform evidence. It loads the journal once per boot through the **read-only** port (`EspNvsJournalReader`, `loadJournal`). It also provides the running slot and `img_state` (`esp_ota_get_*`), the reset reason token and uptime. |
| `src/ota/ota_session_link.h` | `Link::stop()`: the existing sticky §4.2.4 latch, reused for `hello_seq` exhaustion. |
| `src/main.cpp` | Calls `OtaEvidence::begin()` in `setup()`. Supplies the hello evidence (`helloEvidence`), including the stored config's `config_version` and `node_generation`. Calls `NgMqtt::applyWifiLoss()` every iteration. Adds the session state to the alive log. |

One owner: the application task. espMqttClient runs without its internal
task (`UseInternalTask::NO`). Library callbacks run synchronously inside
`NgMqtt::loop()`. The owner touches only the Tracker and the scheduler
(`onChallenge`). Subscription and publication happen in `serviceSession`,
after `s_mqtt.loop()` returns, never from a callback. Nothing pumps the
client recursively. No `V1Message` or `Parsed` pointer is kept: the Tracker
copies decoded values. `s_v1` (the codec's static `Parsed`) is reused
outside the pump as the hello's check scratch; both uses are sequential on
the application task.

No firmware production source changed in the Hub-integration step: the real
Hub answers the node exactly as the contract's table did. The remediation
(§R) changed one firmware production file, `src/net/mqtt_client.cpp`: the
outbound hello budget (§R.4) and the pre-publication check (§R.5).

## 3. Wi-Fi-loss authority barrier

### 3.1 Event model (pinned Arduino-ESP32 2.0.17 / IDF 4.4, espMqttClient 1.7.3)

| Question | Finding |
|---|---|
| What signals STA loss? | `ARDUINO_EVENT_WIFI_STA_DISCONNECTED`. Also `STA_LOST_IP`, `STA_STOP`, and `STA_GOT_IP` with `ip_changed` (lwIP aborts sockets bound to the old address). |
| In which context? | Arduino's `arduino_events` task (`WiFiGeneric.cpp`, priority `ESP_TASKD_EVENT_PRIO - 1`, core 1 like `loop()`). It updates `WiFi.status()`, starts its own auto-reconnect (`WiFi.begin()`), then calls user callbacks in order. It preempts the loop task anywhere. |
| Can down/up outrun the loop? | Yes. The reconnect needs no loop iteration, and a loop iteration can block (mDNS query, camera, restart flush). |
| Can polling `WiFi.status()` miss a cycle? | Yes. The test reproduces it (`wl/flap_polling_missed`). |
| Does the TCP connection die with the link? | Not necessarily. A short outage that keeps the address leaves the socket alive. |
| Does a dead socket stop input at once? | No. `WiFiClient::connected()` is a zero-length `recv`, and lwIP serves buffered data first. |
| What does `disconnect(true)` do? | It sets `disconnectingTcp1`. No state from there reads input. The next `loop()` calls `WiFiClient::stop()`, which drops the socket and its buffer, and then `onDisconnect`. |

### 3.2 Mechanism

**Counting (event task).** One `std::atomic<uint32_t>`, constant-initialized,
written only by the event task (`fetch_add`, release) and read with an
acquire load. On Xtensa it compiles to an inline `s32c1i` loop with `memw`;
there is no library call and no lock. The callback is registered once, before
any event can be in flight; Arduino's event list is an unlocked vector.

**Acting on the count (application task).**

* `retireOnWifiLoss()` runs first in every `NgMqtt::loop()` (restart flush
  included), first in `serviceSession`, and in `applyWifiLoss()`, which
  `main.cpp` calls every iteration, also while Wi-Fi is down. It takes the
  count, resets reassembly, drops the session and calls `disconnect(true)`.
* While a loss is pending (observed during a pump, not yet retired):
  `dispatchComplete` gives no v1 message to the owner; `cbConnect` opens no
  session for a CONNACK and stops the read; `NgMqtt::sessionState()` reads
  DISCONNECTED.

There is no new task, queue, lock or session state.

**Guarantees.**

* A fast down/up cannot revive authority: every loss moves the counter, and
  the next pump, hello or outside read observes it.
* Old buffered input is never read after retirement.
* Within a pump, a loss observed before a dispatch blocks that v1 message
  and any CONNACK.
* **A loss that arrives inside the grant handler** (after the dispatch gate
  let a grant through, while the Tracker applies it): that one grant is
  applied, but no reader can use it. `sessionState()` reports DISCONNECTED
  from the loss on, the next buffered grant of the same pump never reaches
  the handler, no hello is built with the identity, and the session is
  retired in the same `NgMqtt::loop()` (`wl/in_handler_*`). Nothing on the
  node consumes authority in that window: OTA execution is absent, and the
  durable admission owner must keep this rule (§8.4).
* **A loss while a hello is built** (inside the evidence callback or the
  encoder) is caught by the check right before `publish()`: the hello is not
  enqueued (§R.5). A loss after that check, or while the packet waits in the
  outbox, cannot be excluded by any check on this task; such a hello is the
  old connection's and the Hub treats its replay as T-2.
* Legacy messages keep their path. The visible cost to legacy operation is
  one forced reconnect per Wi-Fi loss, which re-subscribes and republishes
  status. QoS 1 input still in a dead socket is lost, as with any reconnect.
* Input dispatched before the event is delivered counts as received while
  connected. Event latency is a bench item (§13).

With the real Hub (§9), a grant the Hub pushed and the node holds in its
socket buffer at a flap, and a grant read while the loss arrives inside the
library's read, are never decided by the node; it renegotiates on a new
connection and the Hub supersedes the old live row.

**Follow-ups of the step 2A review (A, B, C), closed in
`OTA_SESSION_STEP2A_MQTT_LIFECYCLE.md` and `ota_session_link.h`:**

* **A:** the disconnect-before-buffered-input claim is now conditional,
  pointing to this barrier.
* **B:** `WifiManager::begin()` runs inside `setup()`, before
  `NgMqtt::begin()`; association completes later.
* **C:** `rfBacked()` is checked once per synchronous connection attempt, not
  before each `esp_fill_random` draw. The D-13 requirements are unchanged.

## 4. Node hello, challenge, grant

**Hello content (§4.5.1).**

* Session head: the Tracker's live identity at send time, plus the stored
  challenge of that connection.
* Evidence: reset reason, uptime (u31 saturated), `provisioned`, `cfg` iff a
  configuration is stored, `running.slot` / `img_state`, `fw_version` /
  `fw_build_hash`, `journal.*` / `assoc.*` from the boot's journal read and
  its derived state (§7.4 via the accepted `deriveState`).
* `running.app_sha256` / `image_len` are omitted: H(R) is not computed in
  this build (§10.3). `supports.*` are `[1]` and `executor` is `absent`
  (§0.5).

**Variant.** `txn` iff the selected record holds a transaction and the state
is `active`, `unresolved` or `degraded` (the executable codec's
`_r_txn_state`). `journal.pending` lists all present slots, since no final
receipt is held in this build.

**Fail closed.** `encode()` returns nothing unless the bytes pass the
accepted v1 codec. An unreportable value (unknown running slot, token
without a domain value, stored config without a valid generation,
unencodable `assoc`) stops the hello rather than being guessed. A
provisioned node whose stored config is not yet read sends nothing yet.
Failures are held 15 s and logged; no `hello_seq` is consumed.

**Timing (§4.5.1 "Sending", §5.9) — both contract readings resolved.**

* `connect`, then `retry` at 15, 30, 60, 60, … s until a grant with
  `registration: active` answers; from then on `refresh` every 300 s. A
  challenge sends `retry` at once. BLOCKED, NOT_ASSOCIATED and a lost grant
  return to `retry` at 15 s.
* **Backoff 15 → 30 → 60 s.** §4.5.1 says "every 15 s, backing off to 60 s";
  §5.2 needs only ≤ 60 s. Hub liveness does not depend on the interval: the
  node echoes every challenge at once, and the Hub reissues an expired one
  on any later hello. Kept.
* **FENCED refreshes.** FENCED is a grant with `registration: active`, so
  §4.5.1 ("until a grant with registration = active answers; then refresh")
  applies. The §5.9 diagram line named only GRANTED; it now reads
  `GRANTED | FENCED`, citing §4.5.1. The Hub's handling depends only on the
  row state and `hello_seq`, never on `reason`, so both readings were
  wire-compatible; and a fence is cleared only by an operator action whose
  grant the Hub pushes to the live session, so a 300 s refresh loses nothing.
* `hello_seq` counts from 1 per connection. Its exhaustion stops OTA for the
  boot (`Link::stop()`) and exposes the restart intent at the existing idle
  restart point.

**Challenge and grant acceptance.** The accepted Tracker, unchanged: codec
verdict and channel first; then the exact `node_id`, `boot_id`, `conn_seq`
and `session_nonce` (SessionMismatch otherwise); the latest matching
challenge is kept; a lower `grant_rev` is ignored and an identical duplicate
changes nothing; the same `grant_rev` with another body is C-6 (revoked,
BLOCKED for the connection, counted and logged, no disconnect). A `baseline`
is NotSession (next package). A payload `node_id` that differs from the
topic is refused at ingress (§4.1).

**Outbound budget.** At most 2 hellos are unacknowledged at a time; a due
hello waits for a PUBACK rather than adding a packet (§R.4).

**T-2 and identity.** The node never builds a hello with a stale identity or
a foreign challenge, and never enqueues one whose connection was lost or
changed by the final pre-publication check (§R.5). The pinned library keeps
unacknowledged QoS 1 PUBLISH packets across a reconnect and resends them, so
an earlier connection's hello can reach the Hub after a newer one, byte for
byte unchanged. The Hub's §5.2 rows absorb it (§6.4); the integrated run
observes exactly this replay (§9).

## 5. Invariants and fail-closed behaviour (node)

* GRANTED iff the live connection's applied grant has registration `active`
  and authority `ok`. MQTT connectivity alone never grants.
* One session authority on the node (the Tracker); the transport duplicates
  no grant logic.
* Every hello carries exactly one opened identity and only that
  connection's stored challenge (checked over every hello of the run).
* Nothing that ends authority restores it: a new connection, a new nonce and
  a new grant are required.
* The event task never touches the Tracker or the client. No callback pumps,
  publishes or subscribes. Legacy routing, including the H3-B P2 `ota`
  answer, is unchanged.

## 6. Hub session handler

### 6.1 Wiring

| Where | What |
|---|---|
| `hub/nodegarden/ota/session.py` (new) | `SessionHandler` (MQTT handler, one per process), `recompute_grant`, `quarantine_all`, `evaluate_fence`, `grant_body`, `negotiate`; `python -m nodegarden.ota.session quarantine --db PATH`. |
| `hub/nodegarden/mqtt/client.py` | Subscribes `nodegarden/session/+/hello` (QoS 1). `nodegarden/+/+` cannot match it (four levels, T-7), and every existing handler ignores the topic (tested). |
| `hub/nodegarden/main.py` | Creates the handler (step 7, before the ack handler), registers it with the MQTT client, exposes it as `app.state.ota_sessions`, and passes it to `AckHandler`. |
| `hub/nodegarden/commands/finalize.py` | Onboarding finalization recomputes the grant in the caller's transaction (§R.2). |
| `hub/nodegarden/commands/ack_handler.py` | A config ack that finalizes publishes the live grant after its commit (§R.2). |
| `hub/nodegarden/startup.py` | Docstring only: startup finalization recomputes, publishes nothing (no MQTT yet, §R.2). |
| `hub/nodegarden/onboarding/discovery_handler.py` | Reassociation and reinstall recovery call `recompute_grant` inside their transactions, then publish the live grant. A first discovery gets its authority row from a migration-019 trigger in the same transaction. |
| `hub/nodegarden/api/nodes.py` | Node removal calls `recompute_grant` inside the removal transaction, then publishes; a PATCH that finalizes onboarding publishes after its commit. |

The broker has no ACL file (password authentication only), so no broker
change is needed for the new topics.

Concurrency follows the Hub's existing model: the handler runs on the paho
network thread like every other handler; each hello is one `BEGIN IMMEDIATE`
transaction on the thread-local connection; publication happens only after
the commit ("no external I/O inside transactions"). A failed publish keeps
the committed state; the node's next `retry` or `refresh` repairs it.
Candidate rows and challenges are committed state, so a Hub restart loses
nothing (§5.2 "Liveness and loss").

### 6.2 The hello transaction (§5.2, row by row)

| Incoming hello | Implemented result |
|---|---|
| Codec refuses the bytes; payload `node_id` ≠ topic; no common session version | dropped, counted, logged; nothing written |
| No `nodes` row | `grant` / `unknown`, `grant_rev` 0, no `ota_v`; **no row of any kind** |
| Row `superseded` or `expired` | ignored, counted |
| Row `live` or `candidate`, other nonce | protocol conflict: recorded in `ota_protocol_conflicts` (kind `hello`, 16 per node, then `conflicts_dropped` + 1; identical bytes not re-recorded), ignored |
| Row `live`, `hello_seq` > last | snapshot update; grant steps; current grant |
| Row `live`, `hello_seq` ≤ last | current grant; no update |
| Row `candidate`, the stored challenge echoed, issued ≤ 60 s ago (`0 ≤ age ≤ 60 s`, time read after the writer lock, §R.3) | promotion; C-1 invalidation of every other candidate; grant steps; grant |
| Row `candidate`, any other echo, or a negative age (clock stepped back) | fresh-challenge path: the stored challenge if `0 ≤ age ≤ 60 s` (the same bytes), else a new one stored with its issue time; nothing else changes |
| No row, live row of the same boot with a higher `conn_seq` | ignored (older connection, T-2) |
| No row, the nonce already used under another correlation | protocol conflict, recorded, ignored |
| No row, otherwise | new candidate (at most 4; the oldest becomes `expired`); `challenge` |

**Grant steps** (promotion and refresh): fence evaluation (step 1), body and
`grant_rev` (step 2), commit and publish (step 4). Step 3 (baseline
decision) is not implemented (§8.1).

### 6.3 Grant body (§4.5.2, §4.4)

* `registration`: `removed` if `removed_at` is set; `recovery_pending` if the
  Hub records `provisioned` and the live hello reports `provisioned: false`
  or no `cfg`; otherwise `active`.
* `active` adds `node_generation` (the registration generation),
  `generation_ordinal` (its `node_lifecycle_history` number) and `authority`
  (`ok`, `fenced_regressed`, `fenced_conflict`, `quarantined`). A generation
  outside the `gen_id` domain or without a history row gives no body: nothing
  is granted (fail closed).
* `ota_v`: the highest value in both the Hub's set {1} and
  `supports.ota`, whatever the authority, for `active`, `removed` and
  `recovery_pending`; never for `unknown`. (In the Alpha the codec admits
  only `[1]`, §0.5.)
* The stored body is the canonical JSON of these fields;
  `grant_body_json` changes ⇔ `grant_rev` + 1 (trigger). `grant_rev` at
  2³¹−1 aborts the transaction.

### 6.4 Reconnect, replay, fences and quarantine (Hub side)

* **Reconnect.** A new `conn_seq` is a new candidate; its promotion
  supersedes the previous live row. Every later hello of the superseded row
  is ignored. The same body gives no new `grant_rev`.
* **T-2 / replayed QoS 1 hellos.** An older connection's hello without a row
  is ignored; with a row it is either ignored (`superseded`/`expired`) or
  answered only with a challenge addressed to that dead connection, which
  the live node ignores (SessionMismatch). The live row is never changed by
  either.
* **Wrong boot, connection or nonce.** Another boot or a delayed connection
  can only create a candidate whose challenge nobody alive can echo. Another
  nonce for an existing correlation is a recorded conflict. A promotion's
  C-1 invalidation makes every earlier challenge unable to promote (traces
  C1-a and C1-b are tests).
* **Fences (§5.6.1)**, evaluated on promotion and refresh, in table order:
  `assoc` ordinal above every Hub generation → `regressed`; equal ordinal,
  other generation → `conflict`; `op_seq_mark` > `op_seq_last` →
  `regressed`; `cfg.node_generation` not in the node's lifecycle history →
  `regressed`; a lower ordinal → none. A fence is sticky: no hello clears it.
  The authority becomes `fenced_*` and `grant_rev` + 1. `ota_v` stays
  (evidence drains).
* **Quarantine (§5.6.3).** `quarantine_all` (one transaction, also the
  restore-procedure command) sets `quarantined` for every node, keeps the
  previous fence in the evidence and recomputes every grant
  (`grant_rev` + 1 where a live session exists; the body is cleared where
  none does).
* **Registration changes.** Removal, reassociation, reinstall recovery and
  onboarding finalization (PATCH, config ack, startup reconciliation; §R.2)
  recompute the grant in their own transaction and publish it to the live
  session after the commit (startup: no publication, before MQTT). Without a live session the body is cleared (`grant_rev` + 1), so
  a later grant can never be mistaken for an older one.
* **Re-anchor** (clearing a fence or quarantine) is an operator action of
  the durable admission package (§8.1). Until then a fenced or quarantined
  node stays FENCED.

## 7. Migration 019

`hub/nodegarden/init/migrations/019_ota_session_authority.sql`, one
transaction like every Hub migration (the runner's `BEGIN IMMEDIATE` + version
row). It creates every table §10.6 names, with the §10.6 constraints, so
later packages add writers, not tables.

| Table | Written in this package | Constraints (all tested both ways) |
|---|---|---|
| `node_sessions` | hello transaction | `UNIQUE(node_id, boot_id, conn_seq)`, `UNIQUE(node_id, session_nonce)`; one `live` per node (partial unique index); identity immutable; state only `candidate → live / expired`, `live → superseded`; inserts start as `candidate`; only a candidate's challenge changes, always to a new value; `hello_seq_last` strictly increases and the snapshot changes only with it; hex128 domains (no all-zero id); snapshot ≤ 1536 B; promoted/superseded timestamps consistent with the state |
| `ota_node_authority` | discovery trigger; migration backfill (every existing node); hello transaction; registration transactions; quarantine | body change ⇔ `grant_rev` + 1, never decreasing; `op_seq_last` never decreases; drop counters never decrease; fence domain with evidence iff fenced; `live_session_id` names a live session of the same node; a new row starts empty |
| `ota_protocol_conflicts` | hello conflicts | append-only (no update, no delete); `UNIQUE(key_json, conflicting_sha256)` for ledger conflicts |
| `ota_baselines` | — (next package) | `UNIQUE(session_id, grant_rev, evidence_sha256)`; session of the same node; `op_seq_floor = op_seq_last` at insert; operator iff `kind = operator`; immutable; never deleted |
| `ota_admissions` | — (next package) | `UNIQUE(operation_id)`, `UNIQUE(node_id, admission_nonce)`; the §6.1 execution context; immutable; never deleted |
| `ota_event_receipts` | — (next package) | key `UNIQUE(node_id, node_generation, command_id, event_seq)`; content immutable; staged → final once; final immutable; never deleted; disposition/final/applied consistency |
| `ota_operations` + `protocol_v`, `op_seq`, `fingerprint`, installed/confirmed pairs | — (next package) | a v1 row carries `op_seq` and `fingerprint` and its `op_seq` is the one just allocated (§6.6); a legacy row carries neither; `UNIQUE(node_id, op_seq)`; immutable; pairs all-or-none, write-once, equal to the binding, only on v1 rows; a v1 row reaches `installed` only with its installed pair and `verifying`/`succeeded` only with both (M4/M5) |

**Compatibility.** The 018 → 019 upgrade test hashes every existing table's
rows before and after (identical, `ota_operations` on its old columns),
backfills one empty authority row per node (removed nodes included), and
keeps the 018 triggers. Hard deletion of a node without evidence still works
(the product never hard-deletes; tests do): authority and session rows
follow by `CASCADE`, evidence tables `RESTRICT`.

**M7 is not in 019:** by the corrected contract it is a later, separately
approved, versioned migration (§8.3, §R.6).

## 8. Remaining requirements for durable admission (next package)

### 8.1 Hub

* Grant step 3: automatic baseline decisions (§5.5.2) and the operator
  baseline API (T14) — `ota_baselines` writer, `baseline` message.
* Operator re-anchor (§5.6.3): new generation through the lifecycle code,
  `op_seq_last` raise, recovery configuration with `config_version`, fence
  clear, `grant_rev` + 1.
* v1 operation creation (§6.6) with `op_seq` allocation and
  `ota_creation_ready`; the operation-relative `ota_dispatch_eligible` gate;
  admission (§6.1–§6.4, `ota_admissions`); the staged receipt ledger
  (§10.1, `ota_event_receipts`); M1–M3 and M6 code changes; the canonical
  delivery codec. `PRODUCTION_GATE` stays false.

### 8.2 Node

* The production `JournalStore` and `Core::begin()`; the Core's `journal()`
  replaces `OtaEvidence::s_journal` (the 7372 B copy, §12) — never two
  journal copies.
* The §5.3 generation rules: adoption, conflict and regression fence writes,
  RAM fences in the hello's `assoc.fence`, and C-5.
* `baseline` handling (§5.5, T13/T14/T15); `ota_receipt` and pending-slot
  exclusion; the admission `NonceSource` and evidence adapters (H(R), raw
  otadata, NVS stats); the refresh-after-journal-change triggers (§4.4).
* `executor` stays `absent` until F1-C/D/E.

### 8.3 M7: a later versioned migration (contract corrected)

The first version of this report found a conflict: §10.5/§10.6 tied M7's
two triggers to 019, while §10.5, §10.7 and §14.4 kept M7 behind a separate
approval, and M7 would remove the Hub's only operation-creation and ledger
paths (H3-B) before their v1 replacements exist. The architecture owner's
policy is that M7 stays deferred until the v1 path exists and M7 is
approved. The contract now says so normatively (§10.5, §10.6, new §10.6.1,
§10.7, F1-B3, D-6; summary in §R.6). M7 is
`NNN_ota_legacy_transition_gate.sql` with the next free version, trigger
only, and never an edit of the applied 019. Nothing is left to decide for
this package. M7's approval belongs to the durable admission work (§8.1).

### 8.4 Admission owner rule (firmware)

Every authority decision must be made inside the v1 owner, which is reached
only through `dispatchComplete`'s Wi-Fi gate, or after
`NgMqtt::applyWifiLoss()`; and, because a loss can arrive inside the owner
(§3.2), an authority decision with an effect (admission request, journal
write) must re-check `NgMqtt::sessionState()` immediately before acting. It
inherits the no-recursive-pump and no-retention rules (`ota_ingress.h`).
Like the hello (§R.5), an admission message built after lengthy work must
re-check the loss epoch and the connection identity right before it is
enqueued. On the Hub, admission must check the current database authority,
not the last published grant: a published grant can lag a committed change
(the review's notification-latency observation).

## 9. Integrated acceptance: the real Hub replaces the model

`firmware/test/session_e2e.py` no longer contains a Hub model. It drives:

* **node:** `session_e2e_node` — the production `mqtt_client.cpp`,
  `wifi_manager.cpp`, Tracker, Link, hello module and pinned espMqttClient
  over an offline transport; the production V1 owner decides every
  grant-channel input (a recorder only notes the decisions);
* **Hub:** the production `SessionHandler` entered through
  `handle_message` (its MQTT entry point), the production
  `DiscoveryHandler`, `patch_node` (onboarding finalization), `delete_node`
  and `quarantine_all`, over an isolated
  SQLite database migrated to 019 and seeded like a fresh Hub, with the
  Hub's clock following the node's.

Every node hello goes to the Hub handler; every Hub publication goes to the
node, unless a step drops or delays it on purpose. The node's broker can
also withhold PUBACKs and send them late. The run (17 steps, plus 5a and 14a
from the remediation):

1. pre-discovery: `unknown`, no rows; node NOT_ASSOCIATED, `retry` at 15 s;
2. discovery (real handler): authority row created, empty; nothing published;
3. negotiation: `retry` → candidate + challenge → echo → promotion → grant
   rev 1 → node GRANTED on the Hub's live row;
4. refresh at 300 s: snapshot advanced, `grant_rev` unchanged;
5. duplicates: a duplicated hello gets the current grant without update; two
   duplicated grants are `duplicate` on the node;
5a. onboarding finalization (real `patch_node`, configuration applied, garden
    assigned): `recovery_pending`, rev 2, published once after the commit and
    applied by the node (NOT_ASSOCIATED); a duplicate hello answers
    `recovery_pending`, never the stale `active`;
6. the node's configuration of this registration: `active` again at rev 3,
   no fence, GRANTED;
7. reconnect with connection 2's hello lost; connection 3 negotiated,
   connection 1 superseded;
8. T-2: the pinned library **did** replay connection 2's hello during
   connection 3's negotiation; the Hub made it a dead-context candidate whose
   challenge the node ignored; connection 1's replayed hello ignored; the
   live row unchanged;
9. wrong identities: another nonce for the live correlation → recorded
   conflict, no answer; another boot → candidate only, its challenge ignored
   by the node; connection 1's delayed grant ignored;
10. removal (real `delete_node`) → `removed` grant rev 4 pushed → node
    NOT_ASSOCIATED; reassociation (real discovery) → new generation, ordinal
    2, rev 5 pushed → GRANTED on the same connection;
11. Wi-Fi flap with a pushed grant buffered: authority dropped, the grant
    never decided; fresh negotiation; old row superseded;
12. Wi-Fi loss inside the library read of a pushed grant: not decided;
    renegotiated;
13. C-6 (a same-revision grant with another body, forged from the Hub's own):
    BLOCKED; the Hub's answer to the next retry ignored; reconnect → GRANTED;
14. challenge lost, expired: the retry gets a new challenge, then promotion;
14a. the broker stops acknowledging: of five refresh intervals two refreshes
    go out, the rest wait; outbox 2; still GRANTED. Reconnect: both resent,
    the Hub answers the old connection's replays with its current grant
    (rev unchanged), the node ignores them, the new `connect` waits. Late
    PUBACKs: connect, challenge, echo, promotion, GRANTED;
15. the node reports an association ordinal above every Hub generation →
    `fenced_regressed`, rev + 1, node FENCED; a later clean hello does not
    clear it;
16. restore quarantine (real `quarantine_all`) → `quarantined`, rev + 1,
    pushed, node FENCED; the previous fence kept as evidence;
17. invariants: every hello passed the Hub codec and handler; no refused
    hello; exactly one live row; no operation, command, baseline, admission
    or receipt created.

After every GRANTED the driver checks that the node's `conn_seq`, `boot_id`
and nonce are the Hub's live row's: no stale connection ever holds GRANTED.

The hello corpus check (`--corpus`, every journal state and variant through
the Hub codec) and the contract's example hellos (byte for byte, in
`test_ota_hello`) remain.

## 10. Production OTA-disable proof

**Firmware** (offline release link, §12). Present: `Tracker::onGrantChannel`,
`sessionOwner`, `OtaHello::encode` / `Scheduler`, `loadJournal`,
`EspNvsJournalReader::readBlob`, `deriveState`, `onStaEvent`,
`retireOnWifiLoss`. Absent: `OtaCore::`, `authorizeOta` /
`authorizeBaseline` / `authorizeLocalI2`, `buildT01` / `buildI1` /
`persistT01`, `EspNvsJournalStore` and any `writeBlob`, the durable event
encoders, `NonceSource`, `esp_ota_begin`, `esp_ota_write`,
`esp_ota_set_boot_partition`. Only `ignoreV1` was removed compared to HEAD.
Rechecked on the remediated link: 9,319 symbols; the only additions are the
four budget/stale statics (§12); still no `OtaCore`, `persistT01`, journal
writer or `esp_ota_*` write/activation symbol.
On the host, a codec-valid v1 `ota` delivered while GRANTED produces no
publication, no session input and no legacy delivery.

**Hub.** `session.py` writes only `node_sessions`, `ota_node_authority` and
`ota_protocol_conflicts`, and publishes only `challenge` and `grant` on the
session grant topic. It does not import or call the operation, delivery or
gate code; `PRODUCTION_GATE`, `node_reports_ota_capability` and the delivery
engine are unchanged. The remediation's finalization recomputation writes
only `ota_node_authority` and publishes only `grant`. A GRANTED session
therefore enables nothing: creation
and dispatch remain refused exactly as at HEAD. The integrated run ends with
no `ota_operations`, `node_commands`, `ota_baselines`, `ota_admissions` or
`ota_event_receipts` row.

## 11. Evidence

All on the final remediated tree, 2026-11-12/13; the firmware rows, E2E,
runner, mutants and target build were rerun after the §P correction and
again after the §L correction on 2026-11-13 (the Hub rows were not: no Hub
file changed). Hub tests run with the
Hub's runtime dependencies (Python 3.13, FastAPI 0.143, pytest 8.3.5).

| Check | Result |
|---|---|
| **Real Hub ↔ firmware e2e** `session_e2e.py` (production node vs production `SessionHandler`, discovery, finalization, removal, quarantine; §9) | **173 / 0**; also 173 / 0 with the node built with ASan+UBSan |
| Hub `tests/test_ota_session.py` (migration 019 both ways, §5.2 rows, C1-a/C1-b, fences, quarantine, registration and finalization transactions, challenge clock, MQTT wiring) | 61 passed |
| Hub files touching the changed code (all `test_ota_*`, onboarding, lifecycle, recovery, node command/ack, camera ack paths, setup, node detail/events/history, config rules, startup users; 30 files) | 1,428 passed, 1 failed: `test_camera_ingestion_pass2::test_runtime_ip_change…`, the sandbox denies its socket to 127.0.0.2; it fails identically on a HEAD export (environment, as in the review) |
| Hub full suite, worktree vs pristine HEAD export, file-level comparison (first package; not repeated, see below) | see below |
| `test_mqtt_session_control` (real `mqtt_client`, `wifi_manager`, Tracker, Link, hello; pinned espMqttClient), C++11 / C++17, each ± ASan+UBSan | 226 / 0 each, 0 warnings (34 new: outbound budget §R.4, late loss §R.5; 28 more: packet-id aliasing §P.6; 16 more: liveness §L.6) |
| reviewer's probes rerun on the fixed tree (copies, outside the review folder) | Hub: `recovery_pending` rev 2 published; `challenge` for the 61 s lock wait and the −3600 s rollback. Firmware: the queue probe's `≥ 1000` and the late-loss probe's `+ 1` assertions now fail; the independent liveness probe: §L.5 |
| `test_ota_hello`, C++11 / C++17 ± ASan+UBSan, `-Werror` | 117 / 0 each |
| hello corpus through the Hub codec | 18 hellos accepted (19 checks) |
| Hub codec suite `test_ota_protocol_v1.py` | 333 passed (inside the 1,428) |
| `test_mqtt_session_link`, C++11/17 ± sanitizers, `-Werror` | 87 / 0 |
| `test_ota_session` (firmware Tracker), C++11/17 ± sanitizers | 388 / 0 |
| `test_mqtt_inbound` (H3-B P2 route included), ± sanitizers | 1181 / 0 (6 `-Wmaybe-uninitialized` inside the third-party ArduinoJson header in the `-O1` sanitizer build only) |
| `mqtt_reassembly` / `journal_state` / `legacy_ota` (sanitizers) | 21223 / 0, 4315 / 0, pass |
| strict `-Wpedantic -Wconversion -Wold-style-cast … -Werror`: `ota_hello`, `ota_session`, `ota_session_link`, C++11/17 | OK |
| firmware runner, copy with pinned ArduinoJson 7.4.3 + espMqttClient 1.7.3, `HUB_PYTHON` set | 31 passed, 0 failed, 0 skipped |
| firmware runner, worktree (no libdeps) | 25 passed, 6 skipped (named) |
| Hub security mutants (`hub_mutants.py`, 39) | 39 / 39 killed (5 new, §R.8) |
| firmware behavioural mutants (`mutants.py`, 33) | 33 / 33 killed (4 new in §R.8, 4 more in §P.7) |
| Xtensa `gnu++11 -Wall -Wextra -Werror -fstack-usage` (recorded release flags): `mqtt_client`, `wifi_manager`, `main`, `ota_session(_link)`, `ota_hello` | 0 warnings |
| offline replay link of `esp32-node-release` (recorded flags; **not** a qualified PlatformIO release build) | 155 compiles, linked; 9,319 symbols |

**Hub full suite (≈ 4,500 tests) — regressions versus environment.** This
comparison was made for the first package. The review's own comparison
confirmed its classification. The remediation changed only the finalizer, the
ack handler, the nodes API, startup, `main.py` and the session handler; every
test file that uses them was rerun (the 1,428 above). The appliance files that
exhaust this host's temporary space were not repeated. The suite ran in 16
chunks on the worktree and on a pristine `git archive` export
of HEAD; every file that failed, errored or sat in a crashed chunk was then
re-run file by file on both trees and compared by test id.

* **Regressions found and fixed:** 3 schema pins that now correctly see
  migration 019 — `test_setup_state::test_migrations_have_unique_contiguous_versions`
  (last migration name) and two `test_ota_operations_lifecycle` version
  asserts (18 → 19). After the fix the affected files pass.
* **Identical in both trees (environment, 16 tests):**
  `test_installer_shared_core` (7), `test_flash_api_surface` (4 errors),
  `test_factory_flash_bundle` (3), `test_camera_ingestion_pass2` (1),
  `test_nvs_provisioning` (1).
* **Environment, worktree only:**
  `test_appliance_firstboot::test_units_parse_with_systemd_analyze` —
  `systemd-analyze` fails with "Read-only file system" in the sandbox; the
  HEAD export cannot even collect this file (it needs `.git`). Unrelated
  code (appliance units).
* **Environment, baseline only:** 91 release/appliance tests that need a Git
  checkout fail or error in the `.git`-less HEAD export and pass in the
  worktree.
* **Not runnable here (both trees):** `test_appliance_binfmt_host` and
  `test_appliance_dependency_lock` need more temporary space than this
  host's tmpfs allows ("No space left on device" in both).

**Hub mutants (34)**, each killed by an assertion in the unit tests, the
real e2e, or both:

* promotion without the echo, or with an expired echo; a 600 s challenge
  window; the fresh-challenge path always redrawing;
* no C-1 invalidation; no T-2 older-connection check; the nonce not compared;
  superseded rows not ignored; a stale `hello_seq` updating the snapshot;
* fences: cleared by a later hello; replaceable by a later hello (the first
  run's only survivor, killed by the new
  `test_a_hello_never_replaces_a_recorded_fence`); `fenced_regressed` read
  as `ok`; no mark fence; no configuration-generation fence;
* no `recovery_pending`; `ota_v` in an `unknown` grant; pre-discovery
  writing a row; no candidate cap; unbounded conflict records; a grant not
  bound to the hello's connection;
* removal, reassociation or recovery not recomputing the grant; no hello
  subscription;
* SQL: the grant_rev/body rule, the one-live index, backward session
  states, the discovery authority row, `op_seq_last` decreasing, a live
  row's challenge changing, mutable baselines, a receipt finalized twice, an
  unallocated v1 `op_seq`, an evidence pair not bound to the artifact.

Remediation mutants (5): the finalizer not recomputing; the PATCH or the
config ack not publishing; the clock read before the writer lock; a
negative challenge age accepted (§R.8).

Firmware mutants: the 25 of the firmware package (grant handling, missed loss
events, barrier gates, retirement, exposed state, hello lifecycle and
encoding), plus 4 from the remediation: no budget check, no pre-publication
loss/connection check, a PUBACK not freeing its slot, no empty-outbox reset;
plus 4 from the final correction (§P.7): packet-id slot identity (the
original defect), a legacy publish not counted, no count resynchronisation,
a refused publish counted. The §L correction removed the code those last
four (and the remediation's two slot mutants) altered; they are replaced by
the six of §L.7.

## 12. RAM, stack, build

Measured on the offline-linked release ELF (recorded flags, not a qualified
PlatformIO build), against HEAD `7911f8c`, the package of the 2026-11-12
review, the package of the 2026-11-13 final review, and the ordinal package
(§P) of the independent review (its own target ELF, compared directly).

| Section | vs HEAD | vs 2026-11-12 package | vs 2026-11-13 final-review package | vs ordinal package (§P) |
|---|---|---|---|---|
| `.dram0.bss` | +9016 B | +8 B | −8 B | −24 B |
| `.dram0.data` | 0 | 0 | 0 | 0 |
| `.iram0.text` | 0 | 0 | 0 | 0 |
| `.flash.text` | +17472 B | +404 B | +4 B | −36 B |
| `.flash.rodata` | +1816 B | +172 B | 0 | −28 B |

| Static object | Size |
|---|---|
| journal copy (`OtaEvidence::s_journal`) | 7372 B — **consolidation obligation:** replaced by the Core's own copy in the admission package, never two |
| `s_helloBuf` | 1536 B |
| scheduler | 28 B |
| topic and config Strings | 3 × 16 B (plus their heap text) |
| loss counters | 8 B |
| outbound budget (`s_helloWaits`, `s_helloWaiting`; the count itself is read from the library's outbox, §L.2) and `s_helloStale` | 4 + 1 + 4 B |

**Stack** (compiler frames, `-fstack-usage`): `OtaHello::encode` 2592 B (its
on-stack `MessageBuilder`, as in the accepted event encoders; unchanged);
`NgMqtt::loop` (`serviceSession` inlined) 240 B, up from 208 B for the
40 B connection snapshot of the pre-publication check, unchanged by §L (the
outbox walk is inlined into it); `cbPublish` 32 B; `MessageBuilder::write` / `parse`
≤ 240 B; `helloEvidence` / `journalView` / `deriveState` 80 / 80 / 32 B,
called before `encode`, not nested; `onStaEvent` (event task) 32 B. The
hello path is an estimated ~3.2 KB of frames on the 8 KiB loop-task stack
(+32 B), run after the pump returns, not nested in library callbacks. These
are compiler estimates, not measured high-water marks.

**Heap.** Each enqueued hello is one library outbox packet until its PUBACK,
kept across a reconnect (T-2): a 48 B node plus its buffer (590–640 B
observed, ≤ 1,574 B by construction). The budget allows at most 2 in the
outbox, counted there directly (§L.4), so NodeGarden's queued session hellos are
bounded at ≤ 3.3 KB plus allocator block overhead (§R.4, §P.8). Library overhead and other packets are outside that
bound. One 32 B Arduino event-list element is allocated once in `setup()`.

**Hub.** One SQLite transaction per hello; rows per node: one session row per
connection (snapshot ≤ 1536 B), at most 16 hello conflict rows, one
authority row. Session rows are not pruned in this package (none of §10.6's
rules requires it; a retention rule is a later decision).

## 13. Hardware-only gates (open)

1. Wi-Fi loss events on real outages (AP power-off, deauth, roaming, DHCP
   address change) and the loss-to-event latency.
2. Real broker ordering: SUBSCRIBE before the first hello, T-2 replays, the
   Hub's paho thread and Mosquitto; real PUBACK timing against the 2-hello
   budget; recovery under real inbound QoS 1 load (§L, host-proven only).
3. RF-backed RNG (TA-2, §17 item 8).
4. `esp_ota_get_running_partition` / `get_state_partition` on a USB install.
5. Journal read through the real NVS port.
6. Measured stack high-water marks (loop task, `arduino_events`) and heap
   headroom with two held hellos.
7. A normal PlatformIO release build and image/export checks (the offline
   replay uses recorded flags and is not a release qualification).
8. The Hub container: migration 019 on a real (copied) production database
   and the session handler against the live broker.

## 14. Changed files and Git status

Branch `feature/alpha-ota`, HEAD `7911f8c`, nothing staged, nothing
committed. `main` and D4.5.2 untouched.

**Modified (25):**

* docs: `OTA_F1_B0_GENERATION_JOURNAL_ARCHITECTURE.md` (§5.2 status note;
  §5.9 Wi-Fi-loss line and the `GRANTED | FENCED` refresh line; M7:
  §10.5, §10.6, new §10.6.1, §10.7, F1-B3 plan row, D-6),
  `OTA_SESSION_STEP2A_MQTT_LIFECYCLE.md` (follow-ups A–C);
* firmware: `src/main.cpp`, `src/net/mqtt_client.{h,cpp}`,
  `src/net/wifi_manager.{h,cpp}`, `src/ota/ota_session_link.h`, comment-only
  `src/ota/ota_core.h`, `ota_ingress.h`, `ota_session.h`;
* firmware tests: `test/shim/Arduino.h`, `test/shim/espMqttClient.h`,
  `test/test_mqtt_inbound.cpp`, `test/test_mqtt_session_link.cpp`;
* Hub: `nodegarden/api/nodes.py`, `nodegarden/commands/ack_handler.py`,
  `nodegarden/commands/finalize.py`, `nodegarden/main.py`,
  `nodegarden/mqtt/client.py`, `nodegarden/onboarding/discovery_handler.py`,
  `nodegarden/startup.py` (docstring);
* Hub tests: `tests/test_ota_operations_lifecycle.py`,
  `tests/test_setup_state.py` (schema pins);
* `scripts/ci/run-firmware-host-tests.sh`.

**New (untracked, 15 paths; the first report's "17" was a miscount, as the
review noted):** `docs/OTA_SESSION_CONTROL_PLANE.md`;
`firmware/src/ota/ota_evidence.h`, `ota_evidence_esp.cpp`, `ota_hello.h`,
`ota_hello.cpp`; `firmware/test/pinned_mqtt/` (`espMqttClient.h`,
`emc_host_memory.h`), `session_e2e.py`,
`session_e2e_node.cpp`, `session_harness.h`, `shim/WiFi.h`,
`test_mqtt_session_control.cpp`, `test_ota_hello.cpp`;
`hub/nodegarden/init/migrations/019_ota_session_authority.sql`,
`hub/nodegarden/ota/session.py`, `hub/tests/test_ota_session.py`.

Deleted earlier in this package (both were untracked, superseded):
`firmware/test/test_mqtt_wifi_loss.cpp`,
`docs/OTA_SESSION_STEP2B1_WIFI_LOSS_BARRIER.md`.

The firmware runner's e2e needs `HUB_PYTHON` pointing at a Python with the
Hub's runtime dependencies; without it the step is skipped by name. The
runner builds `mqtt_session_control` with
`-include test/pinned_mqtt/emc_host_memory.h` (§R.4).

`git diff --stat` (tracked): 25 files, 841 insertions, 118 deletions after
the §L correction (824 / 124 after §P, 790 / 118 before it); nothing staged.
Neither correction adds a path: §P changed `firmware/src/net/mqtt_client.cpp`
(tracked) and the untracked `session_harness.h`,
`test_mqtt_session_control.cpp` and this report; §L changes
`mqtt_client.cpp` and `test/shim/espMqttClient.h` (tracked),
`test_mqtt_session_control.cpp` and this report.

## 15. Remaining blockers

No functional blocker remains for this package: the production Hub and the
production firmware negotiate a contract-valid session to GRANTED, with the
contract's failure behaviour, and OTA execution stays disabled. The review's
P2/P3 findings and the M7 wording are resolved (§R); the final review's
packet-id aliasing P2 is corrected (§P); the independent review's liveness
defect of that correction is corrected, with safety kept (§L).

Open items, none blocking this package:

1. **M7 approval (§8.3, §R.6).** The contract now places M7 in a later
   versioned migration; its approval belongs to the durable admission work.
2. **Hardware and deployment gates (§13).** Nothing here replaces bench,
   broker or production-database qualification.
3. **Hub environment.** Two appliance test files cannot run in this host's
   temporary space, and one systemd test cannot run in the sandbox (§11);
   they are unrelated to this package and should be confirmed in CI.
4. **espMqttClient upgrades (§L.3).** The budget reads the pinned 1.7.3
   outbox (one private member, public iterator and Packet accessors, the
   PUBLISH header). An upgrade must re-verify them. Renames fail to compile;
   the real-library tests pin the behaviour.

## What this does not show

This is host, cross-language and offline compile/link evidence only.
Nothing was flashed, nothing ran against a broker, a real Hub deployment or an
access point, nothing was published, and no NVS was written.
