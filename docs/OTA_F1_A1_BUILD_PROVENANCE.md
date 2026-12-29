# OTA F1-A1 — Reproducible firmware build and rollback prerequisites

Date: 2026-10-31
Worktree: `~/src/nodegarden-ota`, branch `feature/alpha-ota`.
Base: committed HEAD `e566e251f1dc8545ea6e3ba8fd592b3db743647b`. The work
described here is **uncommitted**.

Status: **software prerequisites established; the physical rollback gate is
open.** This step implements no download, no slot write, no OTA command
handling and no capability advertisement. Production and release boot
behaviour are unchanged (§5.4). Production OTA stays disabled. H3-B is
committed locally (`c30b7ef`, `e566e25`), and its production OTA gate stays
closed. Nothing was flashed, and no device, broker or hub was contacted.

**Independent review.** The first version of this report was reviewed in
`docs/OTA_F1_A1_INDEPENDENT_ACCEPTANCE_REVIEW.md`. The verdict was **BLOCK**,
with defects D1–D6. That review is preserved unchanged. The corrections, with
red/green evidence, are in `docs/OTA_F1_A1_BLOCK_REMEDIATION.md`. This report
has been updated to the corrected state and the re-measured numbers. They
await a targeted re-review.

What this report does and does not establish:

* **Same-host** reproducibility is established. **Cross-host** reproducibility
  (another machine, OS or Python) is **not**.
* Bootloader rollback is proven at **code and link level** only, not on
  physical hardware (F1-A2).
* The debug env is **oversized** (§3.3) and stays so until a separately
  qualified correction.

Inputs:

* `docs/OTA_F1_0_FEASIBILITY_AUDIT.md`, the primary F1-0 audit. It is
  historical and unchanged.
* the second F1-0 audit, whose unique findings are preserved in
  `docs/OTA_F1_0_SUPPLEMENTARY_FINDINGS.md`.

Evidence labels:

* **[F]** observed here, with the command or artifact named;
* **[I]** inferred;
* **[P]** needs physical hardware.

---

## 1. Pinned toolchain and dependency set

All pins are in `firmware/platformio.ini` `[env:esp32-node]` and are inherited
by every env. No env overrides them, and a test enforces that.

| Component | Pinned version | Notes |
|---|---|---|
| PlatformIO Core | 6.1.19 | CI pins it too (`.github/workflows/ci.yml`) |
| Platform | `espressif32 @ 7.0.1` | Builder scripts; its `platform.json` asks for framework `~3.20017.0` |
| Framework | `platformio/framework-arduinoespressif32 @ 3.20017.241212+sha.dcc1105b` | Arduino-ESP32 **2.0.17**; prebuilt ESP-IDF libs **v4.4.7** (`38eeba213a`, app descriptor `v4.4.7-dirty`) |
| Toolchain | `espressif/toolchain-xtensa-esp32 @ 8.4.0+2021r2-patch5` | `xtensa-esp32-elf-gcc (crosstool-NG esp-2021r2-patch5) 8.4.0`; GNU ld 2.35.1.20201223 |
| esptool | `platformio/tool-esptoolpy @ 2.41100.0` | esptool.py **4.11.0**; produces the app `.bin` (with `--elf-sha256-offset 0xb0`) and `bootloader.bin` |
| SCons | tool-scons 4.40801.0 | Resolved by the platform (`~4.40801.0`), not pinned separately |

Libraries, all exact:

| Library | Version | Release date |
|---|---|---|
| bblanchon/ArduinoJson | 7.4.3 | 2026-03-02 |
| bertmelis/espMqttClient | 1.7.3 | 2026-06-22 |
| ESP32Async/AsyncTCP (transitive) | 3.5.0 | 2026-07-21 |
| paulstoffregen/OneWire | 2.3.8 | |
| milesburton/DallasTemperature | 3.11.0 | |
| adafruit/Adafruit BME280 Library | 2.3.0 | |
| adafruit/Adafruit BMP280 Library | 2.6.8 | |
| adafruit/Adafruit Unified Sensor | 1.1.15 | |
| adafruit/Adafruit BusIO (transitive) | 1.17.4 | |
| claws/BH1750 | 1.3.0 | |

Framework-bundled libraries in the dependency graph: WebServer, Preferences,
Wire, WiFi, ESPmDNS, DNSServer (each 2.0.0).

**How the set was selected [F]:**

* The previous `platform = espressif32` was unpinned.
  * Registry state today: the newest platform is **8.0.0** (2026-10-19). Its `platform.json` requires framework **`~4.30312.0`**, Arduino-ESP32 3.x on ESP-IDF 5.
  * A fresh unpinned build today would therefore change **framework major version**, sdkconfig, bootloader and NVS format. That is the very upgrade this step must avoid.
  * Every platform from 6.9.0 to 7.0.1 requires `~3.20017.0`. The only package in that range is 3.20017.241212 (plus the older 3.20017.0). This matches the version `hub/nodegarden/boards/catalog.py` already names as "the exact Arduino core this firmware links against".
  * The esptool version differs between platforms (1.40501 on 6.9–6.11, 2.40900 on 6.12, 2.41100 on 6.13–7.0.1).
  * 7.0.1 was the newest platform on the seed's build date (2026-08-21).
* The libraries are the newest versions inside the former caret ranges as of that date.
* The set was then confirmed empirically (§2), not merely chosen.

**Residual non-pinned inputs:**

* the host Python (3.13.5 here; CI uses 3.12);
* PlatformIO Core's own Python dependencies (`pip freeze` recorded, 22 packages);
* SCons via the platform's range;
* AsyncTCP's compile (pinned, but see §3.4).

None of these was observed to change output bytes. Reproducibility on another
machine or OS has **not** been shown.

**Environment used [F]:**

* An isolated venv plus `PLATFORMIO_CORE_DIR` under the session scratch
  directory (`$TMPDIR/f1a`), with telemetry off.
* No system-wide tool and no file under `~/.platformio` was created or changed.
* Sources were built from local `git clone --shared` checkouts of this
  worktree, so the protected main worktree and this worktree's own tree were
  never built in.
* The pinned set of about 340 MB downloaded at a measured ~280 kB/s. One
  registry mirror (`eu2.contabostorage.com`) was proxy-refused and PlatformIO
  fell back to another mirror.

Build command (per env):

```sh
export PLATFORMIO_CORE_DIR=<isolated dir> PLATFORMIO_SETTING_ENABLE_TELEMETRY=no
cd firmware && pio run -e esp32-node-release -j 2
```

---

## 2. Build evidence and reproducibility

All builds below used the pinned set. Builds took about 40 s each.

| Build | Source | Result | `firmware.bin` SHA-256 | Size |
|---|---|---|---|---|
| Historical seed | `859c94d` (clean clone), env `esp32-node-release` | PASS | `a937489aaf4a0e39cf85ed00e159f8a6534aa3eeeb977bb36bcec6945c5ad08b` | 1,055,952 |
| Tracked seed (`hub/firmware_targets/esp32/release/firmware.bin`) | — | — | `a937489aaf4a0e39…` | 1,055,952 |
| HEAD, clone 1 | `e566e25` clean, `esp32-node-release` | PASS | `a119168cc5456bb84efaec372a26ef120e5b41f0ba08dd2e45d4dbf2e225799d` | 1,084,656 |
| HEAD, clone 2 (other directory) | `e566e25` clean, `esp32-node-release` | PASS | `a119168c…` (identical) | 1,084,656 |
| HEAD + this change, dev | dirty, `esp32-node` | PASS | `5f0d027c…` | 1,084,672 |
| HEAD + this change, release | dirty, `esp32-node-release` | links, export **refused** (dirty tree, by design) | `3e73e91b…` | 1,084,672 |
| HEAD + this change, bench withhold | dirty, `esp32-node-ota-bench-withhold` | PASS | `a3da2474…` | 1,086,272 |
| HEAD + this change, bench confirm | dirty, `esp32-node-ota-bench-confirm` | PASS | `5234c5f0…` | 1,086,320 |
| HEAD and HEAD + this change, debug | `esp32-node-debug` | **FAIL** (pre-existing, §3.3) | — | — |
| **After the D1–D6 remediation** | | | | |
| Historical seed, rebuilt again | `859c94d` (clean clone) | PASS | `a937489a…` (identical) | 1,055,952 |
| Clean HEAD, rebuilt again | `e566e25` (clean clone) | PASS | `a119168c…` (identical) | 1,084,656 |
| Remediated, dev | dirty, `esp32-node` | PASS (gate + identity `e566e25-dirty+dev`) | `50a35360…` | 1,084,704 |
| Remediated, release | dirty, `esp32-node-release` | gate PASS, export **refused** (dirty tree, by design) | `cda2c796…` | 1,084,704 |
| Remediated, bench withhold | dirty | PASS | `ec232cd9…` | 1,086,304 |
| Remediated, bench confirm | dirty | PASS | `7fd34aad…` | 1,086,336 |
| Remediated, debug | dirty | **FAIL** (PlatformIO size check: 1,312,637 B of ELF sections; image 1,319,232 B, §3.3) | — | — |

The remediated images are **32 bytes** larger than before. That is the build
identity record (§4.3), present in every env. For the clean rebuilds the
bootloader, partition table and `boot_app0.bin` are again `3d234a74…`,
`148b959c…` and `f94c5d78…`.

The two clean clones were built with the pin set of this change. `859c94d`
and `e566e25` have identical build configuration, so it was applied to them
unchanged. Only that one `platformio.ini` was swapped in, without the gate
or bench envs, which those commits do not have. It is marked
`assume-unchanged` in the scratch clone, so the clean-tree label and the
export behave as at the commit. Archived as `platformio.build.ini`.

Boot artifacts produced by **every** build above, compared with the tracked bundle [F]:

| Artifact | Built SHA-256 | Tracked SHA-256 | Match |
|---|---|---|---|
| `bootloader.bin` (0x1000) | `3d234a7471f67b013686dabd4dee7c1fa915c9928463616a94bc9297acf1abf8` | same | **identical** |
| `partition-table.bin` (0x8000) | `148b959cbff1c38aa8e1d5c0ba9d612c54997b945e56a63f41223eef650653a1` | same | **identical** |
| `boot_app0.bin` (0xE000) | `f94c5d786a7a8fab06ac5d10e33bf37711a6697636dc037559ea19cc410a17f0` | same | identical; it is the framework's `tools/partitions/boot_app0.bin` |
| `target.json` | export left it byte-unchanged | — | identical |

> **Correction (issue #48).** The reproduction above is unaffected, but
> `boot_app0.bin` is not "blank otadata": it carries a selectable
> `{seq 1, UNDEFINED}` record, under which the pinned bootloader never writes
> VALID. The bundle no longer ships it; `ota_data_initial.bin` is the erased
> partition (8192 × `0xFF`, `7d2c7ac4…`), generated by `export_release.py`.
> The historical file is kept as `hub/tests/fixtures/otadata/
> boot_app0-seq1-undefined.bin` (negative fixture). The bench steps in §7
> that write and compare against `boot_app0.bin` describe the historical
> bench run, not the current install.

**What this demonstrates:**

* **The tracked release seed is reproduced bit for bit from its commit by the pinned set.**
  * The seed was built on 2026-08-21 in an environment nobody recorded.
  * Matching all 1,055,952 bytes establishes that its toolchain, framework and libraries produce the same output as the pinned set.
  * It does not prove they were the same package files, and nothing here shows they were not.
* HEAD rebuilds identically in two directories on this host, so `-ffile-prefix-map` works.
* Not shown: a different host or OS, or a different Python.

**One non-deterministic object exists, but it is not linked [F]:**

* The framework's `FrameworkArduino/firmware_msc_fat.c.o` embeds `__DATE__`/`__TIME__`.
* It differs between every two builds, and the final images are still identical.
* It is the ESP32-S2/S3 USB MSC firmware-update helper and is not referenced on ESP32.

---

## 3. Size, slot margin and layout

### 3.1 Current numbers

| | Seed `859c94d` | HEAD `e566e25` (release) |
|---|---|---|
| `.bin` size | 1,055,952 | **1,084,656** |
| Smallest OTA slot (app0 = app1) | 1,310,720 | 1,310,720 |
| Free in each slot | 254,768 | **226,064** |
| Slot use | 80.56 % | **82.75 %** |
| PlatformIO "Flash" (ELF sections) | 1,049,365 | 1,078,065 |
| Static DRAM (`.dram0.data` + `.dram0.bss`) | — | 29,408 + 26,392 = 55,800 of 327,680 (17.0 %) |
| IRAM (`.iram0.text` + vectors) | — | 89,611 + 1,027 |
| `.flash.text` / `.flash.rodata` | — | 773,983 / 184,036 |

Other sizes [F]:

Re-measured after the remediation (`.bin` = what the gate checks; both OTA slots are 1,310,720 B):

| Env | Image bytes | Free in the smallest slot | Gate |
|---|---:|---:|---|
| `esp32-node` (dev) | 1,084,704 | 226,016 | pass |
| `esp32-node-release` | 1,084,704 | 226,016 | pass (export refused: dirty tree) |
| `esp32-node-ota-bench-withhold` | 1,086,304 | 224,416 | pass |
| `esp32-node-ota-bench-confirm` | 1,086,336 | 224,384 | pass |
| `esp32-node-debug` | 1,319,232 | **−8,512** | would refuse; PlatformIO's own size check stops the build first |

* Versus clean HEAD (1,084,656 B): +16 B for the longer `-dirty` label and +32 B for the identity record (§4.3).
* Before the remediation: dev/release 1,084,672 B; bench 1,086,272 / 1,086,320 B.

**Heap is not static RAM.** Run-time free heap with Wi-Fi, MQTT, the publish
buffer and the camera is unmeasured **[P]**.

### 3.2 The mDNS change after the seed

* Exactly one firmware commit lies between the seed and HEAD: `e3af26e` ("fix: harden appliance discovery contract").
* It added `src/net/hub_endpoint.{h,cpp}` and the stale-address recovery, plus `ESPmDNS` (`MDNS.begin`, `MDNS.queryHost`) in `main.cpp`.
* Image growth: **+28,704 B**.
  * Symbols whose names contain `mdns`: 23,323 B in HEAD, none in the seed.
  * `HubEndpoint`: 541 B.
  * The rest (strings, lwIP/netif glue) is not attributed.

  All three figures come from `nm -S` over both ELFs [F].
* The build configuration (`platformio.ini`, `scripts/`, `partitions.csv`) is unchanged between `859c94d` and `e566e25` [F].

### 3.3 Pre-existing: the debug env does not fit an OTA slot

`esp32-node-debug` (`build_type = debug`, `CORE_DEBUG_LEVEL=3`) fails
PlatformIO's own size check at clean HEAD: "program size (1312589 bytes) is
greater than maximum allowed (1310720 bytes)" [F]. With the remediated tree
it is 1,312,637 B.

That figure is **ELF section accounting**, not the image. The **actual debug
image** is larger:

* 1,319,232 B, which is **8,512 B over** the slot [F].
* It was produced from the rejected debug ELF for measurement only, with the
  same `esptool.py elf2image --flash_mode dio --flash_freq 40m --flash_size
  4MB --elf-sha256-offset 0xb0` that PlatformIO runs.
* The same command reproduces PlatformIO's release `.bin` byte for byte, which
  calibrates the method.
* The gate's own validator refuses the measured image: "8512 over the
  smallest OTA slot app0".

The independent review measured 1,319,200 B before the 32-byte identity
record existed.

This is a pre-existing defect and was **not** changed here. The debug env is
**oversized** and stays so until a separately qualified correction. The
review suggests `debug_build_flags = -Os -g2 -ggdb2`, to be re-measured
through the unchanged gate, without enlarging the layout or relaxing
acceptance. The two bench envs fit, so this does not block F1-A2. Open item.

### 3.4 Deterministic slot gate (new; corrected for D1–D3)

`firmware/scripts/ota_slot_gate.py` is a post script in every env. The
checks live in `firmware/scripts/fwimage.py`, plain Python shared with
`export_release.py` and the tests. They follow the **pinned ESP-IDF v4.4.7**
sources: `flash_partitions.c`, `esp_image_format.c`, `bootloader_common_loader.c`,
the package's `gen_esp32part.py` and `soc.h`, and the symbols of the pinned
`bootloader_dio_40m.elf`.

> **Correction.** The first version claimed "one complete ESP32 image" and
> hooked only `buildprog`. The independent review showed that this was too
> weak and did not cover every target: a truncated table, a corrupted entry
> magic and a bad MD5 were accepted (D1); `bootloader.bin` and a
> misaligned, re-digested seed were accepted as applications (D2); and
> `-t <firmware.bin>` bypassed the gate (D3). `-t upload` and `-t nobuild
> -t upload` uploaded a corrupted image with exit 0; that was reproduced
> here with a fake uploader. Those claims are withdrawn; what holds now is
> below.

**Partition table, fail-closed [F, tested]:**

| Category | Rules |
|---|---|
| Bootloader rule | every entry's magic is `0x50AA`, the single MD5 entry or the `0xFFFF/0xFF/0xFF` end marker, within the **96 entry slots** of 0xC00 bytes (`ESP_PARTITION_TABLE_MAX_ENTRIES`, which includes the end marker); the MD5 matches; every region lies inside the 4 MB flash |
| `gen_esp32part` rule | unique names; no overlap; nothing below 0x9000; app offsets 64 KiB aligned; one otadata of exactly 0x2000; partitions + MD5 below 0xC00 bytes. With MD5, that means at most **94 partitions**: slot 94 holds the MD5, slot 95 the end marker |
| Bootloader slot indexing | OTA slots are `ota_0..ota_(n-1)` without gaps or duplicates, n ≥ 2 |
| POLICY, stricter and stated as such | an MD5 entry must be present; no entry after it; the MD5 entry's bytes 2–15 are 0xFF (gen_esp32part writes them so; neither it nor the bootloader reads them); data offsets 4 KiB aligned; OTA slot sizes multiples of 4 KiB; NUL-padded ASCII names; no unknown flags; an nvs and an otadata partition exist |

*Correction after the self-review (N1):* the first remediated parser scanned
only 95 slots. It refused a 94-partition table that the pinned gen_esp32part
emits and the bootloader accepts. The boundary is now tested in both
directions, and against the pinned `gen_esp32part.py` itself
(`docs/OTA_F1_A1_SELF_REVIEW_FOLLOWUPS.md`).

Nothing partially parsed is ever returned. The exporter now uses the same
parser for `target.json` and validates the table before copying any file
into the bundle.

**Application image [F, tested]:**

* magic, chip id ESP32, ≤ 16 segments;
* each segment length a multiple of 4 and < 16 MB;
* mapped (IROM/DROM) segments agree with their flash offset modulo the 64 KiB MMU page;
* loaded segments pass the bootloader's `verify_load_addresses()`: DRAM/IRAM/RTC classes, the bootloader's own DRAM `0x3FFF0000–0x3FFF04D0` and loader IRAM `0x40078000–0x4007B3AF`, and the D/IRAM alias recursion. Only the run-time stack test is left to the bootloader;
* IDF-API: segment 0's data starts with the `esp_app_desc_t` magic
  `0xABCD5432`. This is where `bootloader_common_get_partition_description()`
  and `esp_ota_get_partition_description()` read it. The pinned bootloader
  reads it only under anti-rollback, which is off, so this is an API
  requirement, not a boot requirement. (Labels corrected after the
  self-review, N1.)
* checksum byte at the 16-byte padded end; appended SHA-256 over all preceding bytes;
* POLICY: segment 0 loads into mapped DROM. IDF does not check this; its
  linker script puts the descriptor there in every framework application.
* POLICY: the digest must be present, and there may be no trailing bytes.
* POLICY: no **non-loaded** segment. IDF's `should_load()` skips an unmapped
  segment below `0x10000000` (`0x0` padding, `0x4` reserved for MD5): it is
  checksummed and hashed, but never placed and never address-checked, so IDF
  accepts it. The pinned esptool's `elf2image` writes such a zero-address
  padding segment when no RAM segment can fill an MMU alignment gap (and for
  secure padding). The gate refuses it, naming the rule:
  `segment N at 0x00000000 is a non-loaded (padding/reserved) segment: valid
  for ESP-IDF, refused by NodeGarden policy`. Before the final review (L1)
  the same image was refused with the bootloader's "bad load address range",
  which misattributed the rule; the accepted set did not change.

**Supported candidate-image profile (F1-A1).** An ESP32 application as the
pinned framework links it, unsigned and unencrypted: ≤ 16 segments, segment 0
in DROM holding `esp_app_desc_t`, every other segment either mapped
(DROM/IROM) or loaded into IRAM/DRAM/RTC memory, a valid checksum, an
appended SHA-256 and no trailing bytes. The seed and every current build fit
it (six segments, none non-loaded). A future build that emits a padding
segment fails closed at the gate, by name. Admitting one is a reviewed
change to this profile, not a silent widening.

A recomputed digest does not rescue a structurally invalid image. The tests
recompute checksum and digest for every structural mutation.

**Size:** the `.bin` must fit the **smallest** OTA slot. It warns above 90 %.

**Identity:** the embedded build identity record must equal what the build
claims (§4.3).

**Coverage of PlatformIO targets (D3) [F, real builds]:** deny by default.

* The gate is a dependency of `buildprog` and `upload`.
* For any explicit target list it is added to SCons' `BUILD_TARGETS` and
  made a dependency of every requested alias, except `checkprogsize`, which
  the image itself depends on.
* The only exemption is a request consisting solely of targets that cannot
  place an application image anywhere: clean, erase, monitor, menuconfig,
  compiledb, envdump, idedata, and the filesystem-image targets.
* With `-t nobuild` the table is read from `$BUILD_DIR/partitions.bin`.

Every case below started from an **existing** valid `firmware.bin` with 3
bytes appended. `upload` used a scratch `upload_protocol = custom` that only
copies `$SOURCE`, so no real upload was made:

| Target | Before | After |
|---|---|---|
| (default) / `buildprog` / `export-factory-bundle` | exit 1 (gate) | exit 1 (gate) |
| `-t .pio/build/<env>/firmware.bin` | **exit 0**, gate never ran | exit 1 (gate) |
| `-t upload` | **exit 0, corrupted image uploaded** | exit 1 (gate), nothing uploaded |
| `-t nobuild -t upload` | **exit 0, corrupted image uploaded** | exit 1 (gate), nothing uploaded |
| `-t size` / `-t checkprogsize` / `-t <firmware.elf>` | exit 0, gate never ran | exit 1 (gate) |

Positive controls with the valid image: default, direct `.bin`, `nobuild
upload`, `checkprogsize` and `size` all exit 0 with the gate's pass line. Both
uploads deliver a byte-identical copy. `envdump` is not gated.

Not covered, by nature: running `esptool.py` by hand.

**Why PlatformIO's check is not enough [F]:** `builder/main.py
_update_max_upload_size` sizes against the first `factory`/`ota_0` partition
only, and `checkprogsize` measures ELF sections rather than the `.bin`.

**Real-build negative test [F]** (first version of the gate; the size rule is
unchanged since):

* With `app1` shrunk to 0x100000 in a scratch copy of `partitions.csv`, PlatformIO's check passed (82.3 % of ota_0).
* The gate stopped the build: `REFUSING THIS IMAGE: application is 1084672 bytes, 36096 over the smallest OTA slot app1 (1048576 bytes)` (exit 1).
* The scratch file was restored.

**Canonical length:** the gate makes "image length" equal "file length". The
artifact SHA-256 therefore covers the entire image including its appended
digest (§4.2).

The partition table is unchanged.

**AsyncTCP:**

* It is compiled (`libAsyncTCP.a`) as a dependency of espMqttClient, but nothing links it: the HEAD ELF has 0 AsyncTCP symbols [F].
* The firmware uses the synchronous `espMqttClient`.
* It is pinned so the compile itself cannot float.

---

## 4. Build identity

### 4.1 Finding confirmed and fixed (labels)

**Confirmed [F]:**

* `env:esp32-node` and `env:esp32-node-release` of one clean commit both reported `0.1.0` / `<short hash>`.
* Their bytes differ: the dev build may compile `include/dev_secrets.h`.
* `git diff --quiet` ignored staged changes and untracked source files, which the build globs from `src/`.

Two consequences:

* H3-A's store would see "one version/build_hash naming two different binaries" (`firmware_store.py:399`).
* A node could claim "current" while running other bytes.

**Change (`firmware/scripts/build_meta.py`).** Release labels are unchanged; non-release labels become distinct:

| Build | Label |
|---|---|
| release env, clean tree | `e566e25` (unchanged scheme) |
| release env, dirty tree | `e566e25-dirty` (export refuses it, as before) |
| any non-release env (dev, debug, bench) | `e566e25+dev`, `e566e25-dirty+dev` |
| no git | `nogit` / `nogit+dev` (dirty state unknown → export refuses) |

How the label is derived:

* **Release vs non-release** is decided from the env's `build_flags` defining `NG_RELEASE_BUILD`, the same define `main.cpp` and the exporter use.
* **Dirty** means any tracked change against `HEAD`, staged or unstaged, anywhere in the repo, **or** an untracked, non-ignored file inside `firmware/`.
* Ignored files (`dev_secrets.h`, `.pio/`) do not count. Their effect is what `+dev` marks.

The hub's label rule (`[!-~]{1,128}`, `firmware_store.py:101`) admits `+`.
Release manifests and the tracked seed are unaffected.

### 4.2 Labels are not the identity

The artifact identity remains the SHA-256 of the complete `.bin`
(contract §3). Three different values exist for the same image [F]:

| | Seed | HEAD release |
|---|---|---|
| Artifact SHA-256 (complete file; hub identity) | `a937489a…` | `a119168c…` |
| Appended ESP image digest (last 32 B; what `esp_partition_get_sha256()` returns for an app partition [I, IDF `bootloader_common_get_sha256_of_partition`]) | `a0d4afbc…` | `e935ebec…` |
| App-descriptor `app_elf_sha256` (ELF file, inserted by `--elf-sha256-offset 0xb0`, `tools/platformio-build.py:247-254`) | `72cada15…` | differs per build |

So **`esp_partition_get_sha256()` is not the artifact hash.** A node that must
report the artifact identity has to hash its running partition from offset 0
for the exact artifact length (F1-B/F1-D).

The app descriptor's version/project/date fields are the framework's
(`arduino-lib-builder`) for every NodeGarden build [F]. A label can never
prove bytes; only the SHA-256 can.

### 4.3 The identity macros are reserved (D4)

**The inherited defect, reproduced [F].** The review's case:

* a clean `e566e25` release build with `PLATFORMIO_BUILD_FLAGS='-DFW_BUILD_HASH=\"manual\"'`;
* it **exited 0 and exported**, with 132 "FW_BUILD_HASH redefined" warnings;
* the published image (`11194263…`) embeds only `manual`, while `firmware.json` says `e566e25`.

The cause: `build_meta.py` appended its define, and a later command-line
definition won. The exporter trusted the build environment, not the bytes.

**Correction: three layers, each tested on a real build:**

1. **Before compilation** (`build_meta.py`). The build is refused, with 0
   objects compiled, when either macro is `-D`/`-U`-defined in any of these:
   * `BUILD_FLAGS`, `SRC_BUILD_FLAGS`, `CPPDEFINES`, `CCFLAGS`, `CFLAGS`, `CXXFLAGS`, `ASFLAGS`, `ASPPFLAGS`, `CPPFLAGS`;
   * the environment variables `PLATFORMIO_BUILD_FLAGS`, `PLATFORMIO_BUILD_SRC_FLAGS` and `PLATFORMIO_SRC_BUILD_FLAGS`.

   It is also refused when `build_unflags` / `PLATFORMIO_BUILD_UNFLAGS`
   names one, or when any `#define`/`#undef` of one appears in
   `src/`, `include/` or `lib/` other than the two in `include/config.h`.
   This covers development, release and bench envs alike.
2. **In the compiler.** `include/config.h` `#error`s if `FW_VERSION` arrives
   already defined.
3. **On the bytes.**
   * `src/build_identity.cpp` compiles one record, `"NGFWID1|" FW_VERSION "|" FW_BUILD_HASH "|"`, into flash rodata (`ng_fw_identity`, kept by `-Wl,--undefined=ng_fw_identity`, 32 B).
   * The gate reads it out of the final `.bin` and refuses unless it equals `config.h`'s `FW_VERSION` and the label `build_meta.py` derived.
   * `export_release.py` repeats that check on the exact bytes it publishes, before writing anything. A mismatch therefore fails the build before any export.

| Real build (remediated tree) | Result |
|---|---|
| release, `PLATFORMIO_BUILD_FLAGS=-DFW_BUILD_HASH=\"manual\"` (the review's case) | exit 1, layer 1, 0 objects compiled |
| dev, `PLATFORMIO_BUILD_SRC_FLAGS=-DFW_VERSION=\"9.9.9\"` | exit 1, layer 1 |
| release, `PLATFORMIO_BUILD_UNFLAGS=-DFW_BUILD_HASH` | exit 1, layer 1 |
| release, `-include <outside header>` that `#undef`s and redefines `FW_BUILD_HASH`, a route layer 1 cannot see | 134 objects compiled, then **exit 1 at the gate**: "image embeds … build 'manual' but this build claims … 'e566e25-dirty'"; no export ran |
| dev, `-include <outside header>` defining `FW_VERSION` | exit 1, layer 2 `#error` |
| dev, no override (control) | exit 0; identity `0.1.0/e566e25-dirty+dev` |

Same-host historical reproducibility is unaffected: `859c94d` and `e566e25`
predate the record and rebuild bit for bit (§2). Labels keep their scheme,
`+dev` included (§4.1). The tracked seed carries no record. It is not
re-exported, so nothing checks it for one, and the hub reads the identity
from `firmware.json`.

---

## 5. Deferred Arduino confirmation (rollback startup prerequisite)

### 5.1 Framework source (pinned package) [F]

`cores/esp32/esp32-hal-misc.c`:

* lines 202–209, compiled only under `#ifdef CONFIG_APP_ROLLBACK_ENABLE`:
  `bool verifyOta() __attribute__((weak)); { return true; }` and
  `bool verifyRollbackLater() __attribute__((weak)); { return false; }`.
  This is a **C** file, so both are C-linkage symbols.
* `initArduino()` lines 224–239 run **first in initArduino**, before PSRAM init, `nvs_flash_init()` and `setup()`:

  ```c
  if (!verifyRollbackLater()) {
      if (esp_ota_get_state_partition(running, &s) == ESP_OK
          && s == ESP_OTA_IMG_PENDING_VERIFY) {
          if (verifyOta()) esp_ota_mark_app_valid_cancel_rollback();
          else esp_ota_mark_app_invalid_rollback_and_reboot();
      }
  }
  ```

  Defaults: any PENDING_VERIFY image is confirmed before NodeGarden runs. An
  override of `verifyRollbackLater()` returning true skips the block
  completely, and `verifyOta()` is then never consulted.
* `cores/esp32/main.cpp`: `app_main()` sets `loopTaskWDTEnabled = false`, then calls `initArduino()`, then creates `loopTask`, which runs `setup()` and then `loop()`.
* The framework's own `libraries/RainMaker/src/RMaker.cpp:10` uses exactly `extern "C" bool verifyRollbackLater() { return true; }`. RainMaker is not linked here.
* The same `initArduino()` erases the whole NVS partition when `nvs_flash_init()` returns `ESP_ERR_NVS_NO_FREE_PAGES` or `ESP_ERR_NVS_NEW_VERSION_FOUND` (lines 249–253). This matters for rollback compatibility (supplementary finding S-13).

### 5.2 Bench module (new, gated)

`firmware/src/ota/boot_validation.{h,cpp}` compiles to **nothing** unless
`NG_OTA_BENCH` is defined. With it:

* strong `extern "C" bool verifyRollbackLater() { return true; }`;
* `BootValidation::begin()` (first in `setup()`) logs:
  * running slot and address, boot slot;
  * the `img_state` token (same vocabulary as the hub's `img_state`);
  * last invalid partition, reset reason;

  It then subscribes the loop task to the task watchdog (`enableLoopWDT()`).
* `BootValidation::tick()` (first in `loop()`) applies a **bench** policy:
  * confirm after `NG_OTA_BENCH_CONFIRM_AFTER_MS`, checking that the persisted state actually became `valid`, never trusting the API call alone;
  * and/or `esp_ota_mark_app_invalid_rollback_and_reboot()` after `NG_OTA_BENCH_INVALIDATE_AFTER_MS`.
* **Deadline semantics (corrected wording).** Both deadlines are elapsed
  `millis()` since the end of `BootValidation::begin()`, which runs first in
  `setup()`, after `delay(200)`. They are wall-clock time from that
  initialization point, **not** accumulated loop time. A long blocking call
  in `loop()` does not stretch them; it is checked on the next `tick()`.

New envs `esp32-node-ota-bench-withhold` (never confirm; app-requested rollback
60 s after `begin()`) and `esp32-node-ota-bench-confirm` (confirm 20 s after
`begin()`):

* they extend the **development** env, so they get `+dev` labels and export nothing;
* they write `firmware.map`;
* **credentials.** Extending the development env used to mean the bench
  images compiled whatever `include/dev_secrets.h` held, so placeholders were
  only assumed from the env name. `main.cpp` now selects
  `dev_secrets.example.h` whenever `NG_OTA_BENCH` is defined, exactly as for a
  release. A test pins that. The bench procedure (§7.4) still checks each
  image for every placeholder value before flashing. The pre-remediation
  bench images were checked the same way and carried all 5 placeholder
  strings; their build clone used a placeholder copy of the header.

A bench confirmation after N seconds is **not** a health policy. It only
qualifies the mechanism.

### 5.3 Link evidence: the override really overrides [F]

| Check | Production `esp32-node` | Bench `-withhold` |
|---|---|---|
| `nm firmware.elf` | `401839fc W verifyRollbackLater` (weak default) | `4018369c T verifyRollbackLater` (strong) |
| Body | `movi.n a2, 0; retw.n` (returns false) | `movi.n a2, 1; retw.n` (returns true) |
| `initArduino` call site | `l32r a8, 0x400d175c; callx8 a8`; literal = `0x401839fc` | `l32r a8, 0x400d17b4; callx8 a8`; literal = `0x4018369c` |
| Linker map (`firmware.map`) | — | `.text.verifyRollbackLater 0x4018369c 0x7 src/ota/boot_validation.cpp.o`; the weak `.text.verifyRollbackLater` of `libFrameworkArduino.a(esp32-hal-misc.c.o)` is listed under discarded input sections at address 0; the cross-reference resolves `verifyRollbackLater` to `boot_validation.cpp.o` |

**Re-checked after the remediation [F]** (remediated builds; disassembly and
maps archived):

| ELF | `verifyRollbackLater` | Body |
|---|---|---|
| `esp32-node` / `esp32-node-release` | `401839fc W` (weak) | `movi.n a2, 0; retw.n` |
| `esp32-node-ota-bench-withhold` | `4018369c T` (strong) | `movi.n a2, 1; retw.n`; map: `boot_validation.cpp.o`, framework copy discarded |
| `esp32-node-ota-bench-confirm` | `401836c4 T` (strong) | `movi.n a2, 1; retw.n`; map: `boot_validation.cpp.o`, framework copy discarded |

Every remediated ELF, debug included, also carries `ng_fw_identity` (`D`, at
`0x3f40132a`, DROM).

Further checks:

* In both builds `initArduino` still contains the `esp_ota_mark_app_valid_cancel_rollback` call. Only the branch is skipped, at run time.
* **Negative control [F]:** the same definition without `extern "C"`, compiled by the pinned g++, yields `_Z19verifyRollbackLaterv`. That symbol cannot override the C weak symbol, so the default would silently survive. A test pins the `extern "C"` spelling.

### 5.4 Production behaviour is unchanged [F]

Release build of HEAD versus release build with this change (both with the pinned set):

* 132 objects compared by name: **128 byte-identical**.
* `src/ota/boot_validation.cpp.o` is empty (0 text/data/bss, 0 symbols).
* The 3 differing objects (`main.cpp.o`, `hardware_info.cpp.o`, `payload.cpp.o`) differ only through the `FW_BUILD_HASH` string:
  * `e566e25` → `e566e25-dirty`, +6 bytes per string section;
  * ArduinoJson instantiated on `char[8]` → `char[14]`;
  * shifted literal offsets.
* The remaining difference is `firmware_msc_fat.c.o` (`__DATE__`, unlinked).
* The production ELF keeps the weak `verifyRollbackLater` (§5.3).

So production and release builds keep Arduino's early auto-confirmation, as
before.

**After the D1–D6 remediation.** The production and release images gain
exactly one thing: the 32-byte identity record `ng_fw_identity` in flash
rodata (§4.3). Nothing references it at run time. The other source changes
do not reach production code:

* the `NG_OTA_BENCH` branch in `main.cpp`'s credential selection is preprocessor-only, and production keeps its `dev_secrets.h` / release `dev_secrets.example.h` choice;
* `config.h` gains only a compile-time guard;
* the remaining changes are build scripts.

The object-by-object comparison above was **not** repeated after the
remediation. The evidence for "behaviour unchanged" is:

* the source diff, as above;
* the weak `verifyRollbackLater` still returning false in the remediated production and release ELFs (§5.3);
* the image size changes being +32 B against the pre-remediation tree (+48 B against clean HEAD, of which 16 B is the `-dirty` label).

That is software evidence, not a hardware observation.

### 5.5 Watchdog and pending-verification behaviour (pinned sdkconfig) [F]

* `CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE=y`, `CONFIG_APP_ROLLBACK_ENABLE=y`, anti-rollback off, secure boot off, flash encryption off.
* `CONFIG_BOOTLOADER_WDT_ENABLE=y` (9 s) and `CONFIG_BOOTLOADER_WDT_DISABLE_IN_USER_CODE` not set:
  * the RTC watchdog covers the bootloader and the very early app start;
  * the app startup then disables it [I, IDF behaviour for that option].
* Task WDT: on, 5 s, `PANIC=y`; idle task checked on CPU0 only (`CHECK_IDLE_TASK_CPU1` not set). Arduino's `loopTask` (CPU1) is **not** subscribed (`loopTaskWDTEnabled = false`).

  So **a hung `loop()` on CPU1 never resets the chip**, and a PENDING_VERIFY image would stay pending until power is cycled. Pending-verify is a state, not a timer.
* Interrupt WDT on (300 ms, both CPUs). Core dump to flash is enabled (the `coredump` partition is used).
* `CONFIG_LWIP_DNS_SUPPORT_MDNS_QUERIES=y`: resolving `*.local` through lwIP is enabled at configuration level. Behaviour is **[P]**.
* `CONFIG_OTA_ALLOW_HTTP` is not set, so `esp_https_ota` refuses `http://`. A plain-HTTP F1 must use `esp_http_client` (or a TCP client) together with `esp_ota_*`.

**Required in F1-D (design, not implemented):**

1. Override `verifyRollbackLater()` in production in the **same** change that adds:
   * an explicit health gate;
   * `esp_ota_mark_app_valid_cancel_rollback()` with a check of the persisted state;
   * a bounded confirmation deadline that ends in `esp_ota_mark_app_invalid_rollback_and_reboot()`;
   * a watchdog that covers the loop for the whole pending window (`enableLoopWDT()` or an explicit TWDT subscription).
2. Every blocking call in the pending window (mDNS query 1.5 s, flash erase, MQTT connect) must stay well under the 5 s TWDT, or feed it. Otherwise a healthy image is reset and rolled back.
3. A brownout, power cut or crash while pending rolls back. This is safe but must be reported as such by the **previous** image.

**Migration plan for the production switch:**

* It takes effect only on images that are themselves installed as OTA candidates, because a USB/factory flash leaves otadata `undefined`.
* Every node must first receive, by USB, a baseline image containing the F1 recovery/reporting logic.
* Images built before F1 have no override, so they auto-confirm. An OTA *to* such an image can never be rolled back by the bootloader. O-6 should refuse pre-F1 targets.

---

## 6. Bootloader provenance

### 6.1 Chain [F]

1. The pinned framework ships `tools/sdk/esp32/bin/bootloader_dio_40m.elf` (sha256 `a22955bf…a5a3`). It was built by arduino-lib-builder with the package's `tools/sdk/esp32/sdkconfig`.
2. The framework's `tools/platformio-build.py:71-119`:
   * uses `variants/esp32/bootloader.bin` if present (it is not; the variant directory holds only `pins_arduino.h`);
   * otherwise runs `esptool.py --chip esp32 elf2image --flash_mode dio --flash_freq 40m --flash_size 4MB` on that ELF.
3. With the pinned esptool 4.11.0 the result is **byte-identical** to the tracked `hub/firmware_targets/esp32/bootloader.bin` `3d234a74…` (§2).

The fleet bootloader is the one the hub's factory flash writes, which is this
file. A node flashed some other way may carry another bootloader **[P]**.

### 6.2 Rollback code is compiled into that bootloader [F]

* `bootloader_dio_40m.elf` contains `write_otadata`, `set_actual_ota_seq`, `bootloader_common_ota_select_invalid` and `bootloader_utility_get_selected_boot_partition`.
* Disassembly of the latter (`objdump -d`, saved as evidence) shows the two `CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE` blocks of ESP-IDF v4.4.7 `bootloader_utility.c:344-353` and `:394-400`. That source is identical at tag `v4.4.7` and commit `38eeba213a`.
  * For each otadata sector: `bnei a8, 1` (state == PENDING_VERIFY) → `movi.n a8, 4` (ABORTED) → `call8 write_otadata`.
  * After selection: `movi.n a8, 1` (PENDING_VERIFY) → `call8 write_otadata`. This is the NEW → PENDING_VERIFY transition.
* Bootloader log level is 0 (`CONFIG_BOOTLOADER_LOG_LEVEL=0`). That is why the shipped binary has no log strings, and why the bootloader will be silent on the bench.

### 6.3 The four categories

| Category | Status | Evidence |
|---|---|---|
| Rollback support present in upstream framework configuration | **Established** | Pinned package sdkconfig: `CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE=y` |
| Rollback support demonstrated in the compiled app | **Established** | `initArduino` PENDING_VERIFY block linked (`esp_ota_get_state_partition` → mark valid/invalid calls; log string present); the override is resolved by the linker (§5.3) |
| Rollback support established in the shipped bootloader | **Established at code level** | `3d234a74…` reproduced from the framework ELF; ELF disassembly contains the ABORTED/PENDING_VERIFY transitions |
| Actual automatic rollback observed on hardware | **NOT DONE** | F1-A2 (§7). Only this category satisfies the physical rollback gate |

**Unresolved:**

* behaviour under power loss during the bootloader's otadata write;
* the bootloader actually present on any already-deployed node;
* chip revision, eFuse and flash-geometry effects;
* whether the bench boards' ROM and flash timing match (all **[P]**).

---

## 7. F1-A2 hardware test plan (prepared, not executed)

> **Corrected after the independent review (BLOCK finding D5).** The first
> version wrote NEW otadata and read it back with esptool's default
> `--after hard_reset`. The write itself would then have booted B and turned
> NEW into PENDING_VERIFY, and a later readback's reset could have aborted
> it before the documented "first" boot. The procedure below no longer
> relies on reset options for that. A strap holds the chip in ROM download
> mode for the whole staging and readback phase. Every normal boot is one
> deliberate, logged operator action.

**Preconditions (human gates):**

* a **dedicated** bench ESP32 DevKit (4 MB, CP210x/CH340 auto-reset circuit), not a D4.5.2/qualification node, on a USB port of a machine that is not the qualification Pi;
* explicit authorization to flash it;
* a removable **IO0 strap**: a jumper wire from GPIO0 to GND (holding the BOOT button for minutes is not reliable);
* no hub or broker. The bench images are compiled against the tracked placeholders (`dev_secrets.example.h`, forced by `NG_OTA_BENCH` in `main.cpp`; §5.2), and no network is required. Before flashing, each bench image is checked to contain every placeholder value (Images, below). The env name alone proves nothing.
* **power arrangement:** the documented arrangement is the DevKit powered by
  its own USB connector, which also carries its on-board USB-UART. With that
  arrangement a **power-on boot cannot be captured**: removing USB power also
  removes the serial port. On replug the ROM prints its banner within
  milliseconds, but the host only reopens the port after enumeration, which
  takes hundreds of milliseconds or more. EN boots are capturable, because the
  port stays open. T3's evidence is limited accordingly (§7.5 T3). Full
  power-on capture needs the optional arrangement described there.
* **added self-review corrections (N3, N4):** a 90 s baseline observation,
  `reset_reason` and unexpected-reset evidence, host timestamps, and explicit
  invalidation rules (§7.6).
* **added final-review corrections (P1, P2):** every test's entry state and
  restart path, so that a restart after S1 rebuilds what it needs (§7.6.2);
  and a classification in which a correctly observed wrong outcome is a FAIL,
  never an INVALID run (§7.6.1).

### 7.1 Boot states and the one rule

| State | How it is entered | 2nd-stage bootloader runs? | otadata can change? |
|---|---|---|---|
| **D**: ROM serial download mode | any reset while GPIO0 is low (strap fitted) | **no** | **no** |
| **N**: normal boot | a reset while GPIO0 is high (strap removed) | **yes**: PENDING_VERIFY → ABORTED, then NEW → PENDING_VERIFY for the selection (§6.2) | **yes** |

**Rule:** the strap is fitted for every flash write and every readback. It
is removed only for an **intended normal boot**, which is always the same
three operator actions, logged in the bench journal with a time:

1. start the serial capture (§7.3), with the strap still fitted;
2. remove the strap;
3. press **EN** once.

With the strap fitted, every reset lands in D, the 2nd-stage bootloader
cannot run, and no otadata transition can happen. That holds for EN, the
DTR/RTS auto-reset, esptool's resets, a watchdog, brownout or power cycle.
esptool's reset options are a second line of defence, not the mechanism.

**Leaving N back to D** (to read otadata after a boot): **hold EN**, fit the
strap, then release EN. The chip is in reset while the strap goes on, so
GPIO0 cannot be driven by the app; on the ESP32-CAM profile it is the camera
XCLK output. Resetting a running image is itself the "reset without
confirmation" event of T1. The bootloader records the consequence (ABORTED)
only at the **next N**. So the PENDING_VERIFY state can be read back in D
first.

**Evidence of the boot count:** the ROM prints its banner on UART0 at
115200 on every reset, independent of the silent 2nd-stage bootloader
(`CONFIG_BOOTLOADER_LOG_LEVEL=0`):

* `boot:0x13 (SPI_FAST_FLASH_BOOT)` marks an N;
* `boot:0x3 (DOWNLOAD_BOOT(UART0/UART1/SDIO_REI_REO_V2))`, or similar `DOWNLOAD_BOOT` wording, marks a D.

Each test's capture must show exactly the planned N banners, wherever the
boot is capturable (EN boots and app-initiated restarts; not the power-on
boot of T3 in the documented arrangement).

**Unplanned normal boots.** While the strap is removed, *any* reset is an N:
the loop task watchdog (enabled by the bench module, panics after 5 s
without a loop iteration), the interrupt watchdog, a panic or exception, a
brownout (for example a weak USB port during Wi-Fi activity), or a loose
cable. The bootloader treats such a boot exactly like the planned one: it
turns PENDING_VERIFY into ABORTED and the previous slot runs. **An unplanned
reset of a pending image therefore produces the same end state as a
successful rollback test.** Only the boot count and the reset reason
distinguish them, which is why both are mandatory evidence.

**Reset reason.** Every bench image prints `reset_reason=<n>`
(`esp_reset_reason()`, `esp_system.h` of the pinned framework) in its
`ota-bench:` line:

| Value | Name | Expected when |
|---|---|---|
| 1 | `ESP_RST_POWERON` | an EN press or a power-on (on ESP32, EN is a power-on reset; `ESP_RST_EXT` does not apply) |
| 3 | `ESP_RST_SW` | the app's own `esp_restart()`; in this plan only T2's rollback request |
| 4–7, 9 | `PANIC`, `INT_WDT`, `TASK_WDT`, `WDT`, `BROWNOUT` | **never**. Each one is an established deviation (§7.6.1) |

The ROM banner's `rst:` field is recorded alongside it: `rst:0x1
(POWERON_RESET)` for EN or power, `rst:0xc (SW_CPU_RESET)` for a software
restart or panic.

**Two clocks.** The bench deadlines (§7.4) are **software uptime**: `millis()`
since `BootValidation::begin()`, restarted by every boot. Observation windows
and the operator's "within 50 s" are **real elapsed time**, taken from the
host timestamps of the serial capture (§7.3). The two differ by the boot
time, under a second, which the 10 s margins absorb. A stability claim, such
as "ran 90 s without a reset", needs a **continuous** timestamped capture over
the whole interval. A period without a running capture is unobserved, and
an unobserved period is no evidence of stability, even if the next readback
looks unchanged.

### 7.2 esptool invocation (pinned esptool.py 4.11.0)

Run from `firmware/` with the pinned package:

```sh
export PORT=/dev/ttyUSB0                 # the bench board only
export ESPTOOL_BEFORE=default_reset ESPTOOL_AFTER=no_reset   # defence in depth
ET="pio pkg exec -p tool-esptoolpy -- esptool.py --chip esp32 --port $PORT --baud 460800 --before default_reset --after no_reset"
```

* Exact 4.11 spellings, with underscores: `--before {default_reset,usb_reset,no_reset,no_reset_no_sync}`; `--after {hard_reset,soft_reset,no_reset,no_reset_stub,watchdog_reset}`. esptool v5 renamed them with hyphens, so do not use v5 syntax with the pinned tool.
* **Every** esptool command in this plan spells `--after no_reset`. The default is `hard_reset`, and `hard_reset`, `soft_reset` and `watchdog_reset` are **forbidden** here. If the strap contact failed, any of them would perform an N.
* `--before default_reset` pulses DTR/RTS to enter download mode. With the strap fitted, that reset lands in D anyway.
* After a stub command, `--after no_reset` makes the stub re-enter the ROM loader by a software reset (`esptool/__init__.py:1098-1101`, `loader.py:1727-1731`). With the strap fitted, this is D.
* No esptool command is ever run while the strap is removed.

**Tripwire:** every otadata write is immediately read back in D. A NEW record
that still reads NEW proves that no N happened in between.

### 7.3 Serial monitor

```sh
pio device monitor -p $PORT -b 115200 --rts 0 --dtr 0 -f time | tee <evidence>/<test>-<step>.log
```

* `-f time` prefixes every line with the host time in milliseconds. That is
  the real-elapsed-time evidence of §7.1. (It replaces `--raw`, which
  disables all filters.)
* `--rts 0 --dtr 0` keep EN and IO0 released on the DevKit auto-reset circuit.
* Some USB-UART drivers still pulse the lines when the port opens. That is why the monitor is started **with the strap fitted**: such a pulse can only cause a D, which shows as a DOWNLOAD_BOOT banner in the capture.
* The monitor and esptool cannot share the port. Close the monitor (Ctrl+C) before any esptool command.

### 7.4 Images

* rebuild from the **committed** F1-A1 tree;
* each image passes the build's gate (image, table, identity; §3.4);
* record each image's SHA-256, size and embedded identity (`NGFWID1|…`);
* before flashing, check the placeholders with `python3 -I <scratch>/placeholder_check.py include/dev_secrets.example.h <image>`, which must report 5/5. (A copy of this checker is archived with the evidence; it prints no values.)
* A = `esp32-node-ota-bench-confirm`: baseline in app0; it logs slot and state;
* B_w = `esp32-node-ota-bench-withhold`;
* B_c = `esp32-node-ota-bench-confirm`;
* the boot bundle is the tracked `bootloader.bin` / `partition-table.bin` / `boot_app0.bin`, with hashes verified first (§2).

Bench deadlines count elapsed `millis()` from the end of
`BootValidation::begin()`, the first call in `setup()`, after
`delay(200)`. They do not count accumulated loop time:

* B_w asks for rollback 60 s after that point;
* B_c confirms 20 s after it.

### 7.5 Procedure

Every step names its state. "read X" means `$ET read_flash <addr> <len> <file>`
followed by `sha256sum` or `otadata.py decode`.

**S0 — identification (D, read-only).** Fit the strap, plug in USB.

* `$ET chip_id`, `$ET read_mac`, `$ET flash_id` (expect 4 MB);
* `pio pkg exec -p tool-esptoolpy -- espefuse.py --port $PORT --before default_reset summary`: secure boot and flash encryption must be off. Record the chip revision.

**S1 — factory staging (D).**

* `$ET erase_flash`;
* `$ET write_flash 0x1000 bootloader.bin 0x8000 partition-table.bin 0xe000 boot_app0.bin 0x10000 A.bin`;
* read back `0x1000` 17,536, `0x8000` 3,072, `0xe000` 0x2000 and `0x10000` `len(A)`: every SHA-256 equals its file. The otadata decodes to the seed: sector 0 seq 1 `undefined`; next boot `ota_0`, no transitions.

**What S1 establishes, and what it destroys.** After S1 the board holds
exactly the tracked boot bundle and A in app0, all hash-verified, and the
seed otadata. **app1 is erased** (`erase_flash`): any B_w or B_c from earlier,
and any otadata record a test produced, are gone. Every S1 therefore starts a
new **evidence sequence** (a new evidence subdirectory). A test's entry state
must be produced within the current sequence; a result from an earlier
sequence never satisfies it (§7.6.2).

**S2 — baseline boot and 90 s observation (N #1).** Nothing state-changing
(T1–T5) starts before S2 has passed.

* Do the intended normal boot. Expect A: `ota-bench: running=app0@0x010000 … img_state=undefined last_invalid=none reset_reason=1`.
* Keep the capture running for at least **90 s** of host time after that
  line, without touching the board. This exceeds the longest bench window
  (B_w's 60 s, T2's 70 s). It shows that the known-good image runs on this
  board, cable and port without a watchdog, panic or brownout reset.
  * PASS: exactly one SPI_FAST_FLASH_BOOT banner, no further `rst:` banner,
    and no `Guru Meditation`, `Task watchdog`, `abort()` or `Brownout` text,
    over one continuous capture of at least 90 s.
  * A failure means the board, supply or image is not fit for the bench.
    Stop. Do not proceed to T1 by retrying until it passes once.
* Then hold EN, fit the strap, release EN (D).
* Read otadata: it must still equal `boot_app0.bin`, because A writes nothing in `undefined`.

**Entry check, every test T1–T5 (D).** Before step 1, read back
`0x10000 len(A)`: SHA-256 == A. app0 holds the known-good image at the start
of every test; T5 adds its own conditions. If the check fails, the test is
not started: nothing in the plan writes app0 before T5, so this is a stop for
review (§7.6.1), not an INVALID run.

**T1 — withheld confirmation, rollback on reset (the gate).** app0 holds A,
and A stays there.

1. (D) `$ET write_flash 0x150000 B_w.bin`; read back `0x150000 len(B_w)` → SHA-256 == B_w.
2. (D) Stage the selection:
   * `otadata.py build od-new.bin --sector0 1:undefined --sector1 2:new` (what `esp_ota_set_boot_partition(app1)` writes from the seed: the next sequence for ota_1, in the other sector);
   * `$ET write_flash 0xe000 od-new.bin`.
3. (D) **Tripwire:** read `0xe000 0x2000`, then decode:
   * `selection` = sector 1, `ota_1`, `new`;
   * `next_boot` = `ota_1`, with transition `new → pending_verify` (sector 1).

   Anything else means an N happened. Stop.
4. **N #2.** Do the intended normal boot. Expect exactly one SPI_FAST_FLASH_BOOT banner, then B_w:
   * `running=app1@0x150000 … img_state=pending_verify`;
   * `automatic confirmation was deferred`.

   No `mark_app_valid` line may appear.
5. Within **50 s** of B_w's `ota-bench:` line (B_w's own rollback request comes at 60 s): hold EN, fit the strap, release EN → D. One DOWNLOAD_BOOT banner. Close the monitor.
6. (D) Read otadata:
   * sector 1 = seq 2 `pending_verify`: the bootloader did NEW → PENDING_VERIFY, and nothing confirmed it;
   * decoded `next_boot` = `ota_0`, with transition `pending_verify → aborted` (sector 1).
7. **N #3.** Do the intended normal boot. Expect A: `running=app0 … img_state=undefined last_invalid=app1`.
8. Hold EN, fit the strap, release EN → D. Then read:
   * otadata: sector 1 = seq 2 `aborted`; selection sector 0 `ota_0`;
   * app0 and app1: both hashes unchanged.

**PASS:**

* exactly 3 N banners;
* every `ota-bench:` line shows `reset_reason=1` (EN), and there is no panic,
  watchdog or brownout text. This is what rules out an unplanned reset
  producing the same end state (§7.1);
* B_w was never `valid`;
* the bootloader's ABORTED is seen only after N #3;
* the PENDING_VERIFY seen in step 6 proves the abort happened at that boot and not earlier.

If step 5 is missed (B_w requests its own rollback at 60 s), that is an
established deviation. Record it, end the run and classify it (§7.6.1,
scenarios P-2 and P-3).

**T2 — app-requested rollback after the deadline.**

1. Repeat T1 steps **1–4**: write B_w to app1 and read it back (SHA-256 ==
   B_w), re-stage `od-new.bin`, read the tripwire, then N. The write is
   repeated even when T1 has just left B_w there: an S1 restart (§7.6.2)
   erases app1, and an erased app1 behind an `ota_1 new` selection does not
   exercise T2 at all — the bootloader cannot load app1 and A runs, while the
   tripwire, which reads only otadata, still looks right.
2. Leave B_w running for ≥ 70 s of host time, under continuous capture. At 60 s of B_w's uptime expect `confirmation deadline passed -> mark_app_invalid_rollback_and_reboot`.
3. `esp_ota_mark_app_invalid_rollback_and_reboot()` writes the running record's state as **INVALID** (`ESP_OTA_IMG_INVALID`), then calls `esp_restart()`. That restart is a **second, app-initiated N** (strap removed). Expect A with `last_invalid=app1 reset_reason=3`, and the ROM banner `rst:0xc (SW_CPU_RESET)`.
4. Hold EN, fit the strap, release EN → D. Read otadata:
   * sector 1 = seq 2 **`invalid`**. INVALID is the app's write. The bootloader leaves an INVALID record unchanged (it rewrites only PENDING_VERIFY) and skips it as not selectable;
   * selection: sector 0, `ota_0`.

   Reading **`aborted`** instead means the bootloader's PENDING_VERIFY →
   ABORTED path ran: B_w was reset before its own request took effect. That
   is T1's outcome, not T2's. If the capture establishes that reset (an
   unplanned banner, `reset_reason` 1, 4–7 or 9 before the 60 s request), the
   run is INVALID (§7.6.1, P-6). Without such evidence, over a continuous
   capture, it is a FAIL: the request did not take effect as specified.

**T3 — power cut while pending.** This test asks one question: does a
PENDING_VERIFY record survive power loss, and does the next power-on boot
abort it? In the documented arrangement (§7, preconditions) the power-on
boots cannot be captured. The evidence is therefore the otadata readbacks
before and after, not a boot count.

1. As T1 steps **1–4**: write B_w to app1 and read it back (SHA-256 == B_w),
   re-stage, tripwire, N, capture B_w's `pending_verify` line. The B_w write
   is never skipped, for the reason given at T2 step 1.
2. Within 50 s: **unplug USB** with the monitor still open. The board is unpowered, and the monitor reports the lost port. Do **not** close the monitor first: closing the port can pulse DTR/RTS, and with the strap removed that is an EN reset, an unplanned N that would abort the record before the power cut.
3. Fit the strap while the board is unpowered, then replug. This is a cold start into D, with no banner captured.
4. Read otadata: sector 1 = seq 2 `pending_verify`.
   * This proves the record survived the power loss.
   * It also proves the cold start in step 3 was a D: an N would already have written `aborted`.
5. **N by power:** unplug, remove the strap, replug. That is a power-on N, with no banner captured. Do **not** open the monitor during this step: opening the port with the strap removed could pulse EN and add a boot. Wait at least 10 s, so the bootloader has run and A is up.
6. Fit the strap by the EN sequence (hold EN, fit, release) → D. Read otadata:
   * sector 1 = seq 2 `aborted`;
   * selection: sector 0, `ota_0`.

**T3 claims, exactly:** a PENDING_VERIFY record survived a power loss, and
the power-on path aborted it and selected the previous slot. **T3 does not
claim** how many boots happened in step 5, or that no unplanned reset occurred
there. Both are unobserved. A brownout loop on replug would end in the same
readback, and that is acceptable for this question.

Step 5 is the one step whose execution only the journal records. A step 6
readback that still shows `pending_verify`, or a selection other than
`ota_0`, after a journal that records step 5 as done, is a FAIL (§7.6.1,
P-7), not an INVALID run: an unevidenced "perhaps the board did not boot"
never downgrades it. The review that follows may use T3-F to examine step 5.

**Optional full-capture variant, T3-F**, only if a complete boot count is
required. It needs:

* a **separately powered serial logger**: a second USB-UART adapter on its own
  USB port, wired to the board's U0TXD (GPIO1) → RX and GND, with the
  DevKit's own USB unplugged. It captures continuously across the board's
  power cycles.
* a **controllable board supply**: a switched 5 V source into the DevKit's
  5V/VIN and GND pins, or a USB power switch that does not carry the logger.
* EN and the strap operated by hand, as before. esptool then runs over the
  logger adapter, with RX/TX both wired and the strap fitted.

With T3-F, steps 3 and 5 are captured, and T3-F's PASS adds: exactly one
power-on banner in step 5, with `reset_reason=1`. T3-F is a separate, approved
bench change. It is not part of the default plan.

**T4 — positive control, confirmation persists.**

1. (D) Write B_c to app1 (`0x150000`) and read it back (SHA-256 == B_c). Re-stage `od-new.bin` and read the tripwire. T4 needs nothing from T1–T3 except a passed S2 in the current sequence.
2. **N.** After ≥ 25 s expect `mark_app_valid -> ESP_OK, img_state now valid`.
3. Hold EN, fit the strap, release EN → D. Read otadata: sector 1 = seq 2 `valid`.
4. **N** twice, each followed by EN-hold / strap / D and an otadata read. Each time B_c runs `running=app1 img_state=valid`, with no rollback, and otadata is unchanged.

**T5 — reverse direction, without risking the recovery image.**

Up to here app0 holds the known-good A, and nothing has written app0 since
S1. T5 is the only step that overwrites app0, and only under these entry
conditions, all checked in D:

* app1 reads back as exactly B_c;
* otadata reads sector 0 = seq 1 `undefined`, sector 1 = seq 2 `valid`;
* T4 **passed in the current evidence sequence** (no S1 since), and showed B_c booting `valid` at least twice;
* the host holds A, B_c and the boot bundle with verified hashes, so a factory re-flash is possible at any time.

If any of these fails, T5 is not run. After a passed T4 nothing in the plan
writes app1 or otadata, so a failed entry condition is a stop for review, not
an INVALID run. The `valid` record must be the one T4 observed the
bootloader and B_c produce; it is never written by hand (`otadata.py build`
with `2:valid`) to satisfy this list.

1. (D) Write B_w to **app0 only** (`0x10000`) and read it back. app1 is never written in T5.
2. (D) Stage the selection:
   * `otadata.py build od-t5.bin --sector0 3:new --sector1 2:valid` (seq 3 maps to `(3-1) % 2 = ota_0`, in the other sector than the active seq 2);
   * write it, then read the tripwire: next boot `ota_0`, `new → pending_verify`.
3. **N.** B_w runs from app0: `running=app0 … pending_verify`.
4. Within 50 s: hold EN, fit the strap, release EN → D. Read otadata: sector 0 `pending_verify`.
5. **N.** Expect B_c from app1, `img_state=valid`, `last_invalid=app0`.
6. → D. Read:
   * otadata: sector 0 `aborted`; selection sector 1 `ota_1`;
   * app1: hash still B_c.

   The validated recovery image was never touched, and the bootloader returned to it.

**Evidence per test:**

* the bench journal: each step, its state (D/N) and its time;
* every serial capture, host-timestamped (`-f time`), with its gaps noted;
* for every N: the ROM `rst:` value and the image's `reset_reason`, or "not
  capturable" (T3 power-on boots);
* every INVALID or INCONCLUSIVE run with its classification row and reason (§7.6);
* every otadata dump with its decoded JSON (`selection` and `next_boot`);
* the slot read-back hashes;
* the esptool, chip and eFuse outputs.

Store everything in a new, access-restricted bench evidence directory outside
the repository, `.d452-qualification/`, `scripts/qualification/` and the main
worktree.

### 7.6 Deviations, classification and restarts (N4; final review P1, P2)

Every run of S2 and T1–T5 ends in exactly one class: **PASS**, **FAIL**,
**INVALID** or **INCONCLUSIVE**. The class is decided by §7.6.1. What an
INVALID run is restarted from is §7.6.2; how often is §7.6.3. All evidence of
every run is kept, whatever its class; nothing is deleted or overwritten.

#### 7.6.1 Classification (P2)

Two kinds of evidence are kept apart.

**Deviations** concern how the run was *executed and observed*. A deviation
is **established** only by positive evidence: the capture, the journal, a
readback or a tool's output. It is never inferred from the behaviour under
test alone. A possible but unevidenced cause ("perhaps the strap did not
seat") is not an established deviation.

1. an N banner the plan does not list, or a planned capturable N without its
   banner;
2. a `reset_reason` or `rst:` value other than the expected one (§7.1 table),
   or any panic, watchdog or brownout text;
3. a **staging** tripwire mismatch: the readback right after the operator's
   own otadata write (T1 step 3 and its repeats, T5 step 2) is not what was
   written. This is before the behaviour under test, and it means an N
   happened (§7.2);
4. an **unreliable read**: esptool reports an error, the dump has the wrong
   length, or two reads of the same region in the same D state differ.
   Reading in D changes nothing, so re-read first; a stable re-read is a
   valid observation;
5. a timing step missed, such as T1 step 5 after B_w's own 60 s request;
6. a gap in the capture over an interval the test makes a claim about;
7. an esptool command run without the strap, or without `--after no_reset`;
8. an entry state not reached: a staging write's read-back hash differs
   from its file.

**Outcome readbacks**, the otadata and slot readbacks *after* the boot under
test, are the behaviour under test. That they differ from the prediction is
never, by itself, a deviation. It is what a FAIL looks like.

**What a deviation can do to a correct bootloader.** These are the only
effects the classification may attribute to a deviation:

| Established deviation | Its effect when the bootloader and the app behave correctly |
|---|---|
| an unplanned N while a candidate is PENDING_VERIFY (any reset with the strap removed: EN, watchdog, panic, brownout, a stray DTR/RTS pulse, esptool with a resetting `--after`) | that record becomes ABORTED, and the previous slot boots |
| an unplanned N while a staged record is NEW | NEW → PENDING_VERIFY early; the staging tripwire (3) shows it |
| B_w reaching its own 60 s request (5) | its record becomes INVALID by the app's write, then a software restart (`rst:0xc`, `reset_reason=3`) boots the previous slot |
| an unplanned D (any reset with the strap fitted) | none: otadata is not touched in D |
| a capture gap (6), a missing banner (1), an unreliable read (4) | none on the board; evidence is missing |
| an entry state not reached (8) | the test does not exercise its question |

No deviation can make B_w's record **VALID**: B_w never confirms, and only an
app's `esp_ota_mark_app_valid_cancel_rollback()` writes VALID. No deviation
can keep a PENDING_VERIFY record pending **across** an N, or leave a
selection on a slot whose record is ABORTED or INVALID.

**Decision table.** Apply the rows in order; the first matching row decides.

| Row | Established deviation? | Outcome | Class | Next |
|---|---|---|---|---|
| 1 | none | meets every PASS criterion | **PASS** | continue |
| 2 | none | misses any PASS criterion | **FAIL** | stop F1-A2 for review; no restart |
| 3 | yes | is **not** producible by correct behaviour plus the established deviations (table above) | **FAIL** | stop F1-A2 for review; no restart |
| 4 | yes | is exactly what correct behaviour plus the established deviations produce, or the run ended before its question was exercised (3, 8), or it meets the PASS criteria but a deviation removes evidence that PASS needs (1, 2, 6) | **INVALID** | restart by §7.6.2, within §7.6.3 |
| 5 | yes | cannot be decided from the evidence: the deviation explains only part of the outcome, or whether it explains it at all is open | **INCONCLUSIVE** | stop F1-A2 for review; no automatic restart |

FAIL therefore takes precedence over every rule about unexpected states: a
correctly executed, fully observed run that shows wrong behaviour is a FAIL
even though its readbacks differ from the prediction. INVALID requires an
established deviation **and** an outcome that deviation accounts for. An
INCONCLUSIVE run is neither discarded nor counted. Only the review may
reclassify it: as FAIL, or as INVALID, which then permits the restart.

The "stop for review" cases outside a run (a failed entry check, a failed T5
entry condition, any S2 failure) are not classes of a test run. They stop
F1-A2 like a FAIL and permit no automatic restart.

**Paper test.** Each scenario is applied to the rows above.

| # | Scenario | Deviation established | Row | Class |
|---|---|---|---|---|
| P-1 | **The final review's T1 case.** T1 fully executed: 3 N banners as planned, `reset_reason=1` each, no timing or capture deviation; step 6 reads sector 1 **VALID** instead of PENDING_VERIFY | none | 2 | **FAIL** |
| P-2 | T1 step 5 late: the capture shows B_w's 60 s rollback request and `rst:0xc`; step 6 reads sector 1 `invalid`, selection `ota_0` | 5 | 4 (what 5 produces; T1's question, abort on reset, never exercised) | **INVALID** |
| P-3 | as P-2, but step 6 reads sector 1 **VALID** | 5 | 3 (no deviation produces VALID) | **FAIL** |
| P-4 | T1: an extra N banner, then A with `reset_reason=6` (TASK_WDT), while B_w pends; step 6 already reads `aborted`, step 8 the predicted `aborted`, `ota_0` | 1, 2 | 4 (an unplanned N produces exactly this, and the end state is indistinguishable from a PASS) | **INVALID** |
| P-5 | T2 fully executed: 70 s continuous capture, the request line, `rst:0xc`, `reset_reason=3`; but B_w runs again, and sector 1 reads `pending_verify` | none | 2 (no rollback) | **FAIL** |
| P-6 | T2: brownout at B_w uptime 40 s (`reset_reason=9` captured, then A); step 4 reads `aborted` | 1, 2 | 4 (exactly what an unplanned N of a pending record produces) | **INVALID** |
| P-7 | default T3, journal records every step; step 6 still reads `pending_verify`, selection `ota_1` | none (step 5 is unobserved by design, not by deviation) | 2 (no abort on the power-on boot) | **FAIL** |
| P-8 | T4 step 3: the first otadata read errors out half-way; two re-reads in D agree and show `valid` | 4, cleared by the stable re-read | 1 | **PASS** (so far) |
| P-9 | T4 step 3: three reads in D give different bytes | 4, not cleared | 4 (no observation exists) | **INVALID** |
| P-10 | T2: the capture has a 15 s gap during B_w's 60 s window; afterwards `rst:0xc`, `reset_reason=3`, sector 1 `invalid` | 6 | 4 (PASS evidence incomplete) | **INVALID** |
| P-11 | default T3: the journal records that the monitor was closed before the unplug in step 2, against the procedure; the closed port captured nothing. Step 4 reads `aborted` instead of `pending_verify` | the closing is established; whether its DTR/RTS pulse caused an N is not | 5 (an N from the pulse would produce `aborted`; without one, `aborted` after a D cold start is wrong behaviour. The evidence cannot tell which) | **INCONCLUSIVE** |
| P-12 | as P-11, but step 4 reads `valid` | the closing | 3 (no deviation produces VALID) | **FAIL** |
| P-13 | T5 entry: app1's hash differs from B_c after a passed T4 | — (entry condition) | — | stop for review; T5 not run |

P-1 and P-3 show the precedence: a VALID B_w is a FAIL whether or not
something else also went wrong. P-4 and P-6 show the converse: an evidenced
unplanned reset whose known effect is the observed state invalidates the
run rather than failing the bootloader.

#### 7.6.2 Dependencies and restart paths (P1)

S1 erases the chip (§7.5): after it, app1 is empty and every test-produced
otadata record is gone. A restart therefore has to rebuild everything the
restarted test needs, inside the new evidence sequence.

| Test | Entry state, checked in D before step 1 | Stages itself | Depends on (same sequence) | Restart after INVALID | The restart rebuilds |
|---|---|---|---|---|---|
| S2 | S1 read-backs equal their files | — | S1 | none: an S2 failure stops F1-A2 | — |
| T1 | app0 == A; otadata == seed | B_w → app1 + hash (step 1); `od-new.bin` + tripwire (2–3) | S1, S2 passed | S1 → S2 → T1 step 1 | A and seed otadata (S1); B_w and the selection (T1.1–3) |
| T2 | app0 == A | B_w → app1 + hash, `od-new.bin` + tripwire (step 1 = T1 steps 1–4) | S1, S2 passed | S1 → S2 → T2 step 1 | A (S1); B_w and the selection (T2.1) |
| T3 | app0 == A | as T2 (step 1 = T1 steps 1–4) | S1, S2 passed | S1 → S2 → T3 step 1 | A (S1); B_w and the selection (T3.1) |
| T4 | app0 == A | B_c → app1 + hash, `od-new.bin` + tripwire (step 1) | S1, S2 passed | S1 → S2 → T4 step 1 | A (S1); B_c and the selection (T4.1); B_c's `valid` record (T4.2–3) |
| T5 | app0 == A; app1 == B_c; sector 0 seq 1 `undefined`, sector 1 seq 2 `valid`; the host holds A, B_c and the bundle | B_w → **app0 only**; `od-t5.bin` + tripwire (steps 1–2) | S1, S2 **and T4 passed** | S1 → S2 → **T4 complete, PASS** → T5 entry conditions → T5 step 1 | A (S1); B_c, its observed `valid` record and two observed `valid` boots (T4); then T5's own staging |

**Check of every restart path.** S1 provides A in app0 and the seed otadata,
and erases app1. S2 adds a passed baseline. T1, T2, T3 and T4 each write
their own candidate into app1 and verify its hash at step 1, then stage and
tripwire their own selection, so each restart rebuilds its own entry state.
T2 and T3 can no longer restart through T1 steps that omit the B_w write:
their step 1 is T1 steps 1–4. T5 needs a recovery image the bootloader and
B_c have been **observed** to confirm on this board since the last factory
flash. S1 destroys that, so its restart repeats T4 completely and requires
its PASS before T5 may touch app0. Rewriting B_c and a hand-built `valid`
record would assert a confirmation that was never observed. The known-good
protections are unchanged: S1 is the factory recovery, app0 is checked at
every test's entry, and T5 still never writes app1.

After a restart, the sequence continues with the tests that follow. Results
of earlier runs that PASSED stand. Each later test still meets its entry
state from its own staging (T5 from the T4 of the current sequence).

#### 7.6.3 The one-restart limit, exactly

* Only an **INVALID** run permits a restart. FAIL, INCONCLUSIVE, a failed
  entry check, a failed T5 entry condition and any S2 failure stop F1-A2 for
  review, with no restart. The review may reclassify an INCONCLUSIVE run as
  INVALID; that counts as the INVALID run of its test.
* Each test (T1–T5) may be INVALID **at most once** in F1-A2. Its second
  INVALID run, in any sequence, stops F1-A2 for review.
* Prerequisite runs within a restart are real runs, classified like any
  other: the S2 of every restart, and the T4 of a T5 restart. A T4 run as T5's
  prerequisite that is INVALID counts as T4's INVALID run; one that FAILs is a
  FAIL.
* A restart begins only after the INVALID run's deviation is recorded, with
  its classification row, in the journal. It always uses a new evidence
  subdirectory, and it starts with the strap fitted, S0's `read_mac` matching
  (the same board), then S1.
* Do not iterate on hardware beyond this. Every stop goes to review.

### 7.7 Not covered by F1-A2 (F1-D/F1-E)

**Not covered:**

* a hanging candidate (TWDT reset path);
* a crash in `setup()`;
* real OTA writes through `esp_ota_*`;
* MQTT-based health;
* camera boards and FireBeetle;
* repeated power cuts during the bootloader's own otadata write.

---

## 8. Changed files, tests and status

**Changed / added (uncommitted), including the D1–D6 remediation:**

| File | Change |
|---|---|
| `firmware/platformio.ini` | Exact platform / framework / toolchain / esptool / library pins with provenance comments; `ota_slot_gate.py` in `extra_scripts`; two bench envs |
| `firmware/scripts/fwimage.py` | New (D1/D2/D4): strict partition-table, application-image and identity-record validation after the pinned ESP-IDF 4.4.7 rules; plain Python |
| `firmware/scripts/ota_slot_gate.py` | New: the candidate gate (table, image, smallest slot, identity), wired deny-by-default into every image target (D3) |
| `firmware/scripts/export_release.py` | The export depends on the gate. The table is parsed fail-closed and validated before any copy (D1). The identity and image are re-checked on the exact published bytes (D4) |
| `firmware/scripts/build_meta.py` | `+dev` for non-release builds; dirty detection covers staged changes and untracked firmware files; reserved identity macros refused before compiling; keeps the identity record (D4) |
| `firmware/scripts/otadata.py` | New: otadata decode/build bench tool. Stored selection versus predicted next normal boot, matching the pinned bootloader (D6) |
| `firmware/src/build_identity.cpp` | New (D4): the 32-byte `NGFWID1|<version>|<label>|` record |
| `firmware/include/config.h` | `#error` if `FW_VERSION` is predefined (D4) |
| `firmware/src/ota/boot_validation.{h,cpp}` | New: bench-only deferred confirmation module (empty unless `NG_OTA_BENCH`) |
| `firmware/src/main.cpp` | Two `#if defined(NG_OTA_BENCH)` call sites and one guarded include; bench images forced onto `dev_secrets.example.h` |
| `.github/workflows/ci.yml` | `pip install platformio==6.1.19` |
| `hub/tests/test_firmware_build_provenance.py` | 138 tests: pins, table, image, target wiring, identity, labels incl. temp-git-repo cases, otadata, bench guards. Every review counterexample is included |
| `docs/OTA_F1_A1_BUILD_PROVENANCE.md` | This report |
| `docs/OTA_F1_A1_BLOCK_REMEDIATION.md` | New: D1–D6 remediation evidence |
| `docs/OTA_F1_0_SUPPLEMENTARY_FINDINGS.md` | The second F1-0 audit's unique findings, preserved |
| `docs/OTA_IMPLEMENTATION_CONTRACT.md` | Status notes in §8 (V-1), §10 (F1), §14 (O-11, O-12), §15. Stale "H3-B uncommitted" and "framework unpinned" wording corrected |

Not modified:

* `docs/OTA_F1_0_FEASIBILITY_AUDIT.md`, the historical F1-0 audit (sha256 `6bd9b2b2…`, unchanged);
* `docs/OTA_F1_A1_INDEPENDENT_ACCEPTANCE_REVIEW.md`, the BLOCK review (sha256 `46d0e79e…`, unchanged).

**Evidence (durable, outside Git).** `~/nodegarden-ota-f1a1-evidence/`,
mode 0700, with a `SHA256SUMS` per tree. No `dev_secrets.h` or `.env` is in it.

* `pre-remediation/`:
  * the exact source snapshot including untracked files, excluding ignored files;
  * builds of all five envs (bins, ELFs, both bench maps);
  * disassembly; build logs;
  * the toolchain inventory: package manifests, a hash list of every package file, registry metadata, `pip freeze`, the Python version, the environment script, the ESP-IDF sources consulted;
  * the reviewer's top-level ephemeral evidence files.
* `remediation/`:
  * Phase A reproduction and Phase B logs;
  * the historical and clean-HEAD rebuild artifacts;
  * the remediated builds of all five envs (bins, ELFs, maps);
  * the debug measurement, link evidence, the injection headers and the scratch scripts.

The session scratch copy (`$TMPDIR/f1a`) is still ephemeral.

**Test results (remediated tree):**

* `hub/tests/test_firmware_build_provenance.py`: **138 passed, 0 skipped**, with the pinned packages present, so the bootloader-ELF and `soc.h` cross-checks ran. Against the **original** scripts the same file gives **61 failed, 44 errors, 33 passed** (red before green).
* Targeted regression in the existing FastAPI venv. Suites: `test_firmware_build_provenance`, `test_release_security`, `test_release_scanners`, `test_factory_flash_bundle`, `test_firmware_release_seeding`, `test_firmware_reinstall_recovery`, all `test_ota_*` (including the H3-B production-gate tests): **901 passed, 3 failed, 6 skipped**.
  * The 3 failures are the established environmental baseline (`mosquitto_passwd` not installed, `test_factory_flash_bundle.py`), identical on clean HEAD.
  * Skips: 4 × `mosquitto_passwd`, 1 × no local `dev_secrets.h`, 1 × `NG_RUN_PIO_TESTS` not set.
* Opt-in real-build run (`NG_RUN_PIO_TESTS=1`, `test_release_security.py` + the new file, build clone with a placeholder `dev_secrets.h`): **166 passed, 0 skipped**.
* The Git-based label tests create throwaway repositories under the pytest temp directory. They ran in every run above.
* Firmware host tests (`scripts/ci/run-firmware-host-tests.sh`) were **not run**: there is no host g++ on this machine (contract §15).
* Target builds: §2. Build-target coverage: §3.4. Identity: §4.3.

**After the self-review follow-ups N1–N6**
(`docs/OTA_F1_A1_SELF_REVIEW_FOLLOWUPS.md`, which also records the exact
commands and environment):

* Additional changes:
  * `fwimage.py`: 96 entry slots, and rule labels;
  * the provenance test file: 147 tests, including the partition-table
    boundary, the gen_esp32part cross-check and the required-cross-check
    mode;
  * new `scripts/ci/run-firmware-crosschecks.sh`, and its step in
    `.github/workflows/ci.yml`;
  * contract §8 trust boundary;
  * this document's §3.4, §7.
* Provenance file **147 passed, 0 skipped** (red before the N1 fix:
  3 failed).
* Opt-in real-build run, repeated with `NG_REQUIRE_PIO_CROSSCHECKS=1`:
  **175 passed, 0 skipped**.
* Hub OTA/firmware/flash/release suites: 1168 passed, with the same 7
  `mosquitto_passwd` failures and errors as before.
* D3 target matrix after the change: 16/16 refused, 7/7 valid controls
  pass.

**After the final independent review's BLOCK (C1, C2, P1, P2, L1, L2;
2026-11-01).** Recorded in `docs/OTA_F1_A1_FINAL_BLOCK_REMEDIATION.md`, with
red/green evidence, commands and an evidence addendum:

* C1: `scripts/ci/firmware_crosschecks.py` (new) runs the required checks by
  exact node id, takes no outside pytest options, and accepts only a report
  with exactly those identities, each passed once.
  `run-firmware-crosschecks.sh` delegates to it.
* C2: `_pinned_package()` inspects only the configured core when
  `PLATFORMIO_CORE_DIR` is set.
* P1, P2: §7.5 entry checks and B_w staging in T2/T3; §7.6 classification,
  dependency/restart matrix and retry limit.
* L1: the non-loaded-segment rule is labelled POLICY, with its own error,
  test and the candidate-image profile (§3.4).
* L2: the hub-suites command record is corrected by an attributed note.

**Git:**

* HEAD `e566e25`, branch `feature/alpha-ota`; no commit, fetch, rebase, merge or push.
* The files above are modified/untracked. Both independent documents were already untracked.

---

## 9. Open items before or in F1-A2

1. Physical rollback (§6.3, last row): **the gate**. The procedure (§7) is corrected, including the final review's P1/P2, but it needs a narrow independent re-review before any flash.
2. The debug env exceeds the slot by 8,512 B (§3.3). It is a separately qualified correction, not part of F1-A2.
3. Reproducibility on another host, OS or Python is not demonstrated. Python and SCons resolution are not completely locked.
4. Run-time heap headroom per board [P].
5. A decision on making `app_sha256` (full-artifact hash of the running slot) mandatory hub evidence (contract §3 match rule).
6. The pinned toolchain lives in session scratch space. A durable build host or CI cache for the pins is a human decision.
7. The image gate cannot see the bootloader's run-time stack-overlap test or the chip revision range (`fwimage.py` header). The bootloader still checks both at boot.
