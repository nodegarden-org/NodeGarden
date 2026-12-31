# What a NodeGarden release is

This describes the software artifacts and the [local candidate build](RELEASING.md).
The private release process is managed separately.

## The short version

For Alpha 4, use the [installation and verification guide](../../SETUP.md).
The pre-release targets Core `dc9cb91c3f3bd1e4df392e0ed7f1b93f824e774a`.
It also includes the Pi 4B image, Setup 0.4.0 for Linux amd64, source
volumes, license notices and a software bill of materials. The release key
signs the checksum list and separate source supplements. The installer
uses a distinct catalog key. A signed catalog is required even for local
Pi images. Follow the instructions on the specific release to verify each file.

The Core software bundle uses one version number across five entries.

| Artifact | What it is |
|---|---|
| `ghcr.io/nodegarden-org/hub:<version>` | The Hub image, for amd64 **and** arm64, under one tag |
| `ghcr.io/nodegarden-org/frontend:<version>` | The web UI image, same deal |
| `nodegarden-<version>.tar.gz` | The install bundle a user downloads |
| `nodegarden-<version>-source.tar.gz` | The exact source that release was built from |
| `RELEASE.json` + `SHA256SUMS` | What it contains, and proof the files are intact |

Everything comes from one source tree and one `VERSION` file. There is no
separate Intel edition and no separate ARM edition — and D2's design exists
mostly to keep it that way.

## VERSION

Read [`VERSION`](../../VERSION) at the approved Core commit. The version
`0.1.0-alpha.2` remains reserved for the existing registry objects and private draft.
A matching version string alone cannot identify the source commit or prove
that a particular Hub/frontend pair is available to testers.

The accepted shape during the Alpha is strictly
`MAJOR.MINOR.PATCH-alpha.N`. That is narrower than SemVer on purpose: it is
the only shape this pipeline can release, so accepting others would only let
you build something you cannot ship.

The release tooling **reads** `VERSION` and never writes it. Changing the
released version is a source change you make and sign off, like any other.

**No release artifact may carry a floating tag** — no `latest`, `main`,
`master`, `edge` or `nightly`. There is deliberately no `latest` alias. An
installed release pins a version. Verify the actual image digests against
the approved commit when identifying a running installation.

### What creates alpha.N

Core CI tests code. A separate private process prepares the Raspberry Pi image.
Only an explicit owner decision for one tested revision and version can
authorize distribution. The older private workflow can still publish on
version tags. Never push test tags to that project.

## The install bundle

`nodegarden-<version>.tar.gz` extracts to `nodegarden-<version>/` and contains
only what a *product installation* reads:

```
install.sh                          the D1 shared installation core
docker-compose.yml                  the stack
config/mosquitto/mosquitto.conf     broker config the installer copies
scripts/nodegarden-report           diagnostics
VERSION                             which images to pin
.env.example                        reference for every knob
LICENSE                             AGPL-3.0-only
README-INSTALL.md                   generated, names this version
RELEASE.json                        what this release is
```

That list lives in `scripts/release/bundle.manifest` and **is** the bundle —
the archive is built from it line by line, never with `tar -czf x.tar.gz .`.
`hub/tests/test_release_bundle.py` fails if the produced archive and that
list disagree in either direction. A missing file breaks an install; an extra
file is how somebody's `.env` reaches a stranger's machine.

The bundle carries **no source tree**. A released install pulls images; it
never builds them. For an existing installation, check the effective version
and [recovery prerequisites](../operations/backup-and-restore.md) before
following [SETUP](../../SETUP.md). The installer can retain an existing
`.env` version even in a newer bundle.
`install.sh --dev --build` still exists for developers and
fails clearly inside a bundle, because there is nothing there to build.

The bundle is **architecture-neutral**. The same file installs on an Intel
server and on an ARM box, and the user is never asked which they have.

## The source archive

`nodegarden-<version>-source.tar.gz` is produced with `git archive` at the
release commit. That matters: `git archive` can only emit *tracked* content at
a *named revision*, so "the source this release was built from" is structural
rather than a promise. Untracked probe documents, local `.env` files, build
caches and runtime databases were never candidates for inclusion.

NodeGarden Core is AGPL-3.0-only, so a release is accompanied by its source.
This is the project's distribution practice; it is not legal advice.

## The images

One Dockerfile per image, built by Buildx for `linux/amd64` and `linux/arm64`,
published under **one tag** whose manifest lists both platforms. Docker on the
user's machine picks the right one.

There is no `hub-amd64` and no `hub-arm64`. If you ever find yourself adding
one, something has gone wrong: a normal NodeGarden code change must never
have to be made twice.

Both images carry:

- the root `LICENSE`, at `/app/LICENSE` (Hub) and `/LICENSE.txt` (frontend,
  where it is also *served*, since that image is the network-facing half of
  an AGPL application)
- OCI labels: `title`, `version`, `revision`, `source`, `url`, `vendor`,
  `licenses`

To let both images carry the one `LICENSE` file, they are built with the
**repository root as the build context** and an explicit `-f`:

```bash
docker build -f hub/Dockerfile .
```

The root `.dockerignore` denies everything and then admits what a build needs.
Developer source builds use the same context via `install.sh --dev --build`
or `docker-compose.override.yml`. A local development build provides no release
qualification.

## RELEASE.json

The machine-readable answer to "what exactly is this?". It records the
version, the git SHA, the image references and their digests, and the SHA-256
of the firmware seed.

It has two states:

- **`candidate`** records local OCI index and platform digests when
  supplied. A full candidate build derives them before publication.
- **`published`** requires a clean tagged revision, an index digest per
  image and both platforms. The script writes and validates this manifest
  **before** promotion. Check both live registry references and the
  workflow outcome separately. A manifest can survive a partial failure.

For both states, `scripts/release/validate-release.sh` requires exactly one
regular file at `nodegarden-<version>/RELEASE.json` in the install bundle.
Its bytes must match `dist/RELEASE.json`, including line endings. Recomputing
`SHA256SUMS` after editing just one copy still fails this check. To check the
pair separately, pass the archive to `validate-release-manifest.py` with
`--bundle` alongside `--manifest` and `--state`.

## Firmware in a release

The Hub image ships a compiled ESP32 application at
`hub/firmware_targets/esp32/release/firmware.bin`, and seeds its firmware
store from it on first start — which is what lets a fresh install flash its
first node with no PlatformIO and no internet.

`RELEASE.json` records the SHA-256 of *those bytes*, computed from the file
rather than copied out of the firmware manifest, and refuses to describe a
seed that:

- disagrees with the manifest beside it,
- declares any credential source other than the example header, or
- was exported from a dirty tree.

Re-stamping the seed is a deliberate act: only `pio run -e esp32-node-release`
may export it, only from a clean tree, and the export scans the linked bytes
both ways before writing. See
[../RELEASE_SECURITY_CONTRACT.md](../RELEASE_SECURITY_CONTRACT.md).

## What "reproducible" means here — and what it does not

D2 does **not** claim bit-for-bit reproducible builds. Nobody has verified
that, so nobody should say it.

What it does claim is that the same source revision, the same pinned
dependencies, the same tooling and the same version produce the same
*intended software composition*, and that the digests of what was actually
published are recorded. Toward that:

- archive layout is sorted, with zeroed ownership and a fixed mtime taken
  from the release commit
- `gzip -n` drops the name/timestamp header
- `SOURCE_DATE_EPOCH` is set for image builds
- the released firmware build remaps build paths out of the binary
  (`-ffile-prefix-map`), so two people building the same source no longer
  produce different bytes for no reason

Known remaining sources of non-determinism: `apt` and `pip` resolve versions
at build time within their pinned constraints, and base images move under
their tags. See "Deferred hardening".

## Immutability

A released version is one release. `0.1.0-alpha.1` must mean the same
software to everybody who ever installs it.

Before pushing, the pipeline asks the registry whether the tag already
exists. If it does, it **refuses** — the next alpha gets the next number.
That is what `alpha.N` is for.

An explicitly approved private resume
with `NODEGARDEN_ALLOW_REPUBLISH=1` skips an identical digest. A different
digest is refused even with the override.

## GHCR and who can pull

**Package
visibility is a separate setting from repository visibility**, and the
release tooling never assumes they are the same.

Anonymous installation from GHCR requires public access to both packages.
Check anonymous access for the exact published version before installation.
Review the visibility of all existing package versions
before any change. Never distribute maintainer credentials.

## Deferred hardening

Real later work, deliberately not done in D2:

- artifact signing and provenance (cosign, SLSA attestations)
- digest-pinning upstream base images
- a consolidated third-party dependency notice / SBOM for the image
  dependency trees. The frontend's notices are maintained
  (`frontend/THIRD_PARTY_LICENSES.md`, the Inter OFL text served at
  `/fonts/inter/OFL.txt`); the Python and Debian dependency trees inside the
  Hub image have no consolidated notice file yet.
- broader OS qualification beyond Debian 12
