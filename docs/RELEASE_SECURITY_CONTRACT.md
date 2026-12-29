# Release security contract

> **Status: living contract. This document is the authority on firmware builds,
> secrets and release artifacts.**
>
> Where another document appears to define how firmware is built or where
> credentials may live, this one wins and the other is to be corrected.
>
> **No real credential value appears in this document, and none may be added.**

## 0. The invariant

**A distributable application must never carry personal developer
credentials.**

That is not a guideline. It is the invariant every rule below exists to make
structurally true, and it is written down because it was once violated: the
development PlatformIO env was also the release env, so an ordinary
`pio run` compiled a developer's real WiFi and MQTT passwords into the
application and exported it over the tracked release seed the hub distributes
to every node it flashes. Three such binaries reached git history.

Two derived rules follow, and everything else is machinery serving them:

1. **A normal development build must never modify the tracked release seed.**
2. **A distributable release build must never use local development secrets.**

## 1. Development vs distributable builds

One firmware source tree. One universal binary. The camera and every runtime
behaviour are identical across environments — board differences are resolved at
runtime from NVS, never by build variant.

| Env | Purpose | Credentials | Exports? |
| --- | --- | --- | --- |
| `esp32-node` | development, the default | may use `include/dev_secrets.h` | **nothing** |
| `esp32-node-debug` | development, louder logs | same | **nothing** |
| `esp32-node-release` | the distributable release | `include/dev_secrets.example.h`, hard-wired | the tracked bundle |

`esp32-node-release` `extends = env:esp32-node` and adds one define,
`NG_RELEASE_BUILD=1`. It is deliberately not a fork: a release must be the same
firmware everyone develops against.

Build a release with:

```
pio run -e esp32-node-release
```

## 2. Where real development secrets may live

`firmware/include/dev_secrets.h` — and nowhere else.

It is gitignored (`firmware/.gitignore`), untracked, and personal to one
machine. It exists so a developer can flash a bench node without running the
provisioning flow every time. It is a bring-up convenience, **not** the product
provisioning mechanism.

`firmware/include/dev_secrets.example.h` is tracked, contains only obvious
placeholders, and is what a release compiles against.

## 3. The release secret-source rule

Selection is explicit, never implicit. `main.cpp` branches on
`NG_RELEASE_BUILD`:

* **release** — includes `dev_secrets.example.h` **by name**. `dev_secrets.h`
  is not deprioritised, it is never textually included, so the preprocessor has
  no opportunity to reach it.
* **development** — `#if __has_include("dev_secrets.h")`, unchanged; developer
  convenience is preserved.

There is one named escape hatch, `NG_ALLOW_DEV_SECRETS_IN_RELEASE`, and setting
it on a release build is a **compile error**. It exists so the refusal is
explicit rather than silent.

The previous behaviour — a bare `#if __has_include("dev_secrets.h")` for every
build — is what made the leak possible, because the presence of a local file
silently changed what a release contained.

## 4. Clean-tree requirement

**A dirty tree is a hard failure for a distributable release. There is no
override.**

`git_dirty` used to be recorded as metadata while the export continued, which
is exactly how a `-dirty` developer build became the tracked release seed. It
is now refused outright, and so is an *unknown* git state — unknown is not
clean, because a release must be reproducible from the `build_hash` in its own
manifest.

Deliberately absent: any `NG_ALLOW_DIRTY_RELEASE`-style bypass. A bypass here
could recreate the original failure mode, and a test asserts none exists. A
developer who needs a binary from a dirty tree builds `esp32-node`, which
exports nowhere.

## 5. What may be tracked

| Path | Tracked? |
| --- | --- |
| `firmware/include/dev_secrets.example.h` | yes — placeholders only |
| `firmware/include/dev_secrets.h` | **never** — gitignored |
| `hub/firmware_targets/esp32/release/firmware.bin` + `.json` | yes — the release seed |
| `hub/firmware_targets/esp32/{bootloader,partition-table,ota_data_initial}.bin`, `target.json` | yes — the factory bundle |
| `data/firmware/**` | **never** — operator runtime store |
| `backup/**`, `data/**` | **never** — runtime and local backups |

## 6. Export gates

`firmware/scripts/export_release.py` refuses, **before writing a single tracked
byte**, unless all of the following hold:

1. the PlatformIO env is exactly `esp32-node-release`
2. the build defines `NG_RELEASE_BUILD`
3. the git tree is clean and its state is known
4. every safe placeholder from `dev_secrets.example.h` **is present** in the
   linked image
5. every real value from a local `dev_secrets.h`, if one exists, **is absent**
   from the linked image

Gate 5 is defence in depth, not the protection itself — §3 already makes the
leak impossible, and gate 5 only runs on a machine that has real secrets to
compare against. It never prints a secret; it names the macro that leaked.

Gates run up front for the whole bundle, so a refusal leaves
`hub/firmware_targets/` exactly as it was. A half-replaced bundle would pair a
new bootloader with a previous application.

## 7. Manifest provenance

`firmware.json` carries `secret_source`. For a distributable release its only
valid value is `example`.

**The hub refuses to seed a release that does not declare a safe secret
source** (`hub/nodegarden/flash/release.py`). Silence is not treated as safety:
a manifest with no `secret_source` is rejected rather than assumed clean. The
values `local`, `development` and `dev_secrets` are never valid for a
distributable release.

This is intentionally not backward compatible with pre-Pass-0B manifests.
Fail-closed behaviour is not weakened to accommodate historical artifacts.

## 8. Tracked seed vs operator store

Two different things, and conflating them was its own defect:

* **Tracked release seed** — `hub/firmware_targets/esp32/release/`. Ships with
  the hub. Committed. Only ever *seeds* an empty store.
* **Operator firmware store** — `data/firmware/`. Runtime state, never
  committed. Whatever it holds wins.

Seeding is not an upgrade mechanism: a populated store is kept untouched
forever, because the hub cannot know whether a stored artifact was chosen on
purpose. Replacing what an operator's hub serves is done through the supported
upload path (`POST /api/ota/upload`), which is atomic and validates the image.

The practical consequence, learned the hard way: **fixing the tracked seed does
not fix a hub that already serves something else.** A hub whose store holds a
compromised binary keeps serving it until the store itself is replaced.

## 9. NVS per-node provisioning

Real credentials reach a node in its **NVS partition**, written at flash time:

* the hub reads the canonical plaintext for `node_shared` from `hub_secrets`
* it builds a provisioning NVS image containing the node's WiFi credentials,
  hub address, MQTT username/password and board profile
* that image is flashed at the offset the target's own flash plan reports

Compile-time `DEV_*` defaults are **not** the provisioning mechanism. They are
a seed-if-empty bring-up bridge: a node with NVS provisioning present ignores
them entirely. A distributable release therefore functions correctly with
placeholder values compiled in, because it never uses them on a provisioned
node.

This is why the release can be credential-free and still flash working nodes.

## 10. Secret rotation

* **Broker credentials** — rotate through `POST /api/settings/broker/rotate`.
  One rotation moves all three representations together (canonical plaintext in
  `hub_secrets`, the derived hash in `broker_credentials`, the Mosquitto
  `password_file`) or none of them. **Mosquitto keeps serving the previous
  credential until it restarts.** Rotating `node_shared` invalidates every
  provisioned node's credential until each is re-provisioned.
* **Application binaries are not rotated.** A node flashed with a
  credential-bearing build still contains those strings in its application
  partition after an NVS rotation. Rotation invalidates the credential; it does
  not erase it from flash. Reflash such nodes when convenient.
* **Never** print, log or commit a credential value — not in a manifest, a
  test, a doc, or an error message. The export gate names the *macro* that
  leaked, never the value.

## 11. Tests

`hub/tests/test_release_security.py` pins every rule above, including a direct
regression for the incident: hash the tracked bundle, run an ordinary
development `pio run`, hash again, require byte-identity. That test is
load-bearing — it is the one that would have caught the original failure.

The real-build test is opt-in (`NG_RUN_PIO_TESTS=1`) because it needs the
toolchain; the rest run everywhere.

## See also

* [`FIRMWARE_ALPHA_CONTRACT.md`](FIRMWARE_ALPHA_CONTRACT.md) — flash and recovery
* [`MQTT_CONTRACT.md`](MQTT_CONTRACT.md) — broker credential roles in context
* [`CAMERA_RUNTIME_CONTRACT.md`](CAMERA_RUNTIME_CONTRACT.md) — camera runtime
* [`DOCKER_COMPOSE.md`](DOCKER_COMPOSE.md) — service and credential topology
