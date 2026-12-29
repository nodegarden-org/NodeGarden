# OTA Firmware Execution: integration report

Functional package 3 of the original NodeGarden OTA plan, on
`feature/alpha-ota` at `ad29785` ("feat(ota): integrate durable admission and
recovery", DCO-signed by Laurin). Everything below is **uncommitted and
unstaged**. The stray untracked file `sion and recovery"` named in the
original assignment was **not present**; nothing was removed.

**Revision 3 (2026-11-16): owner approval and documentation
reconciliation.** The independent final re-acceptance of 2026-11-16
(`~/nodegarden-ota-fe-reacceptance-20261116-independent/ACCEPTANCE.md`,
sha256 `7b7065c3…86fc451d7`) found F1–F4 **closed** and no new
implementation defect. Its verdict was **BLOCK solely** because the B-2
owner approval and its normative amendment were not recorded. In this
revision:
* the architecture owner's approval of **Firmware Execution B-2 —
  Additive Identity** (2026-11-16) is recorded here (§15) and in the
  normative architecture (§10.3 D-8, §10.7, header note);
* the review's documentation follow-ups are reconciled: lwIP scheduling and
  DNS (§2, §3, §13), test attribution (§0, §10, §10.1) and build
  qualification (§10, §11).

Only documentation changed. Firmware, Hub, tests, fixtures, migrations,
build scripts and configuration are byte-identical to the independently
reviewed snapshot (§14).

**Revision 2 (2026-11-16): consolidated acceptance remediation.** The
independent acceptance review of 2026-11-15
(`~/nodegarden-ota-fe-acceptance-20261115-independent/ACCEPTANCE.md`) returned
**CHANGES REQUIRED** with four demonstrated defects, F1–F4. This revision
corrects all four as one change to the same package. §0 records the
closure evidence; §1–§15 are updated in place. D1–D7, T04–T07, durable
admission, session authority, the journal and the Hub ledger are unchanged
in behaviour except where §0 says so. The OTA architecture was not
redesigned, and Post-Boot Recovery was not started.

Contract: `docs/OTA_F1_B0_GENERATION_JOURNAL_ARCHITECTURE.md` (§4.4, §4.5.4,
§4.5.7–§4.5.9, §5.3, §5.4, §6.5, §7.2–§7.5, §8.1 T02–T07, §8.2, §9.2, §10.3,
§10.7 with Approval A, §11, §14.6), `docs/OTA_DURABLE_ADMISSION.md` §12 and
`docs/OTA_SESSION_CONTROL_PLANE.md`. No wire field, journal field, token,
lifecycle state, protocol version, task, queue or lock was added. Every
interpretation that is not a direct reading of the contract is in §15.

---

## 0. Acceptance remediation: F1–F4 closure

| Finding | Root cause | Correction | Permanent regressions | Original probe, re-run |
|---|---|---|---|---|
| **F1** acquisition unbounded (217-byte head at 1 B / 4,999 ms → one `open()` of 1,084,783 ms) | `HttpGet::open()` connected, sent and read the head synchronously; `wait()` restarted its 5 s timer per byte. Underneath, the pinned `WiFiClient` blocks in `hostByName` (up to 16 s + 15 s), in `select()` for its connect timeout, and up to 10 × 1 s per `write()`. | `OtaHttp::Get` is a cooperative state machine (`open()` does no I/O; each `read()` performs at most one socket-port operation per stage and returns). An **absolute acquisition deadline** (`kAcquireMs` = 10 s from `open()`) covers resolve, connect, request and head, and is never extended by bytes. A separate body stall limit (`kStallMs` = 5 s since the last body byte) applies, and the Core checks `install_within_s` at every unit. The ESP adapter replaces `WiFiClient` with an **lwIP socket in non-blocking mode**: `O_NONBLOCK` set before `connect`, the connect polled by a zero-timeout `select`, `send`/`recv` with `MSG_DONTWAIT`. This removes the intentional waits for the peer and the network; it does not bound tcpip-mailbox, scheduler, allocator, lock or driver latency (§3). Names are resolved by lwIP's own asynchronous resolver (`dns_gethostbyname_addrtype`, the function `hostByName` uses, including mDNS `.local`), started and polled on the tcpip thread via `tcpip_api_call`. A stale callback is isolated by generation (no cancellation exists). No new task, no spin, no application allocation (lwIP allocates its own objects, §11). | `GT-*` (timed-byte, fragmented head 1–40 B, DNS / connect / send delays, partial sends, each stage stalled, deadline −1 ms / exact, clock wrap, body stall, slow body, closes, refusals), `AB-*` through the **real adapter** over the lwIP shim. The shim counts every modeled socket call made with blocking flags or a waiting timeout (`blocking == 0` asserted). That checks the adapter's flags and timeouts; it is not evidence that real lwIP calls cannot wait. `AB-2`: a newer grant arriving during the dribble is processed between units → T05 `generation_replaced`. E2E `SA-1…5`. | Reviewed binary: `elapsed_ms=1084783` (reproduced). Adapted probe (`http-probe-v2.cpp`, same scenario, new port API): `result=-2` (`kReadFailed`) at **`elapsed_ms=10000`**, 2 bytes received, socket stopped, 10,001 loop passes, **0 simulated ms inside any single `read()`** (host model; real call latency is §13). |
| **F2** offline OTA restart lost | `applyStep(Restart)` set `s_otaRestart`, but `main.cpp`'s offline branch tested only `serviceExecution()` (= `s_activation`); `sessionRestartWanted()` was read only while connected. | One application-level selection, `NgMqtt::restartSelection(wifiConnected)` → `None` / `Now` (Wi-Fi down) / `AfterFlush` (connected). It covers every OTA restart disposition (`sessionRestartWanted`: §7.3 UNCERTAIN / invariant, the activation boundary, `conn_seq` exhaustion). `main.cpp` acts on it offline right after the executor unit, and connected after the pump. The host harness `loopBody()` calls the **same function** in the same places. `serviceExecution()` runs no unit once a restart is pending. | E2E `OR-1…3` (the review's scenario), `OR-T04` / `OR-T05` (UNCERTAIN execution-journal writes offline), `OR-U` (UNRESOLVED offline), `OR-A1…3` (ordinary selection offline: restart at 10 s without a receipt), `OR-C` (connected: after flush). Never a second `set_boot` (`OR-3`: `set_boots == 1`, `otadata_writes == 1` after 20 s). | Reviewed probe: `restartWanted=1`, no restart taken, unchanged 20 s later (reproduced). Adapted probe (`owner-probe-v2.py`): the same loop pass selects **restart now** (`restart=1`, `wifi=0`, `halted=1`); 20 s later still `set_boots=1`, `otadata_writes=1`. |
| **F3** VERIFIED from a stale time | `executeAuthorized` checked the call's entry `now_ms`, then read the last chunk back, ran D3–D7 and read `otadata`, then wrote T04. | The Core gets a monotonic clock port, bound with the executor (`bindExecutor(x, now_ms)`; production passes `millis()`; without a clock nothing is bound). **Immediately before T04** (after the final readback, D3–D7 and the `otadata` snapshot comparison) it reads fresh time. If `install_within_s` has elapsed → T05 **`failed / verify / install_timeout`, bytes = full size**, and no VERIFIED. The separate last guard before `set_boot` also reads fresh time. The per-unit entry check is unchanged. | `TD-review` (2,999 + 100 ms in the read), `TD-equal` (fresh = deadline → expired), `TD-before` / `TD-none` (in time → T04, then switch), `TD-wrap` / `TD-wrapok` (deadline past the 32-bit wrap), `TM` (expiry inside an earlier readback chunk → next unit: verify / install_timeout), `TR` (final read fault → readback_mismatch), `TL` (last guard on fresh time). Exactly one write (T05), no VERIFIED record. | Reviewed binary: `row=T04` at `after_flush_read=3099`, then `failed/switch` (reproduced). Adapted probe (`boundary-probe-v2.cpp`): **`row=T05`**, event `phase=verify reason=install_timeout bytes=5600` (= size), `set_boots=0`. |
| **F4** lenient parser | Status-code delimiter, line endings and field grammar were not validated. | `OtaHttp::parseHead`: CRLF only (any bare CR or LF refused); `HTTP/1.0` or `HTTP/1.1`, SP, exactly 3 digits, **SP**, reason of SP / HTAB / VCHAR / obs-text; only 200. Field name = token, then `:` at once (refuses obs-fold, `Name :`, a line without a colon). Value = SP / HTAB / VCHAR / obs-text (NUL / CTL refused). Exactly one `Content-Length` of digits only (a second one is refused **even if equal**; lists, signs and > 10 digits are refused). **Any** `Transfer-Encoding` / `Content-Encoding` header refused whatever its value. Exact `Content-Length` = bound size kept; no TLS added. | `HG-*`: 41 heads (the review's 4 plus 2000 / 20 / missing reason SP / TAB / lower-case / 1.2 / 201 / 302 / CTL reason / bare LF in status, header, end / bare CR, including `HG-barecr2/3` where a bare CR would split one line into two valid ones / no colon / SP- and TAB-fold / `Name :` / empty name / SP in name / TE identity, upper case, empty / CE identity, gzip / duplicate, list, `+`, two numbers, empty, 11-digit CL / missing / other CL / no headers / garbage / NUL), each through `parseHead` **and** through `Get` (3-byte fragments; a refused head hands out no body byte). Valid spellings still accepted (`HG-ok*`, `HV-1`). | Reviewed binary: all four malformed responses accepted (reproduced). Adapted probe: all four **refused** (`accepted=0`); excess bytes after `Content-Length` are still never handed out. |

**What the new tests prove, and against which code.** Every permanent
regression above fails against the defect it covers. The 29 mutants
`F1a`–`F1k`, `F2a`–`F2c`, `F3a`–`F3f` and `F4a`–`F4i` (§10.1) re-introduce
each defect, or a weakening of its fix, into the corrected code. 26 are
killed by a test assertion; three are equivalent survivors (`F1i`, `F4b`,
`F4i`; §10.1), documented as equivalent and not counted as kills. (Rev 2 of
this paragraph said "27 … two"; that was a counting error against the
§10.1 table, which was correct.) `F1a` resets the deadline per byte, `F2a`
restarts offline only on activation, `F3a` uses the entry time before T04,
and `F4a` drops the status delimiter: these four are the reviewed defects
exactly. `F3f` (wrap-unsafe shared elapsed helper) is killed by wrap
assertions, first by authorization (`TD-auth`), so it does not isolate the
final T04 guard (§10.1). The reviewed binaries reproduce all three
demonstrations unchanged (`probes/orig-*.log`).

**Unchanged by this revision:** D1–D7 order and reasons; T04–T07 rows and
their DEFINITE / UNCERTAIN dispositions; durable admission; session
authority; journal records and writer; the Hub ledger and every Hub file
(the Hub diff is identical to the reviewed one); release and production
gating.

## 1. Actual execution capability implemented

In controlled software tests, a durably admitted v1 operation now goes
through the steps below. These tests use the real firmware Core, codecs,
builders, writer and selector; the **real ESP32 executor adapter**, compiled
against a host model of the pinned IDF/lwIP APIs; and the real Hub over
SQLite.

1. T02 DURABLE (AUTHORIZED + `accepted`) →
2. `esp_ota_begin` on the inactive slot (within `start_within_s`) and the
   cooperative HTTP GET of the bound artifact URL (resolve, connect, request
   and head within the cooperative acquisition deadline; at most one
   socket-port step per stage and loop pass) →
3. block-wise write to the destination with streamed SHA-256 (D1), exact
   `size` →
4. `esp_ota_end` (D2) → readback of `[0, size)` with D3 (SHA-256), D4 (the
   fwimage.py candidate policy, ported), D5 (exactly one `NGFWID2` whose
   labels/target equal the binding), D6 (protocol sets ∋ 1, `dv=1`), D7
   (recorded destination ≠ running slot) →
5. raw `otadata` re-read equal to the T01 snapshot, **and `install_within_s`
   not elapsed on a fresh clock** → **T04 VERIFIED** →
6. next unit: last guard (install window on a fresh clock, no newer
   generation) → `esp_ota_set_boot_partition` → raw re-read → §9.2
   classifier → **T06 SELECTED + `installed`** (or T07 DONE_FAILED
   `switch_rejected` / UNRESOLVED) →
7. publication of `installed`, Hub ledger applies it (H3-B `installed`, the
   reported pair written, M4), final receipt →
8. the **activation boundary**: a restart is selected once the event is final
   or 10 s after its write. Every restart disposition is honoured with Wi-Fi
   up (after an MQTT flush) or down (at once).

Every failure on the way ends **T05 DONE_FAILED** with the contract's phase,
reason and exact (or omitted) bytes. It aborts the slot write, never touches
the running partition or `otadata`, and the Hub reconciles it as `failed`.
Nothing claims installation without a durable SELECTED; nothing claims
confirmation (Post-Boot package).

**Production is unchanged in behaviour.** Release builds contain no executor
adapter, report `executor: absent`, and refuse every `ota` at §4.5.4 step 7.
The Hub's `PRODUCTION_GATE` creates, dispatches and admits nothing (§9).

## 2. Executor implementation and activation boundary

| Layer | File | Role |
|---|---|---|
| Ports + bounded transfer | `src/ota/ota_exec.{h,cpp}` (new, pure) | `Download` / `Flash` ports. `Download::read()` → bytes, `kReadPending`, `kReadClosed` (short_body) or `kReadFailed` (http_error). `Transfer`: start (begin + open, no network I/O), one unit per `step()` (one download unit and its ≤ 1 KiB write, or one readback chunk), D1–D7 in contract order, `Failure{phase, reason, bytes_known, bytes}`; aborts on every failure |
| D3–D6 checker | `src/ota/candidate_image.{h,cpp}` (new, pure) | streaming port of `fwimage.inspect_app_image` + NGFWID2 grammar; ~0.6 KiB state |
| Switch evidence | `src/ota/ota_switch.{h,cpp}` (new, pure) | T04 snapshot equality, §9.2 classifier (UNREAD / FOREIGN / AMBIG / SEL(s) / NOSEL), T06 witness |
| HTTP GET | `src/ota/http_get.{h,cpp}` (new, pure) | cooperative HTTP/1.1 GET over a socket port whose calls must not wait for the network (§3): acquisition deadline, body stall limit, strict status/header grammar, no redirect, status 200, exactly one `Content-Length` = bound size, no encodings, head ≤ 1 KiB |
| ESP32 adapter | `src/ota/ota_exec_esp.{h,cpp}` (new) | `EspSocket`: lwIP socket in non-blocking mode + lwIP async resolver via `tcpip_api_call`; `EspFlash`: `esp_partition_*` / `esp_ota_*`. **Empty translation unit unless `NG_OTA_EXECUTOR_ESP`**; `#error` with `NG_RELEASE_BUILD` |
| Journal transitions | `src/ota/ota_core.{h,cpp}` | `bindExecutor(x, clock)`, `execute()` (T02 begin, T05, T04 on fresh time, last guard on fresh time, T06/T07), §5.4 in `association()`, `activationRestartDue()`, `progress*()` |
| Records | `src/ota/journal_txn.{h,cpp}` | `buildVerified`, `buildSelected` (+ `installed` encoding), `buildUnresolved`, `buildFailed` for verify/switch, `buildAssociation` with `ExecProgress` |
| Owner | `src/net/mqtt_client.{h,cpp}`, `src/main.cpp` | `OtaPorts.executor` (null in production); `serviceExecution()` every loop iteration, outside the pump, whatever the connectivity; `restartSelection()` (§0 F2); `progress` publication |

**One task, no new concurrency.** Each `execute()` call does one bounded
unit on the application task, outside the MQTT pump. Nothing pumps
recursively, and no pointer into an MQTT message is kept (the URL is copied
into the Transfer at the DURABLE T01).

Since F1, no unit **intentionally** waits for the peer or the network:
the socket is in non-blocking mode (`O_NONBLOCK`, zero-timeout `select`,
`MSG_DONTWAIT`) and a pending lookup is polled, never awaited. That is
**not** the same as every call being non-blocking:
* In the pinned lwIP (core locking off), socket creation, connect, send,
  close and `getsockopt`, and the adapter's own `tcpip_api_call` for the
  lookup, are synchronous dispatches to the tcpip thread. Each posts to the
  32-entry tcpip mailbox (which can wait for space) and then waits on a
  per-thread semaphore **without a timeout** until the tcpip thread has run
  the function. Non-blocking socket flags do not bound this mailbox,
  scheduler, driver, allocation or synchronization latency.
* Each unit also does flash work: one ≤ 1 KiB `esp_ota_write`, which may
  include one 4 KiB sector erase, or one ≤ 1 KiB read. On the final readback
  unit, D3–D7 and two 32-byte `otadata` reads follow.

So per-unit time is bounded application work **plus** stack service and
flash time, not flash time alone. Actual task latency, heap, watchdog and
DNS contention are hardware qualification items (§13).

The §5.4 "switch mutex" is structural: T04 is written in one call, and the
last guard → `set_boot` → re-read → T06/T07 run in the **next** call with no
input between them. A grant processed in between meets §5.4's VERIFIED row
(T16 writes DONE_FAILED `switch` `generation_replaced`).

**Activation boundary (§8.1 T06/T07).** After T06 the record is SELECTED
with slot 2 `installed`, and `otadata` holds `{pred_seq, NEW}` in
`pred_sector`. The owner restarts when the `installed` final receipt is in
RAM or 10 s after the write. For T07 NOSEL it waits for the `failed`
receipt with the same bound; for T07 UNRESOLVED, and for any write after
`set_boot` that is not DURABLE, it restarts at once (UNCERTAIN path).

**Restart selection (F2).** `NgMqtt::restartSelection(wifiConnected)`
returns `Now` while Wi-Fi is down: nothing can be flushed, and no receipt or
reconnection is waited for. Connected, it returns `AfterFlush`. `main.cpp`
calls `esp_restart()` on it in both places.

The next boot meets VERIFIED / SELECTED / TRIAL of an **earlier boot**. This
package leaves those records untouched: no recovery write, a new `ota` is
refused, an association adoption is held in RAM for VERIFIED, and
association-only for SELECTED. A restart therefore never repeats a boot
selection. The R-V/R-S/R-P/R-F/R-Z rows and T08–T10 are the Post-Boot package
(§12).

## 3. Artifact acquisition, download and integrity verification

* **Source.** The URL is the admitting `ota`'s (§4.5.4; its path was bound
  to `artifact_sha256` at step 7). The record holds no URL; a reboot ends the
  transaction (R-A2). Hub side: the existing content-addressed
  `/api/ota/artifacts/<sha>.bin` route (verified before sending,
  `Content-Length` always set), unchanged.
* **Not trusted because it came from the Hub:** D1 SHA-256 of the received
  bytes, D2 `esp_ota_end` (IDF image verification), D3 SHA-256 of the bytes
  read back from flash, D4 policy, D5/D6 NGFWID2, D7 slot. Order and reasons
  exactly as §10.3. The expected hash and labels come from the admitted
  operation, never from HTTP headers or NGFWID2.
* **Scheduling and bounds (F1).** `open()` checks the URL and builds the
  request into the head buffer; it does no I/O. Each `read()` advances the
  stages in order, each at most once and with one socket-port operation,
  and stops at the first stage that did not complete:
  * connect: start the lookup and connect, then poll it;
  * send what the socket takes of the request;
  * receive what has arrived of the head;
  * the body.

  At most five **socket-port** calls happen per `read()` (asserted in
  `GT-*`). That is a work-count bound on the application's calls into the
  `OtaHttp::Socket` port. It is not a bound on the internal lwIP calls
  behind them, nor a wall-clock bound. Partial request, head and
  carried-body state survives between calls.

  **What the deadline means.** The acquisition deadline is checked on a
  fresh clock at the entry of each acquisition unit and is never extended by
  bytes. It cannot preempt a stack call in flight, and it is not rechecked
  between the stages completed inside one `read()`. It is therefore a
  **cooperative logical deadline**: the GET fails closed (`http_error`,
  bytes 0) at the first unit boundary on or after 10 s. It is **not** a
  guaranteed hard real-time bound under arbitrary system load; wall-clock
  completion depends on tcpip-thread service and is a hardware item (§13).

  | Timer | Covers | Value | Reset by bytes? | Failure |
  |---|---|---|---|---|
  | acquisition | lookup + connect + request + complete head | 10 s from `open()` | **no** (absolute) | `http_error`, bytes 0 |
  | body stall | no body byte | 5 s since the last body byte | yes | `http_error`, exact bytes |
  | `install_within_s` (Core) | the whole transaction | from `ota_authorize` (≤ 780 s) | no | `install_timeout`, phase/bytes of the position |

  All three use wrap-safe unsigned differences of the 32-bit millisecond
  clock. The two HTTP values are bench **VERIFY** constants
  (`OtaHttp::kAcquireMs`, `kStallMs`).
* **Pinned blocking behaviour, examined (F1).** In Arduino-ESP32 2.0.17,
  `WiFiClient::connect(host)` calls `WiFiGenericClass::hostByName`, which
  waits up to 16 s for the resolver to be idle and then up to 15 s for the
  answer. It then waits in `select()` for its connect timeout and leaves the
  socket blocking with `SO_RCVTIMEO` / `SO_SNDTIMEO`. `WiFiClient::write`
  retries `select()` up to 10 × 1 s.

  An outer deadline checked after such calls cannot bound the loop latency
  against a slow peer or network, so the executor no longer uses
  `WiFiClient`. In the pinned lwIP
  (IDF 4.4.7, `LWIP_TCPIP_CORE_LOCKING` off, `ESP_SOCKET` inline names,
  `LWIP_POSIX_SOCKETS_IO_NAMES 0`), the adapter calls the `lwip_*` functions
  directly: `fcntl(O_NONBLOCK)` before `connect` (→ `EINPROGRESS`),
  `lwip_select` with a `{0, 0}` timeout, `SO_ERROR`, and `send`/`recv` with
  `MSG_DONTWAIT`.

  DNS goes through `dns_gethostbyname_addrtype(.., LWIP_DNS_ADDRTYPE_IPV4)`
  on the tcpip thread, which answers at once from the cache or for a dotted
  IPv4, or later via a callback that the next poll collects.

  The host shim records every modeled socket call made with blocking flags
  or a waiting timeout, and the count is asserted 0 in every adapter test.
  This checks the adapter's flags and timeouts only. The shim models no
  mailbox, scheduler or allocator, so it is not evidence that real lwIP
  calls cannot wait. The real lwIP timing is a hardware item (§13).
* **Asynchronous DNS: ownership, thread context, callback lifetime, stale
  results.** Verified against the pinned sources, not against modern
  ESP-IDF:
  * the SDK: `esp_idf_version.h` is 4.4.7; lwIP 2.1.2; and
    `LWIP_TCPIP_CORE_LOCKING 0`, `LWIP_NETCONN_SEM_PER_THREAD 1`,
    `LWIP_DNS_SECURE` incl. `NO_MULTIPLE_OUTSTANDING`, `DNS_TABLE_SIZE 4`,
    `DNS_MAX_RETRIES 4`, `CONFIG_LWIP_DNS_MAX_SERVERS 3`,
    `CONFIG_LWIP_DNS_SUPPORT_MDNS_QUERIES 1`,
    `CONFIG_LWIP_TIMERS_ONDEMAND 1`;
  * the esp-lwip commit that ESP-IDF `v4.4.7` pins as its
    `components/lwip/lwip` submodule, `a45be9e438f6…`. Its `init.h`,
    `dns.h` and `priv/tcpip_priv.h` are byte-identical to the pinned SDK's.
    `src/core/dns.c` and `src/api/tcpip.c` were read at that commit (SHA-256
    in the evidence, `lwip-src/`).

  | Question | Pinned behaviour (source) | What the adapter relies on |
  |---|---|---|
  | Who may call the resolver | `dns_gethostbyname_addrtype` has no lock and no core-lock assertion in this version, and with core locking off it must run on the tcpip thread. (Arduino's `hostByName` calls it from the application task, outside that rule.) | `dnsStart` / `dnsPoll` run **on the tcpip thread** via `tcpip_api_call`. |
  | What `tcpip_api_call` waits for (`tcpip.c` 479–518) | Without core locking, the message is on the caller's stack (no allocation). `sys_mbox_post` posts it to the 32-entry tcpip mailbox, waiting only if that is full. The caller then waits on its per-thread semaphore until the tcpip thread has run `fn` (`tcpip.c` 170–174). That wait has **no timeout**: the IDF FreeRTOS port (`sys_arch.c`) treats a zero semaphore timeout as an indefinite wait. | `fn` only reads or writes the DNS slot and, at start, lets lwIP queue one UDP query. The wait is for tcpip-thread dispatch, not for a network round trip, but it is synchronous and has **no absolute wall-clock completion guarantee**; its latency under load is a hardware item (§13). `dnsFound` calls neither sockets nor `tcpip_api_call`, so no call is made from the tcpip thread into this synchronous API (which would deadlock). |
  | Immediate answers (`dns.c` 1647–1731) | `ERR_OK` for a dotted address (`ipaddr_aton`), `localhost` and a cached name; **no callback** then. `ERR_ARG` (bad name / no PCB), `ERR_VAL` (no server set, not `.local`), `ERR_MEM` (table or request slots full: 4 each). | `ERR_OK` → connect at once; `ERR_INPROGRESS` → poll; anything else → `start()` refuses → `http_error`, bytes 0. |
  | Name ownership (`dns_enqueue`, `dns.c` 1556–1559) | The name is copied into the table entry (`MEMCPY(entry->name, …)`); `callback_arg` is stored by value. | The caller's host buffer need not outlive the call. The argument is a 32-bit **generation number**, never a pointer. |
  | When and where the callback runs (`dns_call_found`, `dns.c` 1013–1045) | Exactly once per queued request, then the request is flushed. It runs from `dns_recv` (UDP input) or `dns_check_entry` via `dns_tmr` (the on-demand `sys_timeout`), **both on the tcpip thread**. On timeout or failure it is called with `ipaddr == NULL`. A second request for a name already being asked shares the table entry, and each request's callback is called. | `dnsFound` runs on the tcpip thread and only writes the static `s_dns`. NULL → failed. |
  | Cancellation / abandonment | There is no cancel API. An abandoned query stays until it is answered or times out: retries wait 1, 1, 2, 3 s per server (`entry->tmr = entry->retries`), then the next configured server (≤ 3), and for `.local` there is no server change. So a callback can arrive tens of seconds after the GET gave up. | Staleness is isolated by **generation**, not by cancellation. Every `start()` / `stop()` advances the socket's generation `gen_`. `stop()` does **not** change `s_dns.gen` (that is written only on the tcpip thread by `dnsStart`), so a late callback after `stop()` but before the next lookup may still update the abandoned slot. That is harmless: an idle socket's `ready()` returns −1 without polling or opening anything, and `dnsPoll` reports failed for any generation other than the caller's. The next `dnsStart` resets the slot to the new generation; older success and failure callbacks then find `arg != s_dns.gen` and return without effect. `s_dns` has static storage, so nothing a callback touches is freed. Each abandoned query holds a resolver request slot (and possibly a table entry) until it completes. There is no transfer retry or resume, but a **later admitted operation** can start a new lookup while an abandoned one is still in lwIP, so **more than one** abandoned lookup can temporarily exist in the shared resolver. The 4 request / 4 table slots bound that; exhaustion returns `ERR_MEM` and fails the acquisition closed (`http_error`, bytes 0), never mixing identities. The host shim models one pending lookup only; an independent reviewer probe drove the real callbacks across stop / new lookup / NULL result (outside the repository). Shared-resolver load is a hardware item (§13). |
  | Concurrency with other users | MQTT's `WiFiClient` resolves through `hostByName` with its own callback and event bits; lwIP tables are shared. | No shared state with Arduino's resolver. A full table gives `ERR_MEM` → `http_error`. |

  Not provable on the host and left to F1-C/F1-D (§13): lwIP's real timing,
  the mDNS responder, the tcpip thread's mailbox load under traffic,
  `tcpip_api_call` latency, abandoned lookups under shared-resolver
  contention, heap and watchdog behaviour.
* **Grammar (F4)** — see §0. A 3xx is refused (never followed). Exactly
  `size` bytes are handed out; bytes beyond `Content-Length` are never read
  past, and any that arrived with the head are dropped. Peer closed before
  `size` → `short_body` (exact bytes); a peer close or failure during the
  head → `http_error`, bytes 0.
* **Why neither `esp_http_client` nor `WiFiClient`:** `esp_http_client` pulls
  in esp-tls/mbedTLS (+143 KB) and pushed the qualification image 1,456 B
  past the slot. `WiFiClient` blocks as described above. Compared with the
  reviewed `WiFiClient` version, the lwIP adapter and the cooperative GET add
  1,592 B of qualification `.flash.text`, 136 B of `.flash.rodata` and 80 B
  of static DRAM (§11). The image still leaves 134,320 B free in the slot.
* **NGFWID2 (D-8).** `src/build_identity.cpp` compiles
  `NGFWID2|<FW_VERSION>|<FW_BUILD_HASH>|target=<NG_FIRMWARE_TARGET>|session=1|ota=1|jr=1|jw=1|dv=<0|1>|`,
  with `dv=1` only where `verifyRollbackLater()` is overridden
  (`NG_OTA_BENCH`). `build_meta.py` keeps it through `--gc-sections`.
  `fwimage.embedded_identity_v2` / `check_identity_v2` parse and check it,
  and `ota_slot_gate.py` refuses a build whose record disagrees with its
  labels, target, `dv` or the compiled sets. NGFWID1 is kept (Firmware
  Execution B-2 — Additive Identity, approved by the architecture owner;
  §15).

  The parser's own marker is XOR-masked behind `volatile`. Without that, the
  literal and GCC's constant-folded copy gave every image two records. The
  runner check `ngfwid2_marker_unique` guards against a regression.
  **Re-verified on the rebuilt images: exactly one NGFWID1 and exactly one
  NGFWID2 each (§10).**

## 4. Partition selection and write safeguards

* Destination = the record's `dest_slot` (subtype **and** offset, fixed at
  T01 from the snapshot). `EspFlash::begin` requires:
  * an app partition with that subtype at that offset;
  * ≠ the running partition (by address too);
  * == `esp_ota_get_next_update_partition(NULL)`;
  * `size ≤ partition size`.

  The Transfer refuses first if destination == running slot, or if either
  is unknown; `esp_ota_begin` itself refuses the running partition.
* `esp_ota_begin(.., OTA_WITH_SEQUENTIAL_WRITES)`: incremental 4 KiB erases,
  no whole-slot erase in one call.
* Writes are ≤ 1 KiB per unit from a member buffer. A failed `esp_ota_write`
  aborts and reports `write_failed` with **bytes omitted**.
* **OTA handle lifecycle:** opened only by `Transfer::start` after T02 is
  DURABLE. It is released by `esp_ota_end` (which frees it whatever it
  returns; the adapter clears `open_` first) or by `esp_ota_abort` on every
  failure, cancel, T16 adoption and halt. Every failure test asserts no open
  handle, no open socket (`live == 0`), zero bytes programmed into the
  running partition and zero `otadata` writes. An acquisition failure (F1)
  aborts a handle that has written nothing.
* `set_boot` is called only from a DURABLE VERIFIED of this boot, after the
  last guard, and exactly once (never repeated after a reboot or a restart
  selection).
* Flash writes stay restricted to the authorized operation: the armed URL
  belongs to the durable T01's command, and `start()` refuses any other
  record.

## 5. Core / journal execution transitions

| Row | Trigger | Write | After DURABLE | DEFINITE · UNCERTAIN |
|---|---|---|---|---|
| T02 (begin) | AUTHORIZED this boot, armed URL, within `start_within_s`, no newer generation | (the begin itself) | — | — |
| T05 | failure; `install_within_s` (entry of every unit, **fresh clock before T04**, fresh clock at the last guard); newer generation (live grant `o > oa`, or a held T16 adoption); `otadata` ≠ snapshot | DONE_FAILED, slot 3 `failed`: phase `download` (exact bytes or omitted), `verify` (full size; includes `install_timeout` detected before T04) or `switch` (full size, from VERIFIED) | publish | retried as decided after the bounded wait · restart |
| T04 | D1–D7 pass, `otadata` = snapshot, install window open on the fresh clock | VERIFIED | switch in the next call | T05 `journal_write_failed` (verify) when writable, never `set_boot` · restart |
| T06 | `set_boot` OK and SEL(NEW) | SELECTED + slot 2 `installed` (boot = admitting boot; slot, labels, hash, length = binding) | publish; restart on receipt / 10 s | restart (recovery R-P) |
| T07 | `set_boot` error or re-read ≠ witness | SEL(NEW) → as T06; NOSEL → DONE_FAILED `switch_rejected`; AMBIG/UNREAD → UNRESOLVED `switch_ambiguous`; FOREIGN → `foreign_otadata`; SEL(other) → `unclassified` | publish if there is an event; restart | restart |
| T16 (§5.4) | grant `o > oa` | AUTHORIZED → DONE_FAILED `generation_replaced` with the transfer's exact position; VERIFIED unswitched → `switch`, full size; transfer stopped | refresh hello | RAM verdict; the executor then writes T05 itself |

"Restart" means the owner's restart selection (§2), whatever the
connectivity. All writes go through the accepted writer (W1–W5, V1–V15). The
event sets stay E1 → E2 / E3fp. `installed` is frozen with its digest at T06
and re-serialised for every publication (§4.5.7). `progress` (§4.5.8) is
stateless, sent at most every 10 s per connection, with `bytes` = bytes
written so far.

## 6. Hub delivery / event integration

Unchanged by revision 2.

* **Delivery / artifact:** unchanged and sufficient: the content-addressed
  route, `Content-Length`, the integrity-checked descriptor, size and hash
  bound at creation, and the canonical v1 `ota` with the URL.
* **Events:** the accepted M1–M5 ledger handles `installed` (L3 binding:
  admitting boot, admitted destination, op_seq, admission; M2/M3 identity; M4
  reported pair). No Hub change was needed. `progress` is counted
  (`progress_ignored`) and otherwise ignored.
* **Product API (`POST /api/ota/update`):** `admission.select_protocol()`
  selects the v1 path only when the gate accepts the live session's executor
  **and** the session is v1-compatible; otherwise the legacy path is used,
  unchanged. `get_ota_gate()` is still `PRODUCTION_GATE`, so production
  behaves exactly as before. **M7 not activated.**

## 7. Admission, authority and operation binding

* Per §6.5 / D-11, a committed admission is **not revocable**. After T02
  only node-local aborts apply: the §5.4 generation change and the timers.
  The executor does **not** stop for a fence, quarantine, C-6 BLOCKED,
  disconnect or Wi-Fi loss (`GF-1`). It does stop at a unit boundary for a
  newer generation. Since F1 this includes the acquisition phase (`AB-2`).
* Revalidated before the erase: phase AUTHORIZED of **this boot**, armed
  command = record command, `start_within_s`, no newer generation.
* Before T04: `install_within_s` on a fresh clock and `otadata` = snapshot.
* Before `set_boot`: DURABLE VERIFIED of this boot, `install_within_s` on a
  fresh clock, no newer generation.
* Bindings carried unchanged: transaction generation, op_seq, command_id,
  admission_id, admitting boot and session, artifact SHA-256/size/labels,
  and destination slot.
* An earlier boot's transaction is never continued (no URL, no timers).

## 8. Fault-injection and replay results

`firmware/test/test_ota_execution.cpp`: **1,354 checks, 0 failed** (C++17).
The C++11 build with ASan + UBSan (`-fno-sanitize-recover=all`) also has
0 failed (§10); LeakSanitizer was disabled, so that run is no evidence of
leak freedom. It exercises the real Core, codec, builders, writer,
selector, Transfer, CandidateCheck, `OtaHttp::Get`, and the **ESP adapter
over `test/idf_shim`**. The shim provides:
* 4 MiB flash, B-5 `otadata`, and `esp_ota_*` semantics (including
  running-partition refusal and image verification);
* a model of the lwIP socket API in non-blocking mode and of the async
  resolver (one pending lookup), with timing knobs; no mailbox, scheduler
  or allocator is modeled;
* a fake NVS with fail/torn writes; a reboot is a new Core.

There are two clocks, as the device has one: the Core's time is injected
(`g_coreNow`, also the executor clock port), and the socket's time is the
`Arduino.h` shim `millis()`, advanced 1 ms per loop pass.

| Area | Cases (ids) |
|---|---|
| **F1 acquisition (Get alone)** | `GT-1` (the review's dribble), `GT-2/1…40` (fragmented head), `GT-3` (DNS + connect + send delays, partial sends, request intact), `GT-dns/connect/send/head` (stage never completes), `GT-edge1/2`, `GT-wrap/wrap2`, `GT-stall`, `GT-slowbody`, `GT-close`, `GT-closehead`, `GT-refused`, `GT-startfail`, `GT-excess`, `GT-len`, `GT-open` (no I/O in `open()`), bounded operations per `read()` |
| **F1 through the adapter** | `AB-1` (dribble → T05 http_error 0 at 10 s, loop passes return), `AB-2` (grant during the dribble → T05 generation_replaced), `AB-dns/connect/send/all` (slow but in time → T04), `AB-dnsnever/dnsfail/dnsnoaddr/connectnever/sendlate` (→ http_error 0), `*-nb` (no modeled blocking flag or waiting timeout) |
| **F3 deadline before T04** | `TD-review`, `TD-equal`, `TD-before`, `TD-none`, `TD-wrap`, `TD-wrapok`, `TM`, `TR`, `TL` |
| **F4 grammar** | `HG-*` (41 heads × `parseHead` and `Get`), `HG-nul` |
| Valid install | `OK`, `OK-partial` (97-byte reads): order (nothing before T02), one GET of the admitting URL, slot bytes = artifact, T04 then T06, `{2, NEW}`, `installed` fields, running untouched, one `otadata` write, restart on receipt / 10 s, idle afterwards |
| Digest / size / image | `WD`, `WS`, `WR` (302 not followed), `WM`, `D4-*`, `D5-*`, `D6-*`, `HH-*` (chunked, gzip, two lengths, none, wrong, HTTP/9.1, garbage, head > 1 KiB), `HV-1` |
| Transport / flash | `ND` stall (exact bytes), `SB` early close, `WF` write failure (bytes omitted), `BF`, `RS`, `HO` refused connect, `EF` D2, `RB`/`RF` D3, `D7-*` |
| Timers | `TS`, `TI`, `TG`, `SV-*` |
| otadata / switch | `OC`; `SW-*` (AMBIG, NOSEL, lost write, error-after-write, erase-only, foreign seq, ok); `T6F`; classifier `CL-*` |
| Journal faults / power cuts | `J4`, `JT`, `J5`; `PC`, `PV`, `PS` |
| Generation / authority | `GN-0/dl/vf/sw`, `GH`, `LG`, `GF`, `EB` |
| Duplicates / gates / units | `DU`, `PG`, `PA`, `NB`, `CC-*`, `BU-*`, `TP-*`, `UR-*`, `BI` (the built images) |

**Cross-language E2E** `firmware/test/execution_e2e.py`: **77 checks, 0
failed** (was 59). It runs the production `mqtt_client.cpp` owner and the real
adapter against the production Hub. Scenarios:
* install → `installed` applied, reported pair, activation;
* receipt replay;
* drop (now on the advancing clock) / early close / write failure / D2 /
  tampered bytes / label / dv=0 → Hub `failed`;
* refused switch → UNRESOLVED → automatic baseline;
* reboot mid-download → R-A2 → Hub `failed/interrupted`;
* **new** `OR-*` (F2: the restart selection of the real loop body, offline
  and connected, including UNCERTAIN T04/T05, UNRESOLVED and ordinary
  activation, never a second selection) and `SA-*` (F1: dribbled head →
  Hub `failed/http_error/0` with no modeled blocking call; slow DNS +
  connect →
  `installed`).

`admission_e2e.py` (same node binary, executor not bound): 56/0.

**Do not read into this:** host models cannot show bootloader rollback, real
`esp_image_verify`, flash erase/program timing, lwIP/TCP timing or power loss
on flash (§13).

## 9. Normal versus qualification-build behaviour

| Configuration | Executor code | Executor value (hello / step 7) | Reachable from the wire |
|---|---|---|---|
| `esp32-node-release` (and `esp32-node`, `-debug`) | `ota_exec_esp.cpp` empty; Transfer/checker/GET linked but never bound | `absent` | **no**: every `ota` refused before T01 |
| `esp32-node-ota-qual` (never default, never exported, placeholders only) | real adapter **linked and bound** | `absent` (operational availability only; the adapter code **is** linked) | **no** (same refusal); compiled/linked/sized only |
| bench `-ota-bench-*` | none | `absent` | no |
| host tests / E2E (`NG_OTA_TEST_EXECUTOR`, `#error` on target) | adapter over `test/idf_shim` | `test_fake` | only under an injected test gate |

Shown on the offline links (OTA-path reachability; the product's existing
Wi-Fi/MQTT networking naturally stays linked in every build):
* In the release link, **no** application object (`firmware/src`)
  references `esp_ota_begin/write/end/abort/set_boot_partition`,
  `tcpip_api_call`, `dns_gethostbyname_addrtype` or
  `lwip_{socket,connect,select,send,recv}`. Framework objects (e.g. the MQTT
  transport's `WiFiClient`) are outside this check.
* In the qualification link, **only `ota_exec_esp.cpp.o`** among the
  application objects references them.
* Release + `NG_OTA_EXECUTOR_ESP` fails to compile (`#error`).
* Hub: `PRODUCTION_GATE` accepts no executor, and it is the API route's
  gate.

The distinction between *linked* and *operationally available* is recorded
in §15 B-1.

## 10. Tests, sanitizers, mutations and target builds

| Suite | Result |
|---|---|
| firmware host runner `scripts/ci/run-firmware-host-tests.sh` (pinned libdeps, `HUB_PYTHON`) | **38 passed, 0 failed, 0 skipped** |
| `test_ota_execution` C++17 / C++11 ASan+UBSan (`-fno-sanitize-recover=all`, `ASAN_OPTIONS=detect_leaks=0`) | **1,354 / 0**, **1,354 / 0**. LeakSanitizer was disabled: this is no proof of leak freedom. |
| accepted suites inside the runner | ota_core 2,096/0, admission 187/0, session 388/0, hello 117/0, image identity 27/0, mqtt_inbound 1,181/0, mqtt_session_link 87/0, mqtt_session_control 226/0, session_e2e 19/0 and 173/0, admission_e2e 56/0, execution_e2e **77/0** |
| Hub, the review's 26-module selection (`hub-selection.txt`) | **1,531 passed, 19 skipped, 4 failed, 4 errors**. All 8 non-successes are `MosquittoPasswdMissingError` (no `mosquitto_passwd` on PATH). They are the identical 8 test ids the review reproduced on clean `ad29785`. No behavioural failure. |
| Xtensa strict compile, recorded flags, **gnu++11**, `-Wall -Wextra -Werror -fstack-usage`, against the pinned SDK headers (real lwIP) | release **31/31**, qualification **31/31**: 0 errors, 0 warnings |
| Offline link (recorded `esp32-node-release` build replayed; qualification = same with `NG_RELEASE_BUILD` → `NG_OTA_EXECUTOR_ESP`) | release 162 and qualification 162 compiles, 0 failed, both linked; `firmware.bin` by the pinned esptool `elf2image` |
| Real images: `fwimage.check_candidate` with the pinned partition table, NGFWID1, `check_identity_v2` | both accepted; slot gate v2 passes; **exactly one NGFWID1 and one NGFWID2** each (`dv=0`: OTA sources, not v1 targets) |
| Original review probes re-run | reviewed binaries: F1–F3 reproduced; adapted probes on the corrected code: all closed (§0) |

**Mutations** (one exact text replacement each, compiled freshly; only a
failed test assertion counts as a kill; `INVALID`, fixture, crash and
timeout are listed separately): **see §10.1**.

**Build qualification levels.** Four levels are distinct; only the first
two were performed:

| Level | Status |
|---|---|
| Strict Xtensa compilation (gnu++11, `-Werror`, pinned SDK headers) | **performed**: 31/31 per build, 0 warnings |
| Offline replay build (recorded flags) with full link, `elf2image` and image/identity/slot checks | **performed**: both builds link; images checked. The independent review rebuilt both; same-path rebuilds were byte-identical, and the cross-directory differences were only the embedded ELF SHA (bytes 176–207), the image checksum and the appended digest |
| Normal PlatformIO build (`pio run`) | **NOT performed** |
| Real ESP32 hardware qualification | **NOT performed** (§13) |

**PlatformIO:** a normal `pio run` was **not** executed. PlatformIO is not
installed here, and fetching the platform packages over the ~32 kbit/s link
is not feasible. The recorded-flags replay above is supporting evidence
only and does not replace it. **This is not a qualified release build:** the
`esp32-node-ota-qual` inheritance, the normal metadata derivation, SCons
retention of the second `--undefined`, alias ordering, the slot gate inside
PlatformIO and the release export have not run together. A normal PlatformIO
build remains a gate before any image is distributed or operated. The replay
images carry `0.1.0/nogit`; they are not release artifacts.

### 10.1 Mutation results

**Method.** Each mutant is one exact text replacement in a scratch mirror of
the worktree; the original is restored afterwards. Each runs freshly:
* firmware mutants: the execution test is rebuilt from source, after
  deleting the previous binary (`fx.sh`);
* owner mutants: the E2E node is rebuilt and `admission_e2e.py` +
  `execution_e2e.py` are run (`xe2e.sh`);
* Hub mutants: `pytest` on `tests/test_ota_execution.py`.

Classification uses the captured output (`mutation-results/<id>.log`: id,
class, exit code, full output):
* `KILLED-ASSERT` only when a test assertion failed (a `FAIL <check>` line,
  or a pytest `AssertionError` / `DID NOT RAISE`);
* a compile error is `INVALID`, a setup exit `FIXTURE`, a signal `CRASH`;
* a run over 1,500 s is `CRASH (timeout)`;
* a replacement not found exactly once is `INVALID (pattern)`.

**Final result: 94 mutants → 89 KILLED-ASSERT, 5 equivalent survivors,
0 INVALID, 0 fixture, 0 crash, 0 timeout.**

| Group | Ids | Count | Killed by an assertion | Equivalent |
|---|---|---|---|---|
| Core guards / timers / activation / §5.4 | M1–M22 | 22 | 21 | M14 |
| Transfer, D1–D7 | X1–X12 | 12 | 12 | — |
| Candidate checker (D4–D6) | C1–C8 | 8 | 7 | C8 |
| Switch classifier | S1–S5 | 5 | 5 | — |
| HTTP rules (kept from rev 1, re-pointed) | H1–H6 | 6 | 6 | — |
| **F1** bounded acquisition (Get + adapter) | F1a–F1k | 11 | 10 | F1i |
| **F3** fresh time before T04 / last guard | F3a–F3f | 6 | 6 | — |
| **F4** grammar | F4a–F4i | 9 | 7 | F4b, F4i |
| Records / builders | T1–T5 | 5 | 5 | — |
| Owner wiring (E2E) | O1–O3 | 3 | 3 | — |
| **F2** restart selection (E2E) | F2a–F2c | 3 | 3 | — |
| Hub selection / NGFWID2 tooling | HB1–HB4 | 4 | 4 | — |
| **Total** | | **94** | **89** | **5** |

**Intended kills (from the captured assertion output):**
* F1a / F1b (deadline reset per byte / no deadline): `GT-1` and `AB-1`.
* F1c (no stall limit): `GT-stall`. F1d (stall not reset by body bytes):
  `GT-slowbody`.
* F1e (blocking socket) / F1f (waiting `select`): every `AB-*-nb`.
* F1g / F1h / F1j / F1k: `AB-dns`, `AB-connect` / `AB-1`, `AB-dnsnoaddr`,
  `GT-3req` / `AB-send-req`.
* F2a (offline restart only on activation; the reviewed defect): `OR-2`,
  `OR-T04`, `OR-T05`. F2b: adds `OR-A3`, `OR-U`. F2c: adds `OR-C`.
* F3a (entry time before T04; the reviewed defect), F3b, F3c: `TD-review`,
  `TD-equal`. F3d: `TL`. F3e (exclusive deadline): `TD-equal`.
* F3f (wrap-unsafe) mutates the **shared** elapsed helper, which the
  authorization timers also use. Its first failing assertion is
  `TD-auth` (authorization across the wrap); `TD-wrap` fails as well. It is
  a genuine wrap-behaviour assertion kill, but it does **not** isolate the
  final T04 guard. The independent reviewer added external, targeted
  pre-wrap probes (`TD-prewrap`, `TD-prewrap-sw`; 1,359 assertions on the
  current code) and a mutation confined to the two fresh deadline guards,
  which fails exactly those two. They support the final guard; they are
  reviewer evidence outside the repository, not permanent repository tests,
  and they do not change the 94-mutant count.
* F4a: `HG-2000`. F4c: `HG-barecr2/3`. F4d: `HG-nocolon`. F4e:
  `HG-fold-sp`, `HG-spcolon`. F4f: `HG-nul`. F4g: `HG-ctlreason`. F4h:
  `HG-cl-list`, `HG-cl-two`.
* H1: `HG-302` / `WR`. H2: `HG-te*` / `HG-ce*`. H3: `GT-len` / `HH-badlen`.
* HB1–HB4: pytest assertions (`select_protocol` → None; v1 not selected;
  `DID NOT RAISE` on two NGFWID2; identity dict without `dv`).

No kill relies on a compiler error, a crash, a timeout or a stale binary.
The independent re-acceptance re-ran all 94 from its own snapshot and
confirmed 89 assertion kills and the same five survivors.

**Equivalent survivors (argued, not merely unkilled):**
* **M14** (an earlier boot continued): `start_timer_` / `verified_here_`
  are per-boot RAM and false after a reboot, so the execute branches are
  unreachable for an earlier boot's record.
* **C8** (loader-IRAM overlap allowed): unreachable after the IRAM range
  check; the same holds in `fwimage.py`.
* **F1i** (start ignores an immediate DNS failure): the failed state is
  stored under the same generation. The next `ready()` poll returns −1 and
  gives the same `http_error`, bytes 0; no socket is opened in between.
  Start and the first poll can run in the same `read()`, so the mutant does
  not necessarily cost an additional application read unit before the
  failure. (Rev 2 said "one unit later"; that overstated it.)
* **F4b** (bare-LF check removed): LF is neither a `tchar` nor a text
  character and matches no fixed status-line position. The only byte the
  line scan does not inspect (the one after each CR) is guaranteed LF by the
  bare-CR check. The explicit check is kept as stated intent.
* **F4i** (duplicate `Content-Length` early return removed): the final
  `lengths == 1` refuses the same heads.

**Run history (for the reviewer).** The final dispositions above come from
one complete run of all 94 with captured output. After it, the one F4
survivor that was not equivalent was re-run together with the other
survivors. Earlier partial runs were superseded:
* An early F3 test helper looped unbounded (`while (ends == 0)`), so the
  first run hung at M20. The loop is now bounded and asserts `TD-dl`.
* In the second run, F4b and F4c were not applied because of a pattern-escape
  error in the harness.
* The complete run found **F4c surviving: a real test gap.** The existing
  `HG-barecr` case was refused for an unrelated reason (it produced an empty
  line). `HG-barecr2/3` now isolate the bare-CR rule.
* The six survivors were then re-run on the final test: F4c is killed by
  `HG-barecr2/3`; the other five still survive and are the equivalents
  above. Adding test cases cannot un-kill the other 88. Their logs are from
  the full run (`mutation-results/`); the six survivor logs from before the
  added cases are kept in `mutation-results-pre-HG-barecr2/`.

## 11. Static RAM, heap and stack impact

Offline link of revision 2, no hardware measurement:

| | `ad29785` | release | qualification | reviewed qual (rev 1) |
|---|---|---|---|---|
| `.dram0.data` | 29,456 | 29,456 | 29,512 | 29,480 |
| `.dram0.bss` | 49,560 | 49,600 | 52,776 | 52,728 |
| **static DRAM** | 79,016 | **79,056 (+40)** | **82,288 (+3,272)** | 82,208 |
| `.flash.text` | 832,007 | 840,767 (+8,760) | 846,671 (+14,664) | 845,079 |
| `.flash.rodata` | 200,396 | 201,624 (+1,228) | 202,992 (+2,596) | 202,856 |
| `.iram0.text` | 89,611 | 89,611 | 89,611 | 89,611 |
| image / slot 1,310,720 | 1,159,088 (88.43 %) | **1,169,072 (89.19 %, free 141,648)** | **1,176,400 (89.75 %, free 134,320)** | 1,174,640 |
| image SHA-256 | `435d4e07…` | `2b20675a…` | `ff571880…` | `0d224a82…` |

The qualification image was rebuilt after the last comment edit to
`ota_exec_esp.cpp`. Its size and every section size are unchanged, but its
SHA-256 changed from an intermediate `33bb4eea…`. The likely cause is that
the comment shifted debug line information, whose ELF digest esptool embeds
at offset 0xb0. The intermediate image was not kept, so this was not
confirmed byte-wise. The release image (adapter empty) is byte-identical
across both builds. The independent re-acceptance rebuilt both images: at
the same paths repeat builds were byte-identical, and against the images
above they differed only in the embedded ELF SHA (bytes 176–207), the image
checksum and the appended digest, with identical sizes and executable
content. Every measurement in this section matches its report.

* **Release:** static DRAM is unchanged from the reviewed package (+40 B vs
  `ad29785`: the Core's execution timers/flags plus the clock pointer
  replacing padding, and two owner flags). +132 B text from the strict
  parser.
* **Qualification** (+80 B DRAM vs rev 1): `OtaExec::Transfer` 1,984 B
  (unchanged); `OtaHttp::Get` 1,152 B (1 KiB head/request buffer, stages,
  timers); `EspSocket` 20 B; DNS slot 12 B; `EspFlash` 16 B.
* **Heap.** The new code allocates nothing. Runtime heap use is **not zero**:
  * `lwip_socket` creates an lwIP netconn, a TCP PCB and its receive mailbox,
    and received pbufs live until read. This is lwIP's own pool/heap, bounded
    by `CONFIG_LWIP_MAX_SOCKETS 16` and the TCP windows.
  * The first synchronous tcpip dispatch from the application task
    initializes that task's per-thread semaphore
    (`LWIP_NETCONN_SEM_PER_THREAD`).
  * A pending DNS query uses a request slot and possibly an entry of lwIP's
    static DNS table; abandoned queries keep theirs until they complete
    (§3).
  * `esp_ota_begin` allocates the IDF OTA handle; it is freed by
    `esp_ota_end` / `esp_ota_abort` (§4).
  * The executor no longer creates a `WiFiClient`, so its `shared_ptr`
    socket handle and the 1,436 B receive buffer are gone. The MQTT
    transport still uses its own `WiFiClient`.
* **Stack** (`-fstack-usage`, gnu++11, qualification objects):
  * HTTP and adapter: `Get::read` 32, `Get::open` 128, `parseHead` 48,
    `EspSocket::ready` 80, `start` / `open` / `dnsStart` 64.
  * Core and Transfer: `Core::execute` 64, `failExec` 80,
    `executeAuthorized` 160, `executeSwitch` 160, `Transfer::start` 160,
    `Transfer::download` 96, `Transfer::finishChecks` 240.
  * The deepest new chain (≈ 3.3 KiB, through `encodeInstalled`) is
    unchanged. It is an estimate over the application frames, **not** a
    complete stack bound: framework, lwIP and IDF frames below it are not
    included. `tcpip_api_call` runs the DNS functions on the tcpip thread's
    stack.
  * Runtime high-water marks, heap and timing are hardware work (§13).

## 12. Remaining Post-Boot Recovery dependencies

* Boot rows for transactions of an earlier boot: R-V1/R-V2 (VERIFIED: AMBIG /
  NOSEL), R-F, R-S1, R-P1…R-P8, R-Z. They will use `OtaSwitch::classify`
  (ready) and H(R) (ready). Until then VERIFIED/SELECTED/TRIAL records are
  quiescent.
* T08 (TRIAL), T09 (mark valid with the positive observations), T10, and the
  local safety rules of §9.4 for a pending image. `confirmed` /
  `rolled_back` encoders in `encodeSlot` (they currently return 0, so nothing
  is sent).
* A **target** image must declare `dv=1` (D6). Today only `NG_OTA_BENCH`
  builds do, and their bench auto-confirm policy is not T09.
* T16 for an earlier-boot VERIFIED (held in RAM here) is resolved once R-V
  has written its row.
* Hub `verifying` / `succeeded` / `rolled_back` paths already exist (M1–M5).

## 13. Remaining physical hardware gates

* **H-1:** factory flash / `otadata` qualification.
* **F1-A2:** rollback (both slot directions, first USB boot `valid`,
  first-cycle rollback, fallback state, sequence reuse). The shim's B-5 model
  is not proof.
* **F1-C:**
  * lwIP behaviour on the device: connect / `select` / `SO_ERROR`,
    `MSG_DONTWAIT`; the latency of every synchronous tcpip dispatch
    (`tcpip_api_call`, socket create/connect/send/close, `getsockopt`)
    under mailbox and scheduler load; async DNS and `.local` resolution of
    the Hub host; abandoned-lookup callbacks, including several abandoned
    lookups contending in the shared resolver and `ERR_MEM` exhaustion
    failing closed;
  * whether the cooperative 10 s acquisition deadline holds in wall-clock
    terms under realistic load, and the values of `kAcquireMs` /
    `kStallMs`;
  * `OTA_WITH_SEQUENTIAL_WRITES` erase time per unit;
  * `esp_ota_end` / `set_boot` `esp_image_verify` versus the D4 port on real
    images;
  * D3 readback time.
* **F1-D:** health and watchdog during download. Per-unit time is bounded
  application work plus tcpip-thread service and flash time (§2), not flash
  work alone; the loop task is not on the TWDT outside bench builds. Actual
  task latency, real stack/heap headroom (including lwIP netconn/PCB/pbufs
  under a fast sender and the IDF OTA handle) and watchdog behaviour.
* **F1-E:** power cuts in NVS (T04/T05/T06 writes) and in both `otadata`
  sectors, NVS wear, RNG.
* Actual OTA network transfer and activation on a device; post-boot
  confirmation/rollback.
* A normal PlatformIO build (§10).

## 14. Exact changed files and Git status

Branch `feature/alpha-ota`, HEAD `ad29785`; **nothing staged or committed**
(index empty). `git status`: 22 modified and 15 untracked entries. The
`firmware/test/idf_shim/` entry holds 9 files, so there are 23 untracked
files in total. `git diff --stat`: 22 files, **+1,048 / −70**: the 21
package files at **+991 / −66** exactly as reviewed, plus the architecture
amendment at +57 / −4 (rev 3). The untracked files other than this report
total 5,111 lines. `git diff --check` is clean. HEAD is `ad29785f56ea…`.

**Rev 3 changes documentation only:** this report and
`docs/OTA_F1_B0_GENERATION_JOURNAL_ARCHITECTURE.md` (Firmware Execution B-2
amendment). Every other path is byte-identical to the snapshot of the
independent re-acceptance of 2026-11-16: the tracked diff without the
architecture document equals its `tracked.diff`, and every other untracked
file matches its recorded hash. The path set is its `status-before.txt`
plus the architecture document as modified.

Compared with the rev 1 reviewed tree (`status-before.txt` of the first
review, untracked files listed individually), the rev 2 path set differs only by
`firmware/test/idf_shim/WiFiClient.h` (removed) and
`firmware/test/idf_shim/lwip/{dns.h, sockets.h, priv/tcpip_priv.h}` (added).

* **Modified (22):**
  * `docs/OTA_F1_B0_GENERATION_JOURNAL_ARCHITECTURE.md` (rev 3: §10.3 D-8,
    §10.7 and the header note for Firmware Execution B-2 only);
  * `firmware/platformio.ini` (qual env);
  * `firmware/scripts/{build_meta.py, fwimage.py, ota_slot_gate.py}`;
  * `firmware/src/build_identity.cpp`, `firmware/src/main.cpp` (F2);
  * `firmware/src/net/mqtt_client.{h,cpp}` (F2, clock);
  * `firmware/src/ota/{journal_txn.h, journal_txn.cpp, ota_core.h (F3), ota_core.cpp (F3), ota_hello.h (comment), protocol_v1.h, protocol_v1.cpp}`;
  * `firmware/test/{admission_e2e_node.cpp, session_harness.h (F2), shim/Arduino.h}`;
  * `hub/nodegarden/ota/{admission.py, api.py}`;
  * `scripts/ci/run-firmware-host-tests.sh`.
* **New (untracked):**
  * `docs/OTA_FIRMWARE_EXECUTION.md` (this report);
  * `firmware/src/ota/{candidate_image, http_get (F1/F4), ota_exec (F1), ota_exec_esp (F1), ota_switch}.{h,cpp}`;
  * `firmware/test/{test_ota_execution.cpp, execution_e2e.py}`;
  * `firmware/test/idf_shim/{Arduino.h, esp_err.h, esp_ota_ops.h, esp_partition.h, idf_shim.h, idf_shim.cpp, lwip/sockets.h, lwip/dns.h, lwip/priv/tcpip_priv.h}`;
  * `hub/tests/test_ota_execution.py`.
* **Removed since rev 1:** `firmware/test/idf_shim/WiFiClient.h` (an
  untracked file of this package, no longer used).
* Not touched: `main`, D4.5.2, migrations, pinned libraries, the release
  seed, and the architecture document outside the B-2 amendment. No stage,
  commit, push, fetch, merge or
  rebase; no broker, flashing, NVS hardware write, device boot switch or
  real OTA traffic.
* **Evidence** (outside the repository):
  * Rev 1: `~/nodegarden-ota-fe-evidence-20261115/`.
  * Rev 2: `~/nodegarden-ota-fe-remediation-evidence-20261116/`
    (`MANIFEST.sha256`):
    * `probes/` (original-binary re-runs, adapted probe sources, builds and
      logs);
    * `lwip-src/` (`dns.c`, `tcpip.c` and the compared headers at esp-lwip
      `a45be9e`, and the v4.4.7 submodule record);
    * `images/` (release/qualification `firmware.bin`, `sizes.out`,
      `refs.out`, `imgcheck.out`);
    * `logs/` (strict compile with `.su` stack files, link, runner, both
      execution builds, E2E, Hub, mutation summaries);
    * `mutation-results/` (raw output of every mutant) and
      `mutation-results-pre-HG-barecr2/`;
    * `tooling/`;
    * `git/` (HEAD, status, empty index, diff stat, full tracked diff,
      `diff --check`, SHA-256 of every untracked file).
  * Rev 3: no new evidence was produced (documentation only). The
    independent re-acceptance evidence is
    `~/nodegarden-ota-fe-reacceptance-20261116-independent/`.
  * The independent reviews' directories were read, not modified.

## 15. Contract decisions and interpretations

**B-1: executor token / bench enablement. Decision: remains disabled
(owner instruction, 2026-11-16).** No `ready`, no new token, no bench
executor.

> **Superseded 2026-11-24 (owner, Closed Alpha Package 5):** the regular
> firmware links the adapter and reports `ready`; see
> [OTA_RELEASE_ENABLEMENT.md](OTA_RELEASE_ENABLEMENT.md). The text below is
> the historical record.

Recorded distinction, as reviewed: `esp32-node-ota-qual` **links and binds**
the real adapter, but reports `absent` and refuses every `ota` at step 7. Its
`absent` therefore asserts that **no operationally available executor**
exists. It does not assert that adapter code is absent from the image. The
image is a compile/link/size qualification artifact only. Default, debug and
release builds contain no adapter. No `ready` is advertised, no bench
operation is authorized, no executor token is introduced, M7 is not enabled
and no production gate changes.

Any future scoped bench exception requires a **separate owner approval**, a
reviewed guarded non-exported bench build and an isolated bench plan. The
review's suggested wording (a scoped `ready` exception accepted only by an
injected bench gate) is noted as a possible shape, **not adopted**.

**Firmware Execution B-2 — Additive Identity (NGFWID1 + NGFWID2).
Status: APPROVED by the architecture owner on 2026-11-16; RECORDED in the
normative architecture.** Firmware Execution B-2 — Additive NGFWID1/NGFWID2
identity: **APPROVED**. The approval was granted by the architecture owner
in the project conversation, not by the independent reviewer (whose
re-acceptance found the additive implementation technically consistent and
explicitly did not grant it). This decision is distinct from the
architecture's BootValidation fact B-2 (§1.1: `esp_ota_get_state_partition()`
errors map to `unknown`), which is unchanged.

Approved requirements:
1. F1-B firmware images retain exactly one valid NGFWID1 provenance record
   and additionally contain exactly one valid NGFWID2 record.
2. The version and build labels in both records must match.
3. NGFWID1 remains the identity/provenance interface for existing F1-A1
   export and compatibility consumers.
4. V1 OTA execution requires exactly one unique, valid and correctly bound
   NGFWID2 record, plus every existing D1–D7 validation.
5. Legacy NGFWID1-only firmware images remain valid as legacy/provenance
   inputs but are never valid V1 OTA installation targets.
6. Removal of NGFWID1 requires a separate future architecture-owner
   approval.
7. This decision does not authorize executor enablement, product API
   activation, M7, physical flashing, bench qualification or production OTA
   installation.

Normative amendment applied to
`docs/OTA_F1_B0_GENERATION_JOURNAL_ARCHITECTURE.md`:
* §10.3 D-8: the obsolete "It replaces `NGFWID1` in F1-B images" is
  replaced by the additive rule (exactly one of each record, matching
  labels, NGFWID1 = F1-A1 provenance, NGFWID2 = the only v1 evidence,
  NGFWID1-only images never v1 targets, removal needs a separate approval).
* §10.7: the "F1-A1 identity record" row now reads "`NGFWID2` added beside
  `NGFWID1` (D-8, additive)" with status "approved 2026-11-16", followed by
  the approval block with the seven requirements above.
* The header approval note lists it beside owner approvals A and B.

No other identity or BootValidation contract, wire format, journal format
or code changed.

What the code already enforces for that text:
* `fwimage.check_identity_v2` and `ota_slot_gate.py` refuse a record that
  disagrees with the build's labels.
* `embedded_identity` / `embedded_identity_v2` refuse zero or several
  records.
* D5 refuses anything but exactly one NGFWID2.
* The rebuilt images contain exactly one of each (§10).

**Interpretations:**

1. The switch runs in the call after T04 (single-task switch mutex, §2).
2. T07: UNREAD → `switch_ambiguous`; SEL with a state other than NEW →
   `unclassified` (§9.1 rule 4).
3. T07 NOSEL waits ≤ 10 s for its receipt like T06; UNRESOLVED restarts at
   once.
4. `write_failed` omits `bytes`. Body stall → `http_error` and early close →
   `short_body`, both with exact bytes. Acquisition failure (deadline,
   refusal, malformed head, close during the head) → `http_error`, bytes 0.
   No resume.
5. Fences, quarantine, C-6 and disconnects do not stop a committed execution
   (§6.5); a newer generation and the timers do.
6. T16 for an earlier-boot AUTHORIZED writes `bytes` omitted; for an
   earlier-boot VERIFIED the adoption is held in RAM until recovery.
7. API selection (§6): v1 only when the gate accepts the session's executor
   and the session is v1-compatible.
8. After the activation boundary the owner may still send a refresh hello
   before a connected restart; offline it restarts in the same loop pass.
9. `progress` requires a connection whose grant negotiated `ota_v`.
10. Qualification and release images declare `dv=0`: they are valid OTA
    **sources**, never v1 **targets** (D6).
11. **(rev 2)** Expiry detected on the fresh clock immediately before T04 is
    `failed / verify / install_timeout` with the full size. That is the
    contract's phase for an AUTHORIZED transaction whose bytes are all
    written and read back. The equality `elapsed == install_within` counts
    as expired, as everywhere in the Core.
12. **(rev 2)** The acquisition deadline (10 s) and body stall (5 s) are
    transport bounds below `install_within_s`, not contract timers. Their
    values are bench VERIFY items.
13. **(rev 2)** Every OTA restart disposition is honoured offline at once.
    That includes `conn_seq` exhaustion, whose restart was previously taken
    only when connected. Nothing is lost: there is nothing to flush, and the
    restart is the contract's response in both states.

> **2026-11-25 disposition.** The owner authorized the controlled product
> qualification path with M7 disabled. The following activation conditions
> describe the historical package decision. See [Hub product integration](OTA_HUB_PRODUCT_INTEGRATION.md).

**Product API activation still requires:** an enablement decision for an
executor value (B-1), qualification (§13), a normal PlatformIO build (§10),
a gate that accepts it, M7's own approval and the Post-Boot package (§12).
The recorded B-2 approval is not one of these steps: it authorizes none of
them.
