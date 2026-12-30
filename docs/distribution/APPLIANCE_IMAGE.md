# The Appliance image builder (D3.2–D3.5)

The trusted CI worker lifecycle and preparation/transformation boundary are
specified in TRUSTED_RELEASE_FACTORY.md (private record). That
factory is private build/qualification infrastructure; it does not publish
an Appliance release.

How a NodeGarden Appliance image is built, and — just as important — where
the image builder stops.

The builder has four explicit, regression-tested profiles. D3.2 produces a
prepared OS; D3.3 adds the passive qualified payload; D3.4 adds static
first-boot/convergence machinery; D3.5 adds final clone-safe golden-image
hygiene. None runs the installer during image build. D4.1b adds the read-only
bootstrap status service, its dedicated static service account and its
runtime-only early identity unit to the D3.4 and D3.5 profiles; see
[D4.1b bootstrap status and early identity](#d41b-bootstrap-status-and-early-identity).

---

## The rule this exists to keep

```
IMAGE BUILDER      prepares the machine
                   Raspberry Pi OS + Docker + Avahi + Chrony

SHARED INSTALLER   installs NodeGarden
                   install.sh --mode=appliance
```

These responsibilities are separate, permanently. If the image builder ever
starts recreating installation logic — creating `/opt/nodegarden`, generating
MQTT credentials, setting the hostname to `nodegarden`, writing an Avahi or
Chrony configuration — then the appliance and the shared installer have
forked, and there are two installers to keep correct instead of one.

The hostname is the one piece of identity that moved in D4.1b, and it did not
move into the builder. The sealed image is still upstream-named;
`nodegarden-appliance-identity.service` renames the device at runtime, on the
device. A build that writes `nodegarden` into `/etc/hostname` still fails.

That is not a promise in a document. `stage_assert_prepared_not_installed`
in [`scripts/appliance/stages.sh`](../../scripts/appliance/stages.sh) fails
the build if any of it appears, and
[`hub/tests/test_appliance_image_builder.py`](../../hub/tests/test_appliance_image_builder.py)
plants each one in a fake rootfs to prove the assertion actually fires.

Appliance Mode is **hardware-independent**. Raspberry Pi 4 is the first
implementation, not the definition. Everything Pi-specific lives under
`scripts/appliance/`; nothing Pi-specific is allowed into `install.sh`, and a
test enforces that too. A future generic amd64 appliance reuses the same
Appliance Contract and the same installer.

---

## The pinned base

One file is the source of truth:
[`scripts/appliance/base-images/rpi4-arm64.conf`](../../scripts/appliance/base-images/rpi4-arm64.conf).

| | |
|---|---|
| Product | Raspberry Pi OS Lite, 64-bit |
| Release | 2026-06-18 (directory `raspios_lite_arm64-2026-06-19`) |
| Base | Debian 13 (trixie) |
| Architecture | arm64 |
| Artifact | `2026-06-18-raspios-trixie-arm64-lite.img.xz` |
| SHA256 | `acff736c…56e381b3` (full value in the definition file) |

**There is no "latest" authority.** The definition names the exact artifact
URL. The mutable `raspios_lite_arm64_latest` redirect was used once, by hand,
to confirm that this is the release Raspberry Pi currently ships — it is not
consulted at build time, and it could not change what gets built if it were:
the downloaded bytes are accepted *solely* by the pinned SHA256.

A checksum mismatch is a hard failure **before** decompression, before mount,
before any package installation and before any output exists. A cached
upstream object that fails the pin is never re-used and never deleted — it is
renamed to `*.corrupt-<timestamp>` so it can be inspected, and the build
fetches the real bytes again.

The checksum appears in exactly one file, and a test enforces that. A pin
that exists twice is a pin that can disagree with itself.

---

## Prerequisites

| | |
|---|---|
| Linux on x86-64 | the approved factory substrate; native ARM64 is not a second path |
| Docker | rootful, without userns-remap — see [the host contract](#the-host-contract) |
| the pinned builder toolchain | the frozen runner image every entry point executes in |
| ARM64 binfmt handler | to execute the image's own ARM64 userspace |
| ~11 GB free | decompressed image, its growth, and the compressed output |

The free-space figure is checked before anything is downloaded; see
[Disk space](#disk-space) for where it comes from.

Preparing a host is two commands, in this order, and only the first of them
changes anything:

```bash
./scripts/appliance/setup-builder-host.sh        # once per boot; registers
./scripts/appliance/preflight-builder-host.sh    # checks; repairs nothing
```

What is on disk, and what may be removed, is a third:

```bash
./scripts/appliance/manage-storage.sh status     # read-only; needs nothing prepared
```

Prepare the ARM64 emulation once per boot — it is kernel state, and it does
not survive a reboot:

```bash
./scripts/appliance/setup-builder-host.sh
```

This is the only command in the repository that registers anything. It reads
the exact `qemu-aarch64` out of the pinned `tonistiigi/binfmt` object, checks
its size and SHA256 against `builder/appliance-binfmt.pin.json`, registers
*that* object, re-reads the resulting handler, runs a real ARM64 binary
through it, and records what it verified against this kernel's `boot_id`.

The builder then re-checks all of it and refuses to run if anything is
missing, stale or different. It will not register, repair or replace it for
you: a build that can change the substrate it is measuring cannot honestly
report what it ran on.

If a handler is already registered that NodeGarden did not put there this
boot, setup stops and asks you to take it over deliberately:

```bash
./scripts/appliance/setup-builder-host.sh --replace-arm64
```

which unregisters only the aarch64 entry and leaves every other binfmt
handler alone.

> **`/usr/bin/qemu-aarch64` will not exist on your host afterwards, and that
> is correct.** The registration carries binfmt_misc flag `F`, so the kernel
> opens the interpreter at registration time and holds that inode; the
> emulator it holds lives inside the binfmt container, which exits
> immediately. Nothing needs to be installed on the host, and nothing is.
>
> The consequence is worth stating plainly: after registration the running
> emulator cannot be re-identified by hashing the path the handler reports.
> That is why the identity proof happens *before* registration and is bound
> to the boot it was made in. See `scripts/appliance/builder/binfmt.py`.

### The host contract

Docker and an ARM64 handler are not the whole story. The builder attaches
loop devices, asks the kernel to publish their partitions, mounts ext4 and
VFAT through them, runs its package transaction inside a network namespace,
and hands the finished artifact to your user by `chown`ing it through a bind
mount. Every one of those is something a machine can fail to do while looking
perfectly well configured — and each used to be discovered one at a time, in
the middle of a privileged container, minutes into a build.

So they are a contract, checked in as
[`builder/appliance-host-contract.json`](../../scripts/appliance/builder/appliance-host-contract.json)
under the schema `nodegarden/appliance-builder-host/v1`, and checked before
anything is mutated:

```bash
./scripts/appliance/preflight-builder-host.sh
```

```
── NodeGarden Appliance Builder Host

  ✓ Linux x86_64
  ✓ Docker daemon reachable
  ✓ Docker execution model
  ✓ Docker user namespace policy
  ✓ privileged execution
  ✓ bind semantics
  ✓ loop devices
  ✓ partition scan
  ✓ ext4
  ✓ VFAT
  ✓ network namespaces
  ✓ ARM64 binfmt setup for this boot

  ✓ Host satisfies nodegarden/appliance-builder-host/v1
```

**It asks what WORKS, not what is installed.** The filesystem, loop, bind,
privilege and namespace checks are performed for real, inside the same pinned
builder the build itself runs in, against a 48 MB sparse image this pass
creates and releases. There is no minimum kernel and no minimum Docker
version, because every version-sensitive flag production uses — `--privileged`,
`--pull=never`, `--rm`, `-v` — is exercised by the probe: a CLI or daemon that
cannot honour them fails a capability rather than a version comparison.

Kernel release, Docker engine and API versions, containerd, runc, the storage
driver and the cgroup mode are all reported, and compared against nothing.
They are evidence. `--json` gives the whole result, with the required checks
and the observed evidence in separate blocks.

**A kernel or Docker update does not create a new builder generation.** The
frozen inputs are the builder image, the emulator and the target package
closure — the host is not one of them. After an update or a reboot, run setup
and this preflight; if the capabilities still hold, the same frozen factory
generation is still acceptable. Capability failure blocks production; version
drift by itself does not.

Each entry point checks only what its own work needs, which is why there are
three profiles:

| profile | who runs it | difference |
|---|---|---|
| `build` | `build-appliance-image.sh`, `deps/prove-offline-install.sh` | everything |
| `qualify` | `qualify-appliance-image.sh` | no network namespace — it starts nothing |
| `acquire` | `acquire-appliance-dependencies.sh` | also no VFAT — it mounts only the ext4 root |

All three require the ARM64 handler, qualification included: its Level 2
answers come from running the image's own `dpkg`, `docker` and `systemctl`,
so a host that cannot emulate ARM64 does not fail to *check* the image, it
fails to *ask*.

**The preflight repairs nothing.** It installs no package, edits no daemon
configuration, loads no module, registers no handler, and neither pulls nor
builds an image. Setup mutates, the preflight measures, the build does
neither — and there are tests that fail if any of those three ever starts
doing another's job.

### The build's own passport

The builder image, the emulator and the host contract each decide whether a
build may happen. None of them used to write anything down: a finished
`.img.xz` could name its commit, its packages and its upstream bytes, and
could not name the toolchain that turned one into the other.

Since D3.6.2D the sidecar carries a `toolchain` block, under the schema
`nodegarden/appliance-build-toolchain/v1`. Since D3.6.3 the sidecar itself
declares `nodegarden/appliance-build-evidence/v2` and also names the canonical
input manifest the build was admitted under. The rule it is built on:

> **Evidence is what was VERIFIED, never what was EXPECTED.**

A block assembled by reading `appliance-builder.pin.json` and copying its
values would be true of every build ever run and evidence of none of them. So
nothing reads a pin to fill a field in. Each gate writes down what it measured
in the same invocation whose exit status gated the build:

| gate | what the record carries |
|---|---|
| `builder.py verify` | the config digest and ordered `diff_ids` read out of the local object's own config blob, plus the object that actually ran |
| `binfmt.py verify-host` | the verified emulator identity, the live handler, and this boot's id |
| `host.py check` | the structured contract result and its per-check statuses |

Those three are folded into one document before the runner starts, and handed
in. A runner started without it refuses to build; an evidence writer reached
without it writes no sidecar at all, because half a passport beside a finished
image looks like a whole one.

Two facts are recorded, and they are not the same fact:

* `authority.sha256` — the sha256 of the exact checked-in pin or contract the
  gate read. **Which rules applied.** A later generation changes it.
* `verified.*` — measured from the running object, the live kernel and the
  real daemon. **What was actually there.**

Acceptance-critical identity lives under `verified` and `handler`; a missing
or malformed one fails the build. Descriptive observation lives under
`evidence` — kernel release and version, Docker engine and API, containerd,
runc, the storage driver, the cgroup mode, the QEMU version string — and its
absence never fails anything. **D records drift; the host contract decides
capability.** An artifact does not stop being qualifiable because the machine
that built it later updated its kernel.

What is deliberately *not* recorded: no hostname, no username, no machine-id,
no IP or MAC, no credential path, and no absolute path on the build host. The
preflight's per-check `detail` strings and probe diagnostics are dropped for
the same reason — they name temporary probe directories and the invoking UID,
and say nothing a status field does not. The kernel `boot_id` **is** recorded:
it is already the spine of the same-boot emulation model, and it is ephemeral
rather than persistent machine identity. It also appears twice, from the two
gates independently, and the two must agree — a disagreement means one of the
answers came from a different running kernel.

A `--native` build records `dispatch: "native"`, a null `builder` and a null
`host`, because there is no frozen builder object and no container for the
contract to have been proved against. It still records the verified emulator.
Saying so is the point; inventing the other two would not be.

`qualify-appliance-image.sh` validates the block **structurally** — complete,
internally consistent, and bound to this artifact by its recorded compressed
SHA256 — and compares the recorded identities against the checked-in pins only
while those pins still hash to what the build recorded. It never asks the
original build host to still exist. A sidecar with no `schema` at all is every
sidecar written before D3.6.2D: reported as historical, never rewritten, and
never called corrupt. A sidecar declaring
`nodegarden/appliance-build-evidence/v1` is every sidecar written between
D3.6.2D and D3.6.3: graded as legacy toolchain evidence, held to everything
its own schema promised, and not expected to name an input manifest that did
not exist when it was written.

### The canonical input manifest

The passport above answers *what factory produced this*. It does not answer
the question an auditor asks first — *what exactly went in, under which rules,
with which parameters* — and until D3.6.3 that answer was spread across a
build log, four checked-in authorities and a sidecar written after the image
already existed.

One successful build now produces three files that belong together:

```
output/d3.5-rpi4-arm64-hygiene-<shortsha>[-dirty].img.xz      the artifact
output/d3.5-rpi4-arm64-hygiene-<shortsha>[-dirty].inputs.json what went in
output/d3.5-rpi4-arm64-hygiene-<shortsha>[-dirty].build.json  what came out
```

The manifest declares `nodegarden/appliance-build-inputs/v1`, and the rule it
is built on is the mirror of the passport's:

> **A manifest is an ADMISSION DECISION, not a description.**

It is written by `stage_admit_inputs`, which runs after the upstream cache
stage and **before `stage_prepare_workspace`** — that is, at the last moment
when nothing has been mutated. Every input is verified there, the manifest is
built out of what those verifications *measured*, its exact bytes are frozen
and hashed, and only then may the build decompress anything. If an input fails
to verify there is no manifest; if the manifest cannot be written there is no
build. Neither failure costs a workspace, a loop device or a thirteen-minute
wait.

Four kinds of fact are kept apart, because they fail differently:

| kind | what it is | example |
|---|---|---|
| authority | which rules applied — the sha256 of exact checked-in bytes | `appliance-builder.pin.json`, the dependency lock |
| content | which bytes went in — measured by the gate that admitted them | the base image, the frozen `.deb` closure, the payload |
| parameter | a non-file value that changes the output | `target_free_mb`, `xz_preset`, the build profile |
| observed | what the factory was measured to be | the D3.6.2D `toolchain` block, and it stays there |

Nothing in the manifest is copied from an authority. Each measured identity is
held *against* the authority that is supposed to fix it, and a disagreement
produces no manifest: a base image the dependency lock was not resolved
against, an object closure that is not the size the lock declares, a payload
that is not the composition `identity.pin` names — each of those stops the
build before it starts.

Nor does the manifest become a second lock. The dependency lock already holds
the complete object inventory and holds it once; the manifest records that
lock's identity and a *derived* closure summary — count, bytes, and one
fingerprint computed from the lock's own digests. There is a test that fails
if a 64-hex literal ever appears in the model.

**Source identity.** The manifest records `head`, `dirty` and `version`, and
is honest about what they prove. A dirty HEAD names the commit a tree was
based on and does **not** identify the tree. So it also carries a narrow
deterministic fingerprint over the build-relevant source — everything under
`scripts/appliance/`, plus `VERSION`, which is every repository path an
Appliance build actually opens — and states the limitation in the document
rather than leaving a reader to work it out. A change outside that scope
cannot change an image and is honestly outside the claim.

**Canonical form.** UTF-8, LF, exactly one trailing newline, and
`json.dumps(..., indent=2, sort_keys=True, ensure_ascii=False)` — imported
from `deps/inputs.py` rather than restated, because two implementations of a
canonical form are two canonical forms. Floats, NaN, Infinity and non-string
object keys are refused before serialization: each serializes differently
across runtimes, which would make the digest a property of the interpreter.
The manifest carries **no timestamp and no self-hash**. Its identity is the
sha256 of its bytes on disk, recorded in the sidecar's `inputs` block.

**What binds the set.** Not the shared basename — a basename is a filing
convention, and copying a file preserves it. The sidecar records the image's
compressed sha256 *and* the manifest's sha256, so qualification refuses image
A with manifest B, manifest A with sidecar B, an altered manifest, an altered
image, and a manifest from another build. Qualification is answerable by
somebody holding three files and this repository: it never needs the original
build host, its boot, its Docker, or a historical multi-gigabyte input cache.

> **A hash gives content identity, not authenticity.** Anyone who can rewrite
> the manifest can recompute its digest and rewrite the sidecar that carries
> it. These digests answer *are these the same bytes*, never *who wrote them*.
> Signatures and attestations are a later, deliberate design.

### Why a container

The builder drives `losetup`, `mount`, `sfdisk`, `resize2fs` and `chroot`.
That needs root. Rather than ask you to hand your laptop's disks to a build
script — or require `qemu-user-static`, `fdisk`, `e2fsprogs` and `dosfstools`
on every machine that builds an image — it runs itself inside a privileged
container: the *runner*.

If you already are root and have the tools, `--native` runs it directly.

### The runner is a frozen input, not a build product

Every Appliance entry point used to open by running `docker build` on
[`runner/Dockerfile`](../../scripts/appliance/runner/Dockerfile). The
Dockerfile's `FROM` is digest-pinned, but the `apt-get install` beneath it
resolved against whatever Debian was serving that afternoon — so two builds a
week apart ran on two different toolchains, and nothing recorded that they
had.

Since D3.6.2 the runner is an input the build **consumes and verifies**, like
the pinned Raspberry Pi OS base and the frozen `.deb` closure. Before any
image is touched, the local candidate is measured against
[`builder/appliance-builder.pin.json`](../../scripts/appliance/builder/appliance-builder.pin.json)
— architecture, OS, config digest and ordered rootfs `diff_ids`, all read out
of the image's own config blob — and the verified object is then run by
immutable handle with `--pull=never`.

No entry point builds a runner, and none pulls one. If the pinned builder is
missing or has drifted, the build stops and says so. Restoring it is a
separate, deliberate command:

```bash
./scripts/appliance/acquire-appliance-builder.sh            # restore it
./scripts/appliance/acquire-appliance-builder.sh --status    # what is present
./scripts/appliance/acquire-appliance-builder.sh --preserve  # keep the current one
```

`--preserve` exports the verified image to
`~/.cache/nodegarden/toolchain/appliance-builder/sha256-<config>/`, outside
Git, addressed by the builder's own config digest. A restore verifies that
archive *before* loading it and re-verifies the image afterwards.

The archive's own SHA256 is recorded as storage evidence only. It is not the
builder's identity: a later re-export may hash differently and still restore
exactly the same toolchain.

---

## Building

```bash
# What would be built, and where. Downloads nothing, needs no privileges.
./scripts/appliance/build-appliance-image.sh --dry-run

# The real thing.
./scripts/appliance/build-appliance-image.sh

# D3.3: carry an already-qualified payload, but do not install it.
./scripts/appliance/build-appliance-image.sh --payload-id=d3.3-520fa81

# D3.4: add first-boot/convergence policy to that exact payload.
./scripts/appliance/build-appliance-image.sh \
  --payload-id=d3.3-520fa81 --firstboot

# D3.5: sanitize the distributable image without running first boot.
./scripts/appliance/build-appliance-image.sh \
  --payload-id=d3.3-520fa81 --firstboot --hygiene
```

### Choosing a payload

A payload is selected by **identity**, never by location:

```bash
./scripts/appliance/manage-storage.sh adopt-payload /path/to/payload
./scripts/appliance/build-appliance-image.sh --payload-id=d3.3-520fa81
```

`--payload-id` resolves the candidate through
[`payload/identity.pin`](../../scripts/appliance/payload/identity.pin) and
then finds the one payload in the store whose **content** hashes to that
identity. A directory sitting at a convenient path whose bytes hash to
something else is not selected. Zero matches is a failure.

That mechanism exists because of a real near-miss. The payload assembler's
default output used to be one fixed, mutable `payload/` directory whose name
said nothing about its contents, so "the payload" meant "whichever
composition was assembled there last". On this repository's own development
machine that directory held `d3.3-049b474-dirty` for weeks while every
qualified image was built from a hand-made sibling, `payload-clean-520fa81`.
Two directories, one of them qualified, and nothing in the path able to tell
them apart before admission.

`--payload=DIR` still names a directory, and is held to the same pin. What it
no longer does is pass an unpinned composition on a warning: a payload that
`identity.pin` does not vouch for now **stops the build**. Development has an
explicit way through — `--unqualified-payload` — which is recorded in the
input manifest and appended to the artifact's own filename, so a directory
listing tells a reader which images came from a composition nothing vouches
for.

Useful flags:

| Flag | |
|---|---|
| `--dry-run` | print what would be built and where, then stop |
| `--force` | replace an existing artifact — never implicit |
| `--payload=DIR` | embed a verified D3.3 payload |
| `--payload-id=ID` | embed the qualified payload with this pinned identity |
| `--unqualified-payload` | permit a payload no pin vouches for (development) |
| `--firstboot` | build the D3.4 profile; requires a payload |
| `--hygiene` | build the D3.5 profile; requires `--firstboot` |
| `--target-free-mb=N` | root filesystem free space to build for (default 2048) |
| `--xz-preset=N` | compression preset, 0–9 (default 6) |
| `--native` | run directly as root instead of in the container |
| `--keep-work` | keep this run's scratch for debugging |
| `--output-dir=DIR` | where the artifact set lands |

---

## Storage lifecycle

Everything lands outside the repository, under
`~/.cache/nodegarden/appliance` (override with `NODEGARDEN_APPLIANCE_DIR`),
plus the toolchain store at `~/.cache/nodegarden/toolchain`. Multi-gigabyte
build products are not the repository's business, and `/tmp` is not durable
enough for a build that runs for twenty minutes.

Every object belongs to **exactly one lifecycle class**. There is
deliberately no sixth "cache-ish" class: an object nobody owns is an object
that gets deleted by the wrong hand.

| Class | Where | Who removes it |
|---|---|---|
| `IMMUTABLE_CONTENT` | `cache/`, `deps/`, `payloads/`, `payload*/`, `toolchain/appliance-builder`, `toolchain/appliance-binfmt` | nobody — re-acquire deliberately |
| `HOST_BOOT_STATE` | `toolchain/host/`, `state/locks/` | `setup-builder-host.sh`, or a reboot |
| `RUN_SCRATCH` | `runs/<operation>-<target>.<id>/` | the run itself, or `manage-storage.sh` |
| `FINAL_OUTPUT` | `output/`, `output-<label>/` | you, by hand |
| `DERIVED_CACHE` | *(nothing yet)* | reserved, so the first such object cannot be quietly filed elsewhere |

The rule the whole model turns on:

> **Path existence is never provenance.**

A file at the usual cache path is not thereby the right input. Identity comes
from the checksums, the dependency lock, the pins and the frozen manifest —
never from where a file happens to sit.

```
cache/       upstream.img.xz         IMMUTABLE_CONTENT, checksum-verified every build
deps/        objects/ metadata/      IMMUTABLE_CONTENT, re-hashed every build
payloads/    <candidate-id>/         IMMUTABLE_CONTENT, selected by identity
runs/        build-rpi4-arm64.aB3x/  RUN_SCRATCH, one per invocation
state/locks/ build-rpi4-arm64.lock   HOST_BOOT_STATE, flock only
output/      d3.5-…img.xz + .inputs.json + .build.json   FINAL_OUTPUT
```

### One workspace per invocation

The workspace used to be a fixed `work/<target>`, cleared with `rm -rf` at the
top of the build. That is a cleanup, not an isolation boundary — and not one
at all on a machine where the previous run might still be running. Each run
now gets its own directory, created under a lock, and can never see another's.

Run directory names are **operational labels only**. Nothing in an artifact,
an input manifest or the build evidence is derived from one.

### Concurrency

`flock`, on a descriptor the process holds, one lock per operation and target:

| Operation | Lock | Conflicts with |
|---|---|---|
| build | `build-<target>` | another build of the same target |
| qualify | `qualify-<target>` | another qualification of the same target |
| acquire dependencies | `acquire-<target>` | another acquisition |
| offline proof | `prove-<target>` | another proof |

Conflicting operations **fail closed** with the name of the lock. Operations
that share no mutable state are not serialised: qualifying yesterday's
artifact while today's builds is a perfectly good thing to want.

Because the kernel owns the lock, it is released when the holder dies for any
reason — including a `SIGKILL` no trap survives. A leftover lock *file*
therefore blocks nothing; what blocks is a live holder, and only while it
lives. Host setup, preflight and `manage-storage.sh status` take no lock at
all: they mutate nothing that a build reads.

### Interrupted runs

A run directory carries a small local marker naming the boot id, the owning
PID and that PID's start time. It is not build evidence, it never travels
with an artifact, and nothing canonical is derived from it. It answers one
question at the start of the next run:

* **live** — a process still matches all three. Left completely alone.
* **kept** — finished, preserved on purpose with `--keep-work`. Left alone;
  removable with `manage-storage.sh cleanup runs --run=NAME`.
* **stale** — a different boot, a dead PID, or a PID that has been reused.
  Ownership is *proved*, so the scratch is reclaimed — after any mount inside
  it is unmounted and any loop device backed by a file inside it is detached,
  both identified from the kernel's own records rather than by name.
* **unowned** — no readable marker. **Fails closed**: never reused, never
  deleted, always reported.

A build never inherits any of it. A fresh run directory did not exist a
moment ago, so there is nothing in it to inherit.

### Reclaiming space

```bash
./scripts/appliance/manage-storage.sh status                      # read-only
./scripts/appliance/manage-storage.sh cleanup stale-runs --dry-run
./scripts/appliance/manage-storage.sh cleanup legacy-scratch      # pre-D3.6.4 fixed workspaces
./scripts/appliance/manage-storage.sh cleanup runs --run=NAME
```

`status` needs no prepared host: no binfmt registration, no Docker daemon, no
root. Looking at files must never require the ability to build.

Cleanup is **category-specific by construction**. There is no "cleanup
everything", and the only category that removes anything is run scratch. It
never selects the toolchain, the host setup record, the Pi OS base, the
dependency store, a payload snapshot or any artifact set. It runs no
`docker system prune`, touches no image and removes no volume.

Destructive cleanup goes through one primitive, and it removes exactly one
kind of object: a run directory directly under `runs/`. Before anything is
unlinked it proves the canonical path is strictly one component below the
runs root, that the name is one this builder generates, that it is a real
directory rather than a symlink, and that it is none of the protected roots
(`/`, `$HOME`, the repository, `~/.cache/nodegarden`, the toolchain store,
the cache, the dependency store, the payload store, the output directory).

Root-owned scratch — the normal result of a privileged build — is removed by
the **pinned builder**, verified first, with `--pull=never`, `--network=none`
and `runs/` as the only host path mounted. The argument is a run *name*, not
a path, so there is no host path for a caller to redirect. It cannot express
"delete the toolchain": that directory is not mounted and cannot be named.

---

## The safety model

This is the highest-risk tooling in the repository. It runs as root and it
drives block-device tools. The rules are in
[`scripts/appliance/lib.sh`](../../scripts/appliance/lib.sh), in one place,
so that no stage can invent a weaker one.

**It may mutate exactly two things**: a regular file it created inside its
own workspace, and a loop device it attached to such a file.

Before any destructive partition or filesystem operation, the builder proves
mechanically that the loop device is backed by exactly the current working
image — by resolved path **and** by inode, because a path string alone can be
made to lie. A backing file the kernel reports as `(deleted)` is refused.

`/dev/sd*`, `/dev/nvme*`, `/dev/mmcblk*`, `/dev/vd*` and friends are refused
by name before anything else is considered.

**There is no broad cleanup anywhere.** No `losetup -D`, no `umount -a`, no
`killall` — on a developer machine those release resources belonging to
somebody else's mounted volume. The builder tracks what *this invocation*
created and, on success, failure, SIGINT or SIGTERM, releases exactly that:
its own mounts in reverse order, its own loop device, its own temporary
files. A test asserts the broad forms never appear in the source.

---

## What the build installs

Packages only. Configuration belongs to `install.sh --mode=appliance`.

| | Why |
|---|---|
| `docker-ce`, `docker-ce-cli`, `containerd.io` | the container runtime |
| `docker-compose-plugin` | NodeGarden runs as a Compose v2 project |
| `avahi-daemon` | publishes `nodegarden.local` |
| `avahi-utils` | provides `avahi-resolve-host-name`, the *verifier* |
| `chrony` | serves NTP to ESP32 nodes |
| `iptables`, `pigz`, `procps`, `xz-utils` | Docker's runtime needs |

Since **D3.6.1** these are not resolved at build time at all. The build
installs an exact, frozen set of `.deb` objects from a local repository, with
no public package network — see
[APPLIANCE_DEPENDENCIES.md](APPLIANCE_DEPENDENCIES.md). Their provenance is
still Docker's and Debian's own signed repositories; that trust decision is
now made once, deliberately, by the acquisition tool, instead of being
re-made from whatever the network serves on every build.

**`docker-buildx-plugin` is deliberately absent.** The NodeGarden release
factory needs buildx; an appliance does not. It is a build tool, and this is
a runtime.

**Both Avahi packages, not one.** `avahi-daemon` publishes the name;
`avahi-resolve-host-name`, which proves it was published, ships separately in
`avahi-utils`. Installing only the daemon leaves the appliance mDNS gate
guarded on a tool that is never present — a required check that silently
reports success. That is the defect D3.1 fixed, and the image is what makes
the fix hold.

Docker is **installed and enabled for boot, never started**. A `policy-rc.d`
blocks service starts for the whole build and is removed at the end.

---

## First-boot root expansion — read this before changing anything

Raspberry Pi OS Trixie **does not** use Bookworm's
`init=/usr/lib/raspberrypi-sys-mods/firstboot`. It uses:

```
cmdline.txt `resize`     the Pi initramfs grows the root PARTITION
systemd-growfs-root      grows the root FILESYSTEM into it
rpi-resize.service       ConditionFirstBoot=yes, enabled in sysinit.target.wants
```

`ConditionFirstBoot` is true **only while `/etc/machine-id` reads
`uninitialized`**. That makes machine-id the one-shot marker.

This matters more than it looks. Installing packages in a chroot runs
postinst scripts, and systemd's and dbus's *initialise machine-id*. A build
that leaves a real machine-id behind produces an image that never expands its
root filesystem — silently, on every card ever flashed from it, wasting all
capacity beyond the image size. It would also give every appliance the same
machine identity.

So the builder snapshots the upstream marker, restores it if a postinst
consumed it (`stage_preserve_first_boot`), and then *proves* the whole
mechanism survived by comparing a fingerprint of everything it depends on —
cmdline.txt, the units, their enablement symlinks, the Pi initramfs and the
marker itself — taken before the build and again at the end.

The detector is mechanism-agnostic and understands the Trixie units, the
Bookworm `init=` hook and the older `resize2fs_once` script. If upstream
changes it again, the build **fails loudly** rather than producing an image
that quietly cannot grow.

---

## The output

```
output/d3.2-rpi4-arm64-prepared-<shortsha>[-dirty].img.xz
output/d3.2-rpi4-arm64-prepared-<shortsha>[-dirty].inputs.json
output/d3.2-rpi4-arm64-prepared-<shortsha>[-dirty].build.json
output/d3.3-rpi4-arm64-payload-<shortsha>[-dirty].img.xz
output/d3.4-rpi4-arm64-firstboot-<shortsha>[-dirty].img.xz
output/d3.5-rpi4-arm64-hygiene-<shortsha>[-dirty].img.xz
```

Three files per build, and they are one artifact set: the image, the canonical
input manifest, and the build evidence that binds both by digest.

**Classification: INTERNAL DEVELOPMENT / QUALIFICATION ARTIFACT.**

The name is deliberately unmistakable for a release. It says `d3.2`, it says
`prepared`, and it names the source commit rather than a NodeGarden version —
because the current source is newer than `v0.1.0-alpha.2`, and an artifact
called `nodegarden-appliance-0.1.0-alpha.2-rpi4-arm64.img.xz` would be
claiming to be something that does not exist. Final public appliance metadata
and naming belong to D3.6.

The `.inputs.json` beside it is the canonical statement of what the build
admitted, frozen before the image was touched; see *The canonical input
manifest*. The `.build.json` records the source HEAD and whether the tree was
clean, the upstream artifact and its SHA256, measured sizes and timings, the
ARM64 execution proof, the root-expansion finding, the exact installed package
versions, and — since D3.6.2D — the `toolchain` block naming the builder
object, the ARM64 emulator and the host contract result that produced it. See
[the build's own passport](#the-builds-own-passport).

An existing artifact set is **never silently overwritten** — a build product
that changes underneath its own checksum is not evidence of anything. The
unit is the SET, not the file: if any of the three members is already there
the build refuses, because a directory holding one member of a new set beside
two of an old one is worse than a plain clobber. `--force` replaces all three,
and removes them up front so a build that then fails cannot leave the old
image beside a new manifest.

### Publication

POSIX has no multi-file transaction, and the builder does not pretend
otherwise. What it guarantees is that no reader ever sees a set whose members
contradict each other:

1. all three members are assembled in a private staging directory **inside**
   the output directory, so every later rename is same-filesystem and
   therefore atomic;
2. every member is verified — regular file, non-empty, and the image still
   hashing to what compression measured;
3. they are renamed into place in one ordered pass, with the **build evidence
   last**.

The evidence is the member that names the other two by digest. Until it
lands, nothing claims a complete set exists. A crash between renames leaves
an image and a manifest that nothing binds — which is exactly what they are
at that moment, and which the qualifier already reports as unbound rather
than crediting. A manifest with no evidence beside it is refused outright:
that shape is what an interrupted publication leaves behind.

A build that is killed outright — a power cut, a `SIGKILL` — cannot run its
own traps. Its staging directory and its run scratch are reclaimed by the
next build, which can *prove* they are dead from the boot id and the PID.
Anything it cannot prove, it reports and leaves alone.

### Disk space

Checked before anything is downloaded, decompressed or mounted, from a figure
derived rather than remembered: the pinned upstream's own decompressed size
plus the growth this invocation asked for, doubled for the moment the
compressed artifact exists beside the working image, plus a stated margin. If
the base definition states no size, the builder says it cannot derive a figure
rather than inventing a guarantee.

### The workspace must not be readable in the artifact

ext4 records the directory a filesystem was last mounted on, in its
superblock, and the kernel fills it in the first time a file is opened
through that mount. A released image can therefore carry the build host's
workspace path — `/home/<developer>/…` — inside the shipped filesystem, where
no scan of the evidence documents would ever look.

It has been empty in every artifact this repository has produced, and only by
luck: the kernel builds the string in a 64-byte buffer and gives up if it
does not fit, and the old fixed workspace mount point happened to be exactly
64 characters long. A shorter home directory would have shipped it.

The build now clears the field explicitly before detaching the loop device,
and the qualifier checks the finished artifact. This changes no released
bytes — the value was already empty — but it stops the guarantee depending on
the length of somebody's home directory.

---

## Qualifying an artifact

```bash
./scripts/appliance/qualify-appliance-image.sh \
    --expect=prepared \
    ~/.cache/nodegarden/appliance/output/d3.2-rpi4-arm64-prepared-<sha>.img.xz
```

Runs against the exact bytes the builder produced, not the workspace it
produced them in. Nothing is started; every answer comes from the image at
rest.

**Level 1 (static)** — xz integrity, partition table, both filesystems and
their health, Pi 4 boot structure (`bcm2711-rpi-4-b.dtb`, `start4.elf`,
kernel, `config.txt`, `cmdline.txt` naming this image's own root PARTUUID),
absence of GRUB/UEFI, OS identity, first-boot expansion preserved, and the
absence of every piece of NodeGarden installation state.

**Level 2 (chroot)** — `dpkg --print-architecture` → `arm64`,
`docker --version`, `docker compose version`, Docker and containerd enabled
for boot, all three host prerequisites installed, the tools `install.sh`
reaches for, an empty Docker runtime store, no registry credentials, and no
builder residue left in the image.

Use `--expect=payload` for D3.3, `--expect=firstboot` for D3.4, and
`--expect=hygiene` for D3.5. The D3.4 contract
also requires userconfig and every installed cloud-init entry point to resolve
masked, the NoCloud seed to be absent, the convergence timer to resolve
enabled, the target's own `systemd-analyze verify` to pass, and all runtime
installation state to remain absent. D3.5 includes every D3.4 assertion and
adds the clone-safety contract below.

In both D3.4 and D3.5 the qualifier also holds the D4.1b bootstrap surface to
its canonical source. Every installed runtime file and unit must match the
SHA-256 of its repository source and be `root:root 0644` in `root:root 0755`
directories. Both units must be enabled through exact `multi-user.target`
wants-links and resolve enabled under the target's offline `systemctl`, and
`avahi-daemon` must be enabled. The ordering directives must be as ratified,
the static `nodegarden-bootstrap` account must be non-root, non-login and free
of supplementary group membership, the sealed hostname must still not be
`nodegarden`, and no D4.0 status record may be baked in. `systemd-analyze
verify` runs over the identity, bootstrap and converge units together.
`--expect=prepared` and `--expect=payload` instead require the whole bootstrap
surface, sysusers config and account to be absent. The D4.4.2.1 level holds
the retry bridge the same way: source hashes and modes, `polkitd` installed,
one rule naming the bridge account, the account contract, exact enablement,
the complete sandbox and no stack dependency. The first-boot contracts
require it; the prepared and payload contracts require it absent.

---

## D3.5 golden-image identity and hygiene

D3.5 is an additional profile, not a redefinition of D3.2, D3.3 or D3.4.
`--hygiene` is rejected unless `--firstboot` and its payload are present. The
stage runs after the static first-boot machinery and every package operation,
immediately before filesystem finalization.

The final image has `/etc/machine-id` containing the canonical
`uninitialized` line and no `/var/lib/dbus/machine-id`. This is both a device
identity rule and a boot-correctness rule: it keeps Trixie's
`ConditionFirstBoot=yes` root-growth and SSH host-key generators armed. The
stage never runs `systemd-machine-id-setup` and never generates a host key.

`/var/lib/systemd/random-seed` is absent. systemd's golden-image guidance
requires builders to remove this mutable seed so clones do not start from
identical seed material; `systemd-random-seed.service` remains installed and
wanted by `sysinit.target` to save fresh state acquired by each physical
device. Both halves are gated: removing the generator alongside the seed would
satisfy "absent" while leaving every Appliance with no persistent seed at all.
The systemd service credential key is treated the same way.

SSH is disabled and the FAT boot partition ships with neither `ssh` nor
`ssh.txt`. The pinned Trixie `sshswitch.service` remains enabled as an upstream
power-user opt-in mechanism. Its exact installed script checks only those two
filenames, deletes a marker after consuming it, and enables `ssh.service`; it
does not create or unlock a user, set a password, or write `authorized_keys`.
Because the dormant `pi` placeholder remains locked with a nologin shell, the
marker alone creates no usable universal login. D4 owns useful guided recovery.

### SSH: secure by default, unrestricted by choice (G1)

A factory-fresh Appliance runs no SSH listener and no SSH service. The owner
can still turn SSH on deliberately. Qualification proves the first property,
not that the owner is unable to enable SSH. Installed but inactive OpenSSH
software is allowed.

"Disabled" in the offline image is not enough on its own. Two systemd
mechanisms act at boot and would otherwise switch SSH on:

- **First-boot presets.** The `uninitialized` machine-id makes systemd apply
  preset policy on the first boot. Debian ships no catch-all preset rule, and
  openssh-server installs `ssh.service` and `ssh.socket` with `[Install]`
  sections. Without an explicit rule, that first boot enables the daemon and
  its port-22 socket.
- **`systemd-ssh-generator`.** Whenever `sshd` is executable, the generator
  arms `sshd-unix-local.socket` on every boot: an AF_UNIX socket wanted by
  `sockets.target` and served by `sshd@.service`. On request it also arms
  network listeners, through `systemd.ssh_listen=` or the `ssh.listen`
  credential. `systemd.ssh_auto=no` stops only the automatic sockets, not
  the requested ones.

D3.5 therefore installs two things, and changes nothing else about SSH:

| Path | Content | Effect |
| --- | --- | --- |
| `/etc/systemd/system-generators/systemd-ssh-generator` | symlink to `/dev/null`, root-owned | Masks the vendor generator, which `/etc` outranks. No automatic or requested generator socket is created. |
| `/etc/systemd/system-preset/00-nodegarden-ssh.preset` | `scripts/appliance/ssh/00-nodegarden-ssh.preset`, byte for byte, `0644` | `disable ssh.service`, `disable ssh.socket`, `disable sshd@.service`, `enable sshswitch.service`. |

The preset names the canonical units only. A preset never matches an alias
such as `sshd.service`, and a glob like `ssh*` would also catch
`sshswitch.service`. Presets govern the default and nothing more: a
deliberate `systemctl enable ssh` is unaffected. `enable sshswitch.service`
keeps the marker consumer enabled under any preset mode.

Neither `ssh.service` nor `ssh.socket` is masked. Masking `ssh.service` would
silently break the `sshswitch` marker path. OpenSSH, its units, the vendor
generator binary and per-device host-key generation all stay installed.

The sanitizer installs exactly this and accepts its own earlier result on a
rerun. It refuses, and the build stops, when either path already holds
something else, or when `/etc/systemd`, `system-generators` or
`system-preset` is a symlink. It never follows such a path or overwrites
what is there.

The shared builder/qualifier contract checks the following:

| Assertion | What it requires |
| --- | --- |
| `ssh-generator-masked` | The exact mask, its owner, no symlinked directory, and no other SSH generator in `/run`, `/etc` or `/usr/local/lib`. |
| `ssh-preset` | Exact bytes, owner and mode. |
| `ssh-preset-effective` | systemd's first-match decision, over every preset directory and file. Every installed SSH unit with an `[Install]` section resolves to `disable`, and `sshswitch.service` resolves to `enable`. |
| `ssh-disabled` | Nothing in the shipped unit graph starts an SSH unit: no `.wants`/`.requires`/`.upholds` entry in any unit directory, no local alias or override, no SSH `default.target`, and no starting dependency (`Wants=`, `Requires=`, `Upholds=`, `Unit=`, `Service=`, …) from a unit or drop-in that is not masked. |
| `ssh-recovery` | `ssh.service`, `ssh.socket` and `sshswitch.service` are installed and unmasked, and `sshswitch.service` is enabled. |
| `ssh-boot-directives` | No `systemd.ssh_listen=`, enabling `systemd.ssh_auto`, SSH credential, `systemd.wants=`/`systemd.unit=` of an SSH unit, or `ssh.*` credstore entry. |

Two `ssh-disabled` details need stating explicitly:

- The cloud-init network stage carries `Wants=sshd.service`. It is inert only
  because D3.4 masks it.
- `rescue-ssh.target` requires the daemon by design. It stays reachable by an
  explicit `systemctl isolate` alone.

The exact-artifact qualifier also asks the image's own systemd, in the
chroot. It requires all of the following:

- `is-enabled` is `disabled` for both `ssh.service` and `ssh.socket`.
- `list-unit-files` reports a `disabled` preset for both of those units.
- `sshswitch.service` is `enabled` with an `enabled` preset.

Deliberate recovery stays available in three ways:

- The `ssh` or `ssh.txt` marker, through the unchanged `sshswitch`.
- `systemctl enable --now ssh` by an administrator.
- Removing the generator mask, if the owner wants generator sockets.

Every one of these still needs a deliberately provisioned account or key.
The image ships none.

These are properties of the source and of a built tree. The listener state
of a real first boot is runtime evidence: an authenticated image, booted
once without a marker, must show no SSH listener on TCP, AF_UNIX or AF_VSOCK.

Chrony is the sole time-sync owner. Installing it removes the
`systemd-timesyncd` package, but the pinned base leaves two dangling enablement
links. D3.5 removes only those two links, and qualification fails on any other
broken unit link rather than deleting unrelated upstream state.

That removal is `deinstall ok config-files`, not a purge: dpkg keeps a record
and `/etc/systemd/timesyncd.conf` survives, while the unit itself is gone.
Those are inert — a config file for a unit that does not exist cannot compete
with chrony — so D3.5 leaves them rather than running a package operation
after the chroot has been torn down. The gate therefore asserts the *installed
state* and the unit, not `dpkg -s`, which exits 0 for a merely removed package
and would fail a correctly sanitized image.

The hygiene stage also removes or empties only runtime-derived state: package
and persistent logs, journal files, temporary directories, downloaded `.deb`
files, DHCP leases, cloud-init instance state, Avahi runtime state, SSH host
keys, and the boot SSH marker. It preserves directory scaffolding and modes.
Unexpected credentials, NetworkManager profiles, populated Docker/containerd
stores, NodeGarden runtime state, developer paths, and world-writable managed
files fail the shared builder/qualifier assertion instead of being hidden.

The developer-path check recognizes example home paths in comments shipped by
Trixie's bash-completion and AppArmor packages. Each exception requires the
exact installed path and the SHA-256 digest of the entire file. A copy at
another path or a changed file that still matches the scan fails the check.
Review both digests in `scripts/appliance/hygiene.sh` when updating the base image.

The privileged runner hands ownership of exactly the final `.img.xz` and its
`.build.json` sidecar back to the invoking UID/GID after resolving both files
inside the selected output directory. Disposable cache/workspace ownership is
unchanged and may remain root-owned.

This ownership handoff is the one D3.5 change that is deliberately **global**:
it runs for D3.2, D3.3 and D3.4 builds too. It is not hygiene semantics leaking
into the earlier profiles — those contracts are unchanged and still qualify
exactly as before. It is a build-output usability fix, and leaving it profile-
specific would mean a D3.2 artifact stayed root-owned for no defensible reason.
The handoff chowns two resolved regular files and refuses anything that is a
symlink or resolves outside the selected output directory; it never recurses
and never changes modes.

---

## D3.4 runtime convergence

The D3.4 profile masks the upstream interactive `userconfig.service`, disables
cloud-init with its supported marker plus masks for every installed entry
point, and removes the upstream `user-data`, fixed `meta-data` instance ID and
`network-config` seed. It creates no replacement Linux credential. The dormant
locked, nologin `pi` placeholder remains unchanged.

`nodegarden-appliance-converge.timer` is enabled under `timers.target` and
starts the worker after a short boot delay. The worker is not wanted by or
ordered before `multi-user.target`, so an installer deliberately waiting for
network cannot hold normal boot completion.

On incomplete first boot the worker:

1. creates `/run/nodegarden-appliance` as `root:root 0755`, sources the
   canonical D4.0 writer and publishes `preparing` before appliance work;
2. resolves the mounted root source with `findmnt`, canonicalises it, and uses
   `lsblk` parent metadata plus `/sys/class/block` sector geometry to prove the
   root partition ends within 1 MiB of its backing disk's end; this fixed bound
   covers the standard 1 MiB partition-alignment unit and GPT end metadata
   without permitting a material amount of unused media;
3. independently requires the mounted root filesystem to occupy at least 95%
   of that root partition. It probes immediately and then every 5 seconds, for
   at most 120 attempts (at most 595 seconds sleeping). If either geometry gate
   remains incomplete, it atomically records the observed device and byte
   geometry in persistent
   `/var/lib/nodegarden-appliance/rootfs-growth-failure`, then exits 21 without
   resizing, checking, repairing, or otherwise mutating the filesystem. That
   record is guaranteed whenever the appliance state filesystem is writable, and
   is published whole or not at all. When storage is read-only or broken — which
   is a state a root filesystem that failed to grow can itself be in — the record
   cannot be written; the worker then logs the persistence failure to the journal
   and still exits 21, because the exhausted deadline decides the refusal and the
   diagnostic never does. The service does not restart exit 21 during that boot;
   its boot timer or a manual invocation can retry later. A passing geometry
   probe removes this active failure record. While valid geometry proves growth
   is pending the worker publishes `waiting` with no reason, then returns to
   `preparing` once growth is complete;
4. verifies the embedded D3.3 payload with the shared allow-listed manifest
   parser, committed pins, hashes, archive manifests/configs and Compose refs;
5. requires manifest `LOAD_BYTES` plus 1 GiB of available rootfs reserve;
6. skips images already present only when Docker 29's containerd image store
   reports the tag's target descriptor as the exact pinned single-platform
   manifest digest and `linux/arm64`, loading and rechecking missing or wrongly
   tagged content with the same verifier. `.Id` is not canonical identity. The
   config digest remains verified payload metadata, but is not the runtime
   loaded-image identity gate;
7. publishes `starting`, then invokes the embedded shared
   `install.sh --mode=appliance` with stdin detached;
8. atomically writes `/var/lib/nodegarden-appliance/bootstrap-complete` only
   after the installer returns success; and
9. uses the sourceable canonical installer helpers until the local
   `/api/health` response reports `status=healthy` and a normal UI GET succeeds
   (one 180-second deadline, three-second retry, five-second request bounds),
   then publishes `ready` and exits 0.

A networkless installer may remain active indefinitely and resumes in the same
process when a LAN address appears. On later boots a valid marker skips initial
installation only. The worker publishes `starting`, converges the installed
`/opt/nodegarden` project with `docker compose up -d --pull never`, repeats the
same runtime health gate, and only then publishes `ready`; neither marker nor
compose success is readiness. It does not reload archives or rerun the
installer. Integrity/capacity failures fail closed, while Docker and installer
failures retain systemd retry semantics. Guided First-Boot completion, state
ownership and reboot/re-entry semantics are defined once, in
APPLIANCE_FIRST_BOOT_PRESENTATION.md §7.
The completion marker's `SOURCE_HEAD` is the 40-character lowercase Git object
ID emitted by `git rev-parse HEAD`; SHA-256 fields remain independently
constrained to 64 lowercase hexadecimal digits.

Every explicit terminal 0/20/21/22/23 path publishes its intended status
before exit. One guarded `EXIT` finalizer maps unexpected `set -e`, `pipefail`,
command and function failures to retryable
`failed/service_convergence_failed`, never overwriting an already-finalized
record. Raw external child statuses, including 20–23, normalize to exit 1;
only convergence's explicit classifications can use the non-restartable codes.
A volatile publication failure prevents the associated operation or nominal
outcome and exits 1. Persistent-history failure after volatile success is
logged but does not roll back current state or change the nominal result.
Same-boot retry publications supersede older current-boot status; a prior-boot
persistent record remains history and cannot establish current readiness.

---

## D4.1b bootstrap status and early identity

D4.1b is part of the D3.4 first-boot and D3.5 hygiene profiles, not a new
profile. D3.2 prepared and D3.3 payload images carry none of it, and both
stage 90 and the qualifier fail an image that does. The service contract is
[APPLIANCE_BOOTSTRAP_CONTRACT.md](APPLIANCE_BOOTSTRAP_CONTRACT.md).
The guided presentation and boot-scoped auxiliary network observation are
specified by
[APPLIANCE_FIRST_BOOT_PRESENTATION.md](APPLIANCE_FIRST_BOOT_PRESENTATION.md).

### What the image carries

`stage_install_firstboot` adds these, with no systemd manager running:

```text
/usr/lib/nodegarden-appliance/bootstrap/service.py              root:root 0644
/usr/lib/nodegarden-appliance/bootstrap/evidence.py             root:root 0644
/usr/lib/nodegarden-appliance/bootstrap/network.py              root:root 0644  D4.4.1 auxiliary reader
/usr/lib/nodegarden-appliance/bootstrap/retry_action.py         root:root 0644  D4.4.2.1 Try again (advisory)
/usr/lib/nodegarden-appliance/bootstrap/growth.css              root:root 0644  Embedded startup illustrations
/usr/lib/nodegarden-appliance/status/status.py                  root:root 0644  D4.0 reader
/usr/lib/nodegarden-appliance/status/lib.sh                     root:root 0644  D4.0 writer
/usr/lib/sysusers.d/nodegarden-appliance-bootstrap.conf         root:root 0644
/usr/lib/systemd/system/nodegarden-appliance-identity.service   root:root 0644
/usr/lib/systemd/system/nodegarden-appliance-bootstrap.service  root:root 0644
/etc/systemd/system/multi-user.target.wants/nodegarden-appliance-identity.service
    → /usr/lib/systemd/system/nodegarden-appliance-identity.service
/etc/systemd/system/multi-user.target.wants/nodegarden-appliance-bootstrap.service
    → /usr/lib/systemd/system/nodegarden-appliance-bootstrap.service
/etc/passwd, /etc/group
    nodegarden-bootstrap (allocated non-root system UID/GID, own primary group)
```

D4.4.2.1 adds the retry bridge ([APPLIANCE_RETRY_BRIDGE.md](APPLIANCE_RETRY_BRIDGE.md)):

```text
/usr/lib/nodegarden-appliance/bridge/retry_bridge.py                     root:root 0644
/usr/lib/systemd/system/nodegarden-appliance-retry-bridge.service         root:root 0644
/etc/systemd/system/multi-user.target.wants/nodegarden-appliance-retry-bridge.service
    → /usr/lib/systemd/system/nodegarden-appliance-retry-bridge.service
/usr/lib/sysusers.d/nodegarden-appliance-retry-bridge.conf                root:root 0644
/usr/share/polkit-1/rules.d/60-nodegarden-appliance-retry-bridge.rules    root:root 0644
/etc/passwd, /etc/group
    nodegarden-retry-bridge (allocated non-root system UID/GID, distinct from the bootstrap account)
```

The bridge account is materialized by a second, separately named invocation of
the target's `systemd-sysusers`. The polkit rule goes into polkitd's existing
vendor directory without changing that directory's owner or mode. The D4.3.1
`recovery/` directory still holds only the helper.

Both library directories are `root:root 0755`. The stage refuses before
touching the image if an input is missing or the config/account already exists.
It installs the canonical sysusers source byte for byte, then uses the
established appliance chroot to execute the target image's own
`/usr/bin/systemd-sysusers`, explicitly passing only
`/usr/lib/sysusers.d/nodegarden-appliance-bootstrap.conf`. The release-factory
builder therefore needs no systemd tooling, allocation follows the target OS's
implementation, and unrelated target sysusers configs are not processed. Thus
the account is materialized before first boot; `systemd-sysusers.service` is
only a runtime backstop/order relation. The D4.0 writer is installed byte for
byte as a convergence-owned library, not a service or timer. No status record,
`/run/nodegarden-appliance` or `/var/lib/nodegarden-appliance` state is baked
in; those are created only by the runtime lifecycle.

### Identity stays clone-safe

The sealed image is **still upstream-named** and still carries
`machine-id = uninitialized` with no `/var/lib/dbus/machine-id`. Nothing in the
build sets the hostname.

The prepared image does carry the static `nodegarden-bootstrap` OS service
identity. That account is identical across clones only as an unprivileged
per-image service principal; its allocator-chosen numeric UID encodes no device
identity. It therefore does not alter hostname or machine-id cloneability.

The name is applied on the running device, every boot, by
`nodegarden-appliance-identity.service`. That unit is a oneshot
`hostnamectl set-hostname nodegarden`, ordered after `local-fs.target` and
`dbus.service` and before `avahi-daemon.service`. The packaged Avahi daemon,
which the image already installs, then publishes `nodegarden.local` by ordinary
mDNS host resolution. There is no DNS-SD service and no Avahi configuration
change.

`install.sh --mode=appliance` is unchanged. On an official image it finds the
hostname already set and takes its existing no-op path. Its own rename remains
the fallback for manual appliance-mode installations.

### Boot order

```text
sysuser already baked → local-fs + D-Bus → identity (hostname) → Avahi → bootstrap :8090 → Docker / convergence
```

The bootstrap service runs as `User=nodegarden-bootstrap` and
`Group=nodegarden-bootstrap`; `DynamicUser=yes` is absent. It retains the full
accepted hardening, empty capability sets and read-only application posture.
This identity repair changes no HTTP, status-resolution or evidence semantics.
It `Wants=` the identity unit and orders
`Before=docker.service nodegarden-appliance-converge.service`. Both are
ordering and a soft want, nothing more. It activates neither Docker nor
convergence, requires neither, and does not depend on `network-online.target`.
A failed identity unit, a missing Docker daemon or a failed convergence cannot
keep port 8090 down.

### From bootstrap to the normal UI

```text
http://nodegarden.local:8090/   early bootstrap status, refreshes itself
http://nodegarden.local/        the normal NodeGarden UI (port 80, unchanged)
```

Port 8090 stays up for the life of the appliance. There is no automatic
redirect to port 80, because a recorded `ready` is not live health. Once the
current boot has reported ready, the page offers an "Open NodeGarden" link
(navigation only; APPLIANCE_FIRST_BOOT_PRESENTATION.md §7). If the name
does not resolve, `http://<DHCP-IPv4>:8090/` reaches the same page.

Closed Alpha limits: one appliance per LAN broadcast domain (Avahi renames a
second one), and IPv4-only bootstrap HTTP.

### What is proven, and what is not

Source tests, fake-root stage tests and the static qualifier cover the static
identity and build-time materialization. None of them is a boot.

The first physical proof came with the frozen D4.4.2 image (hashes and seals
in APPLIANCE_RETRY_BRIDGE.md §11). On a real Raspberry Pi 4, Firefox 155
reached the port-8090 page, both while convergence was failed and after it
recovered to READY (merged Q-K seal
`bdcf66cdcacb50aef5f16428e4147d6c89e6b73c24bb89eed6d22b8bd93a3b69`). That
result does not extend to other browsers or to every hostname. The
`nodegarden.local` × raw-IPv4 matrix, Chromium and phone browsers belong to
D4.6. The early-boot ordering claims listed as still open in
APPLIANCE_BOOTSTRAP_CONTRACT §13 *Qualification status* remain unproven.

---

## Testing the builder

```bash
cd hub && python -m pytest tests/test_appliance_image_builder.py -q
```

Fast and offline. They test the builder's *contracts* — the pin, checksum
behaviour, disk-safety refusals, cleanup bookkeeping, output policy, artifact
naming, and the prepared-not-installed assertions — without building a
three-gigabyte image. Actually generating an image is a separate, deliberate
act. D3.6 owns image generation in CI.

---

## What D3.5 still does not do

| | Owner |
|---|---|
| CI image builds; package-version reproducibility policy | D3.6 |
| Boot on real Pi 4 hardware, real SD card, real ESP32 mDNS recovery | D3.7 |
| Wi-Fi onboarding, first-boot UX, recovery | D4 |
| `nodegarden.local` × raw-IPv4 discovery matrix, Chromium and phone browsers (single-browser physical proof: APPLIANCE_RETRY_BRIDGE.md §11) | D4.6 |
| Publishing appliance status records | D4.2 |
| End-user "download this and flash it" documentation | D5 |

The builder adds **no login or administrator account**. Its sole added OS
identity is the locked, non-login, capability-free `nodegarden-bootstrap`
service account described above. It adds **no usable password**, **no**
`authorized_keys`, **no** developer SSH key, **no** Wi-Fi credentials and
**no** network profiles, and it does not enable SSH. Onboarding is D4's.
