"""The Appliance builder toolchain is a frozen input, not a build product.

Every Appliance entry point used to open with `docker build -t
nodegarden/appliance-builder:1`. The Dockerfile's FROM is digest-pinned, but
the `apt-get install` under it resolves against whatever Debian is serving
that afternoon — so two builds a week apart ran on two different toolchains
and nothing recorded that they had. D3.6.2A1 turns the runner into an input
the build CONSUMES and VERIFIES, exactly like the pinned Raspberry Pi OS base
and the frozen .deb closure.

Three properties are worth testing here, and only one of them needs the real
149 MB builder:

* the IDENTITY MODEL — that the gate accepts exactly the pinned builder and
  refuses every way of being a different one, including the subtle ones: a
  reordered diff_id list, a tag pointing at foreign content, a config blob
  that does not hash to the digest it is filed under;
* the CONSUMPTION RULE — that all four entry points run the verified
  immutable object, with --pull=never, and that none of them can reach a
  `docker build` or a toolchain `docker pull` on any path, success or
  failure;
* the RESTORE CONTRACT — that a preserved archive is checked before it is
  allowed into Docker's image store, and checked again after.

HOW THE FAULT PATHS ARE DRIVEN

Against a fake Docker CLI and a synthetic pin. That is not a way of avoiding
the real builder: it is the only way to watch production code be handed a
builder that is absent, wrong, or corrupt without endangering the real
`nodegarden/appliance-builder:1`, which this pass is deliberately not allowed
to recreate.

The synthetic pin is a real pin — same schema, same four identity fields,
compared by the same production code. Only the values differ. Every fixture
below pins the gate to the CORRECT synthetic builder and then perturbs the
IMAGE, so a test that changes nothing is the accept case and a test that
changes one field is that field's refusal case.

The one thing a fake cannot prove is that the actual qualified object still
satisfies the actual checked-in pin. That has its own test, against the real
image, at the bottom.

The fake refuses `build` and `pull` outright. So every test here that merely
runs production code is also, silently, an assertion that production code
never reached for either.

The dispatch tests fake a second thing. Three of the four entry points cross
D3.6.2B's ARM64 emulation gate between verifying the builder and running it,
so they need a host that satisfies that gate before the `docker run` this
file is watching for can happen at all. That host is synthesised too — see
appliance_binfmt_double — because the alternative is a test whose answer
depends on whether the developer has run setup-builder-host.sh since the last
reboot, which is a fact about the laptop and not about the builder gate.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import subprocess
import tarfile
from pathlib import Path

import pytest

from appliance_binfmt_double import Host as BinfmtHost, prepared_host
from appliance_host_double import (
    FAKE_DOCKER_HOST_BRANCHES,
    FAKE_DOCKER_PROBE_BRANCH,
    seed as seed_host,
)


REPO_ROOT = Path(__file__).resolve().parents[2]
APPLIANCE = REPO_ROOT / "scripts" / "appliance"
BUILDER_DIR = APPLIANCE / "builder"
BUILDER_PY = BUILDER_DIR / "builder.py"
PIN = BUILDER_DIR / "appliance-builder.pin.json"
ACQUIRE_BUILDER = APPLIANCE / "acquire-appliance-builder.sh"
RECONSTRUCT_BUILDER = APPLIANCE / "reconstruct-appliance-builder.sh"

DEFAULT_TAG = "nodegarden/appliance-builder:1"
SCHEMA = "nodegarden/appliance-builder/v1"

# The builder the D3.6.1 Appliance image was actually qualified with. Restated
# from the architecture audit so that changing the pin file has to be a
# deliberate edit in two places.
PINNED_CONFIG = "sha256:8d0ab17cb22194fe127b38fcfdb01414a2153e1822004515d58e190e04a1cec5"
PINNED_DIFF_IDS = [
    "sha256:411a86676185cb54d695a805b238194a64e9b77e0c723f3802fbb87d333ea0b3",
    "sha256:0e38f0ee2699f49f4413beb6aaf6ae979ad66743d0ef65899e10188f41feff0c",
]

# Layer identities for the synthetic builder. Arbitrary, but fixed: the point
# of the fixtures is that only the field under test ever moves.
SYNTH_DIFF_IDS = [
    "sha256:" + "1" * 64,
    "sha256:" + "2" * 64,
]


# ══ Synthetic images ═══════════════════════════════════════════

def _config(
    *,
    architecture: str = "amd64",
    os_: str = "linux",
    diff_ids: list[str] | None = None,
    entrypoint: list[str] | None = None,
) -> bytes:
    return json.dumps({
        "architecture": architecture,
        "os": os_,
        "config": {"Entrypoint": entrypoint or ["/bin/bash"]},
        "rootfs": {"type": "layers", "diff_ids": diff_ids or list(SYNTH_DIFF_IDS)},
    }, sort_keys=True).encode()


def _config_digest(**kw) -> str:
    return "sha256:" + hashlib.sha256(_config(**kw)).hexdigest()


# Only the members the gate actually reads. Layer blobs are not written at
# all: the identity of an image lives in its config, and a fake that hauled
# 149 MB of payload around to prove that point would be missing it.
def _write_image(path: Path, *, tag: str = DEFAULT_TAG, corrupt: bool = False, **kw) -> str:
    raw = _config(**kw)
    digest = hashlib.sha256(raw).hexdigest()
    stored = raw + b" " if corrupt else raw

    def _add(tar: tarfile.TarFile, name: str, payload: bytes) -> None:
        info = tarfile.TarInfo(name)
        info.size = len(payload)
        tar.addfile(info, io.BytesIO(payload))

    manifest = json.dumps(
        [{"Config": f"blobs/sha256/{digest}", "RepoTags": [tag], "Layers": []}]
    ).encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(path, "w") as tar:
        _add(tar, f"blobs/sha256/{digest}", stored)
        _add(tar, "manifest.json", manifest)
    return f"sha256:{digest}"


FAKE_DOCKER = r'''#!/usr/bin/env python3
"""A Docker CLI that can only do what the builder gate is allowed to do."""
import json, os, pathlib, shutil, sys, tarfile

state = pathlib.Path(os.environ["NG_FAKE_DOCKER_STATE"])
argv = sys.argv[1:]
with (state / "log").open("a") as fh:
    fh.write(" ".join(argv) + "\n")

refs = json.loads((state / "refs.json").read_text())
cmd = argv[0] if argv else ""

# HOST_CONTRACT_BRANCHES

if cmd == "image" and len(argv) > 1 and argv[1] == "inspect":
    entry = refs.get(argv[-1])
    if entry is None:
        print("Error response from daemon: No such image: " + argv[-1], file=sys.stderr)
        sys.exit(1)
    print(entry["id"])
    sys.exit(0)

if cmd == "save":
    entry = refs.get(argv[-1])
    if entry is None:
        print("Error response from daemon: No such image: " + argv[-1], file=sys.stderr)
        sys.exit(1)
    if "-o" in argv:
        shutil.copyfile(entry["tar"], argv[argv.index("-o") + 1])
        sys.exit(0)
    sys.stdout.buffer.write(pathlib.Path(entry["tar"]).read_bytes())
    sys.exit(0)

if cmd == "load":
    landed = state / "loaded.tar"
    shutil.copyfile(argv[argv.index("-i") + 1], landed)
    with tarfile.open(landed) as tar:
        manifest = json.loads(tar.extractfile("manifest.json").read().decode())
    digest = manifest[0]["Config"].split("/")[-1]
    tag = (manifest[0].get("RepoTags") or ["nodegarden/appliance-builder:1"])[0]
    entry = {"id": "sha256:index" + digest[:52], "tar": str(landed)}
    refs[tag] = entry
    refs[entry["id"]] = entry
    (state / "refs.json").write_text(json.dumps(refs))
    print("Loaded image: " + tag)
    sys.exit(0)

if cmd == "run":
# HOST_CONTRACT_PROBE
    sys.exit(0)

# `build` and `pull` land here. Nothing in the normal transformation path may
# construct or fetch its own toolchain, so an unexpected verb is a failure of
# the code under test, not of this fake.
print("FAKE DOCKER: refusing unexpected subcommand: " + " ".join(argv), file=sys.stderr)
sys.exit(97)
'''.replace("# HOST_CONTRACT_BRANCHES", FAKE_DOCKER_HOST_BRANCHES).replace(
    "# HOST_CONTRACT_PROBE", FAKE_DOCKER_PROBE_BRANCH)


class Docker:
    """A fake Docker CLI, a synthetic pin, and the env that routes to them."""

    def __init__(self, tmp: Path):
        self.tmp = tmp
        self.state = tmp / "docker-state"
        self.state.mkdir(parents=True)
        (self.state / "log").write_text("")
        (self.state / "refs.json").write_text("{}")
        # A host that satisfies D3.6.2C, supplied rather than borrowed. The
        # entry points check it between verifying the builder and dispatching
        # to it, so a dispatch test cannot reach the dispatch without one.
        seed_host(self.state)
        self.bin_dir = tmp / "bin"
        self.bin_dir.mkdir()
        self.path = self.bin_dir / "docker"
        self.path.write_text(FAKE_DOCKER)
        self.path.chmod(0o755)
        self.images = tmp / "images"
        self.pin: Path | None = None
        self._n = 0

    # ── Registering local images ──
    def add(self, reference: str, tar: Path) -> str:
        """Register a local image, with an ID that is NOT its config digest.

        Under Docker's containerd image store `docker image inspect .Id` is
        the OCI *index* digest, not the config digest — which is exactly why
        the gate refuses to treat it as identity. The fake reproduces that,
        so no test can pass by quietly conflating the two."""
        image_id = "sha256:index" + hashlib.sha256(
            f"{reference}:{tar}".encode()).hexdigest()[:52]
        refs = json.loads((self.state / "refs.json").read_text())
        entry = {"id": image_id, "tar": str(tar)}
        refs[reference] = entry
        refs[image_id] = entry
        (self.state / "refs.json").write_text(json.dumps(refs))
        return image_id

    def image(self, *, reference: str = DEFAULT_TAG, **kw) -> str:
        self._n += 1
        tar = self.images / f"image-{self._n}.tar"
        _write_image(tar, tag=reference, **kw)
        return self.add(reference, tar)

    # ── The pin ──
    def write_pin(self, **identity) -> Path:
        self.pin = self.tmp / "pin.json"
        self.pin.write_text(json.dumps({
            "schema": SCHEMA,
            "identity": {
                "architecture": "amd64",
                "os": "linux",
                "config_digest": _config_digest(),
                "diff_ids": list(SYNTH_DIFF_IDS),
                **identity,
            },
        }))
        return self.pin

    def stage(self, *, absent: bool = False, reference: str = DEFAULT_TAG, **kw) -> str | None:
        """Pin the gate to the CORRECT synthetic builder, then register a candidate.

        The pin always describes the unperturbed builder; kw perturbs the
        image. So `stage()` is the accept case and any kw is a refusal."""
        self.write_pin()
        if absent:
            return None
        return self.image(reference=reference, **kw)

    # ── Observation ──
    @property
    def env(self) -> dict:
        env = {
            "NG_FAKE_DOCKER_STATE": str(self.state),
            "NG_APPLIANCE_DOCKER": str(self.path),
            "PATH": f"{self.bin_dir}{os.pathsep}{os.environ['PATH']}",
        }
        if self.pin:
            env["NG_APPLIANCE_BUILDER_PIN"] = str(self.pin)
        return env

    @property
    def log(self) -> list[str]:
        return [ln for ln in (self.state / "log").read_text().splitlines() if ln]

    def verbs(self) -> list[str]:
        return [ln.split()[0] for ln in self.log if ln.split()]


@pytest.fixture
def docker(tmp_path: Path) -> Docker:
    return Docker(tmp_path)


def _builder(*args: str, docker: Docker, expect: int | None = None, **env):
    run_env = dict(os.environ)
    run_env.update(docker.env)
    run_env.update(env)
    proc = subprocess.run(
        ["python3", str(BUILDER_PY), *args],
        text=True, capture_output=True, timeout=120, env=run_env,
    )
    if expect is not None:
        assert proc.returncode == expect, (
            f"expected exit {expect}, got {proc.returncode}\n"
            f"stdout: {proc.stdout}\nstderr: {proc.stderr}"
        )
    return proc


# ══ The checked-in pin ═════════════════════════════════════════

def test_the_pin_fixes_the_qualified_builder_identity():
    """The exact builder the D3.6.1 Appliance image was qualified with."""
    doc = json.loads(PIN.read_text())
    assert doc["schema"] == SCHEMA
    identity = doc["identity"]
    assert identity["architecture"] == "amd64"
    assert identity["os"] == "linux"
    assert identity["config_digest"] == PINNED_CONFIG
    assert identity["diff_ids"] == PINNED_DIFF_IDS


def test_the_pin_keeps_unstable_addressing_out_of_the_identity():
    """Identity is config digest plus ordered diff_ids. Nothing else.

    The index digest, the tag and the archive hash are all recorded — they
    are useful evidence — but each can change while the builder does not, so
    none of them may sit in the block the gate compares against."""
    doc = json.loads(PIN.read_text())
    assert set(doc["identity"]) == {"architecture", "os", "config_digest", "diff_ids"}

    evidence = doc["evidence"]
    assert evidence["historical_tag"] == DEFAULT_TAG
    # Non-vacuity: the index digest really is a different value from the
    # config digest, so a test that confused the two would notice.
    assert evidence["observed_index_digest"].startswith("sha256:")
    assert evidence["observed_index_digest"] != doc["identity"]["config_digest"]


def test_the_pin_is_the_only_identity_authority_in_the_tree():
    """One pin file. A second copy of these digests would be a second answer."""
    hits = subprocess.run(
        ["grep", "-rl", PINNED_CONFIG.split(":")[1], str(APPLIANCE)],
        text=True, capture_output=True,
    ).stdout.split()
    assert [Path(h).name for h in hits] == ["appliance-builder.pin.json"]


# ══ Accepting exactly the pinned builder ═══════════════════════

def test_the_pinned_builder_is_accepted_and_yields_its_immutable_handle(docker: Docker):
    image_id = docker.stage()
    proc = _builder("verify", docker=docker, expect=0)

    # stdout is the runtime handle and nothing else — callers capture it in a
    # command substitution and hand it straight to `docker run`.
    assert proc.stdout.strip() == image_id
    # And the handle is NOT the tag: verifying one object and then executing
    # whatever the mutable tag points to by then would reopen the window the
    # verification just closed.
    assert DEFAULT_TAG not in proc.stdout


def test_identity_is_measured_from_the_config_blob_not_from_docker_inspect(docker: Docker):
    """The gate reads the image's own config bytes.

    The fake's `image inspect` returns an index digest and nothing else — no
    architecture, no diff_ids. If the gate were trusting that projection it
    could not produce these fields at all."""
    docker.stage()
    observed = json.loads(_builder("identity", docker=docker, expect=0).stdout)
    assert observed == {
        "architecture": "amd64",
        "os": "linux",
        "config_digest": _config_digest(),
        "diff_ids": SYNTH_DIFF_IDS,
    }


# ══ Refusing every way of being a different builder ════════════

def test_an_absent_builder_is_refused(docker: Docker):
    docker.stage(absent=True)
    proc = _builder("verify", docker=docker, expect=1)
    assert "not present locally" in proc.stderr
    # Actionable: the operator is told the one command that fixes this, and
    # it is not a build.
    assert "acquire-appliance-builder.sh" in proc.stderr


def test_a_wrong_config_digest_is_refused(docker: Docker):
    """Same architecture, same ordered diff_ids — a different environment.

    Entrypoint, env and everything else about how the builder RUNS live in
    the config blob, so an image can agree about its layers and still be a
    different builder. This is why diff_ids alone are not the identity."""
    docker.stage(entrypoint=["/bin/sh"])
    proc = _builder("verify", docker=docker, expect=1)
    assert "not the pinned builder" in proc.stderr
    assert "config_digest" in proc.stderr
    # The disagreement is ONLY the config digest: the layers still match.
    assert "diff_ids" not in proc.stderr
    assert "architecture" not in proc.stderr


def test_a_wrong_diff_id_is_refused(docker: Docker):
    docker.stage(diff_ids=[SYNTH_DIFF_IDS[0], "sha256:" + "0" * 64])
    proc = _builder("verify", docker=docker, expect=1)
    assert "diff_ids" in proc.stderr


def test_reordered_diff_ids_are_refused(docker: Docker):
    """Layer order is identity. The same layers stacked the other way up are
    a different filesystem."""
    docker.stage(diff_ids=list(reversed(SYNTH_DIFF_IDS)))
    proc = _builder("verify", docker=docker, expect=1)
    assert "diff_ids" in proc.stderr


def test_a_wrong_architecture_is_refused(docker: Docker):
    docker.stage(architecture="arm64")
    proc = _builder("verify", docker=docker, expect=1)
    assert "architecture" in proc.stderr
    assert "arm64" in proc.stderr


def test_a_wrong_os_is_refused(docker: Docker):
    docker.stage(os_="windows")
    proc = _builder("verify", docker=docker, expect=1)
    assert "os:" in proc.stderr
    assert "windows" in proc.stderr


def test_the_mutable_tag_pointing_at_foreign_content_is_refused(docker: Docker):
    """The tag names a candidate; it never certifies one.

    Anyone with a Docker socket can retag anything to
    nodegarden/appliance-builder:1. The gate has to notice — and report every
    wrong field, not just the first, so a drifted toolchain takes one run to
    diagnose rather than four."""
    docker.stage(architecture="arm64", os_="windows", diff_ids=["sha256:" + "b" * 64])
    proc = _builder("verify", docker=docker, expect=1)
    for field in ("architecture", "os:", "config_digest", "diff_ids"):
        assert field in proc.stderr, f"{field} was not reported"


def test_a_config_blob_that_does_not_hash_to_its_digest_is_refused(docker: Docker):
    """What makes this a verification rather than a reading.

    A daemon can file anything under a digest-named path. It cannot make the
    bytes hash to a digest they do not hash to."""
    docker.write_pin()
    tar = docker.images / "corrupt.tar"
    _write_image(tar, corrupt=True)
    docker.add(DEFAULT_TAG, tar)
    proc = _builder("verify", docker=docker, expect=1)
    assert "does not hash to its own digest" in proc.stderr


@pytest.mark.parametrize(
    "kwargs",
    [
        {"absent": True},
        {"architecture": "arm64"},
        {"os_": "windows"},
        {"diff_ids": ["sha256:" + "c" * 64]},
        {"entrypoint": ["/bin/sh"]},
    ],
    ids=["absent", "arch", "os", "diff_ids", "config"],
)
def test_no_refusal_path_builds_or_pulls_a_builder(docker: Docker, kwargs):
    """The rule holds hardest exactly where it is most tempting to break it.

    A gate that repaired a wrong toolchain by building a new one would turn
    "this is not the qualified builder" into "it is now, for a given value of
    now" — the precise failure this boundary exists to prevent."""
    docker.stage(**kwargs)
    _builder("verify", docker=docker, expect=1)
    assert "build" not in docker.verbs()
    assert "pull" not in docker.verbs()


# ══ The runtime handle ═════════════════════════════════════════

def test_the_gate_never_re_resolves_the_tag_after_verifying(docker: Docker):
    """One resolution, then everything speaks about that object.

    The tag is resolved exactly once; the saves that measure the image are
    addressed by the resulting immutable handle, never by the tag again."""
    image_id = docker.stage()
    _builder("verify", docker=docker, expect=0)

    saves = [ln for ln in docker.log if ln.startswith("save")]
    assert saves, "the config blob is read via docker save"
    for line in saves:
        assert image_id in line, f"a save re-resolved the tag: {line}"
        assert DEFAULT_TAG not in line

    inspects = [ln for ln in docker.log if ln.startswith("image inspect")]
    assert len(inspects) == 1, f"the tag is resolved once, not {len(inspects)} times"


# ══ The four entry points ══════════════════════════════════════

# Every production script that dispatches work into the privileged runner.
ENTRY_POINTS = {
    "build-appliance-image.sh": ["--output-dir={out}"],
    "qualify-appliance-image.sh": ["{artifact}"],
    "acquire-appliance-dependencies.sh": [],
    "deps/prove-offline-install.sh": [],
}


# The entry points that drive an ARM64 chroot, and therefore pass D3.6.2B's
# emulation gate on the way to their `docker run`. Derived from the source
# rather than listed, so an entry point that later acquires the gate is
# covered without anyone remembering to add it here.
#
# qualify-appliance-image.sh is the one that does not: it inspects a finished
# artifact on the host's own architecture and emulates nothing.
ARM64_ENTRY_POINTS = sorted(
    name for name in ENTRY_POINTS
    if "appliance_binfmt_prepare_runner_args" in (APPLIANCE / name).read_text()
)


def dispatch_runs(docker: Docker) -> list[str]:
    """The `docker run` lines that are a DISPATCH, not the host preflight.

    D3.6.2C runs one pass-owned probe container before dispatching, in the
    same verified builder. It is a `docker run` like the dispatch is, and the
    consumption rule below is a claim about the dispatch, so the two are
    distinguished by the only thing that separates them: the probe runs
    host-probe.sh."""
    return [ln for ln in docker.log
            if ln.startswith("run ") and "host-probe.sh" not in ln]


def _dispatch(
    name: str, docker: Docker, tmp_path: Path, *, host: BinfmtHost | None = None,
) -> subprocess.CompletedProcess:
    """Drive a real entry point as far as its `docker run`, with a fake Docker.

    And with a fake ARM64 substrate. Three of these entry points check
    D3.6.2B's emulation gate between verifying the builder and dispatching to
    it, so reaching the `docker run` at all requires a host that satisfies it.
    Supplying one is part of what it means to drive the entry point to its
    dispatch — not a per-test choice — so it is a default rather than an
    argument, and `host` exists only for the tests that need to perturb it.

    Crucially the substrate is SUPPLIED, never borrowed from the machine.
    Reading the real /proc/sys/fs/binfmt_misc made these tests pass on a
    laptop where setup-builder-host.sh had been run since the last reboot,
    and fail on every clean runner — a result about the developer's machine
    wearing the name of a result about the code. The two tests below hold the
    ambient host irrelevant in both directions."""
    out = tmp_path / "out"
    out.mkdir(exist_ok=True)
    artifact = tmp_path / "d3.6-rpi4-arm64.img.xz"
    artifact.write_bytes(b"not a real image; dispatch happens before it is read")

    args = [a.format(out=out, artifact=artifact) for a in ENTRY_POINTS[name]]
    env = dict(os.environ)
    env.update(docker.env)
    env.update((host or prepared_host(tmp_path / "binfmt-host")).env)
    env["NODEGARDEN_APPLIANCE_DIR"] = str(tmp_path / "appliance")
    return subprocess.run(
        [str(APPLIANCE / name), *args],
        text=True, capture_output=True, timeout=180, env=env, cwd=str(REPO_ROOT),
    )


@pytest.mark.parametrize("name", sorted(ENTRY_POINTS))
def test_every_entry_point_runs_the_verified_handle_with_pull_never(
    name: str, docker: Docker, tmp_path: Path
):
    """The consumption rule, proved against each production dispatch path."""
    image_id = docker.stage()
    proc = _dispatch(name, docker, tmp_path)
    assert proc.returncode == 0, f"{name} failed to dispatch:\n{proc.stderr}"

    runs = dispatch_runs(docker)
    assert len(runs) == 1, f"{name} dispatched {len(runs)} times"
    run = runs[0]

    # --pull=never, so Docker cannot silently contact a registry even if the
    # reference it were handed had somehow gone wrong.
    assert "--pull=never" in run, f"{name} dispatched without --pull=never: {run}"
    # The exact verified object, addressed immutably.
    assert image_id in run, f"{name} did not run the verified handle: {run}"
    assert DEFAULT_TAG not in run, f"{name} ran the mutable tag: {run}"


@pytest.mark.parametrize("name", sorted(ENTRY_POINTS))
def test_no_entry_point_builds_or_pulls_its_toolchain(
    name: str, docker: Docker, tmp_path: Path
):
    docker.stage()
    _dispatch(name, docker, tmp_path)
    assert "build" not in docker.verbs(), f"{name} built its own runner"
    assert "pull" not in docker.verbs(), f"{name} pulled its own runner"


@pytest.mark.parametrize("name", sorted(ENTRY_POINTS))
def test_a_missing_builder_stops_every_entry_point_before_it_runs_anything(
    name: str, docker: Docker, tmp_path: Path
):
    """Fail closed: no auto-build, no auto-pull, no warn-and-continue."""
    docker.stage(absent=True)
    proc = _dispatch(name, docker, tmp_path)
    assert proc.returncode != 0, f"{name} continued without a builder"
    assert "run" not in docker.verbs(), f"{name} started a container anyway"
    assert "build" not in docker.verbs()
    assert "pull" not in docker.verbs()
    assert "acquire-appliance-builder.sh" in proc.stderr


@pytest.mark.parametrize("name", sorted(ENTRY_POINTS))
def test_a_wrong_builder_stops_every_entry_point_before_it_runs_anything(
    name: str, docker: Docker, tmp_path: Path
):
    docker.stage(architecture="arm64")
    proc = _dispatch(name, docker, tmp_path)
    assert proc.returncode != 0, f"{name} continued with a wrong builder"
    assert "run" not in docker.verbs(), f"{name} started a container anyway"
    # The operator is shown both halves of the disagreement.
    assert "expected" in proc.stderr and "actual" in proc.stderr


# ══ The harness supplies its substrate, and it is load-bearing ═

def test_the_dispatch_harness_does_not_consult_the_ambient_host(
    docker: Docker, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """A dispatch test must not be answering a question about this machine.

    It used to. The gate these entry points cross reads the host's binfmt
    table, its setup record and its boot id, so with nothing injected the
    result depended on whether the developer had run setup-builder-host.sh
    since the last reboot — green on a prepared laptop, red on every clean
    runner, and in neither case a statement about the dispatch code.

    Here the ambient environment is pointed at exactly what a fresh runner
    has: an empty binfmt directory, an empty toolchain store, a foreign boot
    id. The dispatch must still arrive, because the harness supplies its own.
    """
    ambient = tmp_path / "ambient"
    (ambient / "binfmt_misc").mkdir(parents=True)
    (ambient / "toolchain").mkdir()
    (ambient / "boot_id").write_text("ffffffff-ffff-ffff-ffff-ffffffffffff\n")
    monkeypatch.setenv("APPLIANCE_BINFMT_DIR", str(ambient / "binfmt_misc"))
    monkeypatch.setenv("NG_APPLIANCE_TOOLCHAIN_DIR", str(ambient / "toolchain"))
    monkeypatch.setenv("NG_APPLIANCE_BOOT_ID_FILE", str(ambient / "boot_id"))

    image_id = docker.stage()
    proc = _dispatch(ARM64_ENTRY_POINTS[0], docker, tmp_path)

    assert proc.returncode == 0, f"the ambient host leaked in:\n{proc.stderr}"
    runs = dispatch_runs(docker)
    assert len(runs) == 1 and image_id in runs[0]


@pytest.mark.parametrize("name", ARM64_ENTRY_POINTS)
def test_an_unprepared_host_stops_every_emulating_entry_point(
    name: str, docker: Docker, tmp_path: Path
):
    """Non-vacuity for the fixture, and the line it must never cross.

    The synthetic substrate exists to let a dispatch test reach the dispatch,
    not to make the gate optional. Remove the handler from it and production
    refuses, before any container starts — the same refusal a clean CI runner
    gets, which is the behaviour this whole pass was careful not to weaken in
    order to make CI green.

    One case, deliberately. test_appliance_binfmt_host.py drives the other
    nine — disabled, wrong magic, wrong mask, flags without F, missing
    record, malformed record, stale boot, wrong emulator, wrong object — and
    re-proving them here would only mean two places to update when the gate's
    wording changes."""
    host = prepared_host(tmp_path / "binfmt-host")
    host.no_handler()
    docker.stage()

    proc = _dispatch(name, docker, tmp_path, host=host)
    assert proc.returncode != 0, f"{name} built through an unprepared host"
    assert "run" not in docker.verbs(), f"{name} started a container anyway"
    assert "build" not in docker.verbs() and "pull" not in docker.verbs()
    # And it names the one explicit operator command that fixes it.
    assert "setup-builder-host.sh" in proc.stderr


def test_the_emulating_entry_points_are_the_ones_this_harness_prepares_for():
    """The three that went red on GitHub, named once so the scope is checkable.

    If a fourth entry point starts driving an ARM64 chroot, it joins this
    list and the two tests above start covering it; if one stops, the drop
    has to be deliberate."""
    assert ARM64_ENTRY_POINTS == [
        "acquire-appliance-dependencies.sh",
        "build-appliance-image.sh",
        "deps/prove-offline-install.sh",
    ]


# ══ The static guard against reintroduction ════════════════════

# Acquiring a toolchain, and reconstructing one, are different acts from
# USING one, and both are explicit operator commands that are allowed to be
# explicit about what they do. Nothing else may.
#
# D3.6.2A2 adds the second of these. reconstruct-appliance-builder.sh is the
# one place in the tree where `docker build` is legitimate, because building a
# candidate builder from frozen provenance is the whole of what it does — and
# test_appliance_builder_reconstruction.py holds it to that, including that no
# transformation path can reach it.
OPERATOR_COMMANDS = frozenset({ACQUIRE_BUILDER.name, RECONSTRUCT_BUILDER.name})


def _transformation_scripts() -> list[Path]:
    return sorted(p for p in APPLIANCE.rglob("*.sh") if p.name not in OPERATOR_COMMANDS)


def _uncommented(script: Path) -> str:
    """A script's code with whole-line comments dropped.

    These scripts explain at length why they no longer build their runner.
    That explanation is not a use of `docker build`."""
    return "\n".join(
        line for line in script.read_text().splitlines()
        if not line.lstrip().startswith("#")
    )


# Written as a pattern rather than a literal so that `docker buildx build`
# and `docker --context remote build` are caught by the same rule. The
# non-greedy token run is what lets an option with a separate value through
# without letting an unrelated word ending in "build" match.
#
# The separator is horizontal whitespace or a line continuation, NEVER a bare
# newline: a `\s+` here reaches across the whole file and cheerfully matches
# a `docker run` on one line against the word "build" forty lines later.
_SEP = r"(?:[ \t]|\\\n)+"
_ARG = r"[^\s;|&]+"
RUNNER_CONSTRUCTION = re.compile(rf"docker{_SEP}(?:{_ARG}{_SEP})*?build\b")
_PULL = rf"docker{_SEP}(?:{_ARG}{_SEP})*?pull\b"

# A toolchain fetch, specifically. `docker pull` in general is legitimate —
# payload/build-payload.sh fetches the product images it stages, which is a
# different boundary and D3.3's business, not this one's.
TOOLCHAIN_FETCH = re.compile(rf"{_PULL}[^\n]*appliance-builder")


def test_no_appliance_transformation_script_constructs_its_toolchain():
    """The invariant, stated once: normal image transformation must never
    construct the thing that performs it."""
    for script in _transformation_scripts():
        text = _uncommented(script)
        rel = script.relative_to(REPO_ROOT)
        assert not RUNNER_CONSTRUCTION.search(text), f"{rel} builds its own runner"


def test_no_script_anywhere_fetches_the_builder_from_a_registry():
    """Not even the acquisition command. The builder is restored from a
    preserved local object; it has never been published anywhere to pull."""
    for script in sorted(APPLIANCE.rglob("*.sh")):
        text = _uncommented(script)
        assert not TOOLCHAIN_FETCH.search(text), \
            f"{script.relative_to(REPO_ROOT)} pulls the builder"


def test_no_dispatch_path_pulls_anything_at_all():
    """The four entry points touch no registry on the way to the runner.

    Scoped to the dispatch paths and the gate rather than the whole tree,
    because a blanket ban would forbid the payload tooling from fetching the
    product images it exists to stage."""
    for name in [*ENTRY_POINTS, "builder/lib.sh"]:
        text = _uncommented(APPLIANCE / name)
        assert not re.search(_PULL, text), f"{name} pulls from a registry"


def test_the_scan_covers_every_script_that_dispatches_to_the_runner():
    """Non-vacuity. A guard that does not reach the dispatch paths guards
    nothing — and those paths are exactly where the four `docker build`
    calls used to live."""
    scanned = {p.relative_to(APPLIANCE).as_posix() for p in _transformation_scripts()}
    assert set(ENTRY_POINTS) <= scanned, f"missing: {set(ENTRY_POINTS) - scanned}"


def test_the_guard_fires_if_a_runner_build_is_ever_reintroduced(tmp_path: Path):
    """The guard is only worth having if it would actually catch a regression."""
    for line in (
        '  docker build --quiet -t "$RUNNER_IMAGE" "${SCRIPT_DIR}/runner"',
        "docker buildx build -t nodegarden/appliance-builder:1 .",
        'docker --context remote build -t x "${SCRIPT_DIR}/runner"',
    ):
        assert RUNNER_CONSTRUCTION.search(line), f"guard would miss: {line}"
    for line in (
        "  docker pull nodegarden/appliance-builder:1",
        "docker --platform linux/amd64 pull nodegarden/appliance-builder:1",
    ):
        assert TOOLCHAIN_FETCH.search(line), f"guard would miss: {line}"
    # And a line continuation is still one command.
    assert RUNNER_CONSTRUCTION.search('docker \\\n  build -t x .')


def test_the_guard_still_permits_the_operations_this_pass_relies_on():
    """Precision. The rule is about implicit construction during a build, not
    about forbidding the word 'docker' — and a future D3.6.2A2
    reconstruction command must remain expressible."""
    for line in (
        "docker save nodegarden/appliance-builder:1",
        "docker load -i builder.oci.tar",
        'docker run --pull=never "$handle"',
        'docker image inspect --format "{{.Id}}" "$ref"',
        "docker buildx imagetools inspect ghcr.io/x/y",
    ):
        assert not RUNNER_CONSTRUCTION.search(line), f"guard over-reaches: {line}"
        assert not TOOLCHAIN_FETCH.search(line), f"guard over-reaches: {line}"
    # The payload's own registry fetches are a different boundary entirely.
    assert not TOOLCHAIN_FETCH.search('docker pull -q "$DIND_IMAGE"')
    # And two unrelated commands on two lines are two commands. stages.sh
    # runs tonistiigi/binfmt and, much later, mentions build evidence; a
    # pattern whose separator crossed newlines called that a runner build.
    assert not RUNNER_CONSTRUCTION.search(
        'docker run --privileged --rm tonistiigi/binfmt --install arm64\n'
        'app_ok "Build evidence: ${ev}"\n'
    )
    # And the acquisition script is deliberately outside the construction scan.
    assert ACQUIRE_BUILDER.exists()
    assert ACQUIRE_BUILDER not in _transformation_scripts()


def test_the_acquisition_command_does_not_build_a_builder_either():
    """It is excluded from the scan because it is allowed to LOAD one, not
    because it is allowed to make one."""
    text = _uncommented(ACQUIRE_BUILDER)
    assert not RUNNER_CONSTRUCTION.search(text)
    assert not TOOLCHAIN_FETCH.search(text)


def test_no_entry_point_still_names_the_mutable_tag_as_a_run_target():
    """The four `RUNNER_IMAGE="nodegarden/appliance-builder:1"` assignments
    are gone. The tag survives only as the reference the gate LOOKS UP."""
    for name in ENTRY_POINTS:
        text = _uncommented(APPLIANCE / name)
        assert "RUNNER_IMAGE" not in text, f"{name} still carries RUNNER_IMAGE"
        assert DEFAULT_TAG not in text, f"{name} still hardcodes the builder tag"


# ══ Preservation and restore ═══════════════════════════════════

def test_the_preserved_object_is_addressed_by_config_digest(docker: Docker):
    path = Path(_builder("store-path", docker=docker, expect=0).stdout.strip())
    assert PINNED_CONFIG.replace(":", "-") in path.parts
    assert "toolchain" in path.parts
    # Outside Git, always: a 149 MB container image is not source.
    assert REPO_ROOT not in path.parents


def test_a_preserved_archive_verifies_without_docker_at_all(docker: Docker, tmp_path: Path):
    """A preserved object proves its own identity from its own bytes.

    That matters precisely when Docker is the thing that is broken, which is
    the situation a restore exists for. Here the archive is measured, and
    refused for being the wrong builder, with no Docker on PATH at all."""
    archive = tmp_path / "builder.oci.tar"
    _write_image(archive)
    proc = _builder(
        "verify-archive", str(archive), docker=docker, expect=1,
        NG_APPLIANCE_DOCKER="/nonexistent/docker",
    )
    assert "not the pinned builder" in proc.stderr
    assert docker.verbs() == [], "verify-archive consulted Docker"


def test_restore_refuses_a_mismatched_archive_before_loading_it(docker: Docker, tmp_path: Path):
    """Order matters. Refusing after the import would already have polluted
    the image store this gate exists to protect."""
    docker.write_pin()
    archive = tmp_path / "wrong.oci.tar"
    _write_image(archive, architecture="arm64")
    proc = _builder("load", str(archive), docker=docker, expect=1)
    assert "not the pinned builder" in proc.stderr
    assert "load" not in docker.verbs(), "a rejected archive was loaded anyway"


def test_restore_re_verifies_the_image_after_loading_it(docker: Docker, tmp_path: Path):
    """`docker load` is trusted to move bytes, not to have been handed the
    right ones. The check after the load is what closes that."""
    docker.write_pin()
    archive = tmp_path / "pinned.oci.tar"
    _write_image(archive)

    proc = _builder("load", str(archive), docker=docker, expect=0)
    assert "re-verified" in proc.stderr

    verbs = docker.verbs()
    assert "load" in verbs
    # The post-load check is a real re-measurement of what landed, not a
    # restatement of what the archive claimed: the image store is inspected
    # and its config blob re-read only AFTER the load.
    assert verbs.index("load") < verbs.index("image")
    assert verbs.index("load") < verbs.index("save")
    assert "build" not in verbs and "pull" not in verbs


def test_restore_reports_a_missing_archive_without_offering_to_build_one(
    docker: Docker, tmp_path: Path
):
    docker.write_pin()
    proc = _builder("load", str(tmp_path / "absent.tar"), docker=docker, expect=1)
    assert "No preserved builder archive" in proc.stderr
    assert "never rebuilt" in proc.stderr
    assert docker.verbs() == []


# ══ The real object ════════════════════════════════════════════

def _real_builder_present() -> bool:
    try:
        return subprocess.run(
            ["docker", "image", "inspect", DEFAULT_TAG],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30,
        ).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


@pytest.mark.skipif(
    not _real_builder_present(),
    reason="the qualified builder is not in this machine's Docker image store",
)
def test_the_real_qualified_builder_satisfies_the_checked_in_pin():
    """The one thing no fake can establish.

    Every other test in this file proves the gate has the right SHAPE. This
    one proves the object it is actually pointed at is still the builder the
    D3.6.1 Appliance image was qualified with — measured, not asserted, from
    the real image's own config blob."""
    proc = subprocess.run(
        ["python3", str(BUILDER_PY), "verify"],
        text=True, capture_output=True, timeout=300,
    )
    assert proc.returncode == 0, f"the local builder drifted:\n{proc.stderr}"
    assert PINNED_CONFIG in proc.stderr
    # The emitted handle is a runtime address, and deliberately NOT the
    # config digest: those are different things and the gate keeps them apart.
    handle = proc.stdout.strip()
    assert handle.startswith("sha256:")
    assert handle != PINNED_CONFIG
