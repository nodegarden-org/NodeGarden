# OTA production session wiring, step 2A: MQTT connection lifecycle

Status: implemented on `feature/alpha-ota` on top of `2f5e226`
(Session/Grant Step 1); independent review ACCEPT WITH FOLLOW-UPS
(2026-11-11); committed as `7911f8c` (DCO). Follow-ups A–C (documentation)
are corrected in place below by the Session & Control Plane package, and
the review's prerequisite for grant handling (Wi-Fi-loss authority
invalidation) is closed there: `OTA_SESSION_CONTROL_PLANE.md` §3.
Production OTA stays disabled.

## Scope

The accepted `OtaSession::Tracker` now follows the real MQTT connection
lifecycle, and its identifiers come from the hardware RNG (D-13). Nothing
else changed:

* there is no grant or challenge reception, and the production V1 owner
  stays `ignoreV1`;
* there is no hello, no timer, no Core, no journal, no publication and no
  capability advertisement.

The Tracker exists in production but never leaves HELLO_WAIT.

Two follow-ups from the Step 1 review are closed:

* **A: BLOCKED versus the local I2.** Clarified in `ota_session.h`, in
  `OTA_SESSION_GRANT_STEP1.md` and in the §5.9 BLOCKED note.
  `test_ota_session` section 14 is the regression.
* **B: the §5.9 diagram.** Re-evaluation on a higher `grant_rev` now
  names only the eligible connected states: GRANTED, NOT_ASSOCIATED and
  FENCED. BLOCKED is excluded. There is no new wire state, and C-6 is
  unchanged.

## Callback ownership (verified in espMqttClient 1.7.3)

`mqtt_client.cpp` builds the client with `UseInternalTask::NO`, so there is
no library task. In `MqttClient.cpp`:

* `onConnect` fires from `_onConnack()`, inside `_checkIncoming()`, inside
  `loop()`. This happens for every CONNACK with return code 0, including a
  second CONNACK in `connected` state. That case is a reconnect without a
  prior disconnect.
* `onDisconnect` fires from `loop()`, in `disconnectingTcp2` →
  `disconnected`. It also fires after a failed TCP or MQTT connect, with no
  `onConnect` before it.
* `onMessage` fires from `_onPublish()`, inside `_checkIncoming()`.

All three callbacks are sequential, never nested, within one `loop()`.
`connect()` only sets `connectingTcp1`, and `disconnect(force)` only sets
`disconnectingTcp1`. Neither calls back.

`MqttClient::loop()` runs only from `NgMqtt::loop()`. That is called from
the Arduino `loop()` and from its restart-flush loop, all in the loop task.
A new TCP connection must pass through `disconnected`, which fires
`onDisconnect`. It then needs a CONNACK, which fires `onConnect`, before any
PUBLISH is processed (`EMC_WAIT_FOR_CONNACK` 1).

The result is one owner, the application loop task. No handoff, task,
queue or mutex is needed for the MQTT callbacks.

**Corrected by the Session & Control Plane package (accepted follow-up
A).** An earlier version of
this section said that, after Wi-Fi comes back, resumed pumping always
processes the disconnect before any buffered message. That holds only
**if the transport reports disconnected**. It is not unconditional:

* `WiFiClient::connected()` is a zero-length `recv`. While lwIP still
  holds received bytes for the socket, it can report a live socket, so
  `_checkIncoming` delivers those bytes before the socket error is seen.
* A short outage that keeps the IP address does not abort the TCP
  connection at all. The old transport then simply continues, and no
  MQTT disconnect callback fires.
* Polling `WiFi.status()` can miss a whole down/up cycle: Arduino's event
  task reconnects on its own, between two loop iterations.

Step 2A did not rely on the ordering, since no production path acts on
grant authority. The control plane adds an explicit barrier that does not
depend on the MQTT disconnect callback: the Wi-Fi driver's own loss events
drop the session and retire the old transport before any further pump
(`OTA_SESSION_CONTROL_PLANE.md` §3).

## Production hooks

| Hook | Where | Effect |
|---|---|---|
| `s_link.arm(clientId, &hardwareIdSource())` | `NgMqtt::begin` (setup) | records the node id (the client id, T-5, `[0-9a-f]{6}`); draws nothing |
| `s_link.onConnected()` | `cbConnect`, after `s_rx.reset()` | fresh identity, or refusal (logged) |
| `s_link.onDisconnected()` | `cbDisconnect`, after `s_rx.reset()` | DISCONNECTED |
| `NgMqtt::sessionRestartWanted()` | `main.cpp` loop, existing flush-then-restart point | §4.2.4 restart at idle |

`s_session` (Tracker, 176 B) and `s_link` (16 B) are static in
`mqtt_client.cpp`.

## RF-backed identifiers (D-13)

* `IdSource` is the host-testable boundary.
* The production `ota_rng_esp.cpp` implements it:
  * `rfBacked()` is true when Wi-Fi is in STA mode (`WiFi.getMode()` is
    NULL until `esp_wifi_start`) and `WL_CONNECTED`;
  * `fill()` is `esp_fill_random`. The pinned IDF says: "If Wi-Fi or
    Bluetooth are enabled, this function returns true random numbers".
* `boot_id` is drawn at the first connection whose RNG is RF-backed, not at
  `arm()`. `setup()` calls `WifiManager::begin()` before `NgMqtt::begin()`
  (and so before `arm()`), but `WifiManager::begin()` only starts the
  association, which completes later. A draw at `arm()` would therefore
  not be RF-backed. *(Corrected by the control-plane package, follow-up B: an earlier
  version said `setup()` runs before `WifiManager::begin`.)* `boot_id` is
  drawn once per boot, then `Tracker::begin`.
* A fresh `session_nonce` is drawn on every connection.
* `rfBacked()` is checked **once per synchronous connection attempt**
  (one `Link::onConnected()` call), before its first draw. The draws of
  that call (`boot_id`, nonce and their redraws) follow in the same
  synchronous call and are not checked one by one. Without it, nothing is
  drawn and there is no session (`rng_unavailable`). *(Corrected by the
  control-plane package, follow-up C: an earlier version said "before any draw", and the
  adapter header said "before every draw".)* The D-13 requirements are
  unchanged: 128-bit ids, `esp_fill_random`, only while Wi-Fi is started
  in STA mode and associated, no fallback.
* An all-zero draw is drawn again (§4.2.2). So is a nonce equal to the
  previous connection's (`NonceReused`).
* The budget is `kMaxDraws` = 4 per identifier. When it is used up, there
  is no session (`rng_failed`), nothing is substituted, and the next
  connection tries again.
* There is no fallback PRNG and no fabricated value. A Tracker begun with
  a `boot_id` that the Link did not draw is refused.

## Lifecycle and exhaustion

| Event | Result |
|---|---|
| first good connect | HELLO_WAIT, `conn_seq` 1 |
| later connects | +1 each, never reused; a refused connect consumes none |
| second CONNACK without a disconnect | treated as a new connection: the old identity, grant, challenge and block are cleared first, then the next `conn_seq` and a new nonce |
| disconnect, also a duplicate one or one after a failed connect | DISCONNECTED; harmless when repeated |
| any refusal (`not_armed`, `rng_unavailable`, `rng_failed`, `refused`, `exhausted`) | DISCONNECTED, with the previous connection's authority dropped first |
| `conn_seq` exhaustion | `Connect::Exhausted`, then the Link latches `stopped_` |

After exhaustion:

* every later connect is refused without drawing, so there is no session
  and no OTA for the boot;
* `restartWanted()` is sticky.

`main.cpp` restarts at the existing idle point: it pumps the client to
flush, then calls `esp_restart()`, as for a configuration restart. There is
no immediate restart inside a callback, and no new protocol error.

An ordinary disconnect is DISCONNECTED, never BLOCKED.

## Production OTA stays disabled

In the release ELF (offline replay link):

* `Tracker::onGrantChannel` is not linked at all;
* no `OtaCore::`, `authorize*`, `buildT01`/`buildI1` or `JournalStore`
  symbols are linked.

The host test `mqtt_session_link` links `mqtt_client.cpp` without
`ota_core.cpp` and without any journal source. A codec-valid grant for
exactly the live identity reaches `ignoreV1`, and the session stays
HELLO_WAIT. The session publishes and subscribes nothing.

## Tests

`firmware/test/test_mqtt_session_link.cpp` has 87 checks. It includes the
real `mqtt_client.cpp` (shim client) and uses the real Tracker and a fake
RNG. It covers:

* arm domain;
* first connection and disconnect;
* `boot_id` drawn once;
* normal, duplicate and unexpected reconnects;
* old grants after a change (`SessionMismatch`);
* 200 connections with fresh nonces and strictly increasing `conn_seq`;
* no RF;
* all-zero and repeated draws;
* the draw budget;
* exhaustion and its stickiness;
* the production hooks, including no pumping (`loops` counter, never in a
  message callback) and the restart intent.

`test_ota_session` section 14 adds 13 checks, for 388 in total. It uses a
real I1 from `buildI1`. While BLOCKED:

* `authorizeOta` gives `not_granted`;
* a new baseline gives `grant_mismatch`;
* `buildI1` gives `NotAuthorized`;
* the held-decision replay and `authorizeLocalI2` still give `CompleteI2`.

## Remaining prerequisites for grant-channel handling

1. A production V1 owner that feeds `Disposition` inputs from the grant
   channel to `s_session` under the ingress rules. It logs `ProtocolError`
   (§4.5.2), and `baseline` goes to its later handler.
2. Hello publication (connect, retry and refresh) and its timers (§4.5.1,
   §5.9).
3. The node evidence adapters and an RF-backed admission `NonceSource`
   (`Platform::rng` from the same RF condition).
4. A production `JournalStore`, `Core::begin()` and the executor.
5. Bench: the RF-backed RNG condition (TA-2, §17 item 8), real reconnect
   timing, and the stack high-water mark.
6. *(Added by the step 2A review; closed on the host by the control-plane
   package, `OTA_SESSION_CONTROL_PLANE.md`, which also delivers items 1 and
   2.)*
   Explicit authority invalidation on Wi-Fi loss, including a rapid
   down/up and buffered input.

## What this does not show

This is host and offline compile/link evidence only: the replayed recorded
PlatformIO release commands. It is not a normal `pio run` release
qualification, and it did not run `ota_slot_gate`/`export_release` image
checks. Nothing was flashed, nothing ran against a broker, and nothing was
published.
