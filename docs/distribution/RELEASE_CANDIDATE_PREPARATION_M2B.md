# M2-B: one-shot preparation of an untrusted Appliance candidate

This **does not** authorize releases, mutate the trusted Factory host, or
publish. It connects two existing source-build pipelines in a disposable,
Docker-enabled **disposable** preparation VM. The Python process is
non-root, but access to the Docker socket confers effective guest-root
privileges; do not run it against the build host's Docker daemon.

1. `scripts/release/release.sh --candidate` builds and validates Hub/Frontend
   on both platforms and writes `dist/oci/{hub,frontend}` and `dist/RELEASE.json`.
2. `scripts/release/derive-appliance-image-pins.py` (M2-A) verifies the full
   OCI graphs and writes `dist/appliance-images.pin`. Third-party digests come
   from the committed `scripts/appliance/payload/images.pin`.
3. `scripts/appliance/payload/build-payload.sh --pins=... --output=...`
   uses its existing disposable Docker daemon, exact third-party content
   checks, offline load proof and installer integrity gate. **No** `--force`,
   `--allow-dirty`, or `--skip-load-proof` overrides.
4. The orchestrator re-verifies the completed payload with those exact pins,
   SOURCE_HEAD/VERSION/installer checks and whole-payload identity. It writes
   `dist/appliance-preparation.json`, a data-only untrusted candidate receipt.

The command will be invoked by a future disposable *candidate preparation*
workflow, after a separate trustworthy owner-intent gate has been designed.
It does not belong in the privileged or networkless factory worker.

```bash
python3 scripts/release/prepare-appliance-candidate.py \
  --expected-commit="$(git rev-parse HEAD)" --check-only
# On a clean, fresh disposable builder only, with Docker configured:
python3 scripts/release/prepare-appliance-candidate.py \
  --expected-commit="$(git rev-parse HEAD)"
```

The preflight refuses a dirty/untracked checkout, mismatched fetched
`origin/main` and HEAD, contaminated `dist`, or redirected artifact locations.
It is deliberately single-use. It does not silently re-run over existing
outputs, including partial failures. For retry use a fresh disposable checkout.
The `dist/` workspace must be initially empty or absent.

`dist/appliance-preparation.json` binds source/version, candidate payload
identity, installer hash, release manifest hash, candidate-specific pin hash
and payload checksums hash. It does **not** include the sealed object-store
generation (M3 authority), contain an owner signature or claim a public release.
M3 must independently rehash every materialized byte and ensure exact
candidate provenance before accepting or promoting a new immutable generation.

No current GitHub workflow invokes M2-B. The legacy `v*` tag-triggered
publisher remains **unsafe for automatic release testing** until M5/M7.
Do **not** use test tags, `--publish`, the protected object store, or the
running Factory controller to exercise this step.

Current limits: release tooling accepts Closed Alpha only; only Pi 4 ARM64 is
supported; the existing build tools use their current pinned/unpinned input
and dependency policies. This component does not by itself make those
acquisition policies hermetic or independently trusted.
