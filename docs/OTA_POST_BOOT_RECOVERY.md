# OTA Post-Boot Validation, Confirmation and Recovery

> **OA4 update, 2026-12-30.** [Section 18](#18-oa4-restart-decisions)
> supersedes the startup handoff and PB-7 rules in §§16–17 for findings
> 3 and 4. The earlier sections record the original reviews and decisions.

## 1. Package and review status

Functional Package 4, continued in the existing uncommitted worktree on
`feature/alpha-ota`, based on accepted commit `d223602`. This is the
implementation handoff for **one independent Codex acceptance review**;
it is not an acceptance or hardware-qualification claim. Package 5 has
not started. No staging, commit, push, hardware flash or production
enablement is part of this work.

Authority: [the generation/journal architecture](OTA_F1_B0_GENERATION_JOURNAL_ARCHITECTURE.md),
especially §4.5.7–§4.5.9, §7.3, §7.6–§7.7, §8.1 T08–T11,
§9.1–§9.5 and D-13; the accepted
[Firmware Execution package](OTA_FIRMWARE_EXECUTION.md).
The existing journal format, protocol, admission, generation fencing,
executor and Hub ledger remain the foundation.

The interrupted work was inspected before modification. Its tracked patch,
untracked implementation and tests are preserved in
`~/nodegarden-ota-p4-evidence-20261117/recovered/`. Prior scratch evidence
is at `/tmp/claude-1000/pbr/`; it is not final-source evidence.
The initial post-boot document was a placeholder. The final implementation
correction made while completing coverage is T08's failed-write boundary:
a non-durable TRIAL now halts OTA work and requests restart immediately,
including DEFINITE_NOT_WRITTEN. It cannot retry into confirmation later in
the same boot. The new test failed four assertions against the recovered
implementation before that correction.

> **Acceptance remediation (2026-11-23).** The independent Codex review
> (`~/nodegarden-ota-p4-independent-20261122/ACCEPTANCE.md`) returned
> **CHANGES REQUIRED** with eight findings (four High, four Medium) and
> recommendations for PB-1..PB-7. All eight are remediated in this same
> uncommitted package; §15 gives the closure evidence, the reviewer's
> probes before and after, and the validation. §4–§9 and §12–§14 are
> updated where the behaviour changed. The package is again a handoff for
> **one focused independent re-acceptance**, not an acceptance claim.
> Package 5 has not started.

> **Re-acceptance convergence (2026-11-23).** The focused re-review
> (`~/nodegarden-ota-p4-reacceptance-20261123/VERDICT.md`) returned
> **CHANGES REQUIRED**: findings 1, 2, 3 and 5 still open, PB-7 suppressing
> two mandatory restarts, PB-1 writing T08 after the deadline. All are
> corrected in this same uncommitted package; §16 maps each to its
> production path, probe, regression and killed mutant, states the safety
> invariants and their enforcement points, and replaces §15 where they
> differ. Owner decisions remain open (§16.11).

> **Owner integration decision (2026-11-24).** The independent convergence
> re-acceptance
> (`~/nodegarden-ota-p4-convergence-independent-20261123-5sDcKG/REVIEW.md`)
> returned **CHANGES REQUIRED** with four demonstrated software blockers.
> The owner has explicitly decided to include this package, frozen and
> unremediated, in the Closed Alpha. The four defects are knowingly
> accepted as deferred technical debt and tracked in
> pre-alpha issue 34.
> This does not invalidate the review, is not an independent acceptance,
> and establishes neither formal qualification nor production readiness.
> §17 records the decision, the deferred defects, the freeze and the
> exploratory hardware results; it supersedes §16.12's "none known".

## 2. Production restrictions remain in force

* **B-1 remains deferred/disabled**, as recorded in Firmware Execution §15.
  No `ready`, new executor token or bench executor is introduced.
  Default, debug and release builds have no bound execution adapter.
  Qualification images link/bind the adapter but advertise `absent`;
  admission step 7 refuses every wire `ota`. They are build evidence only.
* The Hub's `PRODUCTION_GATE`, executor acceptance and API selection are
  unchanged. Cross-language tests explicitly inject a gate accepting
  `test_fake`; the macro is rejected on the ESP32.
* **M7 is not activated.** There is no new migration and no edit to an
  existing migration. M7 still needs its own approval after an operational
  v1 replacement exists.
* No formal hardware qualification, live broker or production rollback
  result is claimed. Owner-reported exploratory bench observations are
  recorded separately (§17.4). The tests model the pinned bootloader and IDF boundaries.
* Existing `NG_OTA_BENCH` validation remains its own bench policy. Its
  NGFWID2 marker now says `dv=0`: its timed auto-confirmation does not
  promise the journal-controlled T08–T10 behavior required of a v1 target.
  This neither enables a bench executor nor changes its timer policy.

Build roles:

| Role | Executor advertised | Execution adapter | T09/T10 adapter | NGFWID2 dv |
|---|---|---|---|---|
| Default/debug/release | absent | absent | absent | 0 |
| Existing OTA bench | absent | absent | existing bench validation only | 0 |
| `esp32-node-ota-qual` | absent | bound | absent | 0 |
| `esp32-node-ota-qual-dv` | absent | bound | bound | 1 |
| Host E2E | test_fake | IDF shim | IDF shim | test candidate 1 |

The new non-default `esp32-node-ota-qual-dv` environment uses placeholder
credentials, is never exported, and retains the production admission gates.
`NG_OTA_DEFERRED_VALIDATION` is incompatible with `NG_RELEASE_BUILD` and
`NG_OTA_BENCH` at compile time. Only its strong C-linkage
`verifyRollbackLater()` suppresses Arduino's automatic confirmation and
delegates confirmation to the Core. Ordinary non-bench images retain
Arduino's automatic confirmation and are not v1 targets.

## 3. Implementation and ownership

* `ota/post_boot.{h,cpp}`: pure, first-matching-row recovery decisions,
  pre-call T09 guards, post-call confirmation observation and the guard
  that rollback must target the running pending entry. It reuses
  `OtaSwitch::classify`; snapshot equality is never proof of non-selection.
* `ota/ota_core.{h,cpp}`: early recovery, deferred writes after boot identity
  exists, T08–T10, local safety, trial deadline and bounded health scheduling.
* `ota/journal_txn.{h,cpp}`: TRIAL/CONFIRMED/ROLLED_BACK builders and canonical
  encoding of terminal events. The existing writer, selector, validator,
  digest check, receipt matching and retirement rules remain in use.
* `ota/ota_boot_esp.{h,cpp}`: the qualification-only IDF adapter. It obtains
  the running slot/API state and both raw otadata sectors, uses this boot's
  measured image identity, and calls mark-valid/check-rollback/mark-invalid.
* `net/mqtt_client.cpp` and `main.cpp`: the existing application-task owner
  binds the controls, performs recovery before MQTT, runs validation
  outside the pump even while offline, follows restart dispositions and
  emits health observations. Only qual-dv arms the loop watchdog while a
  trial decision is pending.

There is one Core and one journal owner. MQTT callbacks run in the
application-driven pump; the Wi-Fi event task updates the loss counter
and never mutates the session/Core. A fresh boot constructs a fresh Core;
no trial timer or local outcome is carried in RAM across boots.

### Static Session safety and stack reduction

The final `serviceExecution()` does **not** keep a mutable snapshot of the
live session. It passes either the immutable static, zero-initialized
`kNoSession`, or `Tracker::session()`, which returns a
`const Session&` to the application-task-owned Tracker. Both operands of
the conditional are const lvalues: there is no value copy or temporary.
`Core::validate()` consumes the reference synchronously, does not retain it
and does not pump MQTT. The real boot adapter does not re-enter the owner.

The static object's lifetime spans all calls and it has no per-connection
state to clear. The event-task loss barrier makes an unretired Wi-Fi loss
read as no grant. E2E `PLOSS-before/blocked/reconnect` applies a real Hub
grant through the production pump, injects loss before the next validation
unit, runs the unit repeatedly, retires the connection, and reconnects:
no stale confirmation; exactly one confirmation after a fresh session.
Removing the barrier is detected specifically by `PLOSS-blocked`.

On Xtensa the object is 124 bytes in mapped read-only image storage.
The final `serviceExecution` frame is 48 bytes; the retained pre-final
report was 176 bytes. This is a per-function compiler measurement, not a
whole-task high-water measurement.

## 4. Boot, recovery and confirmation behavior

1. `begin()` loads the journal and runs the inherited R-I/R-D1 work.
   `recoverEarly()` then examines the running image and raw otadata before
   MQTT. UNRESOLVED rows can write immediately. A row naming this boot
   waits for D-13's boot identity.
2. At the first CONNACK, `setBoot()` saves the boot identity, reset reason
   and current evidence. The first `service()`, before the first hello,
   performs the deferred recovery row. R-U remains sticky for that boot:
   later availability does not retroactively authorize journal recovery.
   Fresh evidence may still authorize local safety rollback.
3. R-P2/T08 writes TRIAL with this boot's identity and fills `installed`
   only if absent. A failed T08 write requests restart and never confirms.
4. Trial health (§15.3) requires a **GRANTED** answer in this connection
   (§5.9: ota_v=1, registration active, authority ok, echoing this boot,
   sequence and nonce), no fence verdict, and the owner's local application
   readiness (configuration stored, loaded this boot, runtime started).
   Merely reaching setup/loop, opening MQTT, a challenge, an old grant, a
   `recovery_pending`/unknown/removed registration or a fenced/quarantined
   authority is insufficient. Fenced authority still permits evidence flow
   and does not rewrite the transaction's generation, but it is not health.
   Immediately before mark-valid the deadline, health, readiness and the
   owner's loss/connection barrier are sampled again. This local health
   policy is implemented for qualification; it does not claim hardware
   health qualification.
5. The trial deadline is 300,000 ms from boot, including offline time.
   The clock is read again after pre-call observation. A T09 guard that
   positively failed, or the deadline, is T10: attempt rollback without
   creating an outcome event. A guard whose evidence could not be read
   (H(R), API state, raw otadata, running slot) is neither passed nor
   failed: nothing is marked and it is observed again after 1 s.
6. Before mark-valid, require this boot's TRIAL, the destination slot,
   this boot's measured target hash/length, exact target labels, API
   pending_verify and SEL(pending_verify) raw evidence.
7. After mark-valid, require ESP_OK, API valid, the same destination and
   identity, and SEL(valid): intact predicted sequence/state with the
   other sector unchanged. Only then write CONFIRMED. A failed call,
   absent/contradictory observation or failed CONFIRMED write requests
   restart. Recovery may confirm through R-P3 from a later positive
   observation; it does not infer success from the call alone.
8. A pending image without this boot's TRIAL follows §9.4 local safety,
   except while R-P2 legitimately awaits the boot identity before the
   deadline. The supervision is explicit (`Unknown`/`Pending`/`NotPending`
   from the API state and the raw active entry); only a positive
   not-pending observation ends it. Rollback requires positive evidence:
   the raw active pending entry is the running slot (pinned IDF rewrites
   the active entry), the alternate is a selectable entry mapping to the
   **other** slot (PB-6) and the IDF feasibility check passes. Unsafe:
   hold pending, report once, admit no OTA, reassess with a bounded
   backoff. A definite call failure is retried (at most three calls), then
   a plain restart; an uncertain one restarts at once (§15.4). The
   watchdog stays armed while supervised (a hold included).

Recovery uses the contract's exact reason distinctions:

| Evidence | Row/result |
|---|---|
| Raw otadata unread or H(R) unavailable | R-U: no recovery write this boot |
| Foreign otadata | R-F: unresolved/foreign_otadata |
| VERIFIED + ambiguous switch | R-V1: unresolved/switch_ambiguous |
| VERIFIED + positive non-selection | R-V2: failed/switch/interrupted_before_switch |
| SELECTED/TRIAL + positive non-selection | R-S1: unresolved/selection_contradiction |
| Running slot/identity neither recorded source nor destination | R-P1: unresolved/identity_mismatch |
| Destination pending, VERIFIED/SELECTED | R-P2/T08: TRIAL |
| Destination valid, TRIAL, API also valid | R-P3: confirmed by the observing boot |
| Source running, destination aborted | R-P4: trial_reset with TRIAL, otherwise not_confirmed |
| Source running, destination invalid | R-P5: trial_rejected with TRIAL, otherwise rollback_unspecified |
| Source running, destination pending, VERIFIED/SELECTED | R-P6: fallback_boot; never claims the candidate ran |
| Source running, predicted entry not intact, SELECTED/TRIAL | R-P7: rollback_unspecified |
| Remaining selection-proven combinations | R-P8: unresolved/selection_contradiction |

R-Z remains a defensive unclassified branch. With the current exhaustive
classifier, R-U/F/V/S and the SEL/AMBIG branches cover every possible
classification of a post-boot phase; R-Z has no constructible normal input.
Other phases return no post-boot row. Inherited R-J/I/D/Q/A behavior is
covered by the journal/Core/admission suites and the multi-boot tests.

## 5. Events, receipts and false-success prevention

`installed` keeps the admitting boot; `confirmed` names the observing
boot, its reset reason and target identity; `rolled_back` names the
observing boot and the recorded source identity. All events retain
`txn_generation`, including after an association change. An occupied
event is retained byte-for-byte across resets, degraded recovery and
replays. A terminal event is never fabricated for an uncertain identity
or journal.

T11 needs final receipts for every occupied slot. Staged receipts,
wrong digests and partial final masks cannot retire the record. Replayed
confirmations from another boot cannot start health reporting in this
boot. An uncertain T11 write stops immediately; on reboot R-D1 preserves
the survivor's confirmed slot even though the record becomes UNRESOLVED.

After this boot's confirmation has a final receipt, the owner sends
status observations (§15.5): the first 65 s after that receipt, each next
one at least 30 s after the previous actual publication and only with a
strictly greater uptime_s, within 600 s of the receipt, at most 18.
They carry current configuration generation, firmware labels, boot_id
and uptime_s. The existing Hub H3-B checks them; no Hub production logic
was changed. Confirmation moves the operation to verifying, not succeeded.
The E2E proves eventual success with qualifying health observations,
unknown when the node never returns, and health_unconfirmed/unknown when
confirmation arrives but health evidence does not. Old-boot health is
ignored, and a late installed duplicate gets its stored receipt without
changing the operation.

## 6. Behavioral coverage and mutations

The C++ harness installs with the real executor/Core, persists two fake
NVS keys and shim flash/otadata, runs the pinned bootloader model, and
creates a new Core at every simulated boot. The Python E2E uses a new node
process per boot, persisted device/journal files, production MQTT owner,
real ESP adapters over the IDF shim, and the production Hub database,
admission, ledger and health lifecycle under an injected test gate.

| Contract/boundary | Permanent coverage |
|---|---|
| First-match recovery, both positive and contradictory evidence | `RT-*`, `G1/G2/G3`, `RB-source-hash/RB-no-claim` |
| Multi-boot success, T08/T09, final receipts, ordinary later boot | `A-*`; E2E `PA-*` |
| T08 definite/torn write, restart before any retry | `T08-*`; E2E `PT08-*` |
| T09 definite/torn write after VALID, R-P3 versus degraded recovery | `T09-write-stop/no-retry/recovered/degraded` |
| Every pre/post slot, identity, API/raw-read/sequence/CRC/other-sector fault; fresh deadline | `GUARD-*`, `OBS-*`, `HEALTH-*` |
| Health failure, failed labels, offline/no-MQTT deadline | `B1/B2/B3`; E2E `PB-health` |
| Crash before/after TRIAL, fallback without candidate execution | `C1/C2/N1/N2`; E2E `PB-crash/early/never` |
| Journal and mark-call fault sweeps across cuts/reboots | 22 `D-*` cases, immutable-event/truthfulness/quiescence assertions |
| Lost SELECTED after switch, installed reconstruction | `LOST-T06-trial/confirm/rollback` |
| R-U, later readable evidence, rollback impossible, failed rollback | `H1`, `RU-sticky/safety`, `HOLD-source`, `D-mi*` |
| Receipt replay, staged/wrong/partial receipts, uncertain retirement | `E-*`; E2E `PE/PL` with Hub restart |
| New generation and fenced grant during trial | `F-*` |
| Repeated boots and unknown schema preservation | `J-*`, `M-*` |
| Mark error, error after write, erase cut, later recovery | `D-mv*`; E2E `PI-*` |
| Pending-loss Session ownership/reconnect | E2E `PLOSS-*` |
| Remediation (§15): GRANTED/readiness/fence health, boundary loss, inconclusive supervision, rollback retry/hold/alternate, startup backstop, health pacing, restart budget | `H-*`, `W-boundary-*`, `I1..I4-*`, `SV-*`, `R1..R7-*`, `S-*`, `C-*`, `B-*`; E2E `PH-*`, `PW-*`, `PU-*`, `PS-*`, `PR-*`, `PC-*`, `PD-*` |
| No confirmation/success from silence or stale health | E2E `PA-2`, `PM-*`, `PL-2` |
| Build role, NGFWID2 dv, non-export and production gates | Hub provenance/execution tests; strict objects and offline image checks |

`firmware/test/post_boot_mutations.py` builds the unchanged suite first,
then compiles each exact-anchor mutation outside the source tree. It
retains compile/link/run logs and JSON results. A detection requires exit 1
with a failing test assertion; compiler failures, setup failures, crashes
and timeouts are errors, never kills.

**56/56 mutations detected** in the remediated package (§15.7), no
survivors; the 40 below plus 16 for the reviewed defects. The original 40: T08 retry, T09 call-result and
observation bypasses, failed-write continuation, deadline omissions,
missing/stale health, R-U recovery in the same boot, disabled safety,
rollback retry loops, R-P2/R-P3 false transitions, rollback reason errors,
identity/label/boot/state guards, foreign/blank otadata, wrong event boot
or generation, receipt digest/partial-mask errors, lost replay, premature
or old-boot health, and journal uncertainty treated as retryable.
The uncertainty mutant initially survived the eventual-outcome checks;
`E-t11-uncertain` now directly detects the missing immediate restart.
The final complete run is retained in `mutations-final/`.

One additional owner mutation removes the pending-loss empty-session
selection. Its unmutated control passes and the mutant fails
`PLOSS-blocked`. Reproduction and logs are in
`tooling/owner_mutation.py` and `owner-mutation/` in the evidence directory.
The remediation adds five owner (net/mqtt_client.cpp) mutants killed by
the production-Hub E2E with passing controls (§15.7).

## 7. Final regression and build evidence

> Superseded for the current source by §15.7 (evidence root
> `~/nodegarden-ota-p4-remediation-20261122/`). The table below is the
> 2026-11-17 state that the independent review examined.

Evidence root: `~/nodegarden-ota-p4-evidence-20261117/`.
Final source hashes and the unstaged diff are under `git/`; tooling and
commands are retained under `tooling/`. Neither the artifacts nor the
evidence directory is a release export.

| Check | Result |
|---|---|
| Firmware runner | 42 passed, zero failed, zero skipped |
| Post-boot C++17 and C++11 ASan/UBSan | 386 checks each, zero failures |
| Post-Boot E2E | 76/76 |
| Execution E2E | 77/77 |
| Admission E2E | 56/56 |
| Behavioral Core mutations | 40/40 assertion detections |
| Pending-loss owner mutation | 1/1 assertion detection; unchanged control passes |
| Hub selection (26 files) | 1,533 passed, 19 skipped, 4 failures + 4 setup errors |
| Same eight environment failures on d223602 | reproduced; missing `mosquitto_passwd` |
| Strict Xtensa gnu++11 | 33/33 sources per variant, release/qualification/qual-dv; zero warnings |
| Full offline links | 164 compilation commands per variant, all link successfully |
| Images | all three pass canonical image, identity, expected dv and slot checks |

The sandbox initially blocked Hub loopback sockets and LeakSanitizer.
Final reruns used the necessary access; sanitizer checks were not disabled.
The eight remaining Hub failures are baseline-identical; see
`logs/environment-comparison.json` and `logs/baseline-environment.log`.
This does not describe the Hub selection as wholly green.

### Offline build provenance and limits

The pinned toolchain/framework/dependencies and recorded PlatformIO
verbose commands are reused from the accepted build evidence. Fresh
source copies are compiled and linked in `build/<variant>/firmware/`.
Strict builds add `-Wall -Wextra -Werror -fstack-usage`. The replay compiles
all current application sources, adding new sources to the recorded link.
Each variant's `commands.log`, `strict.log`, `link.log`, objects and ELF are
retained. Esptool 4.11.0 produces ESP32 DIO/40 MHz/4 MB images; the partition
table is the repository's pinned release table.

This is **offline compile/link/image evidence**, not a successful normal
PlatformIO package-resolution/export run and not an operational image.
The copied build's labels are `0.1.0/nogit`; no distributable build identity
is claimed. The strict variants use their respective actual executor and
deferred-validation defines.

Each image has exactly one NGFWID1 and NGFWID2, matching labels and the
expected target/protocol sets. The opposite dv expectation is rejected.
The slot size is 1,310,720 bytes.

| Variant | Image bytes | Slot free | dv | SHA-256 |
|---|---:|---:|---:|---|
| Release | 1,175,632 | 135,088 | 0 | `15caa383959fd0b9e4b464c9216869d9034118d1e411c53ead89e52c3d04d728` |
| Qualification | 1,182,864 | 127,856 | 0 | `bcb1d5d09dc3f084b643f86399acd2506607e12e067b8428d288c5b809083284` |
| Qual-dv | 1,183,904 | 126,816 | 1 | `c3f08673e592aa5cae95e51fa10b887c749e2db8a4604ac3da86f701f84f6424` |

Application-object symbol checks show no executor writes or trial mark
calls in release; execution calls only in qualification; trial mark calls
and loop-watchdog binding only in qual-dv. Framework archive code may
contain its own Arduino auto-validation calls. Release/qualification use
the weak default `verifyRollbackLater`; qual-dv has the strong unmangled
C symbol. These are role checks, not evidence of production enablement.

## 8. Resources

> The 2026-11-17 measurements follow; the remediated sizes and frames are
> in §15.8.

Offline ELF section sizes:

| Section | Release | Qualification | Qual-dv |
|---|---:|---:|---:|
| .dram0.data | 29,456 | 29,512 | 29,512 |
| .dram0.bss | 49,816 | 52,992 | 53,040 |
| Static DRAM total | 79,272 | 82,504 | 82,552 |
| .iram0.text | 89,611 | 89,611 | 89,611 |
| .flash.text | 846,407 | 852,211 | 853,027 |
| .flash.rodata | 202,536 | 203,904 | 204,136 |

Relative to the accepted Package 3 measurements in Firmware Execution §11,
static DRAM grows by 216 bytes in release and qualification; qual-dv
uses 264 bytes more than accepted qualification. Image growth is 6,560,
6,464 and 7,504 bytes respectively (qual-dv compared to qualification).
The Core is 14,272 bytes and the qual-dv boot adapter is 44 bytes.
New recovery/validation state and buffers are bounded/static; no new
application heap allocation is introduced. Existing MQTT, NVS and IDF
internals still use their own memory.

Qual-dv compiler frames: serviceExecution 48 B, recoverEarly 64 B,
postBootRow 96 B, validate 160 B, confirmTrial 176 B,
rollbackOrHold 176 B, terminal-event encodeSlot 384 B. The inherited codec,
writer and framework frames also contribute to nested calls. These
numbers are not summed into a claimed worst-case task-stack bound.
The prior 176 B serviceExecution frame is superseded by the final 48 B
measurement. Raw .su, nm, section and application-call reports are retained.

Hardware qualification still owns actual stack high-water marks,
heap minima, flash/NVS latency, task-watchdog behavior, power cuts through
erase/program, scheduler/lwIP behavior and real bootloader fallback.
The five-second loop watchdog is now armed at the first loop pass, and a
positively pending image is covered from the first statement of setup()
by the startup backstop (§15.1 finding 3); the backstop's real timing is
an F1-D item.
The 300-second health deadline and health policy need qualification.
The accepted executor's synchronous tcpip mailbox hop is also still an
unbounded scheduler wait; its clarified source comment adds no new behavior.

## 9. Reproduction and acceptance handoff

With pinned ArduinoJson/espMqttClient available under firmware/.pio and a
Hub Python environment:

```sh
HUB_PYTHON=/path/to/hub/python scripts/ci/run-firmware-host-tests.sh
python3 firmware/test/post_boot_mutations.py --output /path/to/mutation-evidence
```

The runner covers both C++ standards, sanitizers, all three cross-language
drivers and the behavioral mutations. Source-freeze comparisons verify
that the final build's application source matches the worktree. The
evidence tooling additionally records the 26-file Hub selection, its
baseline environment comparison, offline builds, image checks and the
owner mutation.

Independent review should verify the whole uncommitted Package 4 diff,
including the untracked source/tests, T08 restart fix, static Session
lifetime, multi-boot reason distinctions, immutable replay, journal
uncertainty and build-role restrictions. The accepted Package 3 document
is historical context; its “remaining Post-Boot” list is implemented here,
without reopening B-1 or M7.

Remaining work is the requested independent acceptance decision and
separately authorized hardware/production qualification. It is not
authorization to stage, commit, push, flash, enable a gate or start
Package 5.

> **Documentation completion (2026-11-20).** Sections 10–14 were added to
> cover deliverable items that §1–§9 did not state: bootloader evidence,
> image-role/downgrade compatibility, hardware-only gates, exact changed
> files and owner decisions. Before adding them, every changed and
> untracked file except this document was re-hashed against
> `git/changed-sha256.json`: **28/28 identical**. The tracked diff equals
> `git/tracked.patch` and the index is still empty. The test, build and
> mutation evidence of §6–§8 therefore still describes the code. Only this
> document changed. Its own hash in `changed-sha256.json` is now stale.

## 10. Pinned bootloader support and configuration evidence

Independently re-derived from the pinned packages
(`framework-arduinoespressif32 3.20017.241212+sha.dcc1105b`,
`esp_idf_version.h` 4.4.7). Retained in
`~/nodegarden-ota-p4-evidence-20261117/bootloader/` (`MANIFEST.sha256`).

| Question | Finding | Evidence |
|---|---|---|
| Rollback in the configuration | `CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE=y`, `CONFIG_APP_ROLLBACK_ENABLE=y`; anti-rollback, factory reset and test app off; bootloader WDT 9 s; task WDT 5 s with panic, idle check on CPU0 only; `CONFIG_OTA_ALLOW_HTTP` off | pinned `tools/sdk/esp32/sdkconfig` (sha256 `a4fe490a…`), `sdkconfig-rollback.txt` |
| Rollback compiled into the shipped bootloader | `bootloader_dio_40m.elf` (`a22955bf…`) → pinned esptool `elf2image` → `3d234a74…`, **byte-identical** to the tracked `hub/firmware_targets/esp32/bootloader.bin`. `bootloader_utility_get_selected_boot_partition` contains, per sector, `bnei a8, 1` → `movi.n a8, 4` → `call8 write_otadata` (PENDING_VERIFY → ABORTED), and after selection `movi.n a8, 1` → `write_otadata` (NEW → PENDING_VERIFY) | `get_selected.dis`, `nm.txt`, `regen-bootloader.bin`, `sha256.txt` |
| otadata selection | Selectable = `seq ≠ 0xFFFFFFFF`, CRC correct, state ∉ {INVALID, ABORTED}. Active = higher seq, sector 0 on a tie. Slot = `(seq − 1) % 2`. With no selectable entry and no factory app, `ota_0` is tried. A blank/CRC-bad pair then gets `{1, VALID}`. A failed load falls back to lower, then higher slots with otadata unchanged. This is the shim's `bootloaderBoot()` and `firmware/scripts/otadata.py`. | cached v4.4.7 `bootloader_utility.c` (`3850c010…`), `bootloader_common_loader.c` (`41750a5e…`) |
| App-side confirmation APIs | `libapp_update.a` exports `esp_ota_mark_app_valid_cancel_rollback`, `esp_ota_mark_app_invalid_rollback_and_reboot`, `esp_ota_check_rollback_is_possible` and `esp_ota_get_state_partition`. As pinned (`esp_ota_ops.c`, `559f0a03…`; its LOGE strings occur in the archive), **both mark calls rewrite the ACTIVE entry in place, whichever partition runs**. `get_state_partition` returns the first CRC-intact sector whose `(seq − 1) % 2` is the partition. Rollback is possible only when the other sector is selectable and its image validates. | header doc comments; cached source |
| Arduino startup | `initArduino()` confirms a PENDING_VERIFY image before `setup()` unless a strong C-linkage `verifyRollbackLater()` returns true. **Pending validation is observable only in builds that override it.** Here that is qual-dv for T09; bench builds have their own policy. | pinned `esp32-hal-misc.c:202–239` |

**What the contract relies on.** It relies on native bootloader rollback (PENDING_VERIFY → ABORTED on an
unconfirmed reset, NEW → PENDING_VERIFY on selection). It also relies on
application-directed mark valid/invalid through the pinned IDF calls.
There is no custom otadata writer (§0.5 item 5). The Core uses the extra
raw guards because the pinned calls rewrite the active entry. Before
mark-valid it requires SEL(pending_verify). Before mark-invalid the
active pending entry must be the running slot.

**Not established by any of this:**

* which bootloader is actually on deployed nodes (only the Hub factory
  flash is known to write `3d234a74…`);
* real rollback on hardware;
* power loss inside `write_otadata` or the mark calls' erase/program.

Therefore **H-1 and F1-A2 remain prerequisites** (§12). The bootloader,
sdkconfig, partition table and flashing requirements were not changed.

## 11. Image roles and downgrade compatibility

* **Only `esp32-node-ota-qual-dv` is a valid v1 target.** It is
  NGFWID2 `dv=1` and implements T08–T10, and D6 refuses every `dv=0`
  candidate. If a `dv=0` image were selected anyway, Arduino would confirm
  it before `setup()`. Recovery then sees SELECTED + D-ok + VALID without
  TRIAL. That is R-P8 UNRESOLVED (`RT-P8s`), never `confirmed`.
* **Bench images now declare `dv=0`.** They override
  `verifyRollbackLater()` but confirm by timer, not T09 (§14 PB-4).
* **Sources.** Every image that can write T01 links the same Core, so it
  contains the post-boot rows. A rollback to the source recovers its own
  transaction (K: `C1/C2/N1`, E2E `PB-*`).
* **Package 3-only qualification images** were never exported. Such an
  image leaves VERIFIED/SELECTED/TRIAL untouched: the journal stays
  `active` and OTA is refused, which fails closed.
* **Pre-F1 images**, such as the NGFWID1-only seed, never read `ng_ota`.
  The journal survives untouched, and the Hub sees no event and reaches
  `unknown` by deadline. Neither path can produce a false
  confirmation. Execution-bearing downgrades to these images are outside
  the v1 path: they can never be v1 targets (D6, B-2 item 5).
* **Unknown journal schema** is FUTURE → S2 `unreadable`: never
  rewritten, and a pending trial does not confirm (R-J3, `M-1..3`).
* **NVS engine format** is unchanged (pinned framework, R-J6).

## 12. Remaining hardware-only qualifications

None of these were performed; all stay open:

* **H-1:** factory flash / otadata qualification.
* **F1-A2:**
  * both slot directions;
  * first USB boot `valid`;
  * first-cycle rollback;
  * fallback state;
  * sequence reuse;
  * the actually installed bootloader.
* **F1-C:** downloader and lwIP behaviour; `esp_image_verify` versus the
  D4 port.
* **F1-D:**
  * the trial health policy and its 300 s deadline;
  * loop-watchdog timing over the whole pending window, and the startup
    backstop (esp_timer one-shot at 300 s, armed before provisioning) on
    the device, including the provisioning-halt path;
  * application readiness (configuration loaded, runtime started) as the
    health input, slow healthy startup and Hub outage behaviour;
  * blocking calls;
  * stack/heap high-water.
* **F1-E:**
  * power cuts in both NVS keys and both otadata sectors, including inside
    mark valid/invalid and between a failed mark-invalid and its retry;
  * persistent NVS write failure on a valid source (the PB-7 budget) and
    RTC no-init retention across esp_restart/watchdog/power-on;
  * wear;
  * RNG.
* **Q2 / F1-E end-to-end:** real broker, real Hub, real bench device.
* **A normal PlatformIO build:** only the offline replay was done (§7).

## 13. Exact changed files and Git status

> The list below is the 2026-11-17/20 state. The remediated state (20
> modified + 10 untracked, +1,572/−82 tracked) is in §15.9.

Branch `feature/alpha-ota` at `d223602` (DCO-signed). **Nothing staged or
committed; no push, fetch, merge or rebase.** `git diff --shortstat`:
20 files changed, +1,211 / −82. There are 8 untracked files.

* **Modified (20):**
  * build: `firmware/platformio.ini` (qual-dv env),
    `firmware/scripts/ota_slot_gate.py`, `firmware/src/build_identity.cpp`
    (dv rule);
  * firmware: `firmware/src/main.cpp`, `firmware/src/net/mqtt_client.{h,cpp}`,
    `firmware/src/ota/journal_txn.{h,cpp}`, `firmware/src/ota/ota_core.{h,cpp}`,
    `firmware/src/ota/ota_exec_esp.cpp` (two comments only);
  * tests: `firmware/test/admission_e2e_node.cpp`,
    `firmware/test/idf_shim/{esp_err.h, esp_ota_ops.h, idf_shim.h, idf_shim.cpp}`,
    `firmware/test/test_ota_execution.cpp`,
    `hub/tests/test_firmware_build_provenance.py`, `hub/tests/test_ota_execution.py`;
  * CI: `scripts/ci/run-firmware-host-tests.sh`.
* **Untracked (8):**
  * this document;
  * `firmware/src/ota/{ota_boot_esp, post_boot}.{h,cpp}`;
  * `firmware/test/{test_ota_post_boot.cpp, post_boot_e2e.py, post_boot_mutations.py}`.
* **Not touched:** Hub production code, migrations (M7 not activated),
  bootloader, `partitions.csv`, sdkconfig, pinned libraries, the release
  seed, `main` and D4.5.2. The normative architecture document was not
  edited. The decisions in §14 are recorded here for the owner, not
  applied to it.

## 14. Unresolved normative dependencies and owner decisions

Updated after the independent review's recommendations (its "Seven
decisions for the owner"). **No decision below is approved by this
document.** Each is classified as: a **normative approval** the package
needs before acceptance; a **behaviour changed** because a defect was
demonstrated; a **hardware-only** obligation; or a **deferred** product
choice. Proposed wording is offered for the owner to accept, amend or
reject.

| PB | Classification | Status in this package |
|---|---|---|
| PB-1 | behaviour changed (re-review R-2) + normative approval | T08 deadline enforced at the write (§16.4); wording §16.11 |
| PB-2 | behaviour changed (A1, A2, Wi-Fi) + normative approval + hardware (F1-D) | predicate tightened; approve predicate and 300 s |
| PB-3 | behaviour changed (C) + normative approval + hardware (Q2) | pacing fixed; approve best-effort policy |
| PB-4 | clarification approval | unchanged |
| PB-5 | behaviour changed (B2, re-review 5) + narrow policy approval + hardware (F1-A2/E) | bounded retry, reassessment and the T10/§9.4 latch (§16.1) |
| PB-6 | behaviour changed (alternate) + approval + hardware (F1-A2) | alternate-slot guard added |
| PB-7 | behaviour changed (B1, re-review R-1) + **§7.3 amendment required** + hardware (F1-E) | narrowed to storage-only restarts with a fresh witness (§16.3); amendment wording §16.11 supersedes the one below |

* **PB-1: timing of the boot-ID rows** (§9.1 Amendment B, D-13, §9.3
  R-V2/R-P2..R-P7, §9.4, T08). *Implemented (unchanged):* UNRESOLVED rows
  run before MQTT; rows naming this boot run in the first `service()` after
  the initial CONNACK, before the first hello and before any grant or
  admission is consumed. While R-P2 waits for a CONNACK, §9.4 waits only
  until the trial deadline; after it, local safety applies (no T08). A
  non-durable T08 restarts.
  *Proposed wording:* "Amendment B item 6 is extended to the post-boot
  rows that name the current boot (R-V2, R-P2..R-P7) under the same
  completion barrier. An R-P2 that awaits the boot_id defers §9.4 at most
  until kTrialDeadlineMs after boot; T08 is never written after that
  point. A T08 that is not DURABLE stops OTA work and restarts."
  *Alternative:* run §9.4 immediately when no CONNACK exists (a healthy
  candidate without a Hub then always rolls back).
* **PB-2: trial health and deadline** (§0.5 invariant 3, §8.1 T08–T10,
  F1-D). *Changed because of findings A1/A2/Wi-Fi;* the predicate is in
  §15.3. *Proposed wording:* "T09 'health passed' holds when, in the boot
  that wrote TRIAL and before kTrialDeadlineMs (300 s) from boot: (a) the
  live connection's applied grant is GRANTED (§5.9); (b) it is no fence
  verdict and no fence is stored; (c) the application is locally ready:
  the configuration the node had at T01 is stored, loaded this boot and
  its configured runtime started; (d) immediately before the mark-valid
  call the deadline, (a)–(c) and the absence of a pending link loss on
  that connection are sampled again. A T09 guard whose evidence was not
  read is neither passed nor failed; it is observed again until the
  deadline. Expiry is T10." *Alternatives:* add service-specific checks
  (camera, sensor buses) to (c); confirm offline on (c) alone (the Hub
  would not have seen the running identity); a different budget than
  300 s (it is a proposed budget, not a derived safety limit). *Behaviour
  change to note:* a fenced authority no longer counts as health
  (previously `F-4` confirmed under it). *Hardware:* F1-D slow healthy
  startup and Hub outage.
* **PB-3: health observations** (H3-B §2.4.7/§2.4.8, §10.4/§10.6 M5).
  *Changed because of finding C* (§15.5). *Proposed wording:* "Health
  observations are best effort: the first at least 65 s after this boot's
  confirmed final receipt, each next one at least 30 s after the previous
  publication and only with a strictly greater uptime_s, while less than
  600 s after that receipt, at most 18. They are not retransmitted beyond
  MQTT QoS 1. Without two counted observations the Hub's existing
  deadline yields `unknown/health_unconfirmed`." The Hub's two-observation
  rule, deduplication and window are unchanged. *Hardware:* Q2 transport.
* **PB-4: bench `dv`.** Unchanged: bench images declare `dv=0` because
  their timed confirmation is not T09; only qual-dv is `dv=1`. *Decision:*
  confirm (changes only bench NGFWID2 bytes).
* **PB-5: failed or impossible rollback** (§8.1 T10, §5.5.6, §9.4, §9.5).
  *Changed because of finding B2* (§15.4); the permanent no-retry hold is
  withdrawn. *Proposed wording:* "Before every mark-invalid call the
  running entry, the alternate and feasibility are re-observed. A call
  whose failure left both raw entries byte-identical is retried after
  15 s, at most three calls per boot, then the node restarts so the
  bootloader aborts the pending entry. A failure after which the raw
  entries changed or cannot be read restarts at once and is never
  retried. When no distinct viable alternate exists the image stays
  pending (hold), OTA is refused, the hold is reported once and
  reassessed with a backoff of 15 s doubling to 300 s. No call result is
  a rollback outcome; the next boot's §9.3 row decides." *Hardware:*
  F1-A2/F1-E mark interruption and fallback.
* **PB-6: extra raw guards.** *Changed because of the alternate finding.*
  SEL(pending_verify) before mark-valid; active pending entry = running
  slot **and** the alternate selectable entry maps to the other slot
  before mark-invalid. These only strengthen the contract for the pinned
  API. *Decision:* approve the guard set. *Hardware:* both slot directions.
* **PB-7: persistent journal failure on a valid source** (§7.3 caller
  rule, §7.4 S9, §8.1 T12, §9.1/§9.3 R-D1, §9.5). *Changed because of
  finding B1;* this deviates from the literal §7.3 rule and **needs an
  owner amendment before acceptance**. *Proposed amendment to §7.3:*
  "When a boot began on a running image positively not pending_verify
  (API state and raw active entry), at most three consecutive
  UNCERTAIN/invariant restarts are performed. The count is kept in RTC
  memory that survives a software reset but not power-on and is never
  OTA evidence. The next such request performs no restart: OTA work stops
  for that boot (no further journal write, event, mark or consequential
  OTA step), the journal is left as found and the device continues its
  non-OTA operation. A boot that runs 600 s without such a request clears
  the count. An image that is pending_verify, or not positively known not
  to be, restarts as before." *Alternatives:* unbounded restarts (status
  quo: a storm); longer fixed delays (still loses the service, per the
  review); an explicit service mode that also stops the application (more
  conservative, less available); a budget of one (less tolerance of a
  single transient fault). *Hardware:* F1-E NVS behaviour and RTC
  retention.

Also unchanged:

* B-1 stays deferred (no bench activation);
* M7 is not activated;
* Firmware Execution B-2 and approvals A/B are untouched;
* `executor: ready` is never advertised; no production gate is enabled.

## 15. Independent acceptance remediation (2026-11-23)

Review: `~/nodegarden-ota-p4-independent-20261122/` (`ACCEPTANCE.md`,
`EVIDENCE.md`, `MUTATIONS.md`, `probes/`, `logs/`), read in full together
with its probes. Remediation evidence:
`~/nodegarden-ota-p4-remediation-20261122/`. The worktree before any
remediation edit is preserved there in `baseline/` (HEAD, status,
`tracked.patch` sha256 `dfbb5ef5…`, `untracked.tgz` `4e9f8cc2…`, 28 path
hashes).

### 15.1 Findings and closure

Line numbers are the reviewed snapshot's.

1. **High: a Hub grant could confirm a candidate that lost its
   configuration** (finding group A). *Cause:* `validate()` accepted
   `evidenceFlows(s)` (any registration/authority) as health
   (`ota_core.cpp:1199`) and had no local readiness input. *Change:*
   `Core::trialHealthy` = `granted(s)` ∧ no RAM or stored fence ∧ the
   owner's `app_ready()`; bound through `OtaPorts::app_ready` and
   `bindBoot(…, app_ready)`; unbound means never ready. Production
   `main.cpp appReady()`: `ConfigHandler::isProvisioned()` ∧ the stored
   configuration was loaded this boot with a well-formed registration
   identity (`ConfigIdentity::effective().known`; formerly `s_cfgKnown`,
   which issue #48 showed set even when the generation was empty) ∧ the
   scheduler was built from it ∧ the whole configuration was applied from
   one parse of the stored document (`applyStoredConfig()`: scheduler,
   camera block or its absence, identity; a camera member that could not be
   applied is not ready, camera hardware that did not come up is not judged
   here, R4 F3) ∧ no newer configuration has been committed this boot
   (`ConfigIdentity::superseded()`: the restart that applies it is pending,
   R4 F2). Each configured device must have its runtime entry: a device
   whose driver cannot be constructed (a historical `generic_i2c`) makes
   `Scheduler::begin()` report an incomplete application (R4c F3; a sensor
   that does not answer is a reading, not judged here). The configuration's
   restart waits while the Core supervises the pending image
   (`NgMqtt::restartSelection(connected, applicationRestart)`: TRIAL, a
   rollback HOLD); a superseded trial is then rejected by T10 at the
   deadline, or held while the alternate is unsafe, and the Core's own
   restart applies the committed configuration (R4c F2.2). The barrier
   holds new identity-bound OTA work only (`ota`, an authorizing
   `ota_authorize`, `baseline`); a grant's T16 fence still runs (R4c F2.1).
   Every trial comes from a configured source: a v1 `ota`
   reaches T01 only on the provisioned command topic, which an
   unprovisioned node does not subscribe. *Regressions:* `H-recovery-
   pending`, `H-unknown-registration`, `H-removed`, `H-quarantined`,
   `H-fenced`, `H-config-lost*`, `H-fence-*`, `H-late-ready-*`,
   `H-unbound`, `F-4`; E2E `PH-uncfg-*` (genuine `recovery_pending` grant,
   no mark, T10 at the deadline, source reports `trial_rejected`) and
   `PH-app_fail-*` (genuine `active` grant, required service failed).
2. **High: a trial could lose its deadline and recovery worker** (group A).
   *Cause:* `pending_` came from one API observation at boot
   (`ota_core.cpp:1179`) and any non-pending API read at T10 cleared it
   (`:1256`). *Change:* explicit `OtaPostBoot::Supervision`
   (`Unknown`/`Pending`/`NotPending`) from the API state **and** the raw
   active entry; `Unknown` is re-observed every 1 s and never ends the
   supervision; `Guard::Unavailable` marks nothing; `rollbackCheck()`
   `Unavailable` re-observes. R-U stays sticky for journal writes.
   *Regressions:* `I1-*` (reviewer case 1), `I2-*` (permanent failure,
   then recovery), `I3-*` (reviewer case 2), `I4-*`, `SV-*`,
   `OBS-1-{1,4,5}-wait`, `OBS-1-10`; E2E `PU-1..4`. The shim gained
   `state_read_fail` (NOT_FOUND for an existing entry, as pinned IDF does
   on a failed read), which the reviewer noted was not modelled.
3. **High: a startup failure could strand the pending candidate**
   (`main.cpp:288` halt before OTA start). *Change:* qual-dv calls
   `OtaBootEsp::armStartupBackstop(300 s)` as the first statement of
   `setup()`. Only on a positively pending image (up to three
   observations) a one-shot `esp_timer` restarts the device at boot+300 s
   unless the first `loop()` pass, with the Core started, disarms it; the
   bootloader then aborts the pending entry. The loop watchdog is armed at
   that first pass instead of mid-setup. A valid source is never armed, so
   its provisioning halt stays a deliberate degraded mode. *Regressions:*
   `S-1..S-4` (arming logic on the shim). The timer and `esp_restart` are
   ESP-only: strict compile and the qual-dv link reference
   `esp_timer_create`/`esp_timer_start_once` only in that role. *Residual:*
   with the API state and raw otadata both unreadable at the first
   instruction three times, nothing is armed; actual timing is F1-D.
4. **High: persistent UNCERTAIN writes rebooted a valid source without
   bound** (group B1, PB-7). *Change:* `ota/restart_budget.{h,cpp}`, a
   12-byte RTC no-init cell owned by `main.cpp`, consulted by the owner
   (`decideStorageRestart`) only when this boot began on a positively
   not-pending image: three restarts, then no restart, OTA stopped (Core
   halted), journal left as found; cleared after 600 s without a request;
   garbled (power-on) reads as zero. Pending images always restart.
   *Regressions:* `B-0..B-5`; E2E `PS-0..PS-9` (ten boots: restarts
   `[1,1,1,0,0,0,0,0,0,0]`, Core halted every boot, source stays ota_0
   VALID, the survivor key byte-identical, Hub stays `installed`; healthy
   storage then R-D1 durable and the automatic baseline without a
   restart; settle clears; garbled cell; a pending candidate with a spent
   budget still restarts).
5. **Medium: rollback hold conflated unsafe, transient and uncertain**
   (group B2, PB-5). *Change:* §15.4. *Regressions:* `R1-*` (reviewer
   case), `R2-*`, `R3-*`, `R4-*`, `R5-*`, `R6-1`, `D-mi0/1`, `HOLD-source`;
   E2E `PR-transient-*`, `PR-persistent-*`.
6. **Medium: two selectable sectors could name the same partition**
   (PB-6). *Change:* `OtaPostBoot::alternateDistinct()` in
   `rollbackCheck()`. *Regressions:* `R7-1` (reviewer case: IDF
   feasibility true, no mark-invalid, hold), `SV-10..14`.
7. **Medium: a Wi-Fi loss during T09's hardware read did not stop it.**
   *Change:* `confirmTrial()` samples the deadline, health, readiness and
   the AuthorityProbe (no loss pending, live connection = the grant's)
   right before `markValid()`; on failure no decision, TRIAL kept.
   *Regressions:* `W-boundary-1/2`; E2E `PW-1..3` (the reviewer's probe as
   a permanent harness seam). A loss after that sample cannot be excluded;
   it is the defined decision boundary.
8. **Medium: nine health reports with the same uptime** (group C, PB-3).
   *Change:* §15.5. *Regressions:* `A-16`, `C-burst/pace/window/distinct`;
   E2E `PA-10..12b`, `PC-0..7`.

### 15.2 Reviewer probes, before and after

Re-run on the remediated code with only mechanical adaptation (five-
argument `bindBoot`; harness knob names; asserts encoding the defect turned
into printed results). Outputs: `repro/`.

| Probe | Reviewed result | Now |
|---|---|---|
| unconfigured Hello, genuine `recovery_pending` grant | mark-valid 1, Hub `verifying` | mark-valid 0, pending, T10 at deadline |
| transient invalidation error, 24 min | 1 call, no restart, pending | 2nd call after 15 s lands; restart; next boot `trial_rejected` |
| no loadable source | UNRESOLVED next boot | unchanged (correct) |
| same-slot alternate | mark-invalid 1, restart, UNRESOLVED | mark-invalid 0, no restart, hold; an external reset still UNRESOLVED (no invention) |
| startup API read unavailable, later pending | unscheduled 25 min | supervised; T10 rolls back at the deadline (`I1` confirms when healthy) |
| one API error at T10 | supervision cleared, holds 0 | re-observed after 1 s; rolls back |
| first decision after a skipped 2³² ms | valid call 1 | unchanged; documented clock limit (§15.10) |
| PB7, permanent UNCERTAIN, 7 (now 10) boots | restart every boot | restart boots 1–3; boots 4–10 no restart, OTA halted |
| receipts: reconnect at 548 s | nine reports at 553, Hub counts 1, `unknown` | one at 553, a second 30 s later; Hub counts 2, `succeeded` |
| Wi-Fi loss during observation | CONFIRMED with one mark | no mark; reconnect confirms |
| SQLite abort at slot-3 receipt | installed, then replay → verifying | unchanged (correct) |

### 15.3 Trial health semantics (as implemented)

A received Hub response is not health. `T09` is attempted only when, in
the boot that wrote TRIAL and before 300,000 ms from boot:

1. the applied grant is **GRANTED** in the live connection: ota_v 1,
   registration `active`, authority `ok`, echoing this boot id, conn_seq
   and session nonce. A challenge, a repeated or earlier grant,
   `recovery_pending`/`unknown`/`removed`, `fenced_*`/`quarantined` do not
   count. A new generation (`o > oa`, §5.4) does count; the transaction
   keeps `txn_generation` (`F-1..3`);
2. no fence verdict is held in RAM and none is stored;
3. the owner reports local readiness (configuration stored, loaded this
   boot, configured runtime started);
4. every T09 guard holds on evidence read now; unread evidence waits;
5. at the decision boundary the deadline, 1–3 and the owner's
   loss/connection barrier hold again; then `markValid()`; CONFIRMED only
   on the positive post-call observation (unchanged).

Expiry, or a guard that positively failed, is T10. Nothing confirms
offline; a Hub outage longer than the window rolls back (PB-2).

### 15.4 Rollback, hold and retry (PB-5/PB-6)

Every decision re-observes first, then `rollbackCheck()`:

* `Unavailable` (inconclusive): no call, re-observe after 1 s;
* `NotPending`: the supervision ends;
* `Unsafe` (the active entry is not the running pending one, the
  alternate is not a selectable entry of the other slot, or the IDF
  feasibility check is false): hold pending, refuse OTA, count/report
  once, reassess after 15 s doubling to 300 s; a later `Safe` leaves the
  hold;
* `Safe`: `esp_ota_mark_app_invalid_rollback_and_reboot()`. On the device
  it returns only on failure. Then the raw entries are read again:
  * both byte-identical (**definite failure**): retry after 15 s, at most
    three calls per boot, then a plain restart (the bootloader aborts the
    pending entry; the next boot reports R-P4 `trial_reset`);
  * changed or unreadable (**uncertain**: INVALID landed behind an error,
    erased, torn): restart at once, never another call; the next boot
    reports what it observes (R-P5 / R-P7).

No API result is a rollback outcome.

### 15.5 Health cadence and Hub reconciliation (PB-3)

The Core arms only for this boot's confirmation after its final receipt.
It allows the first observation at arm+65 s, each next one at least 30 s
after the previous **actual** publication, while arm+600 s has not passed,
at most 18. The owner sends one only if uptime_s (64-bit `esp_timer`,
no 49-day wrap; millisecond spans are wrap-safe) is strictly greater than
the previous one, and records time and uptime when it publishes. Overdue
observations never drain at once. A new boot never inherits the arming.
The Hub is unchanged: two distinct observations at least 60 s after
`confirmed_at` and of uptime, within 600 s, strictly increasing uptime_s;
duplicates and reorderings are `duplicate`, late ones `out_of_order`.
Nominal sends: 65, 95, … 575 s. A reconnect at 548 s leaves 553 s and
583 s: two counted, `succeeded` (`PC-1..3`). Lost observations count
nothing; a duplicate or an older one is not counted; one delivered after
the window never makes success (`PC-4..7`).

### 15.6 Cross-boot scenarios (production Core, owner and Hub)

| # | Scenario | E2E (multi-process) | C++ multi-boot |
|---|---|---|---|
| 1 | genuine health → confirmation → success | `PA-*`, `PC-3` | `A-*` |
| 2 | `recovery_pending` grant, no mark | `PH-uncfg-*`, `PH-app_fail-*` | `H-*` |
| 3 | transient state read, later recovery | `PU-1` | `I1-*`, `I3-*`, `I4-*` |
| 4 | permanent state read | `PU-2..4` | `I2-*` |
| 5 | 10 source boots with journal failure, recovery | `PS-*` | `B-*` |
| 6 | transient/persistent invalidation failure | `PR-*` | `R1..R6-*`, `D-mi*` |
| 7 | reconnect, spaced health | `PC-*` | `C-*`, `A-16` |
| 8 | Hub SQLite abort and replay | `PD-1/2` | — |
| 9 | missing/delayed/duplicate receipts | `PE-*`, `PL-*`, `PC-4..7` | `E-*` |
| 10 | power cuts at persistence and bootloader boundaries | `PT08-*`, `PI-*`, `PB-crash/early/never` | 22 `D-*` cuts, `C1/C2/N1/N2`, `LOST-*` |

### 15.7 Validation

Firmware runner and E2E ran in a mirror of the worktree with the pinned
libdeps; Hub tests with the existing Hub venv; LeakSanitizer and loopback
sockets enabled (outside the command sandbox).

| Check | Result |
|---|---|
| Firmware runner | **42 passed, 0 failed, 0 skipped** |
| Post-boot C++17 / C++11 ASan+UBSan | 478 / 478 checks, 0 failed (was 386) |
| Post-boot E2E | 119/119 (was 76) |
| Session / Admission / Execution E2E | 173/173, 56/56, 77/77 |
| Execution C++17 / C++11 sanitized | 1,354 / 1,354 |
| Core behavioural mutants | **56/56** assertion detections (40 + 16 new) |
| Owner (mqtt_client) mutants via production-Hub E2E | **5/5**, four unmutated controls pass |
| Hub 26-file selection | 1,533 passed, 19 skipped; the same 8 `mosquitto_passwd` environment failures as d223602 |
| Strict Xtensa gnu++11 `-Werror` | 34/34 per role (33 + `restart_budget.cpp`), 0 warnings |
| Offline full links | 165 commands per role, all link |
| Images | canonical length, NGFWID1/2, expected dv, opposite dv refused, slot fit: all three |

Every new mutant's first failing check is the finding's own assertion
(e.g. `health_accepts_any_registration` → `F-4`/`H-*`;
`supervision_from_api_only` → `I1-1`; `rollback_failure_holds_forever` →
`D-mi0-1`; `alternate_slot_unchecked` → `R7-1`;
`health_scheduled_from_receipt` → `C-pace`; `budget_unbounded` → `B-2`).
Owner mutants: `storage_budget_ignored` → `PS-1`;
`budget_applies_to_pending` → `PS-9`; `owner_barrier_ignores_loss` →
`PW-2`; `readiness_not_bound` → `PH-app_fail-1`;
`health_publication_not_recorded` → `PC-1`. An initial run found two
gaps, both fixed before the final run: a test dereferenced a null reason
(a crash is not a kill; now `whyOf`), and the pre-call State guard had no
positive-contradiction case (now `OBS-1-10`). One owner mutant first
drafted to fight the Core's pacing was ill-formed and was replaced, not
counted. Logs: `logs/`, `mutations/`, `owner-mutation/`, `hub-results.json`.

### 15.8 Resources and image roles

| Role | Image bytes (Δ) | Slot free | Static DRAM (Δ) | RTC no-init | dv | SHA-256 |
|---|---:|---:|---:|---:|---:|---|
| Release | 1,177,648 (+2,016) | 133,072 | 79,312 (+40) | 32 (+16: the 12-byte cell, aligned) | 0 | `04befba5…` |
| Qualification | 1,184,864 (+2,000) | 125,856 | 82,544 (+40) | 32 | 0 | `45cbed30…` |
| Qual-dv | 1,186,448 (+2,544) | 124,272 | 82,616 (+64) | 32 | 1 | `7ecabe2f…` |

Application references: release none of the OTA app-update/WDT calls;
qualification only the execution adapter; qual-dv the boot controls, the
loop WDT, and `esp_timer_create`/`esp_timer_start_once` (backstop). Release
and qualification keep the weak `verifyRollbackLater`; qual-dv the strong
one. Qual-dv frames: `validate` 160→192 B, `rollbackOrHold` 176→240 B (a
68-byte pre-call otadata copy), `confirmTrial` 176 B, `armStartupBackstop`
176 B (setup, before provisioning), `setup` 192→208 B, `loop` 144 B,
`serviceExecution` 48 B. The deepest post-boot chain grows by 96 B. No
heap allocation and no task were added; the backstop is one esp_timer
callback that only calls `esp_restart()`. Peak task stack, timer task
behaviour and blocking latency remain hardware items.

### 15.9 Git status and changed paths

`feature/alpha-ota` at `d223602`; index empty; nothing staged, committed,
pushed or fetched. Tracked: 20 files, +1,572 / −82. Untracked: 10.
Changed by this remediation (18 paths + this document):

* firmware: `src/main.cpp`, `src/net/mqtt_client.{h,cpp}`,
  `src/ota/ota_core.{h,cpp}`, `src/ota/post_boot.{h,cpp}`,
  `src/ota/ota_boot_esp.{h,cpp}`, **new** `src/ota/restart_budget.{h,cpp}`;
* tests: `test/test_ota_post_boot.cpp`, `test/post_boot_e2e.py`,
  `test/post_boot_mutations.py`, `test/admission_e2e_node.cpp`,
  `test/idf_shim/idf_shim.{h,cpp}`;
* CI: `scripts/ci/run-firmware-host-tests.sh` (`restart_budget.cpp`).

Unchanged by it: the other 11 package paths, Hub production code,
migrations, protocol, journal schema, bootloader, partitions, sdkconfig,
`main` and D4.5.2. Final per-path hashes: `git/changed-sha256.txt`.

### 15.10 Remaining blockers

*Superseded by §16.12 (the re-review found further defects; this list is
kept as the record of the first remediation).*

* **Owner decisions before acceptance:** the PB-7 §7.3 amendment, and
  approval of the PB-2 predicate/deadline, PB-3 cadence, PB-5 retry and
  hold policy and PB-1/PB-6 scope (§14). No new protocol, journal schema,
  task or state machine was introduced.
* **Documented limits:** the trial clock is the owner's 32-bit
  millisecond clock; a first decision delayed by a whole 2³² ms wrap is not
  recognised (unchanged). Reaching it requires the owner loop not to run
  `validate()` for about 49.7 days on a pending image, which the armed
  loop watchdog would normally turn into a reset first; this is not
  hardware-qualified. The backstop needs one
  positive pending observation at startup.
* **Hardware and build gates (§12):** H-1, F1-A2, F1-C, F1-D, F1-E, Q2 and
  a normal PlatformIO build/export remain open. B-1 and M7 remain inactive.

## 16. Re-acceptance convergence (2026-11-23)

Review: `~/nodegarden-ota-p4-reacceptance-20261123/` (`VERDICT.md`,
`EVIDENCE.md`, `probes/`, `logs/`), read in full together with the probes
it names: **CHANGES REQUIRED**. Four original findings closed (4, 6, 7,
8); four open (1, 2, 3, 5); PB-7 suppressed two mandatory restarts; PB-1
wrote T08 after the deadline. Evidence of this round (original probes and
logs copied unchanged, corrected probes, logs, frozen source snapshot,
builds, mutations): `~/nodegarden-ota-p4-convergence-20261123/`. The two
earlier evidence directories are untouched. §15 remains the record of the
first remediation; where this section differs, this section applies.

The remediation adds no state machine, task, protocol, topic, journal
record or persistence authority. It replaces the cached owner decision of
PB-7 with two existing facts (why the Core halted, what the boot evidence
shows now), adds two latches to the existing validate() state, and makes
the existing startup backstop fail closed.

### 16.1 Findings, production paths and closure

Reviewer IDs are the order and titles of the original report (the re-review
uses the same numbering); "R-1"/"R-2" are the re-review's additional PB-7
and PB-1 blockers.

| ID | Original probe (re-review log) | Production path | Correction | Regression | Mutant (killing assertion) | Status |
|---|---|---|---|---|---|---|
| 1 · scheduler failure confirms | `counterexamples.log` line 3, `readiness-process.log` | `main.cpp` loop: `s_schedulerBuilt = true` after `Scheduler::begin()` whatever it did; `appReady()` read that flag | `appReady()` additionally requires `Scheduler::built()` (the scheduler's own result; its tick does nothing otherwise). Not ready → no T09; T10 at the deadline | `test/app_ready_extract.py` (extracts `appReady()`, loop's build block and `Scheduler::begin/built` verbatim; faulting ArduinoJson allocator; real Core + trial controls; AR-ok-1/2, AR-fault-1/2/3) | `appready_mutant.sh`: appReady without `Scheduler::built()` → `FAIL AR-fault-1` | **closed** |
| 2 · ambiguous evidence ends supervision | `counterexamples.log` line 5 (`blank+notfound supervision=2 worker_early=0`) | `OtaPostBoot::supervision()` returned NotPending for erased otadata + NOT_FOUND | NotPending needs a positive witness from both sides: an API state for the running slot (not error/no_entry) **and** a selectable raw entry of the running slot (the newest) that is not pending. Erased, entry-less, unread or contradictory → Unknown; Unknown keeps `validate()` running, re-observing every 1 s, never marking (§16.2 I2) | W-1..W-5, SV-8, U-1..U-8 | `no_raw_witness_needed` → `FAIL W-2`; `inconclusive_is_not_pending` → `FAIL SV-8` | **closed** |
| 3 · startup leaves a pending candidate without backstop | `startup-timer.log` modes 1–3; handoff note | `OtaBootEsp::armStartupBackstop()` armed only on Pending; create/start failure left nothing; `loop()` disarmed on Core readiness although `enableLoopWDT()` can fail silently | Armed unless positively NotPending (Unknown included). Timer create/start failure on a positively pending image → `esp_restart()` at once (bootloader aborts; fail closed). Unknown + no timer → no restart per boot; the provisioning halt loop calls `startupHalted()` (restart at the deadline on the 64-bit esp_timer clock). `loopHandoff()` disarms only when the Core started **and** `esp_task_wdt_status(NULL) == ESP_OK`, or nothing is pending; otherwise the backstop stays armed | S-5..S-17 (the device branch over the shim's esp_timer / esp_restart / esp_task_wdt) | `backstop_pending_only` → `FAIL S-7`; `backstop_failure_tolerated` → `FAIL S-8`; `handoff_trusts_enable` → `FAIL S-14`; `halt_loop_unbounded` → `FAIL S-12` | **closed in software**; silicon timer/WDT/reset behaviour is hardware (H-1, F1-C) |
| 5 · rejected trial can be confirmed | `counterexamples.log` line 4 (`first=T10 … next=T09/confirmed`) | `rollbackOrHold()` cleared the hold and scheduled a retry; the next `validate()` re-entered the health branch | `reject_` is set on entry to `rollbackOrHold()` (T10 or §9.4 selected) and is never cleared; `validate()` then pursues only `rollbackOrHold(…, "reassess")` across unavailable reads, backoff, retries, later grants and reconnects. Restart boundary: the pending entry is aborted by the bootloader (R-P4/R-P5/R-P7 report it) | L-1..L-4, D-3/D-5 | `reject_not_latched` → `FAIL L-1` | **closed** |
| R-1 · PB-7 suppresses mandatory restarts | `pending-budget.log`, `post-switch.log` | `decideStorageRestart()` used one flag set at `beginOta()` for every OTA restart | Budget only for `Core::storageRestartOnly()` (halt caused by an UNCERTAIN write alone; never invariant, fail-closed, T06/T07 after `set_boot`, T08, T09, T10/§9.4) **and** a positive NotPending witness observed at the decision. The cached `s_safeSource` is removed. The RTC cell carries the image tag and is kept only across a software reset of the same image | K-1..K-4, B-6..B-10, `persist/uncertain_*/pb7`, `persist/invariant/pb7`; E2E PE-1..PE-6, PS-0..PS-9 | `switch_restart_is_storage` → `FAIL K-2a`; `trial_restart_is_storage` → `FAIL K-3`; `budget_kept_across_power_on` → `FAIL B-8`; `budget_ignores_image` → `FAIL B-9`; owner `budget_ignores_restart_cause` → `FAIL PE-2fail`; `budget_without_fresh_witness` → `FAIL PE-1`; `budget_kept_across_any_reset` → `FAIL PE-4`; T01 cause (manual) → `FAIL persist/invariant/pb7` | **closed**; owner amendment still required (§16.11) |
| R-2 · T08 after the deadline | `counterexamples.log` line 6 (`late_connack … connack=R-P2/trial`) | `postBootRow()` R-P2 at the first CONNACK wrote TRIAL whenever the boot_id arrived | The deadline is checked at the deferred write; once passed (latched, §16.4) no TRIAL is written; the record stays SELECTED and §9.4 decides | D-1..D-7; E2E PL-299000/300000/300001, PL-hold, PL-next | `t08_after_deadline` → `FAIL D-2`; `deadline_not_latched` → `FAIL D-5` | **closed** |
| 4, 6, 7, 8 | re-review: closed | unchanged | — | PS-*, SV-10..14, PW-*, PC-* (all still pass) | unchanged mutants still killed | **closed** (re-review) |

### 16.2 Safety invariants and enforcement points

| Invariant | Enforced at |
|---|---|
| I1 positive evidence at the mark-valid boundary | `Core::validate()` T09 branch: `trialHealthy()` (§5.9 GRANTED + no fence + `app_ready_()` = config stored, loaded this boot, `Scheduler::built()`), `confirmGuards()` (slot, identity, labels, API pending, raw SEL pending; unread = Unavailable, never Ok); `confirmTrial()` re-samples deadline, `trialHealthy()`, `stillCurrent()` immediately before `markValid()`; CONFIRMED only on `confirmObserved()` |
| I2 unknown evidence never disables supervision | `OtaPostBoot::supervision()` (two-sided witness); `validationPending()` true for Unknown; `validate()` Unknown branch re-observes every `kReobserveMs`, never marks; `rollbackCheck()` Unavailable → re-observe; startup backstop armed on Unknown; PB-7 never applies without a fresh NotPending witness |
| I3 rollback obligation precedes confirmation | `reject_` (set in `rollbackOrHold()`, read first in `validate()`); bootloader abort on any restart; next boot's R-P4/R-P5/R-P7 from observation |
| I4 mandatory restarts are never budgeted | `Core::haltFor()`: Storage only for `TxnProgress::Uncertain` / `Progress::Uncertain`; every other halt Mandatory and never downgraded; T06/T07, T08, T09, T10/§9.4 call `haltFor(Mandatory)`; owner `decideStorageRestart()` requires `storageRestartOnly()` and a fresh NotPending witness; activation and link restarts excluded before |
| I5 deadlines at consequential boundaries | `Core::deadlinePassed()` (fresh clock, latched): `validate()` (expired), T09 recheck, `confirmTrial()`, `postBootRow()` T08; startup backstop and `startupHalted()` on the 64-bit esp_timer clock; a CONNACK, reconnect or grant never resets it |
| I6 no false durable outcome | unchanged: CONFIRMED only after positive post-call observation; no rollback outcome from an API return (§15.4); a deadline-suppressed T08 leaves SELECTED for the next boot's observation |

### 16.3 PB-7: restart eligibility and the mandatory bypass

> For the current eligibility test and RTC format see [§18](#18-oa4-restart-decisions).

One positive rule, decided once per boot at the first restart selection
after a Core restart request:

> budget-eligible ⇔ `Core::storageRestartOnly()` (the Core halted because a
> journal write was UNCERTAIN, and no boot-state restart was requested)
> **and** the evidence observed at that moment witnesses the running image
> positively not pending (`supervision() == NotPending`).

Everything else restarts as §7.3 / §8.1 say and is never counted:
pending or Unknown images (erased/unread otadata, NOT_FOUND, contradictory
entries), invariant results and fail-closed T01 outcomes, any restart after
`set_boot` (T06/T07 not durable, definite or uncertain), T08 not durable,
T09 after mark-valid, T10/§9.4 after mark-invalid, the activation
boundary, the session link. Within the eligible class at most three
restarts in a row; the next request is held: the Core is already halted
(no write, event, mark or consequential step), the journal is left as
found, OTA is fenced for the boot, the device keeps operating.

RTC cell (`OtaRestartBudget::Cell`, 16 B in `.rtc_noinit`, section still 32
B per role): `{magic, used, image, check = ~(magic ^ used ^ image)}`.
`boot()` keeps `used` only when the reset reason is `sw` (the
`esp_restart()` it counts) **and** the cell is valid **and** its image tag
equals the first four bytes of this boot's H(R); power-on, brownout,
watchdog, panic, external reset, another image, a bad check or an
out-of-range count start at zero. A boot that runs 600 s without a restart
request or hold clears it. A short power cut that retains RTC contents is
therefore not honoured (the reset reason is not `sw`); actual retention is
hardware (F1-E).

Proportionality: the rule is two existing facts and one 16-byte cell; no
special case per restart site beyond tagging the halts that are not
storage. The minimal safe alternative, should the owner prefer it, is to
revert PB-7 entirely (§7.3 as written: unbounded restarts on a valid
source with failing storage).

### 16.4 PB-1: the deadline at the deferred T08

R-P2 decided before MQTT waits for the first CONNACK's boot_id (D-13,
Amendment B). At that write, `deadlinePassed()` is consulted: before
300,000 ms TRIAL is written (and a non-durable TRIAL restarts, Mandatory);
at or after it nothing is written, `trial_due_` is cleared, and §9.4 local
safety decides (rollback, or hold when no distinct viable alternate
exists). The deadline is latched the first time any check sees it, so a
later reconnect, or a 32-bit `millis()` wrap after the deadline was once
observed, reopens neither T08 nor T09. No hello or grant is consumed before
the barrier (unchanged). Unavailable evidence at the CONNACK is R-U (no
write, unchanged). Remaining limit: a first decision delayed by a whole
2³² ms wrap without any intervening `validate()` is still not recognised;
`validate()` runs every loop pass while supervision is pending and the
startup backstop bounds a boot that never reaches `loop()`.

### 16.5 Startup and watchdog (finding 3)

> For the rollback HOLD exception see [§18](#18-oa4-restart-decisions).

Software now guarantees: a pending or Unknown image at `setup()` has an
armed one-shot esp_timer (restart at the deadline) unless it is positively
not pending; if the timer cannot be created or started, a positively
pending image restarts at once, and an Unknown one bounds the provisioning
halt by polling the 64-bit clock; the backstop is released only when the
started Core supervises and the loop task's task-watchdog subscription is
verified, or nothing is pending. Not guaranteed in software, and
hardware-only: that the esp_timer task runs while `setup()` blocks in a
driver, that `esp_restart()` from it resets the chip, that the bootloader
then aborts the pending entry, the 5 s task-watchdog panic on silicon, and
a hang in `setup()` other than the provisioning halt when the timer could
not be armed for an Unknown image (H-1, F1-C). The installed bootloader's
identity also remains a physical item (re-review §Boot).

### 16.6 Reviewer probes, before and after

Re-run against the frozen snapshot (`probes/`, `logs/*.corrected.log`).
Probes compiled against changed interfaces were adapted only where noted
in their headers (the 4-field RTC cell, `NG_E2E_BLANK_EVIDENCE` for
`REVIEW_BLANK`, the shim's esp_timer instead of local fakes).

| Probe | Before (re-review) | After |
|---|---|---|
| scheduler allocation fault + active grant | `appReady=1 … valid=1 phase=6` | `scheduler_built=0 … appReady=0 … valid=0 phase=5` |
| rollback latch | `next=T09/confirmed … valid_calls=1` | `next=T10/rollback_failed_retry invalid_calls=2 valid_calls=0` |
| blank + NOT_FOUND | `supervision=2 worker_early=0 … invalid_calls=0` | `supervision=0 worker_early=1 … invalid_calls=1 valid_calls=0` |
| late CONNACK 300,001 ms | `connack=R-P2/trial phase=5` | `connack=R-P2/trial_deadline phase=4` |
| startup timer modes 1/2/3 | not armed, 0 restarts | 1: armed, callback restarts; 2/3: restart at arm (fail closed); 5 (new, WDT not enrolled): stays armed |
| pending-budget (spent, blank evidence) | `hold 1, restart 0` | `hold 0, restart 2`, both variants |
| post-switch T06 (spent) | `restart 0, hold 1` | `restart 1/2, hold 0` for `fail` and `torn`; budget not consumed |
| RTC cells | valid stale cell honoured on any start | kept only for `sw` + same image; power-on, panic, other image, bad check/count → 0; settle at 600,000 ms unchanged |

### 16.7 Cross-case regressions (production Core, owner, startup, Hub)

* unknown evidence × restart budget: PE-1 (pending, blank evidence,
  spent), PE-3 (source, otadata unread at boot), PE-6 (valid at boot,
  unread at the decision; readable control held);
* failed rollback × late health: L-1/L-2 (failed call, new connection and
  grant, then the call lands), L-4 (hold, clean guards, live grant);
* scheduler failure × healthy Hub session: AR-fault-1..3 (real Core, active
  grant); PH-app_fail (multi-process, production Hub);
* late CONNACK × expired validation: D-1..D-7, PL-299000/300000/300001,
  PL-hold, PL-next (process level, production Hub, next-boot outcome);
* selected slot × failed T06: K-2a/K-2b, PE-2fail/PE-2torn (process level,
  spent budget);
* source storage failure × candidate rollback: PS-9 (T08 UNCERTAIN on the
  pending candidate, spent budget), K-3, PE-1;
* twelve boots of persistent journal failure on a valid source: PS-1..PS-8
  (restarts `[1,1,1,0×9]`, OTA halted every boot, survivor key unchanged,
  Hub `installed`; healthy storage then recovers without restart).

### 16.8 Validation (frozen source)

Source freeze: 35 changed paths (`logs/source-freeze.sha256`); the test
mirror, the snapshot and all three build trees verified against it.

| Check | Result |
|---|---|
| firmware host runner (LeakSanitizer active) | **43 passed, 0 failed, 0 skipped** (`logs/firmware-runner.log`) |
| post-boot C++17 / C++11 ASan+UBSan | 535 / 535 checks, 0 failed |
| OTA core suite | 2,099 checks, 0 failed |
| app-ready extraction | 5 checks, 0 failed |
| session / admission / execution E2E | 173 / 56 / 77, 0 failed |
| post-boot multi-process E2E (production Hub) | 135 checks, 0 failed |
| Hub 26-file selection | 1,533 passed, 19 skipped; 4 failed + 4 errors = the same 8 baseline case IDs (`mosquitto_passwd` absent); per-file summaries identical to §15.7 |
| strict Xtensa gnu++11 `-Wall -Wextra -Werror` | 34/34 per role, 0 warnings |
| offline links (165 compile commands each) | release, qualification, qual-dv: link ok |
| image checks | NGFWID1 = NGFWID2 = 1 each, labels equal, canonical length, slot fit; dv: release 0, qualification 0, qual-dv 1; the other dv refused |
| production executor reachability | unchanged from §15.7: qualification links the adapter, executor value `absent`; release/default cannot admit; B-1/M7 inactive |

Offline replay is not a normal PlatformIO build/export (§7).

### 16.9 Behavioural mutations

* Core suite (`test/post_boot_mutations.py`): **68/68 detected**, each by a
  `FAIL` assertion of the intended check (`mutations/results.json`); 12
  new (§16.1) and 5 re-anchored to the changed code without changing the
  defect they reintroduce.
* Owner level (`tooling/owner_mutants.py`, multi-process E2E against the
  production Hub): 7/7 detected with every scenario control passing
  (`owner-mutation/results.json`).
* `main.cpp` readiness (`tooling/appready_mutant.sh`): detected
  (`FAIL AR-fault-1`), control passes.
* T01 restart cause (manual, `test_ota_core.cpp`): detected
  (`FAIL persist/invariant/pb7`).

Three guards were removed during convergence because no test could reach
them, each being implied by another rule: a `reject_` re-check inside
`confirmTrial()` (only reachable through the non-latched branch), a
`reject_` term in the T08 barrier (§9.4 is selected only once no R-P2 is
due before the deadline), and a "boot-state call made" taint (no journal
write occurs between a durable T06 and the activation restart; the three
boot-state sites tag their own halts).

### 16.10 Build and resource figures (offline replay)

| Role | Image (B) | Δ vs re-review | Slot free (B) | static DRAM (B) | `.rtc_noinit` | SHA-256 |
|---|---:|---:|---:|---:|---:|---|
| release | 1,178,192 | +544 | 132,528 | 79,312 (=) | 32 (=) | `15dfb9cc…` |
| qualification | 1,185,408 | +544 | 125,312 | 82,544 (=) | 32 (=) | `7e7fe805…` |
| qual-dv | 1,187,296 | +848 | 123,424 | 82,632 (+16) | 32 (=) | `1ee472b2…` |

Static frames (qual-dv, `-fstack-usage`): `validate` 192 B, `rollbackOrHold`
240 B, `confirmTrial` 176 B, `postBootRow` 96 B (all unchanged);
`OtaPostBoot::supervision` 48 → 80 B; `armStartupBackstop` 176 → 192 B;
`beginOta` 64 → 80 B; `restartSelection` (with the inlined budget decision)
32 B. `decideStorageRestart()` re-uses the owner's static evidence buffer
(no stack copy). The esp_timer is created once per boot before
provisioning and deleted at handoff; `esp_timer_create` allocates from the
heap and can fail (handled, §16.5). Peak stack, heap high-water and timer
task latency are hardware items.

### 16.11 Owner decisions (none approved)

| PB | Clause | Implemented | Remaining trade-off | Proposed approval wording |
|---|---|---|---|---|
| PB-1 | §9.1 Amendment B item 6, D-13, §9.3 R-V2/R-P2..R-P7, §9.4, §8.1 T08 | rows naming this boot run at the first CONNACK before any hello/grant; T08 only before the latched deadline; after it the record stays SELECTED and §9.4 decides | a candidate whose first CONNACK arrives after 300 s is rolled back (or held) without a trial | "Amendment B item 6 extends to R-V2 and R-P2..R-P7 under the same completion barrier. The deferred T08 is written only while the trial deadline has not passed, checked at the write on a monotonic clock that a reconnect does not reset; afterwards no TRIAL is written and §9.4 applies. A non-durable T08 stops OTA work and restarts." |
| PB-2 | §0.5 inv. 3, §5.9, §8.1 T08–T10, F1-D | §15.3 predicate; readiness = config stored, loaded this boot, `Scheduler::built()` | a healthy image without Hub contact is rolled back at 300 s when rollback is possible; slow starts need F1-D; T01-configuration continuity beyond "a configuration is loaded" is not checked | §14 PB-2 wording, with (c) reading: "the scheduler built from that configuration reports itself built (Scheduler::built())" |
| PB-3 | H3-B §2.4.7–8, §10.4/§10.6 M5 | unchanged from §15.5 | prolonged loss ends `unknown` | §14 PB-3 wording (re-review: APPROVE) |
| PB-4 | D-8 NGFWID2, execution D5/D6 | unchanged | none new | §14 PB-4 (re-review: APPROVE) |
| PB-5 | §8.1 T10, §5.5.6, §9.4–9.5 | T10/§9.4 latched for the boot (`reject_`); retries ≤3 on unchanged failure, immediate restart after a change, hold with 15–300 s reassessment; never T09 after selection | a hold keeps an unconfirmed image running (availability over a bootloader-unsafe restart); F1-A2/E | §14 PB-5 wording, plus: "Once T10 or §9.4 is selected in a boot, no later evidence, grant, health, retry, backoff or reconnect in that boot permits T09." |
| PB-6 | §8.1 T09/T10, §9.2/§9.4, §5.5.6 | unchanged (§15.4) | hold when the alternate is unsafe | §14 PB-6 (re-review: APPROVE) |
| PB-7 | §7.3 caller rule, §7.4 S9, §8.1 T06/T07/T12, §9.1/§9.3 R-D1, §9.5 | §16.3 | a valid source with persistently uncertain storage keeps running without OTA after three restarts; RTC retention unqualified (F1-E) | "Exception to the §7.3 caller rule: a restart requested solely because a journal write was UNCERTAIN, with no set_boot, mark-valid, mark-invalid, T08 or invariant restart requested in that boot, on a running image that evidence observed at the decision positively shows not pending_verify (API state read for the running slot and a selectable raw entry of that slot, not pending), is performed at most three times in a row. The count lives in RTC memory, binds the running image and survives only a software reset; it is never OTA evidence. The next such request performs no restart: OTA work stops for that boot, the journal is left as found, and the device continues non-OTA operation. Every other restart required by §7.3 or §8.1 is performed unconditionally." |

B-1 stays deferred; M7 stays disabled; no hardware bench exception is
approved; no production enablement follows from any decision above.

### 16.12 Software blockers and hardware-only gates

* **Software implementation blockers: none known.** Every demonstrated
  defect of the re-review is corrected and covered by a permanent
  regression and a killed behavioural mutant (§16.1).
* **Owner decisions** (§16.11) are required before acceptance; PB-7 needs
  the explicit architecture-owner amendment, PB-5 the latch wording.
* **Hardware-only** (§12, unchanged scope): H-1, F1-A2, F1-C, F1-D, F1-E,
  Q2, the installed bootloader identity, esp_timer/task-watchdog/reset
  behaviour on silicon (§16.5), RTC retention across power events, peak
  stack and heap; and a normal PlatformIO build/export with provenance.

### 16.13 Changed paths and Git status

`feature/alpha-ota` at `d223602`; index empty; nothing staged, committed,
pushed, fetched, merged or rebased. 35 changed paths (21 tracked
modified, 14 untracked). Changed in this round:

* firmware: `src/main.cpp`, `src/net/mqtt_client.cpp`,
  `src/ota/ota_core.{h,cpp}`, `src/ota/post_boot.{h,cpp}`,
  `src/ota/ota_boot_esp.{h,cpp}`, `src/ota/restart_budget.{h,cpp}`;
* tests: `test/test_ota_post_boot.cpp`, `test/test_ota_core.cpp` (two
  PB-7 assertions; first change to this file in Package 4),
  `test/post_boot_e2e.py`, `test/post_boot_mutations.py`,
  `test/admission_e2e_node.cpp`, `test/idf_shim/{idf_shim.h,idf_shim.cpp,esp_err.h}`,
  **new** `test/app_ready_extract.py`,
  **new** `test/idf_shim/{esp_timer.h,esp_system.h,esp_task_wdt.h}`;
* CI: `scripts/ci/run-firmware-host-tests.sh` (`app_ready_extract`);
* this document (§1 note, §14 pointers, §16).

Unchanged: Hub production code and tests, migrations, protocol, journal
schema, bootloader, partitions, sdkconfig, `main` and D4.5.2. Per-path
hashes of the final tree: `git/changed-sha256.txt` in the evidence
directory.

## 17. Owner integration decision and frozen inclusion (2026-11-24)

### 17.1 Decision

The owner has explicitly decided to include Package 4 in the Closed Alpha
in its current, partially defective state. This supersedes the earlier
decision to exclude Package 4 from the main integration. The package is
committed frozen: the runtime implementation, tests and CI are exactly
the convergence snapshot of §16 (§17.3).

The decision does **not**:

* invalidate or answer the independent convergence re-acceptance
  (`~/nodegarden-ota-p4-convergence-independent-20261123-5sDcKG/REVIEW.md`,
  verdict **CHANGES REQUIRED**);
* constitute independent acceptance, formal F1-A1/F1-A2 qualification or
  production readiness;
* approve any of PB-1..PB-7 (§16.11 remains "none approved"; the
  reviewer's REJECT of PB-7 as implemented stands);
* enable B-1, M7, the Hub `PRODUCTION_GATE` or any Factory gate (§2 is
  unchanged).

### 17.2 Deferred defects (Issue #34)

The four software blockers the convergence re-acceptance demonstrated
remain open. They are knowingly accepted as deferred technical debt for
this integration milestone and tracked in
pre-alpha issue 34. They
are not remediated in this package. §16.12's "Software implementation
blockers: none known" is superseded by this list.

| # | Review blocker | Defect and triggering conditions | Affected policy |
|---|---|---|---|
| 1 | Repeated Unknown observations can outlive the 300 s deadline and then confirm | The trial deadline can be bypassed after the 32-bit millisecond wrap (≈49.7 days). Trigger: a successful but blank early read (R-F, write DEFINITE_NOT_WRITTEN) leaves the record SELECTED, evidence then stays unreadable, and later both the evidence and the session authority recover. A first CONNACK after the wrap writes TRIAL and the healthy session marks the candidate valid. | PB-1, PB-2 |
| 2 | A pre-deadline rejection can still create TRIAL | The Core selects rollback before the first CONNACK and the invalidation call fails. The later first CONNACK still writes the deferred T08 TRIAL; the reject latch is not applied to it. The latch still prevents T09, but the durable rollback attribution after a reset changes from `not_confirmed` to `trial_reset`. | PB-1, PB-5 |
| 3 | A failed WDT handoff lets the startup callback override the live Core's unsafe-fallback hold | Task-watchdog enrollment fails at loop handoff, so the startup backstop stays armed. The fallback source is unloadable, and the responsive Core deliberately enters HOLD (`local_safety`/`rollback_not_possible`). The startup timer requests a restart anyway. The candidate runs again: phase 9 UNRESOLVED, no terminal event. | PB-5 (finding 3) |
| 4 | PB-7 eligibility exceeds the proposed §7.3 exception | With the PB-7 restart budget exhausted, a required restart is suppressed despite contradictory evidence: IDF API INVALID with a raw otadata VALID entry for the running slot, or two sectors naming the same slot. The classifier treats such evidence as positively not pending, so the owner holds instead of restarting (invariant I4). The budget also accumulates across boots without reliable running-image identity. | PB-7 |

The owner independently retrieved Issue #34 on 2026-11-24. It is open, and
its findings match the four rows above.

Exposure in the Closed Alpha follows §2: B-1 stays disabled, no build
advertises a bound executor, and admission refuses every wire `ota`, so no
network path creates a candidate. The defects are reachable through
qualification images, bench fixtures and the host test harness. Each fix
requires code and independent regression on the resulting snapshot
(review "Commit and Package 5").

> **Superseded 2026-11-24 (owner, Closed Alpha Package 5):** B-1 is
> enabled in the regular firmware (executor `ready`, `dv=1`) and the four
> defects above are accepted as residual Closed Alpha risks, not fixed
> before enablement (this replaces §17.1's B-1 bullet and §17.5 step 4).
> Issue #34 stays open; PB-1..PB-7 stay unapproved. See
> [OTA_RELEASE_ENABLEMENT.md](OTA_RELEASE_ENABLEMENT.md).

### 17.3 Freeze integrity (2026-11-24)

* `feature/alpha-ota` at `d223602`, index empty.
* All 35 paths of §16.13 verified byte-identical to
  `~/nodegarden-ota-p4-convergence-20261123/git/changed-sha256.txt`
  (`sha256sum -c`, 35/35 OK) and to the independent reviewer's mirror
  (`…-5sDcKG/mirror`).
* After this round exactly two documentation paths differ from that
  snapshot: this document (§1 owner note, §2 hardware bullet, §17) and the
  new [OTA_HARDWARE_QUALIFICATION.md](OTA_HARDWARE_QUALIFICATION.md). No
  firmware, test, CI, Hub, migration, protocol, partition or sdkconfig
  path changed.
* Regression on the frozen tree from a scratch mirror (libdeps linked,
  `HUB_PYTHON` with Hub runtime dependencies): firmware host runner
  **43 passed, 0 failed, 0 skipped** (identical to §16.8); focused Hub
  `tests/test_firmware_build_provenance.py` and `tests/test_ota_execution.py`
  **206 passed**.
* Credential and content scan of all 36 paths: no binary files, private
  keys, tokens, passwords, PSKs, SSIDs, IP addresses or e-mail addresses.
  Flash backups, NVS snapshots, raw serial captures and otadata dumps stay
  outside the repository (§17.4).
* Whitespace: `git diff --check` is clean for the tracked paths. The
  frozen untracked `firmware/test/post_boot_mutations.py` ends with one
  extra blank line; it is left unchanged to preserve the snapshot.

### 17.4 Exploratory hardware observations

Owner-reported, non-formal bench tests on ESP32 node `90723c`, recorded in
[OTA_HARDWARE_QUALIFICATION.md](OTA_HARDWARE_QUALIFICATION.md) with
procedures, evidence index and limits. The test laptop artifacts have not
been inspected from the development host or independently reviewed.

* **T1–T5** (simplified bench timer policy): bootloader rollback,
  application rollback, trial power loss, confirmation and persistence,
  rollback to a confirmed OTA slot. Exploratory PASS; T3 with a serial gap,
  T4 on a corrected staging attempt. Both slot images verified after each
  test.
* **P4-HW-01, local rejection of an unauthorized trial boot** (actual
  Package 4 Core and ESP-IDF post-boot adapter): the deferred-validation
  qualification image `ota-qual-dv.bin` (`dv=1`, SHA-256 `4a41eae8…af0c5a`)
  booted `PENDING_VERIFY` in app0 with no journal (`journal absent (rule
  S10); running image pending_verify`). Without WLAN, MQTT, a session
  grant or Hub authority, it invalidated itself and requested a software
  reset (`SW_CPU_RESET`). The confirmed app1 resumed with app0 reported as
  last invalid. Final otadata: app0 seq 3 `INVALID`, app1 seq 2 `VALID`
  selected, both CRCs valid; byte-identical to the pre-test otadata. Final
  integrity: `verify_flash` of both slots OK. Exploratory PASS. The
  `local_safety` / `not_this_boots_trial` label was not printed; the
  behavior is consistent with it. NVS changed between the private
  snapshots; its entries were not decoded, and no journal mutation or
  corruption is inferred.

Neither establishes journal-based trial confirmation, T08–T11
correctness, network OTA execution, Hub reconciliation or health
verification, formal qualification, or resolution of Issue #34. They do
not discharge the hardware-only gates of §12 and §16.12 (H-1, F1-A2,
F1-C, F1-D, F1-E, Q2).

### 17.5 Next steps

1. Owner DCO commit of this frozen package on `feature/alpha-ota`.
2. Integration of all four OTA packages into the main-based integration
   worktree and preparation for Trusted Factory deployment, with B-1, M7
   and the production and Factory gates unchanged.
3. Practical end-to-end hardware qualification of the complete OTA
   implementation.
4. Issue #34 remediation, followed by independent regression, before any
   production enablement.

## 18. OA4 restart decisions

This change covers findings 3 and 4 in §17.2. The millisecond clock wrap
and the deferred TRIAL after rejection (findings 1 and 2) remain open.
Issue 34 stays open. The existing OTA gates, release decisions and
hardware qualification status are unchanged.

### 18.1 Startup timer during rollback HOLD

A pending trial keeps startup coverage when the loop fails to join the
task watchdog. If the running Core finds rollback unsafe or the fallback
unloadable, it withdraws the startup timer's permission to restart before
entering HOLD. The timer callback must atomically claim that permission.
A callback dispatched before cancellation but running after withdrawal
cannot restart the device. A callback that already claimed the restart
wins the race.

The Core keeps the trial pending and checks the fallback again. A working
loop watchdog stays subscribed. If enrollment failed, a subsequent loop
hang in HOLD has no independent protection from this timer or watchdog.
When rollback becomes possible, the Core still attempts it and requests
any mandatory restart, including after an uncertain invalidation.

### 18.2 PB-7 storage restart budget

The owner checks the budget once at restart selection. Only an uncertain
journal write alone (`storageRestartOnly()`) can qualify. Activation, link
and mandatory boot-state restarts always bypass the budget. The general
trial supervision rules are unchanged. PB-7 requires all of the following.

* At boot, the running OTA slot, nonzero length and full 32-byte H(R)
  must be known. At selection, the observed identity must still match.
  The ESP adapter measures H(R) once per boot. It reads the running slot,
  IDF state and both raw otadata sectors again at selection.
* IDF must report `VALID`. Exactly one intact entry must name the running
  slot and it must be `VALID`. A second reference to that slot disqualifies
  the observation regardless of sequence or state.
* The other sector must be erased or contain an intact `VALID`, `INVALID`
  or `ABORTED` entry for the other slot. A valid running fallback can
  therefore qualify even when the other slot has a newer valid entry.

Ineligible requests restart without charging the budget. For an eligible
source the first three requests restart. Another request leaves OTA halted
for that boot, preserves the journal and lets the device continue operating.

The 52-byte RTC cell contains the new `NGR2` marker, count, slot, length,
full H(R) and CRC32. The old 16-byte format is discarded. Only a software
reset with a valid cell and the same known identity carries the count.
Unknown identity at boot discards the binding for the whole boot. The
600-second clearing rule in §16.3 is unchanged. No flash migration is needed.

### 18.3 Regression coverage

Host cases S-18–S-21 exercise watchdog enrollment failure, a callback
during cancellation and subsequent rollback. B-0–B-21 and PE-7–PE-8
exercise state disagreement, duplicate slots, changed and unavailable
identity, and repeated storage failures. PS and PE controls retain the
three-restart bound and mandatory bypass. The host model cannot establish
ESP timer scheduling, watchdog behavior or RTC retention on hardware.
