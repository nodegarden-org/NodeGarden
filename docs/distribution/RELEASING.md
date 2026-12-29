# Building a NodeGarden release candidate

The Core repository contains the software build tools. Its CI runs tests.
The owner operates a separate private image factory. A successful Core build
does not authorize publication, and this repository has no tag publisher.

**Do not push test tags to the private project.** Its legacy workflow can
publish packages. Public distribution requires a separate owner decision
for the exact source revision, version and approved artifacts.

See [release contents and limitations](RELEASES.md) for the artifact layout.

## Build a release candidate first

Use an approved, isolated release builder. Preserve any earlier output
needed for review outside `dist/`. Host changes such as restarting Docker
or registering a privileged binfmt handler require host authorization.
A passing candidate provides evidence for a release decision.

```bash
scripts/release/release.sh --candidate
```

Three host prerequisites, all required rather than nice to have, because a
release that cannot meet them cannot qualify its own images:

**Buildx**, because the classic builder cannot produce a multi-platform
image. If it is missing the script says so and stops.

**The containerd image store**, because the release loads one multi-platform
object and runs both architectures out of it. The classic image store cannot
hold such an object at all, so the load fails — and so does the release.
There is deliberately no fallback to pulling the other architecture from a
registry: that would qualify bytes this run did not build.

```jsonc
// /etc/docker/daemon.json — then restart dockerd
{ "features": { "containerd-snapshotter": true } }
```

Docker Desktop has it under Settings → General → *Use containerd for pulling
and storing images*. CI gets it from `docker/setup-docker-action`. Check with:

```bash
docker info --format '{{json .DriverStatus}}'   # expect io.containerd.snapshotter.v1
```

**QEMU binfmt for `linux/arm64`**, because the arm64 image is qualified by
being executed, not merely built. Without a handler the required arm64 smoke
test cannot run, so qualification fails rather than being skipped. Register
it once per boot:

```bash
docker run --privileged --rm tonistiigi/binfmt --install arm64
```

> **If this machine also builds Appliance images, use the Appliance command
> instead.** The line above is the D2 container-release prerequisite: it asks
> only that *some* arm64 handler exists, and it takes whatever
> `tonistiigi/binfmt:latest` serves today. The Appliance factory (D3.6.2B)
> requires a handler registered from a *digest-pinned* object whose
> `qemu-aarch64` was measured before registration and recorded against this
> boot, and it refuses to build through a handler it has no record of.
>
> ```bash
> ./scripts/appliance/setup-builder-host.sh
> ```
>
> That satisfies this prerequisite too, so on a combined host it is the one
> to run. Registering the mutable tag afterwards would displace the approved
> handler, and the next Appliance build would refuse until
> `setup-builder-host.sh --replace-arm64` took it back. Neither pipeline
> repairs the other's state; see
> [APPLIANCE_IMAGE.md](APPLIANCE_IMAGE.md#prerequisites).

It writes to `dist/` (git-ignored):

```
dist/nodegarden-<version>.tar.gz
dist/nodegarden-<version>-source.tar.gz
dist/RELEASE.json
dist/SHA256SUMS
dist/images.json                   the digests read off the objects below
dist/oci/hub/                      OCI DIRECTORY layout, both platforms
dist/oci/frontend/                 OCI DIRECTORY layout, both platforms
```

`dist/oci/<name>/` is the canonical release image object — one multi-platform
OCI layout per product, on disk, unpublished. It is a directory rather than a
tar because `docker buildx imagetools create` can promote a directory layout
to a registry *by digest*, which is what makes publishing a copy of known
bytes instead of a second build.

The digests in `images.json` are read off those layouts. That is the correct
source, not a workaround: an index digest is a **content address**, computed
from the bytes, so it is fully determined the moment the object exists. A
registry does not mint it — it stores the object and reports the same digest
back. Recording it before publication is exactly what lets the pipeline prove
afterwards that the registry received this object and not another.

After initial checks the script clears the previous manifest, checksums,
scan findings and this version's two archives before building. It retains
`images.json` and `oci/` for `--skip-images`. Early refusal, a version
change or failure can still leave old or partial files. Use a fresh
directory for each qualification and verify the exact run's outputs.

`validate-release.sh` is bound to the checkout it runs in: `RELEASE.json`'s
`git_sha` must be the current `HEAD`, in both `--state candidate` and
`--state published`, or validation fails. A same-version candidate built from
a different commit is not this checkout's release, however internally
consistent it is. (`validate-release-manifest.py` stays checkout-independent,
for inspecting a manifest that arrived from anywhere.)

A candidate can build from a dirty checkout, where the source archive
from HEAD can differ from local build inputs. Use a clean checkout for
qualification. Candidate mode makes no registry writes.

To rebuild only the artifacts without rebuilding images:

```bash
scripts/release/release.sh --candidate --skip-images
```

This reuses `dist/images.json` and `dist/oci/`, and it still requires both
qualified images to be in your image store — validation scans them, and a
scan that skips its inputs is not a scan. If you have pruned them since the
last build, run without `--skip-images`.

You can also run any single step: `build-images.sh`, `build-bundle.sh`,
`build-source-archive.sh`, `generate-release-manifest.py`,
`validate-release.sh`, `scan-artifacts.py`. `release.sh` is only their
correct order.

## After testing

Keep the artifacts private. Record the exact source revision, versions and
checksums. Keep local paths and operator logs out of public issue reports.
A separate owner review covers image distribution, package visibility and
the release decision.
