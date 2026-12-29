# OTA Release Enablement (Closed Alpha Package 5)

P5 received independent ACCEPT at `55e05d3`. Its firmware decision and
build evidence below describe the P5 review boundary.

**2026-11-25 owner decision.** Following P6 and P7 acceptance, the owner
authorized opening the Hub command gate for V1 executor `ready` on the
controlled Closed Alpha qualification path. The P5 restriction on Hub
activation is superseded. Legacy OTA and M7 remain disabled. R-1, R-2,
the pending Q0–Q9 qualification and the separate distribution decision are
recorded in [OTA Hub Product Integration](OTA_HUB_PRODUCT_INTEGRATION.md#2-owner-decisions-of-2026-11-25).

## 1. Owner decision (2026-11-24)

The owner revised the B-1 decision for the Closed Alpha:

* The regular NodeGarden firmware links the existing ESP32 executor and the
  existing deferred post-boot validation, advertises executor `ready` and
  declares NGFWID2 `dv=1`. No new executor, state machine, protocol, journal
  format or recovery path is added.
* The four Issue #34 defects (OTA_POST_BOOT_RECOVERY.md §17.2) are accepted
  as residual Closed Alpha risks. They are not remediated; Issue #34 stays
  open; P4 convergence is not reopened.
* Not part of the Closed Alpha: a separate Stage A qualification
  environment, a kill switch, cancellation, M7, Trusted Factory changes, SSH
  access to the appliance.
* The Hub `PRODUCTION_GATE` stays closed in this package: `ota` is not in
  `FIRMWARE_SUPPORTED_COMMANDS`, `accepts_executor("ready")` is false, and
  the legacy path (`node_reports_ota_capability`) stays false. Hub
  activation is a separate reviewed commit after Packages 6 and 7.

Evidence scope. T1–T5 and P4-HW-01 (OTA_HARDWARE_QUALIFICATION.md) are
reused only within what they demonstrated. Integrated product behaviour is
assessed by Q0–Q9 on the actual Closed Alpha appliance (Package 8).
Exhaustive F1-E testing is deferred. PB-1..PB-7 are **not** approved or
qualified by this decision (OTA_POST_BOOT_RECOVERY.md §16.11 still reads
"none approved").

## 2. Superseded historical restrictions

Only the deliberate build-role restrictions that kept the executor and
deferred validation out of the regular firmware are superseded:

| Where | Historical restriction | Now |
|---|---|---|
| OTA_FIRMWARE_EXECUTION.md §15 B-1 | "remains disabled": no `ready`, default/debug/release contain no adapter | regular firmware links the adapter and reports `ready` |
| OTA_POST_BOOT_RECOVERY.md §17.1, §17.2 (exposure), §17.5 step 4 | B-1 disabled, no network path creates a candidate; Issue #34 fixed before enablement | B-1 enabled with Issue #34 as accepted residual risk |
| OTA_F1_B0_GENERATION_JOURNAL_ARCHITECTURE.md §0.5 item 9 (executor half), §14.6 | production builds report `absent` | regular firmware reports `ready`; `absent` remains for builds without both flags. At P5 the Hub half stayed closed until the 2026-11-25 decision |
| `ota_exec_esp.h`, `ota_boot_esp.h` | `#error` with `NG_RELEASE_BUILD` | removed; the bench `#error` in `ota_boot_esp.h` stays |
| `ota_hello.h` | `ready` never compiled | `ready` iff `NG_OTA_EXECUTOR_ESP` and `NG_OTA_DEFERRED_VALIDATION` |

The historical documents are left as the record of their decisions.

## 3. Build roles

Both flags are now the base env's (`[env:esp32-node]` `build_flags`), so the
development, debug and release envs are one universal binary with one OTA
role and differ only in credential source and labels.

| Env | Before: executor / dv / token | After: executor / dv / token | Credentials |
|---|---|---|---|
| `esp32-node` (default, CI) | no / 0 / absent | **yes / 1 / ready** | `dev_secrets.h` |
| `esp32-node-debug` | no / 0 / absent | **yes / 1 / ready** | `dev_secrets.h` |
| `esp32-node-release` (only exporter) | no / 0 / absent | **yes / 1 / ready** | example (`NG_RELEASE_BUILD`) |
| `esp32-node-ota-bench-withhold` | no / 0 / absent | no / 0 / absent (`build_unflags`) | example (`NG_OTA_BENCH`) |
| `esp32-node-ota-bench-confirm` | no / 0 / absent | no / 0 / absent (`build_unflags`) | example (`NG_OTA_BENCH`) |
| `esp32-node-ota-qual` | yes / 0 / absent | yes / 0 / absent (unflags dv) | example (`NG_PLACEHOLDER_SECRETS`) |
| `esp32-node-ota-qual-dv` | yes / 1 / absent | yes / 1 / **ready** | example (`NG_PLACEHOLDER_SECRETS`) |

All qualification envs are retained. The bench envs must drop the flags:
deferred validation and the bench policy both override
`verifyRollbackLater()` and `ota_boot_esp.h` refuses the combination. The
executor-only qualification env keeps its qualified role. `esp32-node-ota-qual-dv`
is now the non-exported twin of the release role (placeholders, linker map).

Credential selection in `main.cpp` no longer keys off the OTA flags: the
qualification images name `NG_PLACEHOLDER_SECRETS`, so the development env
keeps `dev_secrets.h` while carrying the OTA role.

## 4. Unchanged mechanisms and safeguards

No change to build identity (`build_identity.cpp` already derives `dv` from
`NG_OTA_DEFERRED_VALIDATION`), slot gating (`ota_slot_gate.py` already
derives the expected NGFWID2 target/dv from the defines and checks the
linked image) or release export (`export_release.py`). Preserved:
release-only export, clean-tree refusal, release credential scan and
`NG_ALLOW_DEV_SECRETS_IN_RELEASE` `#error`, pinned platform, framework,
toolchain and libraries, OTA slot-size enforcement, NGFWID1/NGFWID2
provenance, `NG_OTA_TEST_EXECUTOR` host-only exclusivity (it wins over
`ready`), bench exclusion from regular firmware, and every runtime
admission (§4.5.4 steps 1–9), integrity, installation and recovery check.

## 5. Not done here

`esp32-node-debug` does not fit the 0x140000 OTA slot: 1,439,865 B with
the OTA role, and already 1,428,877 B at `08ff4b2` without it. PlatformIO's
size check fails that env before and after this package. It is a
development-only env, never exported, and is left unchanged.

The tracked firmware seed (`hub/firmware_targets/esp32/`) is not
regenerated; it is still the pre-OTA 0.1.0 image without NGFWID2. A release
artifact requires a clean-tree `pio run -e esp32-node-release` after the
owner commit (Package 8).
