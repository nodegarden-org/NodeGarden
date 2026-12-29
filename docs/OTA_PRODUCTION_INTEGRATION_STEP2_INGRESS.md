# OTA production integration, step 2: v1 MQTT ingress and single-owner handoff

Implemented and validated 2026-11-10. This slice adds the production seam
through which a complete v1 message reaches its owner. Production OTA stays
disabled: the production owner is inert, and no production code calls
`OtaCore::Core`.

Revised 2026-11-10 after the independent review
(`~/review-reports/ota-ingress-20261110/review.md`, CHANGES REQUIRED):

* **P2.** The lifetime contract now requires that no owner or callee pumps
  the MQTT client recursively. The guard's guarantee is limited to
  NodeGarden's own scratch, and the topic storage is described correctly.
* **P3.** The allocation claim is limited to this slice.

Only comments, test descriptions and this report changed; executable
behaviour did not.

## Baseline and scope

Branch: `feature/alpha-ota`. HEAD:
`5bb17148031da88e898afae7e51f0c7d967ec009`,
`fix(ota): reject legacy H3-B OTA commands with protocol_unsupported`,
DCO-signed by Laurin. The index and worktree were
clean at entry.

In scope: the handoff from `dispatchComplete` (net/mqtt_client.cpp) to one
v1 owner, the lifetime of what is handed over, and nested callbacks. Not in scope:
the §5.9 session state machine, the hello/challenge/grant handshake, new
authorization rules, T02–T16, download, flash, activation, confirmation, an
executor, bootloader/otadata adapters, admission publication, R-D1 and other
recovery, and H-1.

## Verified ownership model

* `espMqttClient` is constructed with `UseInternalTask::NO`. This is
  `static_assert`ed and covered by test_mqtt_task_mode.
* In espMqttClient 1.7.3, the message callback runs only inside
  `MqttClient::loop()` → `_checkIncoming()` → `_onPublish()`.
* `publish()` only enqueues. It never calls `loop()`.
* Only the Arduino `loop()` in main.cpp calls `NgMqtt::loop()`. It does so
  in the normal pass and in the restart-flush loop. Nothing else in `src/`
  does, and no task is created for it.
* Reassembly, routing, the codec and the handoff therefore run synchronously
  on the application task, one message at a time.

That task is the single owner context that `OtaCore::Core` requires. A
queue or a dedicated task would add a second lifetime and buy nothing, so
this slice adds neither.

The one way a second message could arrive during a handler is a handler
that drives the client itself (`NgMqtt::loop()`, `MqttClient::loop()`).
No handler does this today, and the integration contract forbids it (next
section). The library would run its whole receive path again inside the
running handler:

1. `_checkIncoming()` reads the next bytes into `_rxBuffer`, the buffer a
   whole message's payload points into.
2. The shared parser parses them, writing the new topic into
   `Parser::_packet.variableHeader.topic`, the storage a whole message's
   topic points into.
3. `_onPublish()` calls `cbMessage` again.

Only step 3 reaches NodeGarden code. The sink refuses it: `s_inCallback` is
set around the whole callback, and a callback that arrives while it is set
is dropped before `s_rx.feed()` and counted in `s_reentered`, with a log
line. That keeps NodeGarden's own scratch intact: the reassembly buffer is
not refilled, and `s_v1` is not re-parsed. It cannot undo steps 1 and 2,
which have already changed the library storage that a whole message's
`topic`, `data` and `s_v1`'s slices borrow. The guard is also not atomic
and not a cross-task lock; it relies on the single-task model above.

| | Status |
|---|---|
| Serialized delivery on the app task | Implemented and verified (library source, call sites) |
| Nested sink callback refused (NodeGarden scratch protected) | Implemented and tested |
| Recursive pumping of the client from a handler or owner | Forbidden by contract; not made safe by the guard; no current code does it |
| OtaCore owned by that task | Not implemented: no production Core instance exists |
| Session, evidence and nonce inputs | Not implemented (see "Production boundary") |

## Ingress and handoff path

```
cbMessage ── s_inCallback? → drop, count s_reentered
  └ s_rx.feed (§4.6) ── complete message only ─► dispatchComplete
      OtaInbound::route
        Drop   → log, nothing else
        Legacy → s_handler (ConfigHandler::handleMessage, incl. the P2 `ota` branch)
        V1     → OtaInbound::parseV1 → s_v1 (verdict, failed or not; refusal logged)
                 → s_v1Owner(s_v1OwnerCtx, V1Message{channel, topic, data, len, &s_v1})
```

`ota/ota_ingress.h` defines `V1Message` and the `Owner` function type. The
owner is chosen at build time. `s_v1Owner` is `ignoreV1`, and the file has
no setter. On Xtensa the compiler folds it into a direct call to `ignoreV1`,
and no storage for the pointer is emitted.

The owner receives every v1 verdict, failed ones included. A failed verdict
is never authority. It is handed over only so that a future owner can apply
§4.5.4 step 1 (rejected / protocol_invalid, behind the §5.9 gate) through
`Core::onOta`, which already implements it.

## Buffer and parsed-message lifetimes

A `V1Message` is a borrowed, synchronous, non-owning view, valid only until
the owner returns. The storage behind it:

| View | Message delivered whole | Assembled message |
|---|---|---|
| `data` | library receive buffer, `MqttClient::_rxBuffer` | `s_rx`'s payload buffer (NodeGarden, static) |
| `topic` | library parser's topic storage, `Parser::_packet.variableHeader.topic` | `s_rx`'s topic buffer (NodeGarden, static) |
| `parsed` | `&s_v1` (static); its key and string slices point into `data` | the same |

These stay unchanged for the owner call because:

* `cbMessage` does not return until the owner returns, and the library
  resumes reading and parsing only after `cbMessage` returns.
* `Reassembly` refills its buffers only from a later `feed()`, and the
  guard refuses any nested `feed()` during the call.
* `s_v1` is written only by `dispatchComplete`, which cannot run again
  during the call for the same reason.
* **Precondition: nothing pumps the client during the call.** The owner and
  everything it calls (nonce and store adapters, diagnostics, transport, a
  future dispatcher, any callback path started while the message is being
  processed) must not call `NgMqtt::loop()` or `MqttClient::loop()`, or
  otherwise drive the same client.

The precondition is mandatory, not a refinement. Codex reproduced the
failure with the pinned espMqttClient 1.7.3 `MqttClient.cpp`/`Parser.cpp`, an
in-memory transport and the unchanged production `cbMessage` path
(`~/review-reports/ota-ingress-20261110/real_mqtt_probe.cpp`,
`real-mqtt-contract.log`):

* An owner handling a whole, refused v1 command runs one nested library
  `loop()`, which receives a grant.
* The nested callback is refused, the guard is released, there is exactly
  one owner delivery, and `s_v1.error` is still `UnknownField`.
* But the owner's `topic`, payload and parsed string views have all
  changed before it returns: the library overwrote `_rxBuffer` and its
  topic storage before calling back.
* Without the nested `loop()` the views are stable. The assembled variant
  is stable too, because its views are `s_rx`'s.

A recursive pump would also consume the nested message only for the sink
to drop it. At QoS 1 the pinned library tries to queue the PUBACK when the
last fragment arrives, before the callback (`MqttClient.cpp:529-534`, which
also handles a failed enqueue). A queued PUBACK proves neither that the
broker received it nor that the broker will or will not redeliver. A
message dropped in a nested callback may thus be acknowledged without being
processed, and its redelivery cannot be relied upon. That is a second
reason to forbid it. (Correction 2026-11-10, Codex final ingress review
item 6: an earlier wording said the broker "would not redeliver" it; the
accepted ingress behaviour is unchanged.)

The current production code satisfies the precondition. The only pumps are
`main.cpp`'s `loop()`, normally and in the restart flush, both on the
application task outside any callback. `ignoreV1` calls only `LOG_W`, and
`ConfigHandler` sets a restart intent rather than flushing from inside the
handler.

Retention: nothing is deferred, so nothing is copied. No owner may keep a
pointer from a `V1Message`, or a shallow copy of it or of `*parsed`, after
it returns, because the next message reuses all of that storage. A future
owner that defers work must copy the bytes (and the topic) during the call
and re-derive its views from that copy, by parsing it again or by keeping
decoded values. `OtaCore::Core::onOta` already takes private copies of its
request, evidence and session, and consumes its `Outcome` synchronously.
It still needs `p` unchanged for the call, which is this same precondition.

## V1/legacy separation and P2

`route()` and `classifyCommand()` are unchanged, so the following hold as
before:

* An H3-B `ota` without `ota_v` is Legacy and reaches `ConfigHandler`'s P2
  branch unchanged.
* Ambiguous payloads are dropped and never reach either handler.
* v1 on the unprovisioned topic is dropped.
* Other nodes' topics and unconsumed channels are dropped.

The H3-B response envelope, the wire fields and the legacy config,
calibrate, camera, sleep and other handling are untouched.

On this node's grant topic, a payload whose `node_id` is another node's
reaches the owner only as the codec's refusal (`bad_value` /
`topic.node_id`).

## Production boundary and remaining work

The production owner `ignoreV1` logs a valid message and returns. It
publishes nothing, writes nothing and calls nothing else. The test checks
that no publish or (un)subscribe call is made. In the linked release ELF,
`mqtt_client.o` references no `OtaCore`, `OtaJournal`, `esp_restart`, NVS,
`esp_ota_*` or `esp_fill_random` symbols, and no `OtaCore::`/`OtaJournal::`
symbol survives the link at all.

This slice does not touch OTA capability advertisement, admission, the
journal or restart.

Calling `Core::onOta` in production is not yet meaningful or safe. Each of
these must exist first:

1. **The §5.9 session state machine.** It needs HELLO_WAIT, challenge,
   grant evaluation and GRANTED with `ota_v` 1 for this connection, and it
   must be cleared on disconnect. Until then, every `onOta` would stop at
   the Gate stage. GRANTED must never be inferred from MQTT connectivity.
2. **An RF-backed `NonceSource`.** It must use `esp_fill_random` only
   while the RNG is RF-backed (D-13).
3. **`NodeEvidence` adapters.** These cover the running image identity and
   H(R), the raw otadata snapshot and the NVS statistics.
4. **A production `JournalStore` and a static `Core` with `begin()` at
   boot.** The latter is about 9 KiB of static RAM and an NVS read at boot.
5. **An executor and a transport for intents.** The transport must publish
   rejected / already_current / admission_request behind the gate and
   handle Restart. Until an executor exists, `Platform::executor` stays
   Absent.
6. **A grant-channel consumer**, which is the session state machine, not
   `Core::onOta`.

When these exist, the wiring change is local. `s_v1Owner` points at the
owner that holds the Core and the session, and that owner runs on the same
application task. It inherits the ingress preconditions: no recursive
pumping of the client (including from its adapters and transport) and no
retention of borrowed views, in addition to the Core's own unchanged-input
rule.

## P2 release follow-up (retained)

A focused handler or bench qualification is still owed. It must show that a
real node publishes exactly the 158-byte H3-B reply for an H3-B `ota` on its
provisioned cmd topic:

* on `nodegarden/{id}/status`;
* at QoS 1;
* not retained.

It must also show that nothing is published for an unprovisioned or invalid
command.

This slice does not provide that seam. `ConfigHandler::handleMessage`
depends on the stores and the NVS, and building an MQTT simulation for it
is out of scope. The obligation stays open.

## Validation evidence

Evidence is in `~/nodegarden-ota-ingress-evidence/`. It contains
validate.sh, mutants.py, xcompile.py, replay_link.py and logs/.

* **Strict builds.** The `ota_ingress.h` TU was built at C++11 and C++17
  with `-Wpedantic -Wshadow -Wconversion -Wsign-conversion -Werror`.
  `mqtt_client.cpp` against the shim was built at C++11 and C++17 with
  `-Wall -Wextra -Werror`. All 4/4 are ok.
* **test_mqtt_inbound (C++17 `-Werror`, ASan/UBSan): 1181/0.** HEAD had
  846. The added checks cover:
  * every v1 vector, handed over once, with bytes and verdict identical to
    an independent `parseV1`, and every slice inside the handed bytes;
  * non-V1 routes, which never reach the owner;
  * every split and 1-byte fragments, for a valid cmd, a valid grant and a
    refused cmd;
  * a repeated tail, a restart mid-way and a redelivery;
  * nested sink callbacks during the owner call (`ingress/nested_callback`,
    whole and assembled): 4/4 are dropped and counted before `s_rx.feed()`,
    the reassembly buffer and `s_v1` stay intact, the guard is released, and
    the next message is processed normally. The shim calls `cbMessage`
    directly from caller-owned buffers, so these tests protect NodeGarden's
    own scratch only. They do not show that pumping the real library from
    an owner is safe; Codex's real-library probe shows that it is not;
  * 14 topic/payload pairs that must never reach the owner;
  * P2 unaffected;
  * the production owner, which is inert.
* **Other suites.** test_mqtt_reassembly (ASan/UBSan) 21223/0;
  test_legacy_ota (ASan/UBSan) 3718/0; test_mqtt_task_mode passes.
* **Full firmware runner** (external copy, ArduinoJson 7.4.3): 25 passed,
  0 failed, 0 skipped.
* **Negative controls: 11/11 mutants killed.** Each one:
  * removes the re-entry guard;
  * never releases the guard;
  * skips refused verdicts;
  * calls the owner twice;
  * passes a wrong length;
  * passes a stale Parsed;
  * passes a wrong channel;
  * also hands Legacy to the owner;
  * hands Drop to the owner;
  * makes the inert owner publish;
  * gives the owner a context.

  Without the guard, both the whole and the assembled nested-callback cases
  fail.
* **Xtensa gnu++11, release flags, `-Wall -Wextra -Werror`.** mqtt_client,
  mqtt_reassembly, ota_inbound, protocol_v1, config_handler and main: 6/6
  compiled, 0 warnings.
* **Full release link, no image and no flashing.** The recorded PlatformIO
  verbose build was replayed offline: 150 compiles plus the archive and the
  `firmware.elf` link. It succeeds for the worktree and for HEAD. This is not
  a PlatformIO release build: it runs no dependency discovery, build
  metadata, elf2image, slot gate or partition check, and its build identity
  is `nogit`. A normal release build with image checks is still owed.
* **Hub.** No Hub, wire or vector file changed, so no Hub run was needed.

## Memory and stack

| | HEAD | step 2 | Δ |
|---|---|---|---|
| ELF `.dram0.bss` | 32200 | 32208 | +8 (`s_inCallback` 1 B, `s_reentered` 4 B, alignment) |
| ELF `.dram0.data` | 29408 | 29408 | 0 |
| ELF `.flash.text` | 784523 | 784659 | +136 |
| ELF `.flash.rodata` | 194448 | 194540 | +92 |
| `dispatchComplete` frame | 80 | 112 | +32 (`V1Message`, 20 B) |
| `ignoreV1` frame | — | 32 | after `parseV1` returns, so not added to its peak |
| `cbMessage` frame | 64 | 64 | 0 |

Every frame on the path is static (`.su`). These are compiler frame
estimates, not a measured task high-water mark.

Allocation: the new `V1Message` handoff (a 20-byte stack value) and the
scratch it hands over (`s_rx`, `s_v1`, both static) allocate nothing; this
slice adds no heap allocation. Existing allocation is outside that claim and
unchanged: `LOG_W` goes through Arduino `Print::vprintf`, which formats into
a 64-byte local buffer and mallocs for a longer line; the legacy route builds
`String`s; and espMqttClient allocates its packets. The valid-message log
line existed before this slice.

The large buffers stay static and off the stack: `s_rx` is 2156 B and
`s_v1` is 3648 B.

## Files

* `firmware/src/ota/ota_ingress.h`: new, header only.
* `firmware/src/net/mqtt_client.cpp`: the owner handoff, `ignoreV1` and the
  re-entry guard.
* `firmware/src/ota/ota_core.h`: the "Production status" comment.
* `firmware/test/test_mqtt_inbound.cpp`: the owner spy and the step 2
  tests.
* `docs/OTA_PRODUCTION_INTEGRATION_STEP2_INGRESS.md`: this report.

Everything is uncommitted, for independent review.
