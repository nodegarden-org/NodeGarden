"""The payload tooling's own resource hygiene.

Both scripts that assemble a payload promise, in their headers, never to touch
the developer's own Docker state. That promise has a second half people forget:
the disposable dind daemons they start declare VOLUME /var/lib/docker, so each
one gets an ANONYMOUS volume holding every layer it loads — several hundred
megabytes for a NodeGarden payload. `docker rm -f` deletes the container and
leaves that volume behind. Run them a few dozen times and the developer's
Docker fills with dangling volumes that nothing names and nobody expects.

Covered here:

  prove-offline-load.sh   two disposable daemons, one per storage driver
  build-payload.sh        one disposable acquisition daemon, plus the
                          throwaway workspace it assembles the payload in

These tests hold both to the whole promise: what they create, they remove —
and nothing else. A build that fails or is interrupted is exactly when a leak
goes unnoticed, so those paths are tested as carefully as the happy one.

They are behavioural rather than textual. A test that greps for "-v" passes
for a script that spells the flag and never reaches the line. Instead a fake
`docker` on PATH models the part of Docker's lifecycle that matters here —
containers own anonymous volumes, and `rm` releases them only when asked with
-v — and the tests then assert on the volume set the proof leaves behind.
The fake also refuses to remove a volume it was not asked about, so a proof
that reached for a prune would fail these tests rather than pass them.

No real Docker daemon is involved. The real-daemon proof is a deliberate act
(scripts/appliance/payload/prove-offline-load.sh) and is not run here.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import signal
import subprocess
import tarfile
import textwrap
import time
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parents[2]
PROOF = REPO_ROOT / "scripts" / "appliance" / "payload" / "prove-offline-load.sh"

IMAGES = ("hub", "frontend", "influxdb", "mosquitto")
COMPOSE_REFS = {
    "hub": "ghcr.io/nodegarden-org/hub:0.1.0-alpha.2",
    "frontend": "ghcr.io/nodegarden-org/frontend:0.1.0-alpha.2",
    "influxdb": "influxdb:1.8.10",
    "mosquitto": "eclipse-mosquitto:2.0.20",
}

# A fake Docker, in the only detail this file is about: a container may own an
# anonymous volume, and `docker rm` releases it only when given -v. Every call
# is logged, so a test can also assert what was NOT called.
FAKE_DOCKER = r"""#!/usr/bin/env bash
S="$FAKE_DOCKER_STATE"
mkdir -p "$S/containers" "$S/volumes"
printf '%s\n' "$*" >> "$S/calls"

die() { echo "fake-docker: $*" >&2; exit 1; }

cmd="${1:-}"; shift || true
case "$cmd" in
  info)    exit 0 ;;
  pull)    exit 0 ;;
  version) echo "fake"; exit 0 ;;

  image)
    case "${1:-}" in
      prune)   die "BROAD CLEANUP: 'docker image prune' is forbidden" ;;
      inspect) exit 0 ;;                  # the dind image is "present"
      *)       exit 0 ;;
    esac ;;

  volume)
    sub="${1:-}"; shift || true
    case "$sub" in
      ls)      ls -1 "$S/volumes" 2>/dev/null; exit 0 ;;
      create)  name="${1:?}"; : > "$S/volumes/$name"; echo "$name"; exit 0 ;;
      inspect) [ -f "$S/volumes/${1:?}" ] || exit 1; exit 0 ;;
      rm)      # Only ever legitimate for a volume the caller names.
               for v in "$@"; do rm -f "$S/volumes/$v"; done; exit 0 ;;
      prune)   die "BROAD CLEANUP: 'docker volume prune' is forbidden" ;;
    esac ;;

  network) case "${1:-}" in
             prune) die "BROAD CLEANUP: 'docker network prune' is forbidden" ;;
           esac; exit 0 ;;
  builder) case "${1:-}" in
             prune) die "BROAD CLEANUP: 'docker builder prune' is forbidden" ;;
           esac; exit 0 ;;
  system)  die "BROAD CLEANUP: 'docker system $*' is forbidden" ;;

  run)
    name=""; driver="overlayfs"; rm_on_exit=0; args=("$@")
    for ((i=0; i<${#args[@]}; i++)); do
      case "${args[$i]}" in
        --name) name="${args[$((i+1))]}" ;;
        --storage-driver) driver="${args[$((i+1))]}" ;;
        --rm) rm_on_exit=1 ;;
      esac
    done
    # A --rm helper container, as build-payload uses to take ownership of a
    # freshly saved archive. Docker takes it, and its anonymous volume, away
    # when it exits: it can never be the leak these tests are about.
    if [ -z "$name" ] && [ "$rm_on_exit" -eq 1 ]; then exit 0; fi
    [ -n "$name" ] || die "run without --name"
    if [ -n "${FAKE_RUN_FAIL:-}" ] && [[ "$name" == *"$FAKE_RUN_FAIL"* ]]; then exit 1; fi
    mkdir -p "$S/containers/$name"
    # dind declares VOLUME /var/lib/docker: an anonymous volume is created.
    vol="anon$(head -c 16 /dev/urandom | od -An -tx1 | tr -d ' \n')"
    : > "$S/volumes/$vol"
    printf '%s' "$vol"    > "$S/containers/$name/volume"
    printf '%s' "$driver" > "$S/containers/$name/driver"
    printf '0'            > "$S/containers/$name/du"
    # An indelible record that this container and this volume once existed,
    # so a test can prove cleanup had something real to do.
    printf '%s %s\n' "$name" "$vol" >> "$S/created"
    # Created, and reported as a failure anyway: a daemon that starts and
    # immediately dies leaves exactly this behind — a container record, an
    # anonymous volume, and a non-zero `docker run`.
    if [ -n "${FAKE_RUN_CREATE_THEN_FAIL:-}" ] \
       && [[ "$name" == *"$FAKE_RUN_CREATE_THEN_FAIL"* ]]; then exit 1; fi
    echo "$name"; exit 0 ;;

  rm)
    force=0; withvol=0; names=()
    for a in "$@"; do
      case "$a" in
        -f|--force)   force=1 ;;
        -v|--volumes) withvol=1 ;;
        -fv|-vf)      force=1; withvol=1 ;;
        -*)           ;;
        *)            names+=("$a") ;;
      esac
    done
    rc=0
    for n in "${names[@]}"; do
      if [ ! -d "$S/containers/$n" ]; then rc=1; continue; fi
      if [ "$withvol" -eq 1 ]; then
        v="$(cat "$S/containers/$n/volume" 2>/dev/null || true)"
        [ -n "$v" ] && rm -f "$S/volumes/$v"
      fi
      rm -rf "$S/containers/$n"
    done
    exit $rc ;;

  exec)
    name="${1:?}"; shift
    [ -d "$S/containers/$name" ] || die "no such container: $name"
    if [ "${1:-}" = "docker" ]; then
      shift; sub="${1:-}"; shift || true
      case "$sub" in
        info)
          for a in "$@"; do
            [ "$a" = "--format" ] && { cat "$S/containers/$name/driver"; exit 0; }
          done
          exit 0 ;;
        pull) exit 0 ;;
        tag)  exit 0 ;;
        load)
          archive=""
          for ((i=1; i<=$#; i++)); do
            [ "${!i}" = "-i" ] && { j=$((i+1)); archive="${!j}"; }
          done
          if [ -n "${FAKE_BLOCK_ON_LOAD:-}" ]; then sleep 25; fi
          if [ -n "${FAKE_LOAD_FAIL:-}" ] && [[ "$archive" == *"$FAKE_LOAD_FAIL"* ]]; then
            exit 1
          fi
          exit 0 ;;
        save)
          # The acquisition daemon writes the archive into the bind-mounted
          # /out. The fake stages a prepared one into the same directory on
          # the host, so everything downstream reads a real OCI layout.
          out=""
          for ((i=1; i<=$#; i++)); do
            [ "${!i}" = "-o" ] && { j=$((i+1)); out="${!j}"; }
          done
          if [ -n "${FAKE_BLOCK_ON_SAVE:-}" ]; then sleep 25; fi
          if [ -n "${FAKE_SAVE_FAIL:-}" ]; then exit 1; fi
          [ -n "${FAKE_SAVE_DIR:-}" ] || die "save with no FAKE_SAVE_DIR"
          cp "$FAKE_SAVE_SRC" "${FAKE_SAVE_DIR}/$(basename "$out")" \
            || die "could not stage the archive"
          exit 0 ;;
        image)
          case "${1:-}" in
            inspect)
              for a in "$@"; do
                case "$a" in
                  *'{{.Id}}'*)           printf '%s\n' "${FAKE_MANIFEST_DIGEST:-}"; exit 0 ;;
                  *'{{.Architecture}}'*) echo "arm64/linux"; exit 0 ;;
                esac
              done
              echo "arm64/linux"; exit 0 ;;
            ls)      # What a loaded oci-layout is called, when a test says.
                     if [ -n "${FAKE_IMAGE_LS:-}" ]; then echo "$FAKE_IMAGE_LS"; exit 0; fi
                     for n in HUB FRONTEND INFLUX MOSQ; do echo "$n"; done; exit 0 ;;
          esac ;;
        ps) exit 0 ;;                      # nothing was started
      esac
      exit 0
    fi
    if [ "${1:-}" = "sh" ]; then
      script="$3"
      case "$script" in
        *getent*) exit 1 ;;                # no registry is reachable
        *du\ -sb*)
          n="$(cat "$S/containers/$name/du")"
          d="$(cat "$S/containers/$name/driver")"
          if [ "$n" = "0" ]; then printf '1' > "$S/containers/$name/du"; echo 1000000
          elif [ "$d" = "overlay2" ]; then echo 3600000
          else echo 2000000; fi
          exit 0 ;;
      esac
      exit 0
    fi
    exit 0 ;;
esac
exit 0
"""


def _manifest(payload: Path) -> str:
    lines = [
        "SCHEMA=nodegarden-appliance-payload/1",
        "STAGE=D3.3",
        "CANDIDATE_ID=d3.3-test",
        f"IMAGES={' '.join(IMAGES)}",
    ]
    for name in IMAGES:
        up = name.upper()
        lines += [
            f"IMAGE_{up}_COMPOSE_REF={COMPOSE_REFS[name]}",
            f"IMAGE_{up}_ARCHIVE=images/{name}-linux-arm64.tar",
            f"IMAGE_{up}_PLATFORM=linux/arm64",
        ]
    return "\n".join(lines) + "\n"


@pytest.fixture
def env(tmp_path: Path):
    """A payload directory, a fake docker on PATH, and the state it records."""
    payload = tmp_path / "payload"
    (payload / "images").mkdir(parents=True)
    for name in IMAGES:
        (payload / "images" / f"{name}-linux-arm64.tar").write_bytes(b"archive")
    (payload / "APPLIANCE_PAYLOAD").write_text(_manifest(payload))

    bindir = tmp_path / "bin"
    bindir.mkdir()
    docker = bindir / "docker"
    docker.write_text(FAKE_DOCKER)
    docker.chmod(0o755)

    state = tmp_path / "state"
    (state / "volumes").mkdir(parents=True)
    (state / "containers").mkdir(parents=True)

    environ = dict(os.environ)
    environ["PATH"] = f"{bindir}:{environ['PATH']}"
    environ["FAKE_DOCKER_STATE"] = str(state)

    return {"payload": payload, "state": state, "environ": environ}


def _volumes(state: Path) -> set[str]:
    return {p.name for p in (state / "volumes").iterdir()}


def _containers(state: Path) -> set[str]:
    return {p.name for p in (state / "containers").iterdir()}


def _sentinel(state: Path, name: str = "developers-own-data") -> str:
    """A volume the tooling did not create and must never remove."""
    (state / "volumes" / name).write_text("")
    return name


def _created(state: Path) -> dict[str, str]:
    """Every container the fake ever created, and the volume it owned.

    Written at creation time and never erased, so a test can prove cleanup
    had something real to release rather than passing vacuously.
    """
    record = state / "created"
    if not record.exists():
        return {}
    return dict(line.split() for line in record.read_text().splitlines() if line)


def _wait_for_owned_daemon(state: Path, before: set[str], timeout: int = 30) -> str:
    """Block until a daemon exists AND owns a live anonymous volume.

    Returns the volume's name. Interrupting before both are real would prove
    nothing about releasing them.
    """
    deadline = time.time() + timeout
    while time.time() < deadline:
        owned = set(_created(state).values()) - before
        live = {v for v in owned if (state / "volumes" / v).exists()}
        if _containers(state) and live:
            return sorted(live)[0]
        time.sleep(0.05)
    raise AssertionError(
        f"no daemon with an anonymous volume appeared within {timeout}s; "
        f"containers={_containers(state)} created={_created(state)}"
    )


def _run(env, *args, timeout: int = 120):
    return subprocess.run(
        ["bash", str(PROOF), str(env["payload"]), *args],
        text=True, capture_output=True, timeout=timeout, env=env["environ"],
    )


# ── Success path ───────────────────────────────────────────────

def test_a_successful_proof_leaves_no_container_and_no_volume_behind(env):
    """The whole promise, on the path that is taken every time it works."""
    sentinel = _sentinel(env["state"])
    before = _volumes(env["state"])

    result = _run(env)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "OFFLINE LOAD PROVED" in result.stdout
    assert _containers(env["state"]) == set(), "a proof container survived"
    assert _volumes(env["state"]) == before, (
        "the proof changed the volume set it found:\n"
        f"  leaked: {sorted(_volumes(env['state']) - before)}\n"
        f"  removed: {sorted(before - _volumes(env['state']))}"
    )
    assert sentinel in _volumes(env["state"])


def test_the_proof_really_did_create_volumes_that_had_to_be_cleaned_up(env):
    """Guards the test above from passing because nothing was ever created.

    If the fake stopped modelling dind's anonymous volume, the cleanup
    assertions would hold vacuously. Two daemons run, so two are created.
    """
    _run(env)
    calls = (env["state"] / "calls").read_text().splitlines()
    runs = [c for c in calls if c.startswith("run ")]
    assert len(runs) == 2, f"expected two disposable daemons, saw: {runs}"
    removals = [c for c in calls if c.startswith("rm ")]
    assert removals, "nothing was ever removed"
    assert all("-v" in c.split() or "-fv" in c or "-vf" in c for c in removals), (
        f"a container was removed without releasing its volume: {removals}"
    )


def test_both_storage_modes_are_proved_and_the_worst_case_is_reported(env, tmp_path):
    """The fix must not have narrowed what the proof actually covers."""
    out = tmp_path / "proof.json"
    result = _run(env, f"--json={out}")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "overlayfs" in result.stdout and "overlay2" in result.stdout
    body = out.read_text()
    assert '"registry_used": false' in body
    assert '"network": "none"' in body
    # The graphdriver number is the larger one and must be the worst case.
    assert '"load_bytes_worst_case": 2600000' in body, body
    for ref in COMPOSE_REFS.values():
        assert ref in result.stdout, f"{ref} was not proved present"


# ── Failure path ───────────────────────────────────────────────

def test_a_failing_proof_still_leaves_no_container_and_no_volume_behind(env):
    """A proof that fails is exactly when a leak would go unnoticed."""
    sentinel = _sentinel(env["state"])
    before = _volumes(env["state"])
    env["environ"]["FAKE_LOAD_FAIL"] = "hub-linux-arm64.tar"

    result = _run(env)

    assert result.returncode == 1, "a failed load must fail the proof"
    assert "OFFLINE LOAD PROOF FAILED" in result.stdout
    assert _containers(env["state"]) == set(), "a proof container survived a failure"
    assert _volumes(env["state"]) == before, (
        f"a failed proof leaked: {sorted(_volumes(env['state']) - before)}"
    )
    assert sentinel in _volumes(env["state"])


def test_an_abort_between_the_two_daemons_cleans_up_what_already_ran(env):
    """pay_fail exits through the trap; the trap owns everything created so far."""
    sentinel = _sentinel(env["state"])
    before = _volumes(env["state"])
    env["environ"]["FAKE_RUN_FAIL"] = "graphdriver"

    result = _run(env)

    assert result.returncode != 0
    assert _containers(env["state"]) == set()
    assert _volumes(env["state"]) == before, (
        f"an aborted proof leaked: {sorted(_volumes(env['state']) - before)}"
    )
    assert sentinel in _volumes(env["state"])


def test_a_daemon_created_but_reported_as_failed_is_still_released(env):
    """Ownership must be known BEFORE the resource exists.

    `docker run -d` is not atomic from the caller's side: it can write the
    container record, create the anonymous volume, and still exit non-zero —
    a daemon that starts and dies, a hiccup after creation. A script that
    registers the name only after a successful run has, at that instant, a
    container and a volume owned by nobody, and its cleanup walks a list the
    leaked name is not on.
    """
    sentinel = _sentinel(env["state"])
    before = _volumes(env["state"])
    env["environ"]["FAKE_RUN_CREATE_THEN_FAIL"] = "default"

    result = _run(env)

    assert result.returncode != 0, "a daemon that failed to start must fail the proof"
    # Non-vacuity: the container and its volume really were created.
    created = _created(env["state"])
    assert created, "the fake never created the container that was to be leaked"
    leaked = [c for c in created if "default" in c]
    assert leaked, f"the failing daemon was never created: {created}"

    assert _containers(env["state"]) == set(), (
        "a container that `docker run` reported as failed was left behind"
    )
    assert _volumes(env["state"]) == before, (
        "the anonymous volume of a container whose creation was reported as "
        f"failed leaked: {sorted(_volumes(env['state']) - before)}"
    )
    assert sentinel in _volumes(env["state"])


# ── Interrupt path ─────────────────────────────────────────────

@pytest.mark.parametrize("interrupt_signal", (signal.SIGINT, signal.SIGTERM),
                         ids=("ctrl-c", "termination"))
def test_an_interrupted_proof_cleans_up_the_daemon_it_left_running(env, interrupt_signal):
    """Both stop signals must abort and release the live daemon and volume.

    The proof is stopped mid-load, with a daemon up and its anonymous volume
    holding whatever had been loaded. Cleanup must run once, then terminate.
    """
    sentinel = _sentinel(env["state"])
    before = _volumes(env["state"])
    env["environ"]["FAKE_BLOCK_ON_LOAD"] = "1"

    proc = subprocess.Popen(
        ["bash", str(PROOF), str(env["payload"])],
        text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        env=env["environ"], start_new_session=True,
    )
    try:
        # Wait for the daemon AND its anonymous volume. The container record
        # exists a moment before the volume does, and interrupting inside
        # that window tests nothing about releasing a volume.
        _wait_for_owned_daemon(env["state"], before)
        assert _containers(env["state"]), "the proof never started a daemon"
        assert len(_volumes(env["state"])) > len(before), (
            "the daemon's anonymous volume was never created"
        )
        # Send to the whole process group, including any foreground docker CLI.
        os.killpg(os.getpgid(proc.pid), interrupt_signal)
        proc.wait(timeout=60)
    finally:
        if proc.poll() is None:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            proc.wait(timeout=30)

    assert proc.returncode != 0, "a signalled proof must never succeed"
    assert _containers(env["state"]) == set(), "an interrupted proof left a daemon"
    assert _volumes(env["state"]) == before, (
        f"an interrupted proof leaked: {sorted(_volumes(env['state']) - before)}"
    )
    assert sentinel in _volumes(env["state"])


# ── Scope of the cleanup ───────────────────────────────────────

def test_the_proof_never_reaches_for_a_broad_cleanup(env):
    """It may remove what it created, and nothing else.

    `docker volume prune` would clean up after this proof perfectly well and
    take the developer's unrelated volumes with it. The fake docker fails the
    run outright if a prune is attempted; this also pins the intent for
    anyone tempted to "fix" a future leak the quick way.
    """
    _sentinel(env["state"], "unrelated-one")
    _sentinel(env["state"], "unrelated-two")

    result = _run(env)

    assert result.returncode == 0, result.stdout + result.stderr
    calls = (env["state"] / "calls").read_text()
    for forbidden in ("volume prune", "system prune", "image prune"):
        assert forbidden not in calls, f"the proof ran a broad cleanup: {forbidden}"
    # Nothing the proof did not create may be named in a removal at all.
    for line in calls.splitlines():
        if line.startswith("volume rm") or line.startswith("rm "):
            assert "unrelated-one" not in line and "unrelated-two" not in line
    assert {"unrelated-one", "unrelated-two"} <= _volumes(env["state"])


def test_keep_leaves_the_daemon_and_its_volume_for_inspection(env):
    """--keep is an explicit request to inspect; cleanup must respect it."""
    result = _run(env, "--keep")

    assert result.returncode == 0, result.stdout + result.stderr
    assert _containers(env["state"]), "--keep removed the daemons anyway"
    # The volume belonging to a kept container is still there to be inspected.
    for name in _containers(env["state"]):
        vol = (env["state"] / "containers" / name / "volume").read_text()
        assert (env["state"] / "volumes" / vol).exists()


# ══ build-payload.sh ═══════════════════════════════════════════
# The acquisition daemon is the same shape of resource as the proof's, and
# the same leak: docker:dind's anonymous /var/lib/docker volume, holding
# every layer acquired for the payload. It also has a second disposable
# resource the proof does not — the workspace it assembles the payload in,
# which a failed build used to leave on disk until the next run overwrote it.
#
# These tests drive the real script end to end against the fake Docker. The
# expensive collaborators are real too: the bundle really is built by the
# release tooling, and the assembled payload really is verified. Only the
# daemon is fake, and only because acquiring gigabytes of ARM64 images to
# test a teardown would be absurd.

BUILD_PAYLOAD = REPO_ROOT / "scripts" / "appliance" / "payload" / "build-payload.sh"

# One image, not four: this file is about the staging daemon's lifecycle, and
# a second archive would exercise the same teardown again for minutes of
# extra runtime. A registry-sourced pin avoids needing the canonical OCI
# release layout, which is not in a checkout.
PIN_NAME = "mosquitto"
PIN_REF = "eclipse-mosquitto:2.0.20"


def _synthetic_archive(path: Path, compose_ref: str) -> dict[str, str]:
    """A minimal but self-consistent `docker save` archive.

    Real in every way the payload tooling reads it: an OCI index naming one
    linux/arm64 manifest, the legacy manifest.json that decides what `docker
    load` will call the image, and the manifest blob the config digest is
    read out of. The digests are the true hashes of the blobs, so the pins
    written from them are checkable rather than merely asserted.
    """
    config_blob = json.dumps(
        {"architecture": "arm64", "os": "linux"}, sort_keys=True
    ).encode()
    config_digest = "sha256:" + hashlib.sha256(config_blob).hexdigest()
    manifest_blob = json.dumps(
        {
            "schemaVersion": 2,
            "config": {"digest": config_digest, "size": len(config_blob)},
            "layers": [],
        },
        sort_keys=True,
    ).encode()
    manifest_digest = "sha256:" + hashlib.sha256(manifest_blob).hexdigest()
    index = {
        "schemaVersion": 2,
        "manifests": [
            {
                "digest": manifest_digest,
                "size": len(manifest_blob),
                "platform": {"architecture": "arm64", "os": "linux"},
                "annotations": {"io.containerd.image.name": compose_ref},
            }
        ],
    }
    legacy = [
        {
            "Config": "blobs/sha256/" + config_digest.split(":")[1],
            "RepoTags": [compose_ref],
            "Layers": [],
        }
    ]
    with tarfile.open(path, "w") as tar:
        def add(name: str, data: bytes) -> None:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))

        add("index.json", json.dumps(index).encode())
        add("manifest.json", json.dumps(legacy).encode())
        add("blobs/sha256/" + manifest_digest.split(":")[1], manifest_blob)
        add("blobs/sha256/" + config_digest.split(":")[1], config_blob)
    return {"manifest": manifest_digest, "config": config_digest}


@pytest.fixture
def builder(tmp_path: Path):
    """A payload builder rooted entirely inside tmp_path."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    docker = bindir / "docker"
    docker.write_text(FAKE_DOCKER)
    docker.chmod(0o755)

    state = tmp_path / "state"
    (state / "volumes").mkdir(parents=True)
    (state / "containers").mkdir(parents=True)

    root = tmp_path / "builder"
    root.mkdir()

    archive = tmp_path / "staged.tar"
    digests = _synthetic_archive(archive, PIN_REF)
    upper = PIN_NAME.upper()
    pins = tmp_path / "images.pin"
    pins.write_text(
        "PLATFORM=linux/arm64\n"
        f"IMAGES={PIN_NAME}\n"
        f"IMAGE_{upper}_COMPOSE_REF={PIN_REF}\n"
        f"IMAGE_{upper}_SOURCE=registry\n"
        f"IMAGE_{upper}_SOURCE_PATH={PIN_REF}\n"
        f"IMAGE_{upper}_MANIFEST_DIGEST={digests['manifest']}\n"
        f"IMAGE_{upper}_CONFIG_DIGEST={digests['config']}\n"
    )

    environ = dict(os.environ)
    environ.update(
        {
            "PATH": f"{bindir}:{environ['PATH']}",
            "FAKE_DOCKER_STATE": str(state),
            # Everything the builder writes goes here, so a test can assert
            # on the workspace without going near the developer's cache.
            "NODEGARDEN_APPLIANCE_DIR": str(root),
            "FAKE_SAVE_DIR": str(root / "payload-work" / "stage" / "images"),
            "FAKE_SAVE_SRC": str(archive),
            "FAKE_MANIFEST_DIGEST": digests["manifest"],
        }
    )
    return {
        "state": state,
        "pins": pins,
        "environ": environ,
        "work": root / "payload-work",
        # Named explicitly, because the DEFAULT is now the candidate's own
        # identity (payloads/<candidate-id>) and would move with this
        # checkout's HEAD. These tests are about resource lifecycle; the
        # default's shape has its own test below.
        "output": root / "published",
        "root": root,
    }


def _build_argv(builder) -> list[str]:
    return [
        "bash", str(BUILD_PAYLOAD), f"--pins={builder['pins']}",
        f"--output={builder['output']}",
        # The load proof has its own tests above; running it here would test
        # it twice and add two more daemons to every case.
        "--skip-load-proof",
        # These tests are about resource lifecycle. They must not start
        # failing because the developer has an unrelated edit to a file the
        # bundle carries.
        "--allow-dirty",
    ]


def _build(builder, timeout: int = 600):
    return subprocess.run(
        _build_argv(builder), text=True, capture_output=True,
        timeout=timeout, env=builder["environ"],
    )


# ── Where a payload lands when nobody says ─────────────────────

def test_the_default_output_is_named_after_the_composition(builder):
    """D3.6.4 — no mutable "current payload" directory.

    The default used to be one fixed <root>/payload whose name said nothing
    about its contents, so "the payload" meant "whichever composition was
    assembled there last". On this repository's own developer machine that
    directory held a dirty candidate for weeks while every qualified image was
    built from a hand-made sibling — two directories, one of them qualified,
    and nothing in the path able to tell them apart.

    The default is now the candidate's own id, so two different compositions
    cannot land on one path, and the image builder selects by identity
    anyway."""
    argv = [a for a in _build_argv(builder) if not a.startswith("--output=")]
    result = subprocess.run(argv, text=True, capture_output=True,
                            timeout=600, env=builder["environ"])
    assert result.returncode == 0, result.stdout + result.stderr

    root = builder["root"]
    assert not (root / "payload").exists(), \
        "the mutable default payload directory is back"
    store = root / "payloads"
    assert store.is_dir(), "no payload store was created"
    published = [d for d in store.iterdir() if d.is_dir()]
    assert len(published) == 1, f"expected one composition, found {published}"
    candidate = published[0].name
    manifest = (published[0] / "APPLIANCE_PAYLOAD").read_text()
    assert f"CANDIDATE_ID={candidate}" in manifest, \
        "the directory is not named after the composition inside it"


# ── Success path ───────────────────────────────────────────────

def test_a_successful_payload_build_leaves_no_container_and_no_volume_behind(builder):
    sentinel = _sentinel(builder["state"])
    before = _volumes(builder["state"])

    result = _build(builder)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "PAYLOAD VERIFIED" in result.stdout
    assert _containers(builder["state"]) == set(), "the staging daemon survived"
    assert _volumes(builder["state"]) == before, (
        "the build changed the volume set it found:\n"
        f"  leaked: {sorted(_volumes(builder['state']) - before)}\n"
        f"  removed: {sorted(before - _volumes(builder['state']))}"
    )
    assert sentinel in _volumes(builder["state"])


def test_the_staging_daemon_really_owned_an_anonymous_volume(builder):
    """Guards the test above from passing because nothing was ever created.

    If the fake stopped modelling dind's anonymous volume — or if the build
    stopped starting a daemon at all — the cleanup assertions above would
    hold vacuously.
    """
    _build(builder)

    created = _created(builder["state"])
    staging = {n: v for n, v in created.items() if "ng-payload-staging" in n}
    assert len(staging) == 1, f"expected exactly one staging daemon, saw: {created}"
    name, volume = next(iter(staging.items()))
    assert volume.startswith("anon"), f"{name} owned no anonymous volume"
    assert not (builder["state"] / "volumes" / volume).exists(), (
        f"{name}'s anonymous volume {volume} outlived it"
    )


def test_a_successful_payload_build_removes_its_disposable_workspace(builder):
    """The payload is promoted out of the workspace; the workspace goes."""
    result = _build(builder)

    assert result.returncode == 0, result.stdout + result.stderr
    assert builder["output"].is_dir(), "the payload was not published"
    assert (builder["output"] / "APPLIANCE_PAYLOAD").is_file()
    assert not builder["work"].exists(), (
        f"the disposable workspace survived a successful build: {builder['work']}"
    )


# ── Failure path ───────────────────────────────────────────────

def test_a_failed_build_releases_the_daemon_its_volume_and_its_workspace(builder):
    """A build that fails is exactly when a leak goes unnoticed.

    The failure is injected after the daemon is up and acquiring, which is
    the whole window in which the anonymous volume exists and has grown.
    """
    sentinel = _sentinel(builder["state"])
    before = _volumes(builder["state"])
    builder["environ"]["FAKE_SAVE_FAIL"] = "1"

    result = _build(builder)

    assert result.returncode != 0, "a failed save must fail the build"
    created = _created(builder["state"])
    assert any("ng-payload-staging" in c for c in created), (
        f"the daemon was never created, so nothing was proved: {created}"
    )
    assert _containers(builder["state"]) == set(), "a staging daemon survived a failure"
    assert _volumes(builder["state"]) == before, (
        f"a failed build leaked: {sorted(_volumes(builder['state']) - before)}"
    )
    assert sentinel in _volumes(builder["state"])
    assert not builder["work"].exists(), (
        "a failed build left its disposable workspace behind, where it sits "
        "until some later run happens to overwrite it"
    )
    assert not builder["output"].exists(), "a failed build published a payload"


# ── Interrupt path ─────────────────────────────────────────────

@pytest.mark.parametrize("interrupt_signal", (signal.SIGINT, signal.SIGTERM),
                         ids=("ctrl-c", "termination"))
def test_an_interrupted_build_releases_everything_it_owns(builder, interrupt_signal):
    """Both stop signals must abort and release the daemon, volume and workspace."""
    sentinel = _sentinel(builder["state"])
    before = _volumes(builder["state"])
    builder["environ"]["FAKE_BLOCK_ON_SAVE"] = "1"

    proc = subprocess.Popen(
        _build_argv(builder), text=True, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, env=builder["environ"], start_new_session=True,
    )
    try:
        volume = _wait_for_owned_daemon(builder["state"], before, timeout=300)
        assert builder["work"].is_dir(), "the workspace was never created"
        # Send to the whole process group, including any foreground docker CLI.
        os.killpg(os.getpgid(proc.pid), interrupt_signal)
        proc.wait(timeout=120)
    finally:
        if proc.poll() is None:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            proc.wait(timeout=30)

    assert proc.returncode != 0, "a signalled build must never succeed"
    assert _containers(builder["state"]) == set(), "an interrupted build left a daemon"
    assert not (builder["state"] / "volumes" / volume).exists(), (
        f"the live daemon's anonymous volume {volume} survived the interrupt"
    )
    assert _volumes(builder["state"]) == before, (
        f"an interrupted build leaked: {sorted(_volumes(builder['state']) - before)}"
    )
    assert sentinel in _volumes(builder["state"])
    assert not builder["work"].exists(), (
        "an interrupted build left its disposable workspace behind"
    )


# ── Scope of the cleanup ───────────────────────────────────────

def test_the_payload_build_never_reaches_for_a_broad_cleanup(builder):
    """It may remove what it created, and nothing else.

    A prune would clean up after this build perfectly well and take the
    developer's unrelated volumes with it. The fake fails the run outright if
    one is attempted.
    """
    _sentinel(builder["state"], "unrelated-one")
    _sentinel(builder["state"], "unrelated-two")

    result = _build(builder)

    assert result.returncode == 0, result.stdout + result.stderr
    calls = (builder["state"] / "calls").read_text()
    for forbidden in ("volume prune", "system prune", "image prune", "network prune"):
        assert forbidden not in calls, f"the build ran a broad cleanup: {forbidden}"
    assert {"unrelated-one", "unrelated-two"} <= _volumes(builder["state"])


def test_the_build_removes_only_the_container_it_created(builder):
    """Every removal names this build's own staging daemon, and nothing else."""
    _build(builder)

    removals = [
        line for line in (builder["state"] / "calls").read_text().splitlines()
        if line.startswith("rm ") or line.startswith("volume rm")
    ]
    assert removals, "nothing was ever removed"
    for line in removals:
        named = [a for a in line.split()[1:] if not a.startswith("-")]
        assert named, f"a removal named no target: {line}"
        for target in named:
            assert target.startswith("ng-payload-staging-"), (
                f"the build removed something it did not create: {line}"
            )
    # And every one of them released the container's anonymous volume.
    assert all("-v" in line.split() for line in removals if line.startswith("rm ")), (
        f"a staging container was removed without its volume: {removals}"
    )
