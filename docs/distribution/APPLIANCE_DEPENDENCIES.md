# Appliance target dependencies (D3.6.1)

How a NodeGarden Appliance image gets its packages, and why the build cannot
reach the Internet to get them.

---

## The problem this solves

Through D3.5 the image builder did this, inside the mounted image, on every
build:

```sh
curl -fsSL https://download.docker.com/linux/debian/gpg -o /etc/apt/keyrings/docker.asc
apt-get update
apt-get install -y --no-install-recommends docker-ce docker-ce-cli containerd.io …
```

Every line of that is a build whose result depends on what the Internet served
at the moment it ran:

* the **trust root itself** was downloaded — whatever `download.docker.com`
  returned became the key that authorized every Docker package on the
  appliance;
* `apt-get install` resolved against live repositories, so the same commit
  built a different appliance on Tuesday than on Monday, silently;
* no record was kept of which bytes were installed, so the question "what is
  actually on this card?" had no answer after the fact.

D3.5's own evidence shows the drift concretely: it recorded
`containerd.io 2.3.3`, and three days later the same command resolved to
`2.3.4`.

**R2 — exact dependency bytes reproducible — was not met, and could not be.**

---

## The split

D3.6.1 divides one operation into two, with a hard boundary between them.

| | **Acquisition** | **Build** |
|---|---|---|
| tool | `acquire-appliance-dependencies.sh` | `build-appliance-image.sh` |
| network | **allowed** | **no public package network** |
| trust | validates signed upstream metadata | verifies frozen SHA256s |
| versions | resolves them | is *told* them |
| runs | when a maintainer decides | every build |
| output | a lock + content-addressed objects | an image |

A missing dependency **fails the build**. It never triggers acquisition, and
there is no fallback path that could reach a public mirror — the transaction
runs in a network namespace with no interface but loopback.

---

## The trust chain

A package object is admitted only if its bytes trace back to signed metadata:

```
InRelease              clearsigned; APT validates it against a keyring
   └─ Packages index    its hash is recorded in that InRelease
        └─ stanza       names a SHA256 for one package
             └─ .deb    whose bytes hash to exactly that SHA256
```

The last link is checked **twice**: once by APT as it downloads, and again
independently by `deps/build-lock.py`, which hashes the downloaded file and
looks that hash up in the parsed indices. A `.deb` whose hash appears in no
signed index is refused.

That is the difference between *"we verified this package"* and *"we computed
a hash of whatever arrived"*.

### Where each keyring comes from

| Repository | Keyring | Source |
|---|---|---|
| Debian trixie | `debian-archive-keyring.pgp` | **inside the pinned base image** |
| Raspberry Pi trixie | `raspberrypi-archive-keyring.pgp` | **inside the pinned base image** |
| Docker trixie stable | `deps/keys/docker-linux-debian.asc` | **reviewed, committed here** |

Debian's and Raspberry Pi's keyrings are not acquired at all. They ship inside
the SHA256-pinned base image, so the pin that fixes the operating system also
fixes its trust roots. Fetching them would *replace* something already frozen
with something downloaded.

Docker's key had no such anchor, so it is a reviewed input of this repository.
Its fingerprint is Docker's published one for *Docker Release (CE deb)*:

```
9DC85822 9FC7DD38 854AE2D8 8D81803C 0EBFCD88
```

`deps/lib.sh` pins **both** that fingerprint and the file's SHA256, and
acquisition refuses to run if either disagrees. Both are needed: a fingerprint
is a function of the primary key packet alone, so a truncated keyring keeps its
fingerprint while losing subkeys and signatures. Only the SHA256 catches that.

Key identity is computed by `deps/pgp.py` rather than by shelling out to
GnuPG — the fingerprint of a key is a defined function of its own bytes, and
computing it here makes the builder environment smaller rather than larger.

---

## Base state versus transaction closure

A Raspberry Pi OS image is not an empty machine. Three different things have
to be modelled separately:

**Base package state** — the **632** packages the pinned image already
carries. Fixed by the base image's SHA256, so they are recorded as a hash and
never downloaded again. Freezing them would mean carrying hundreds of
megabytes to reinstall packages that are already installed.

**Transaction closure** — the **13** `.deb` objects it takes to move *that
exact base* to the prepared appliance rootfs. This is the R2 input:

| | Packages |
|---|---|
| newly installed (11) | `avahi-utils`, `chrony`, `containerd.io`, `docker-ce`, `docker-ce-cli`, `docker-compose-plugin`, `iptables`, `libavahi-client3`, `libip4tc2`, `libip6tc2`, `pigz` |
| upgraded (2) | `liblzma5`, `xz-utils` |
| removed (1) | `systemd-timesyncd` — displaced by `chrony` |
| already satisfied by the base | `avahi-daemon`, `procps` |

**Final package state** — the **642** packages that must be installed when the
transaction is done. This is R3 *output* evidence, and the build is checked
against it package by package.

`632 + 11 − 1 = 642`, and a test asserts exactly that arithmetic against the
committed manifests.

---

## The files

| Path | What it is | In Git |
|---|---|---|
| `deps/rpi4-arm64.inputs.json` | the lock — `nodegarden/appliance-inputs/v1` | yes (~32 KB) |
| `deps/rpi4-arm64.base-packages.txt` | canonical base package manifest | yes |
| `deps/rpi4-arm64.final-packages.txt` | canonical expected final manifest | yes |
| `deps/keys/docker-linux-debian.asc` | the reviewed Docker signing key | yes |
| `deps/inputs.py` | the canonical model — read *and* written by it | yes |
| `$NODEGARDEN_APPLIANCE_DIR/deps/objects/` | the `.deb` objects (~64 MB) | **no** |
| `$NODEGARDEN_APPLIANCE_DIR/deps/metadata/` | preserved signed `InRelease`/`Packages` | **no** |

Small deterministic text belongs in Git. Sixty-four megabytes of immutable
third-party binaries do not, and a test enforces that.

### Canonical form

`deps/inputs.py` is the *single* implementation of the serialization, used by
the tool that writes a lock and by the build that reads one — two
implementations of a canonical form are two canonical forms.

* UTF-8, LF, exactly one trailing newline
* `json.dumps(…, indent=2, sort_keys=True)` — keys lexicographic at every depth
* every array of objects sorted by a **declared** key; an array whose ordering
  is not declared is *rejected*, so a schema addition cannot silently depend on
  acquisition order
* the `digest` field is excluded from its own computation

A canonical **package manifest** is `name\tarchitecture\tversion`, sorted under
C collation. Its SHA256 is the package-state hash.

---

## The object store

```
$NODEGARDEN_APPLIANCE_DIR/deps/objects/sha256/ab/abcdef…
```

* identity **is** the SHA256; the filename cannot vouch for the contents
* every object is **re-hashed on every build**, before it is used — a cache hit
  is not evidence
* downloads land on a temporary name and are promoted with an atomic rename, so
  a killed acquisition cannot leave a half-written file under a hash that
  claims to describe it
* size and hash must both match, or the build stops

---

## The offline local repository

The build materializes the frozen objects as a flat `file://` repository inside
the image, then installs from it and nothing else.

The `Packages` index is assembled from **the upstream stanza bytes themselves**,
with only `Filename:` rewritten to the local pool. Everything a dependency
decision is made from — `Depends`, `Conflicts`, `Provides`, `Size`, `SHA256` —
is therefore signed upstream content, not something this repository invented.

**No `Release` file is generated**, so there is no `Date:`, no `Valid-Until:`,
and no clock anywhere in the build. Nothing has to be classified as "a
timestamp that happens not to matter", because there is no timestamp.

APT is pointed at it through options, for the duration of two commands:

```
-o Dir::Etc::SourceList=/dev/null
-o Dir::Etc::SourceParts=/run/nodegarden-apt/sources.list.d
-o Dir::State::Lists=/run/nodegarden-apt-lists
```

The image's own `/etc/apt` is **never edited**. Nothing has to be restored
afterwards, so nothing can be left behind if the build dies partway.

Every package is named `name=version`, so APT is not choosing a version at
all — it is being told one, and the only repository it can see holds exactly
that one.

---

## Why the build cannot reach the network

Three independent mechanisms, none of which relies on the others:

1. **No sources.** The public apt sources are not in the option set above.
2. **No DNS.** The builder no longer stages a `resolv.conf`. Through D3.5 it
   wrote `nameserver 1.1.1.1` into the image for the package download; there is
   nothing left that needs it.
3. **No network namespace.** Every package operation runs under
   `unshare --net`, so the transaction has only `lo`.

The third is the one that makes this a *proof* rather than an absence of
observed downloads. `deps/prove-offline-install.sh` checks it two ways — the
interface list read from `/proc/net/dev` inside the namespace, and an actual
connection attempt to `deb.debian.org` that must fail — plus a **control**: the
same request from outside the namespace, which must succeed, so that a passing
proof cannot be a machine that simply has no Internet.

> Note for anyone extending that check: reading `/sys/class/net` would report
> the *host's* interfaces. sysfs is bound into the chroot during chroot
> preparation, before any namespace exists, and a sysfs mount stays attached to
> the network namespace it was mounted in. `/proc/net` is a symlink to
> `/proc/self/net` and is resolved per reading process, so it does reflect the
> namespace.

---

## Base binding

A lock is valid **only** against the base image it was resolved against. The
same transaction against a different Raspberry Pi OS release is not the same
transaction: its base already carries different versions of the packages being
upgraded.

Before installing anything, the build checks three things:

| | |
|---|---|
| base compressed SHA256 | equals the lock's |
| base **decompressed** SHA256 | equals the lock's — hashed before the working copy is grown |
| base **package state** SHA256 | measured from the mounted rootfs, equals the lock's |

Any mismatch fails with `dependency lock does not match this base image`. The
build never re-resolves. Silently picking newer packages is precisely the
behaviour this pass removes.

---

## Refreshing dependencies

This is a deliberate maintainer action, and it is never implicit.

```sh
# Re-acquire the bytes for the versions already in the lock.
scripts/appliance/acquire-appliance-dependencies.sh

# Propose an UPDATE — resolve freely against current repositories.
scripts/appliance/acquire-appliance-dependencies.sh --refresh

# Hold one package at an exact version, recorded in the lock.
scripts/appliance/acquire-appliance-dependencies.sh \
    --pin containerd.io=2.3.3-1~debian.13~trixie
```

Without `--refresh`, acquisition reproduces the existing lock's versions: that
is "re-acquire what I already reviewed", not "propose a change".

After `--refresh`, **read the diff**. The lock, the base manifest and the final
manifest are all plain text in Git precisely so that a dependency change shows
up as a reviewable diff rather than as a different image.

Then re-prove it:

```sh
scripts/appliance/deps/prove-offline-install.sh --no-network
```

---

## Verifying without building an image

A full image build spends most of a quarter-hour on payload staging, first-boot
machinery, hygiene and `xz` — none of which has anything to do with
dependencies. The proof harness runs the **real** builder stages up to and
including the final package-state check, then stops:

```sh
scripts/appliance/deps/prove-offline-install.sh --no-network
```

It sources `stages.sh` rather than reimplementing it. A proof that exercises a
copy of the build proves something about the copy.

The model, the verifier and the generated metadata are covered by
`hub/tests/test_appliance_dependency_lock.py`, which needs no image at all:

```sh
cd hub && python -m pytest tests/test_appliance_dependency_lock.py -q
```

Almost all of those tests are negative. Each takes the real lock, breaks
exactly one thing, and requires the failure.

---

## Licensing

`APPLIANCE_DEPENDENCY_LICENSING.md` is generated from the lock and lists, for
every frozen binary: its source package, its repository, and where its own
licence statement is — including the three Docker packages that ship **no
`copyright` file at all**.

It is an inventory for a later review. It is **not** a clearance, and nothing
in this pass publishes a `.deb`, a source package, or an image.

---

## What this does not cover

**The builder environment.** The container this runs in still installs its own
tools from live Debian at image-build time. Freezing that is D3.6.2, and this
pass deliberately does not pretend to have done it: R2 is claimed for the
**target** dependencies only.

**Bit-for-bit image reproducibility.** Two builds from the same lock install
the same package bytes and reach the same package state; the resulting `.img.xz`
is not asserted to be byte-identical. That is R4 and is not a D3.6 gate.

**Raspberry Pi OS itself.** The base image is pinned by SHA256, not rebuilt.
Whether it may be redistributed is a separate question with its own answer.
