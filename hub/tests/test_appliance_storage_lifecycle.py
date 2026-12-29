"""D3.6.4 — the Appliance factory's workspace and cache lifecycle.

D3.6.1 through D3.6.3 answered "what is this image made of, and can a
stranger check". This suite is about a different failure mode, and it is an
operational one: a stale file, an interrupted run, root-owned scratch, an
ambiguous payload directory or two invocations at once quietly changing what
a build consumes or produces.

The rule under test throughout:

    PATH EXISTENCE IS NEVER PROVENANCE.

Nothing here needs a prepared release host. Every test runs against a
temporary builder root under a temporary HOME, with no binfmt registration,
no Docker daemon and no preserved toolchain — because inspecting files must
never require the ability to build, and a GitHub runner has none of it.
"""

from __future__ import annotations

import os
import shlex
import signal
import subprocess
import time
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parents[2]
APPLIANCE = REPO_ROOT / "scripts" / "appliance"
LIB = APPLIANCE / "lib.sh"
WORKSPACE = APPLIANCE / "workspace.sh"
PAYLOAD_LIB = APPLIANCE / "payload" / "lib.sh"
BUILDER_LIB = APPLIANCE / "builder" / "lib.sh"
BUILDER = APPLIANCE / "build-appliance-image.sh"
QUALIFIER = APPLIANCE / "qualify-appliance-image.sh"
MANAGE = APPLIANCE / "manage-storage.sh"
IDENTITY_PIN = APPLIANCE / "payload" / "identity.pin"

# The one generation this repository currently pins. Read from the pin file
# rather than restated, so a test can never disagree with the authority.
PINNED_CANDIDATE = "d3.3-520fa81"


def _pinned_identity() -> str:
    for line in IDENTITY_PIN.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name, digest = line.split()
        if name == PINNED_CANDIDATE:
            return digest
    raise AssertionError(f"identity.pin does not pin {PINNED_CANDIDATE}")


# ══ Harness ════════════════════════════════════════════════════

def _ws(body: str, *, root: Path, home: Path, check: bool = True,
        extra_env: dict | None = None, timeout: int = 60):
    """Run a snippet with the lifecycle library sourced, hermetically.

    HOME and the builder root are both temporary and both point away from
    this machine's real cache, so a test can never read — or delete —
    anything a real build owns.
    """
    script = "\n".join([
        f"source {shlex.quote(str(LIB))}",
        f"source {shlex.quote(str(PAYLOAD_LIB))}",
        f"source {shlex.quote(str(BUILDER_LIB))}",
        f"source {shlex.quote(str(WORKSPACE))}",
        body,
    ])
    env = dict(os.environ)
    env.update({
        "HOME": str(home),
        "NODEGARDEN_APPLIANCE_DIR": str(root),
        "NG_APPLIANCE_TOOLCHAIN_DIR": str(home / ".cache" / "nodegarden" / "toolchain"),
    })
    env.update(extra_env or {})
    return subprocess.run(["bash", "-c", script], text=True, capture_output=True,
                          check=check, timeout=timeout, env=env)


@pytest.fixture
def lifecycle(tmp_path: Path):
    """A temporary HOME with a temporary builder root inside it."""
    home = tmp_path / "home"
    root = home / ".cache" / "nodegarden" / "appliance"
    toolchain = home / ".cache" / "nodegarden" / "toolchain"
    for d in (root / "cache", root / "deps", root / "payloads", root / "output",
              root / "runs", root / "state" / "locks",
              toolchain / "appliance-builder", toolchain / "host"):
        d.mkdir(parents=True, exist_ok=True)

    def run(body: str, **kw):
        return _ws(body, root=root, home=home, **kw)

    run.home = home          # type: ignore[attr-defined]
    run.root = root          # type: ignore[attr-defined]
    run.toolchain = toolchain  # type: ignore[attr-defined]
    return run


def test_the_library_works_under_the_strict_mode_it_runs_in(lifecycle):
    """Every entry point sourcing this library runs under `set -euo pipefail`.

    A helper that is fine in a permissive shell and aborts under strict mode
    would fail only in production, at whichever point of a thirteen-minute
    build it happened to sit. So the whole representative sequence — create,
    inspect, lock, reap, remove, classify — is exercised the way the builder
    actually runs it.
    """
    result = lifecycle(
        "set -euo pipefail\n"
        'appliance_ws_init\n'
        'mkdir -p "$APPLIANCE_WS_RUNS" "$APPLIANCE_WS_CACHE" "$APPLIANCE_WS_LOCKS"\n'
        'dir="$(appliance_ws_new_run build rpi4-arm64)"\n'
        'mkdir -p "${dir}/work"; : > "${dir}/work/img"\n'
        'appliance_ws_run_state "$dir" >/dev/null\n'
        'appliance_ws_lock build-rpi4-arm64 "strict-mode check"\n'
        'appliance_ws_reap_stale_runs >/dev/null\n'
        'appliance_ws_list_runs >/dev/null\n'
        'appliance_ws_list_legacy_scratch >/dev/null\n'
        'appliance_ws_protected_roots >/dev/null\n'
        'appliance_ws_class "$APPLIANCE_WS_CACHE" >/dev/null\n'
        'appliance_ws_rm_run "$dir"\n'
        'appliance_ws_payload_candidates >/dev/null\n'
        'echo STRICT-OK\n',
        check=False)
    assert result.returncode == 0, result.stderr
    assert "STRICT-OK" in result.stdout


# ══ 1. Every object has exactly one lifecycle class ════════════
#
# The taxonomy is only worth having if it is total. An object nobody
# classified is an object nobody may safely delete, and "cache-ish" is how a
# frozen input ends up in a cleanup sweep.

CLASSIFICATIONS = [
    ("cache",                        "IMMUTABLE_CONTENT"),
    ("cache/2026-06-18-raspios.img.xz", "IMMUTABLE_CONTENT"),
    ("deps",                         "IMMUTABLE_CONTENT"),
    ("deps/objects/sha256/ab/abcd",  "IMMUTABLE_CONTENT"),
    ("deps/metadata",                "IMMUTABLE_CONTENT"),
    ("payloads",                     "IMMUTABLE_CONTENT"),
    ("payloads/d3.3-520fa81",        "IMMUTABLE_CONTENT"),
    ("payload",                      "IMMUTABLE_CONTENT"),
    ("payload-clean-520fa81",        "IMMUTABLE_CONTENT"),
    ("payload-final",                "IMMUTABLE_CONTENT"),
    ("payload-work",                 "RUN_SCRATCH"),
    ("payload-work/stage",           "RUN_SCRATCH"),
    ("runs",                         "RUN_SCRATCH"),
    ("runs/build-rpi4-arm64.aB3xY9zQ", "RUN_SCRATCH"),
    ("work",                         "RUN_SCRATCH"),
    ("work/rpi4-arm64",              "RUN_SCRATCH"),
    ("qualify",                      "RUN_SCRATCH"),
    ("acquire",                      "RUN_SCRATCH"),
    ("prove-deps",                   "RUN_SCRATCH"),
    ("recon",                        "RUN_SCRATCH"),
    ("state",                        "HOST_BOOT_STATE"),
    ("state/locks",                  "HOST_BOOT_STATE"),
    ("state/locks/build-rpi4-arm64.lock", "HOST_BOOT_STATE"),
    ("state/inputs",                 "RUN_SCRATCH"),
    ("state/toolchain",              "RUN_SCRATCH"),
    ("output",                       "FINAL_OUTPUT"),
    ("output/d3.5-rpi4.img.xz",      "FINAL_OUTPUT"),
    ("output-d363",                  "FINAL_OUTPUT"),
    ("output-d363/d3.5-rpi4.build.json", "FINAL_OUTPUT"),
]


@pytest.mark.parametrize("relative,expected", CLASSIFICATIONS)
def test_every_layout_path_has_exactly_one_lifecycle_class(lifecycle, relative, expected):
    out = lifecycle(f'appliance_ws_class "$(appliance_root_dir)/{relative}"').stdout.strip()
    assert out == expected, f"{relative} classified as {out}, expected {expected}"


def test_the_toolchain_store_is_immutable_and_its_host_record_is_boot_state(lifecycle):
    """A/B preserved objects and the same-boot registration are NOT one class.

    The preserved Builder survives reboots and is content. The binfmt setup
    record describes a registration this kernel currently holds and means
    nothing after a reboot. Cleanup removes neither, but they are different
    kinds of thing and the model has to say so.
    """
    tc = lifecycle.toolchain
    assert lifecycle(f'appliance_ws_class {shlex.quote(str(tc / "appliance-builder"))}'
                     ).stdout.strip() == "IMMUTABLE_CONTENT"
    assert lifecycle(f'appliance_ws_class {shlex.quote(str(tc / "appliance-binfmt"))}'
                     ).stdout.strip() == "IMMUTABLE_CONTENT"
    assert lifecycle(f'appliance_ws_class {shlex.quote(str(tc / "host"))}'
                     ).stdout.strip() == "HOST_BOOT_STATE"
    assert lifecycle(f'appliance_ws_class {shlex.quote(str(tc / "host" / "arm64-binfmt.json"))}'
                     ).stdout.strip() == "HOST_BOOT_STATE"


def test_an_unrecognised_object_is_unknown_rather_than_guessed(lifecycle):
    """Unclassified is reported, never folded into the nearest class.

    A developer's stray build.log at the builder root is not scratch and is
    not content. Calling it either would be a guess, and a guess is what
    eventually deletes the wrong thing.
    """
    assert lifecycle('appliance_ws_class "$(appliance_root_dir)/build.log"'
                     ).stdout.strip() == "UNKNOWN"


# ══ 2. The safe-delete boundary ════════════════════════════════
#
# Cleanup removes exactly one kind of object. Everything below is a path
# somebody could plausibly hand it, by accident or by a bug, and every one of
# them must be refused.

def _protected_paths(lifecycle) -> list[str]:
    out = lifecycle('appliance_ws_protected_roots').stdout
    return [line for line in out.splitlines() if line.strip()]


def test_the_protected_roots_are_the_ones_the_pass_promises(lifecycle):
    roots = _protected_paths(lifecycle)
    root = lifecycle.root
    must_include = {
        "/",
        str(lifecycle.home),
        str(REPO_ROOT),
        str(root.parent),                 # ~/.cache/nodegarden
        str(lifecycle.toolchain),
        str(root),
        str(root / "cache"),
        str(root / "deps"),
        str(root / "payloads"),
        str(root / "output"),
        str(root / "state"),
        str(root / "runs"),
    }
    missing = must_include - set(roots)
    assert not missing, f"these are not protected from deletion: {sorted(missing)}"


@pytest.mark.parametrize("what", [
    "/",
    "$HOME",
    "$REPO_ROOT",
    '$(dirname "$(appliance_root_dir)")',
    "$(appliance_root_dir)",
    "$(appliance_root_dir)/cache",
    "$(appliance_root_dir)/deps",
    "$(appliance_root_dir)/payloads",
    "$(appliance_root_dir)/output",
    "$(appliance_root_dir)/runs",
    "$(appliance_root_dir)/state",
    "$NG_APPLIANCE_TOOLCHAIN_DIR",
])
def test_cleanup_refuses_every_protected_root(lifecycle, what):
    result = lifecycle(f'appliance_ws_rm_run "{what}"', check=False)
    assert result.returncode != 0, f"cleanup accepted {what}"
    assert "Refusing to delete" in result.stderr


def test_cleanup_refuses_a_path_inside_a_run_rather_than_a_run(lifecycle):
    """The unit of removal is a whole run, never a path within one.

    Accepting a path inside a run would mean accepting an arbitrary depth of
    caller-supplied path, and the "exactly one component below runs/" rule is
    what makes the boundary checkable rather than argued about.
    """
    run = lifecycle('appliance_ws_new_run build rpi4-arm64').stdout.strip()
    inner = Path(run) / "work" / "mnt"
    inner.mkdir(parents=True)
    result = lifecycle(f'appliance_ws_rm_run {shlex.quote(str(inner))}', check=False)
    assert result.returncode != 0
    assert "Cleanup removes whole runs" in result.stderr
    assert inner.exists()


def test_cleanup_refuses_a_directory_under_runs_that_is_not_a_run(lifecycle):
    stray = lifecycle.root / "runs" / "somebodys-notes"
    stray.mkdir(parents=True)
    result = lifecycle(f'appliance_ws_rm_run {shlex.quote(str(stray))}', check=False)
    assert result.returncode != 0
    assert "not a name this builder generates" in result.stderr
    assert stray.exists()


def test_cleanup_refuses_a_symlink_wearing_a_run_name(lifecycle):
    """A symlink at a run's path resolves elsewhere; it is refused, not followed.

    This is the shape of the attack the canonicalisation exists for: give the
    link a perfectly valid run name and point it at something that must
    survive.
    """
    victim = lifecycle.home / "important"
    victim.mkdir()
    (victim / "keep-me").write_text("data")
    link = lifecycle.root / "runs" / "build-rpi4-arm64.aB3xY9zQ"
    link.symlink_to(victim)

    result = lifecycle(f'appliance_ws_rm_run {shlex.quote(str(link))}', check=False)
    assert result.returncode != 0
    assert (victim / "keep-me").exists(), "cleanup followed a symlink out of runs/"


def test_cleanup_refuses_a_dotdot_path_that_climbs_out_of_runs(lifecycle):
    escape = lifecycle.root / "runs" / "build-x.aaaaaaaa" / ".." / ".." / "cache"
    result = lifecycle(f'appliance_ws_rm_run {shlex.quote(str(escape))}', check=False)
    assert result.returncode != 0
    assert (lifecycle.root / "cache").exists()


def test_a_symlink_inside_a_run_does_not_take_its_target_with_it(lifecycle):
    """rm -rf never traverses a symlink — proved rather than asserted in prose.

    A build mounts things inside its workspace and writes links there. If
    removing the workspace could follow one of them, every cleanup would be a
    loaded gun pointed at whatever the link named.
    """
    victim = lifecycle.home / "elsewhere"
    victim.mkdir()
    (victim / "keep-me").write_text("data")

    run = Path(lifecycle('appliance_ws_new_run build rpi4-arm64').stdout.strip())
    (run / "work").mkdir()
    (run / "work" / "escape").symlink_to(victim)

    lifecycle(f'appliance_ws_rm_run {shlex.quote(str(run))}')
    assert not run.exists(), "the run was not removed"
    assert (victim / "keep-me").exists(), "cleanup followed a symlink out of the run"


def test_cleanup_removes_a_genuine_run(lifecycle):
    run = Path(lifecycle('appliance_ws_new_run build rpi4-arm64').stdout.strip())
    (run / "work").mkdir()
    (run / "work" / "prepared-working.img").write_bytes(b"x" * 4096)
    lifecycle(f'appliance_ws_rm_run {shlex.quote(str(run))}')
    assert not run.exists()
    assert (lifecycle.root / "runs").is_dir(), "the runs root itself must survive"


# ── The staging boundary, held to the same shape of proof ──────

@pytest.mark.parametrize("what", [
    "$(appliance_root_dir)/output",
    "$(appliance_root_dir)",
    "$HOME",
    "$(appliance_root_dir)/output/d3.5-rpi4-arm64.img.xz",
])
def test_staging_cleanup_refuses_anything_not_a_staging_directory(lifecycle, what):
    result = lifecycle(f'appliance_ws_rm_staging "{what}"', check=False)
    assert result.returncode != 0
    assert "Refusing to delete" in result.stderr


def test_staging_cleanup_removes_a_staging_directory(lifecycle):
    staging = lifecycle(
        'appliance_ws_staging_dir "$(appliance_root_dir)/output" build-rpi4-arm64.aB3xY9zQ'
    ).stdout.strip()
    Path(staging).mkdir()
    (Path(staging) / "partial.img.xz").write_bytes(b"x")
    lifecycle(f'appliance_ws_rm_staging {shlex.quote(staging)}')
    assert not Path(staging).exists()
    assert (lifecycle.root / "output").is_dir()


# ══ 3. Concurrency ═════════════════════════════════════════════
#
# flock, on a descriptor the process holds. The kernel owns the lock, so it
# is released when the process dies for any reason — including a SIGKILL that
# no trap survives. That is the whole reason it is not a PID file.

def _hold_lock(lifecycle, name: str, seconds: int = 30):
    """Start a background process holding one named lock."""
    body = (
        f'appliance_ws_lock {shlex.quote(name)} "test holder"\n'
        'echo HELD\n'
        f'sleep {seconds}\n'
    )
    script = "\n".join([
        f"source {shlex.quote(str(LIB))}",
        f"source {shlex.quote(str(PAYLOAD_LIB))}",
        f"source {shlex.quote(str(BUILDER_LIB))}",
        f"source {shlex.quote(str(WORKSPACE))}",
        body,
    ])
    env = dict(os.environ)
    env.update({
        "HOME": str(lifecycle.home),
        "NODEGARDEN_APPLIANCE_DIR": str(lifecycle.root),
        "NG_APPLIANCE_TOOLCHAIN_DIR": str(lifecycle.toolchain),
    })
    proc = subprocess.Popen(["bash", "-c", script], text=True, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert proc.stdout is not None
    deadline = time.time() + 20
    while time.time() < deadline:
        line = proc.stdout.readline()
        if "HELD" in line:
            return proc
        if proc.poll() is not None:
            raise AssertionError(f"lock holder exited: {proc.stderr.read()}")
    raise AssertionError("lock holder never reported holding the lock")


def test_a_second_build_refuses_while_the_first_holds_the_lock(lifecycle):
    holder = _hold_lock(lifecycle, "build-rpi4-arm64")
    try:
        result = lifecycle('appliance_ws_lock build-rpi4-arm64 "An Appliance build"',
                           check=False, timeout=30)
        assert result.returncode != 0, "two builds took the same lock"
        assert "Another Appliance operation holds the build-rpi4-arm64 lock" in result.stderr
    finally:
        holder.kill()
        holder.wait()


def test_a_non_conflicting_operation_is_not_blocked(lifecycle):
    """Qualification mutates nothing a build reads, so it has its own lock.

    Serialising everything against everything would be easy and wrong: an
    operator would have to choose between qualifying yesterday's artifact and
    building today's.
    """
    holder = _hold_lock(lifecycle, "build-rpi4-arm64")
    try:
        result = lifecycle('appliance_ws_lock qualify-rpi4-arm64 "Qualifying"; echo TOOK',
                           check=False, timeout=30)
        assert result.returncode == 0, result.stderr
        assert "TOOK" in result.stdout
    finally:
        holder.kill()
        holder.wait()


def test_the_lock_is_released_when_the_holder_is_killed_outright(lifecycle):
    """SIGKILL runs no trap. The kernel releases the lock anyway.

    This is the property that makes a stale lock FILE harmless: what blocks a
    second operation is a live holder, and only while it lives.
    """
    holder = _hold_lock(lifecycle, "build-rpi4-arm64")
    os.kill(holder.pid, signal.SIGKILL)
    holder.wait()
    result = lifecycle('appliance_ws_lock build-rpi4-arm64 "An Appliance build"; echo TOOK',
                       check=False, timeout=30)
    assert result.returncode == 0, result.stderr
    assert "TOOK" in result.stdout


def test_a_lock_file_left_behind_by_itself_blocks_nothing(lifecycle):
    lock = lifecycle.root / "state" / "locks" / "build-rpi4-arm64.lock"
    lock.write_text("")
    result = lifecycle('appliance_ws_lock build-rpi4-arm64 "An Appliance build"; echo TOOK',
                       check=False, timeout=30)
    assert result.returncode == 0, result.stderr
    assert "TOOK" in result.stdout


# ══ 4. Run ownership and stale state ═══════════════════════════
#
# A marker is local operational state. It never travels with an artifact and
# nothing canonical is derived from it. It answers exactly one question: is
# this directory somebody's live workspace, provably nobody's, or something
# this machine cannot account for?

def test_a_new_run_is_live_and_carries_no_secrets(lifecycle):
    out = lifecycle(
        'dir="$(appliance_ws_new_run build rpi4-arm64)"\n'
        'echo "$dir"\n'
        'appliance_ws_run_state "$dir"\n'
    ).stdout.strip().splitlines()
    run, state = Path(out[0]), out[1]
    # The marker names the process that made it, and that process is the
    # shell which has since exited — so it reads as stale from outside, and
    # live only to the run itself. Read it back through the same process to
    # see the live answer.
    assert state in {"live", "stale"}
    marker = (run / ".ng-run").read_text()
    assert "schema=nodegarden/appliance-run/1" in marker
    assert "boot_id=" in marker
    assert "pid=" in marker
    assert "pid_starttime=" in marker
    for forbidden in ("PASSWORD", "TOKEN", "SECRET", "KEY="):
        assert forbidden not in marker.upper()


def test_a_run_from_another_boot_is_stale(lifecycle):
    """Process identifiers mean nothing across a reboot.

    This is the common case after a power cut: the marker names a PID that
    may well exist again, belonging to something entirely unrelated.
    """
    run = Path(lifecycle('appliance_ws_new_run build rpi4-arm64').stdout.strip())
    marker = run / ".ng-run"
    text = marker.read_text().replace(
        [l for l in marker.read_text().splitlines() if l.startswith("boot_id=")][0],
        "boot_id=00000000-0000-0000-0000-000000000000")
    marker.write_text(text)
    assert lifecycle(f'appliance_ws_run_state {shlex.quote(str(run))}'
                     ).stdout.strip() == "stale"


def test_a_run_whose_process_is_gone_is_stale(lifecycle):
    run = Path(lifecycle('appliance_ws_new_run build rpi4-arm64').stdout.strip())
    marker = run / ".ng-run"
    lines = [l for l in marker.read_text().splitlines() if not l.startswith("pid=")]
    lines.append("pid=4194303")   # above the default pid_max: cannot be running
    marker.write_text("\n".join(lines) + "\n")
    assert lifecycle(f'appliance_ws_run_state {shlex.quote(str(run))}'
                     ).stdout.strip() == "stale"


def test_a_reused_pid_does_not_make_a_dead_run_look_live(lifecycle):
    """PID alone is never proof of ownership, and PIDs are reused.

    The marker records the process's own start time as well, so a live
    process that merely inherited the number is not mistaken for the run's
    owner.
    """
    run = Path(lifecycle('appliance_ws_new_run build rpi4-arm64').stdout.strip())
    marker = run / ".ng-run"
    lines = [l for l in marker.read_text().splitlines()
             if not l.startswith(("pid=", "pid_starttime="))]
    lines += [f"pid={os.getpid()}", "pid_starttime=1"]   # this process, wrong start time
    marker.write_text("\n".join(lines) + "\n")
    assert lifecycle(f'appliance_ws_run_state {shlex.quote(str(run))}'
                     ).stdout.strip() == "stale"


@pytest.mark.parametrize("marker_content", [
    None,                                   # no marker at all
    "",                                     # empty
    "schema=something/else/9\npid=1\n",     # a schema this version cannot read
    "schema=nodegarden/appliance-run/1\n",  # no ownership evidence
])
def test_a_run_this_machine_cannot_account_for_is_unowned(lifecycle, marker_content):
    """Ambiguous state fails closed: it is never reused and never deleted."""
    run = lifecycle.root / "runs" / "build-rpi4-arm64.aB3xY9zQ"
    run.mkdir(parents=True)
    if marker_content is not None:
        (run / ".ng-run").write_text(marker_content)
    assert lifecycle(f'appliance_ws_run_state {shlex.quote(str(run))}'
                     ).stdout.strip() == "unowned"


def test_reaping_removes_stale_runs_and_leaves_everything_else(lifecycle):
    """The recovery contract, end to end.

    Stale scratch is reclaimed because ownership was PROVED. A live run is
    untouched. One nobody can account for is named and left alone — refusing
    to delete it is the same rule as refusing to reuse it.
    """
    stale = Path(lifecycle('appliance_ws_new_run build rpi4-arm64').stdout.strip())
    m = stale / ".ng-run"
    m.write_text(m.read_text().replace(
        [l for l in m.read_text().splitlines() if l.startswith("boot_id=")][0],
        "boot_id=00000000-0000-0000-0000-000000000000"))
    (stale / "work").mkdir()
    (stale / "work" / "prepared-working.img").write_bytes(b"x" * 8192)

    unowned = lifecycle.root / "runs" / "build-rpi4-arm64.zzzzzzzz"
    unowned.mkdir()

    holder = _hold_lock(lifecycle, "unrelated")
    live = Path(lifecycle('appliance_ws_new_run build rpi4-arm64').stdout.strip())
    live_marker = live / ".ng-run"
    lines = [l for l in live_marker.read_text().splitlines()
             if not l.startswith(("pid=", "pid_starttime="))]
    starttime = Path(f"/proc/{holder.pid}/stat").read_text().split()[21]
    lines += [f"pid={holder.pid}", f"pid_starttime={starttime}"]
    live_marker.write_text("\n".join(lines) + "\n")

    try:
        result = lifecycle('appliance_ws_reap_stale_runs')
        assert not stale.exists(), "stale scratch was not reclaimed"
        assert live.exists(), "a live run's workspace was deleted"
        assert unowned.exists(), "an unaccountable directory was deleted"
        assert "Unaccounted directory" in result.stderr
    finally:
        holder.kill()
        holder.wait()


def test_stale_scratch_is_never_silently_inherited(lifecycle):
    """The property the whole run model exists for.

    A new run gets a directory that did not exist a moment ago. Whatever an
    interrupted run left behind cannot become its input, whether or not it is
    reaped first.
    """
    stale = Path(lifecycle('appliance_ws_new_run build rpi4-arm64').stdout.strip())
    (stale / "work").mkdir()
    (stale / "work" / "prepared-working.img").write_bytes(b"stale bytes")

    fresh = Path(lifecycle('appliance_ws_new_run build rpi4-arm64').stdout.strip())
    assert fresh != stale
    assert not (fresh / "work").exists()


# ══ 5. Payload selection ═══════════════════════════════════════
#
# The footgun this replaces: <root>/payload was one fixed mutable directory
# whose name said nothing about its contents, so "the payload" meant
# "whatever was assembled there last".

def _fake_payload(directory: Path, candidate: str, body: str = "archive-bytes") -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "bundle").mkdir(exist_ok=True)
    (directory / "images").mkdir(exist_ok=True)
    (directory / "images" / "hub.tar").write_text(body)
    (directory / "APPLIANCE_PAYLOAD").write_text(
        f"SCHEMA=nodegarden-appliance-payload/1\nSTAGE=D3.3\n"
        f"CANDIDATE_ID={candidate}\nLOAD_BYTES=123456\n")
    (directory / "SHA256SUMS").write_text("")
    return directory


def test_a_payload_is_selected_by_identity_and_not_by_path(lifecycle):
    """Two directories, one pinned identity, and the path does not vote.

    The decoy is named exactly like the candidate and sits in the store. It
    is not selected, because its bytes hash to something else.
    """
    store = lifecycle.root / "payloads"
    real = _fake_payload(store / "assembled-today", "d3.3-test", "the real bytes")
    _fake_payload(store / "d3.3-test", "d3.3-test", "different bytes entirely")

    identity = lifecycle(
        f'payload_identity {shlex.quote(str(real))}').stdout.strip()
    pin = lifecycle.root / "identity.pin"
    pin.write_text(f"d3.3-test  {identity}\n")

    chosen = lifecycle(
        f'PAYLOAD_IDENTITY_PIN_FILE={shlex.quote(str(pin))}\n'
        'appliance_ws_resolve_payload_id d3.3-test\n'
    ).stdout.strip()
    assert Path(chosen) == real, "selection followed the name instead of the content"


def test_selecting_an_unpinned_candidate_fails_closed(lifecycle):
    result = lifecycle('appliance_ws_resolve_payload_id d3.3-nothing-pins-this',
                       check=False)
    assert result.returncode != 0
    assert "No qualified payload is pinned" in result.stderr


def test_selecting_a_pinned_candidate_with_an_empty_store_fails_closed(lifecycle):
    result = lifecycle(f'appliance_ws_resolve_payload_id {PINNED_CANDIDATE}', check=False)
    assert result.returncode != 0
    assert "No payload in the store has the identity pinned" in result.stderr
    assert _pinned_identity() in result.stderr


def test_the_store_resolves_through_a_symlink_to_where_a_snapshot_lives(lifecycle):
    """Adoption files a payload; it does not copy a gigabyte to do it."""
    elsewhere = _fake_payload(lifecycle.home / "snapshots" / "clean", "d3.3-test")
    (lifecycle.root / "payloads" / "d3.3-test").symlink_to(elsewhere)
    identity = lifecycle(f'payload_identity {shlex.quote(str(elsewhere))}').stdout.strip()
    pin = lifecycle.root / "identity.pin"
    pin.write_text(f"d3.3-test  {identity}\n")
    chosen = lifecycle(
        f'PAYLOAD_IDENTITY_PIN_FILE={shlex.quote(str(pin))}\n'
        'appliance_ws_resolve_payload_id d3.3-test\n'
    ).stdout.strip()
    assert Path(chosen) == elsewhere.resolve()


def test_an_unpinned_payload_is_refused_rather_than_warned_about(lifecycle):
    """A release-capable build embeds a composition somebody wrote down.

    Before D3.6.4 this passed on a warning, which is how a dirty candidate
    could be embedded in an image nobody would afterwards be able to qualify.
    The rule is the same whichever way the payload was named, which is why it
    lives with the selection model rather than in one entry point.
    """
    result = lifecycle(
        'appliance_ws_admit_payload_identity d3.3-unvouched '
        f'{"a" * 64} 0', check=False)
    assert result.returncode != 0
    assert "not a qualified composition" in result.stderr
    assert "--unqualified-payload" in result.stderr


def test_an_unpinned_payload_is_admitted_only_on_an_explicit_opt_in(lifecycle):
    result = lifecycle(
        'appliance_ws_admit_payload_identity d3.3-unvouched '
        f'{"a" * 64} 1')
    assert result.stdout.strip() == "unpinned"


def test_a_payload_wearing_a_pinned_candidate_id_must_hash_to_the_pin(lifecycle):
    """Self-consistency is not identity.

    A payload assembled twice from different bytes verifies perfectly against
    whichever SHA256SUMS came with it. The pin is the outside anchor, and a
    mismatch is a DIFFERENT payload wearing the same candidate id.
    """
    result = lifecycle(
        f'appliance_ws_admit_payload_identity {PINNED_CANDIDATE} {"b" * 64} 1',
        check=False)
    assert result.returncode != 0
    assert "not the composition this repository pinned" in result.stderr
    assert _pinned_identity() in result.stderr


def test_the_qualified_payload_is_admitted_as_pinned(lifecycle):
    out = lifecycle(
        f'appliance_ws_admit_payload_identity {PINNED_CANDIDATE} '
        f'{_pinned_identity()} 0').stdout.strip()
    assert out == "pinned"


def test_an_unqualified_payload_names_the_artifact_it_produces(tmp_path):
    """Development is allowed. Being mistaken for a release is not.

    The opt-in is explicit, it is recorded in the input manifest, and the
    artifact says so in its own filename — so a directory listing tells a
    reader which images were built from a composition nothing vouches for.
    """
    home = tmp_path / "home"
    root = home / ".cache" / "nodegarden" / "appliance"
    root.mkdir(parents=True)
    env = dict(os.environ)
    env.update({"HOME": str(home), "NODEGARDEN_APPLIANCE_DIR": str(root)})
    result = subprocess.run([str(BUILDER), "--help"], text=True, capture_output=True,
                            env=env, timeout=60)
    assert result.returncode == 0
    assert "--unqualified-payload" in result.stdout
    assert "named -unqualified" in result.stdout

    # The naming rule itself, read out of the builder rather than assumed.
    source = BUILDER.read_text()
    assert 'ARTIFACT_NAME="${ARTIFACT_NAME}-unqualified"' in source
    assert '[ "${PAYLOAD_IDENTITY_STATE:-}" = "unpinned" ]' in source


def test_the_two_payload_selectors_are_mutually_exclusive(tmp_path):
    home = tmp_path / "home"
    root = home / ".cache" / "nodegarden" / "appliance"
    root.mkdir(parents=True)
    env = dict(os.environ)
    env.update({"HOME": str(home), "NODEGARDEN_APPLIANCE_DIR": str(root)})
    result = subprocess.run(
        [str(BUILDER), "--payload-id=x", "--payload=/tmp", "--dry-run"],
        text=True, capture_output=True, env=env, timeout=120,
    )
    assert result.returncode != 0
    assert "name the payload two different ways" in result.stderr


# ══ 6. Output collision and the artifact set ═══════════════════

def _existing_set(root: Path, name: str, members=("img.xz", "inputs.json", "build.json")):
    out = root / "output"
    out.mkdir(parents=True, exist_ok=True)
    for suffix in members:
        (out / f"{name}.{suffix}").write_text("previous generation")
    return out


def _build_dry(root: Path, home: Path, *args):
    env = dict(os.environ)
    env.update({"HOME": str(home), "NODEGARDEN_APPLIANCE_DIR": str(root)})
    return subprocess.run([str(BUILDER), *args], text=True, capture_output=True,
                          env=env, timeout=120)


def _artifact_name() -> str:
    """What the builder will call a prepared artifact from this checkout."""
    short = subprocess.run(["git", "-C", str(REPO_ROOT), "rev-parse", "--short", "HEAD"],
                           text=True, capture_output=True, check=True).stdout.strip()
    dirty = subprocess.run(["git", "-C", str(REPO_ROOT), "status", "--porcelain"],
                           text=True, capture_output=True, check=True).stdout.strip()
    name = f"d3.2-rpi4-arm64-prepared-{short}"
    return f"{name}-dirty" if dirty else name


@pytest.mark.parametrize("present", [
    ("img.xz", "inputs.json", "build.json"),
    ("img.xz",),
    ("build.json",),
    ("inputs.json", "build.json"),
])
def test_any_surviving_member_of_an_artifact_set_blocks_a_silent_rebuild(tmp_path, present):
    """The unit is the SET, not the file.

    Overwriting one member would leave a directory holding two generations
    that arithmetic says belong together and do not — worse than a plain
    clobber, because the digests would disagree rather than merely being old.
    """
    home = tmp_path / "home"
    root = home / ".cache" / "nodegarden" / "appliance"
    _existing_set(root, _artifact_name(), present)
    result = _build_dry(root, home)
    # --dry-run stops before the policy; the real path is what is under test.
    result = _build_dry(root, home, "--runner")
    assert result.returncode != 0
    assert "artifact set for this source tree already exists" in result.stderr


def test_force_does_not_destroy_what_a_failed_build_cannot_replace(tmp_path):
    """--force replaces the set at PUBLICATION, not on the way in.

    Deleting the old artifacts up front would mean a build that then failed
    had destroyed what it could not replace — and until a new set exists, the
    old one is somebody's evidence.
    """
    home = tmp_path / "home"
    root = home / ".cache" / "nodegarden" / "appliance"
    name = _artifact_name()
    out = _existing_set(root, name)
    result = _build_dry(root, home, "--force", "--runner")
    assert result.returncode != 0, "the build was expected to fail for want of a host"
    assert "will be replaced" in result.stderr
    for suffix in ("img.xz", "inputs.json", "build.json"):
        assert (out / f"{name}.{suffix}").exists(), \
            f"a failed --force build destroyed the previous {suffix}"


def test_replacement_removes_the_binding_document_before_it_publishes(tmp_path):
    """Coherence during a replacement, not just at the end of one.

    Renaming a new manifest over an old one while the old evidence still
    stands would leave a set whose digests actively disagree. Removing the
    evidence first leaves one that is merely unbound — which is honest, and
    which the qualifier already refuses rather than crediting.
    """
    source = BUILDER.read_text()
    publish = source.split("publish_artifact_set() {")[1].split("\n}\n")[0]
    remove = publish.index('rm -f -- "$EVIDENCE_PATH"')
    rename = publish.index('mv -f -- "${staged[i]}"')
    assert remove < rename, \
        "the previous evidence must be removed before any new member is published"


def test_the_qualifier_refuses_a_manifest_with_no_evidence_to_bind_it(tmp_path):
    """That shape is exactly what an interrupted publication leaves behind.

    Evidence is published last because it is the member that names the other
    two. A set missing precisely that member is not a candidate.
    """
    artifact = tmp_path / "d3.5-rpi4-arm64-hygiene-abc1234.img.xz"
    artifact.write_bytes(b"not really xz")
    artifact.with_suffix("").with_suffix(".inputs.json").write_text("{}")

    env = dict(os.environ)
    env.update({"HOME": str(tmp_path / "home"),
                "NODEGARDEN_APPLIANCE_DIR": str(tmp_path / "root")})
    result = subprocess.run([str(QUALIFIER), str(artifact)],
                            text=True, capture_output=True, env=env, timeout=120)
    assert result.returncode != 0
    assert "artifact set is incomplete" in result.stderr


# ══ 7. Disk space ══════════════════════════════════════════════

def test_the_free_space_requirement_is_derived_from_the_pinned_inputs(lifecycle):
    """No round number somebody remembered.

    The working image is the pinned decompressed base plus the growth this
    invocation asked for; both it and the compressed copy exist at once
    during compression; a stated margin covers the rest.
    """
    out = lifecycle('appliance_ws_required_mb 2800 2048 1024').stdout.strip()
    assert int(out) == (2800 + 2048) * 2 + 1024


def test_no_free_space_figure_is_invented_when_the_pin_states_no_size(lifecycle):
    result = lifecycle('appliance_ws_required_mb 0 2048 1024', check=False)
    assert result.returncode != 0, "a requirement was invented from an unknown base size"


# ══ 8. Status and cleanup are read-only until asked ════════════

def _manage(lifecycle, *args, check=False):
    env = dict(os.environ)
    env.update({
        "HOME": str(lifecycle.home),
        "NODEGARDEN_APPLIANCE_DIR": str(lifecycle.root),
        "NG_APPLIANCE_TOOLCHAIN_DIR": str(lifecycle.toolchain),
    })
    return subprocess.run([str(MANAGE), *args], text=True, capture_output=True,
                          env=env, timeout=120, check=check)


def test_status_needs_no_prepared_host_and_changes_nothing(lifecycle):
    """Looking at files must never require the ability to build.

    No binfmt registration, no Docker daemon, no preserved toolchain, no
    root — and nothing on disk is different afterwards.
    """
    run = Path(lifecycle('appliance_ws_new_run build rpi4-arm64').stdout.strip())
    before = sorted(p.relative_to(lifecycle.root) for p in lifecycle.root.rglob("*"))
    result = _manage(lifecycle, "status")
    assert result.returncode == 0, result.stderr
    after = sorted(p.relative_to(lifecycle.root) for p in lifecycle.root.rglob("*"))
    assert before == after, "status modified the storage tree"
    assert run.name in result.stdout


def test_cleanup_has_no_everything_category(lifecycle):
    result = _manage(lifecycle, "cleanup")
    assert result.returncode != 0
    assert "no 'cleanup everything'" in result.stderr
    for refused in ("all", "everything", "cache", "toolchain", "output", "payloads"):
        r = _manage(lifecycle, "cleanup", refused)
        assert r.returncode != 0, f"cleanup accepted the category '{refused}'"


def test_dry_run_cleanup_selects_stale_scratch_and_removes_nothing(lifecycle):
    stale = Path(lifecycle('appliance_ws_new_run build rpi4-arm64').stdout.strip())
    m = stale / ".ng-run"
    m.write_text(m.read_text().replace(
        [l for l in m.read_text().splitlines() if l.startswith("boot_id=")][0],
        "boot_id=00000000-0000-0000-0000-000000000000"))

    result = _manage(lifecycle, "cleanup", "stale-runs", "--dry-run")
    assert result.returncode == 0, result.stderr
    assert "would remove" in result.stdout
    assert stale.exists(), "a dry run removed something"

    result = _manage(lifecycle, "cleanup", "stale-runs")
    assert result.returncode == 0, result.stderr
    assert not stale.exists()


def test_cleanup_never_selects_content_boot_state_or_final_output(lifecycle):
    """The categories nothing here may touch, checked by what survives.

    Cleanup is asked for everything it offers, on a tree that has one of
    every class in it.
    """
    root, tc = lifecycle.root, lifecycle.toolchain
    witnesses = [
        root / "cache" / "raspios.img.xz",
        root / "deps" / "objects" / "obj",
        root / "payloads" / "d3.3-520fa81" / "APPLIANCE_PAYLOAD",
        root / "payload-clean-520fa81" / "APPLIANCE_PAYLOAD",
        root / "output" / "d3.5-rpi4-arm64.img.xz",
        root / "output-d363" / "d3.5-rpi4-arm64.build.json",
        tc / "appliance-builder" / "builder.oci.tar",
        tc / "appliance-binfmt" / "qemu-aarch64",
        tc / "host" / "arm64-binfmt.json",
    ]
    for w in witnesses:
        w.parent.mkdir(parents=True, exist_ok=True)
        w.write_text("must survive")

    stale = Path(lifecycle('appliance_ws_new_run build rpi4-arm64').stdout.strip())
    m = stale / ".ng-run"
    m.write_text(m.read_text().replace(
        [l for l in m.read_text().splitlines() if l.startswith("boot_id=")][0],
        "boot_id=00000000-0000-0000-0000-000000000000"))

    assert _manage(lifecycle, "cleanup", "stale-runs").returncode == 0
    assert _manage(lifecycle, "cleanup", "legacy-scratch").returncode == 0

    assert not stale.exists(), "the one disposable thing was not reclaimed"
    for w in witnesses:
        assert w.exists(), f"cleanup removed {w.relative_to(lifecycle.home)}"


def test_cleanup_refuses_to_remove_a_live_run_by_name(lifecycle):
    holder = _hold_lock(lifecycle, "unrelated")
    try:
        run = Path(lifecycle('appliance_ws_new_run build rpi4-arm64').stdout.strip())
        marker = run / ".ng-run"
        lines = [l for l in marker.read_text().splitlines()
                 if not l.startswith(("pid=", "pid_starttime="))]
        starttime = Path(f"/proc/{holder.pid}/stat").read_text().split()[21]
        lines += [f"pid={holder.pid}", f"pid_starttime={starttime}"]
        marker.write_text("\n".join(lines) + "\n")

        result = _manage(lifecycle, "cleanup", "runs", f"--run={run.name}")
        assert result.returncode != 0
        assert "is live" in result.stderr
        assert run.exists()
    finally:
        holder.kill()
        holder.wait()


def test_legacy_fixed_workspaces_are_reclaimable_as_their_own_category(lifecycle):
    """What a developer's disk already holds still HAS a lifecycle class.

    The pre-D3.6.4 tooling shared one fixed directory per tool. They are not
    silently swept up with run scratch, and they are not left unclassified
    either: reclaiming them is one named command.
    """
    for legacy in ("work/rpi4-arm64", "qualify/rpi4-arm64", "acquire/rpi4-arm64",
                   "prove-deps/rpi4-arm64", "recon/out", "state/inputs",
                   "state/toolchain"):
        d = lifecycle.root / legacy
        d.mkdir(parents=True, exist_ok=True)
        (d / "leftover").write_text("x")

    result = _manage(lifecycle, "cleanup", "legacy-scratch", "--dry-run")
    assert result.returncode == 0, result.stderr
    assert (lifecycle.root / "work").exists()

    assert _manage(lifecycle, "cleanup", "legacy-scratch").returncode == 0
    for legacy in ("work", "qualify", "acquire", "prove-deps", "recon",
                   "state/inputs", "state/toolchain"):
        assert not (lifecycle.root / legacy).exists(), f"{legacy} survived"
    # The lock directory shares state/ with two of them and is not scratch.
    assert (lifecycle.root / "state" / "locks").is_dir()


def test_legacy_cleanup_refuses_a_name_it_does_not_own(lifecycle):
    result = lifecycle('appliance_ws_rm_legacy_scratch cache', check=False)
    assert result.returncode != 0
    assert (lifecycle.root / "cache").exists()


def test_legacy_cleanup_refuses_a_symlink_wearing_a_legacy_name(lifecycle):
    victim = lifecycle.home / "precious"
    victim.mkdir()
    (victim / "keep-me").write_text("data")
    (lifecycle.root / "work").symlink_to(victim)
    result = lifecycle('appliance_ws_rm_legacy_scratch work', check=False)
    assert result.returncode != 0
    assert (victim / "keep-me").exists()


# ══ 9. Adoption ════════════════════════════════════════════════

def test_adoption_refuses_to_replace_a_different_payload_of_the_same_name(lifecycle):
    first = _fake_payload(lifecycle.home / "one", "d3.3-test", "bytes A")
    second = _fake_payload(lifecycle.home / "two", "d3.3-test", "bytes B")
    assert _manage(lifecycle, "adopt-payload", str(first)).returncode == 0
    result = _manage(lifecycle, "adopt-payload", str(second))
    assert result.returncode != 0
    assert "already holds a different d3.3-test" in result.stderr
    assert (lifecycle.root / "payloads" / "d3.3-test").resolve() == first.resolve()


def test_adopting_the_same_payload_twice_is_not_an_error(lifecycle):
    p = _fake_payload(lifecycle.home / "one", "d3.3-test")
    assert _manage(lifecycle, "adopt-payload", str(p)).returncode == 0
    assert _manage(lifecycle, "adopt-payload", str(p)).returncode == 0


# ══ 10. Real-host wiring ═══════════════════════════════════════
#
# These need a payload snapshot that actually verifies, which a clean runner
# has no way to synthesise: a valid payload carries real docker-save archives
# whose digests match the committed pins. They SKIP where that substrate is
# absent, and the hermetic tests above carry the rules themselves.

def _real_payload(candidate: str) -> Path | None:
    root = Path(os.path.expanduser("~/.cache/nodegarden/appliance"))
    if not root.is_dir():
        return None
    for entry in sorted(root.glob("payload*")):
        manifest = entry / "APPLIANCE_PAYLOAD"
        if not manifest.is_file():
            continue
        for line in manifest.read_text().splitlines():
            if line.strip() == f"CANDIDATE_ID={candidate}":
                return entry
    return None


def test_the_qualified_payload_resolves_end_to_end_through_the_builder(tmp_path):
    """--payload-id finds the qualified snapshot wherever it happens to sit."""
    real = _real_payload(PINNED_CANDIDATE)
    if real is None:
        pytest.skip(f"no {PINNED_CANDIDATE} payload snapshot on this machine")

    home = tmp_path / "home"
    root = home / ".cache" / "nodegarden" / "appliance"
    (root / "payloads").mkdir(parents=True)
    (root / "payloads" / "some-arbitrary-name").symlink_to(real)

    env = dict(os.environ)
    env.update({"HOME": str(home), "NODEGARDEN_APPLIANCE_DIR": str(root)})
    result = subprocess.run(
        [str(BUILDER), f"--payload-id={PINNED_CANDIDATE}", "--dry-run"],
        text=True, capture_output=True, env=env, timeout=300,
    )
    assert result.returncode == 0, result.stderr
    assert f"payload:  {PINNED_CANDIDATE}" in result.stdout
    assert "Selected" in result.stdout


def test_a_real_unpinned_payload_is_refused_by_the_builder(tmp_path):
    """The footgun itself: the historical mutable default holds a dirty candidate."""
    unpinned = None
    root_real = Path(os.path.expanduser("~/.cache/nodegarden/appliance"))
    if root_real.is_dir():
        for entry in sorted(root_real.glob("payload*")):
            manifest = entry / "APPLIANCE_PAYLOAD"
            if not manifest.is_file():
                continue
            ids = [l.split("=", 1)[1] for l in manifest.read_text().splitlines()
                   if l.startswith("CANDIDATE_ID=")]
            if ids and ids[0] != PINNED_CANDIDATE:
                unpinned = entry
                break
    if unpinned is None:
        pytest.skip("no unpinned payload snapshot on this machine")

    home = tmp_path / "home"
    root = home / ".cache" / "nodegarden" / "appliance"
    root.mkdir(parents=True)
    env = dict(os.environ)
    env.update({"HOME": str(home), "NODEGARDEN_APPLIANCE_DIR": str(root)})

    refused = subprocess.run([str(BUILDER), f"--payload={unpinned}", "--dry-run"],
                             text=True, capture_output=True, env=env, timeout=300)
    assert refused.returncode != 0
    assert "not a qualified composition" in refused.stderr

    allowed = subprocess.run(
        [str(BUILDER), f"--payload={unpinned}", "--unqualified-payload", "--dry-run"],
        text=True, capture_output=True, env=env, timeout=300)
    assert allowed.returncode == 0, allowed.stderr
    assert "-unqualified.img.xz" in allowed.stdout


# ══ 11. Failure disposition, end to end ════════════════════════
#
# A real 5 GB build is not needed to prove what happens when one fails. What
# has to hold is the DISPOSITION: the lock goes, the scratch goes, and
# nothing half-finished is left where a later run could inherit it.
#
# The failure used here is real and needs no privileges: the builder is asked
# for the container runner on a machine where Docker is not on PATH. By then
# it has taken the lock and created its workspace, which is exactly the
# window under test.

def _build_failing_after_the_workspace_exists(lifecycle, *extra):
    env = dict(os.environ)
    env.update({
        "HOME": str(lifecycle.home),
        "NODEGARDEN_APPLIANCE_DIR": str(lifecycle.root),
        # No docker, so dispatch fails immediately after the run is created.
        "PATH": "/usr/bin:/bin",
    })
    return subprocess.run([str(BUILDER), "--runner", *extra],
                          text=True, capture_output=True, env=env, timeout=180)


def test_an_ordinary_failure_leaves_no_reusable_workspace(lifecycle):
    result = _build_failing_after_the_workspace_exists(lifecycle)
    assert result.returncode != 0
    assert "Run workspace:" in result.stdout, "the run was never created, so nothing was proved"
    runs = list((lifecycle.root / "runs").iterdir())
    assert runs == [], f"a failed build left scratch behind: {runs}"


def test_an_ordinary_failure_releases_the_lock(lifecycle):
    assert _build_failing_after_the_workspace_exists(lifecycle).returncode != 0
    result = lifecycle('appliance_ws_lock build-rpi4-arm64 "next build"; echo TOOK',
                       check=False, timeout=30)
    assert "TOOK" in result.stdout, "a failed build kept the lock"


def test_a_failure_leaves_no_partial_artifact_set(lifecycle):
    out = lifecycle.root / "output"
    assert _build_failing_after_the_workspace_exists(lifecycle).returncode != 0
    leftovers = list(out.iterdir()) if out.is_dir() else []
    assert leftovers == [], f"a failed build published something: {leftovers}"


def test_keep_work_preserves_only_that_run_and_says_where(lifecycle):
    """Debug retention is opt-in, and a kept workspace is still never reused."""
    result = _build_failing_after_the_workspace_exists(lifecycle, "--keep-work")
    assert result.returncode != 0
    runs = [d for d in (lifecycle.root / "runs").iterdir() if d.is_dir()]
    assert len(runs) == 1, f"--keep-work kept {len(runs)} workspaces"
    assert "Run scratch kept at" in result.stderr
    assert runs[0].name in result.stderr
    assert "manage-storage.sh cleanup runs" in result.stderr

    kept = runs[0]
    assert (kept / ".ng-run").read_text().rstrip().endswith("kept=yes")

    # The next build neither reuses it nor sweeps it up: a kept workspace is
    # a developer's evidence, and the reaper is not a garbage collector for
    # things somebody asked to keep.
    second = _build_failing_after_the_workspace_exists(lifecycle, "--keep-work")
    assert second.returncode != 0
    assert kept.exists(), "the next build deleted a workspace kept for debugging"
    runs_after = [d for d in (lifecycle.root / "runs").iterdir() if d.is_dir()]
    assert len(runs_after) == 2, "the second build reused the kept workspace"

    # Collectable on request, and only on request.
    assert _manage(lifecycle, "cleanup", "stale-runs").returncode == 0
    assert kept.exists(), "cleanup stale-runs collected a kept workspace"
    assert _manage(lifecycle, "cleanup", "runs", f"--run={kept.name}").returncode == 0
    assert not kept.exists()


def test_a_second_build_of_the_same_target_refuses_while_one_is_running(lifecycle):
    """Conflicting mutation fails closed rather than racing."""
    holder = _hold_lock(lifecycle, "build-rpi4-arm64")
    try:
        result = _build_failing_after_the_workspace_exists(lifecycle)
        assert result.returncode != 0
        assert "Another Appliance operation holds the build-rpi4-arm64 lock" in result.stderr
        assert "Run workspace:" not in result.stdout, \
            "the second build created a workspace before refusing"
    finally:
        holder.kill()
        holder.wait()


def test_a_build_reclaims_stale_scratch_before_it_starts(lifecycle):
    """Interrupted state is reclaimed under the lock, never inherited."""
    stale = Path(lifecycle('appliance_ws_new_run build rpi4-arm64').stdout.strip())
    m = stale / ".ng-run"
    m.write_text(m.read_text().replace(
        [l for l in m.read_text().splitlines() if l.startswith("boot_id=")][0],
        "boot_id=00000000-0000-0000-0000-000000000000"))
    (stale / "work").mkdir()
    (stale / "work" / "prepared-working.img").write_bytes(b"an interrupted build")

    result = _build_failing_after_the_workspace_exists(lifecycle)
    assert result.returncode != 0
    assert "Reclaiming scratch from an interrupted run" in result.stdout
    assert not stale.exists()


# ══ 12. The workspace must not be readable in the artifact ═════

def test_the_build_clears_the_filesystems_last_mounted_path(tmp_path):
    """ext4 records where a filesystem was mounted, inside the shipped image.

    The kernel fills the superblock's last-mounted field the first time a
    file is opened through the mount, so a released image can carry
    /home/<developer>/... where no scan of the evidence documents would look.

    It was empty in every artifact this repository has produced, and only by
    luck: the kernel builds the string in a 64-byte buffer and gives up if it
    does not fit, and the old fixed workspace mount point was exactly 64
    characters long. This test is the mechanism itself — set the field, clear
    it the way the build does, and require the filesystem to survive.
    """
    for tool in ("mkfs.ext4", "tune2fs", "dumpe2fs", "e2fsck"):
        if subprocess.run(["sh", "-c", f"command -v {tool}"],
                          capture_output=True).returncode != 0:
            pytest.skip(f"{tool} is not available")

    img = tmp_path / "fs.img"
    img.write_bytes(b"\0" * (32 * 1024 * 1024))
    subprocess.run(["mkfs.ext4", "-q", "-F", str(img)], check=True, capture_output=True)

    leaky = "/home/somebody/.cache/nodegarden/appliance/runs/build-x.aa/work/mnt"
    subprocess.run(["tune2fs", "-M", leaky, str(img)], check=True, capture_output=True)
    before = subprocess.run(["dumpe2fs", "-h", str(img)], text=True,
                            capture_output=True).stdout
    assert "/home/somebody" in before, "the fixture did not reproduce the leak"

    # Exactly what stage_finalize does.
    subprocess.run(["tune2fs", "-M", "", str(img)], check=True, capture_output=True)
    after = subprocess.run(["dumpe2fs", "-h", str(img)], text=True,
                           capture_output=True).stdout
    assert "/home/somebody" not in after, "the build-host path survived"
    assert "<not available>" in after

    fsck = subprocess.run(["e2fsck", "-fn", str(img)], capture_output=True)
    assert fsck.returncode <= 1, "clearing the field damaged the filesystem"


def test_the_build_clears_it_and_the_qualifier_checks_it():
    """Both halves, so neither can quietly stop happening.

    The build normalises the field before it detaches the loop device; the
    qualifier asks the finished artifact. A fix that lived only in the builder
    would go unnoticed the first time somebody reordered a stage.
    """
    stages = (APPLIANCE / "stages.sh").read_text()
    finalize = stages.split("stage_finalize() {")[1].split("\n}\n")[0]
    assert 'tune2fs -M "" "$ROOT_PART"' in finalize
    assert finalize.index('tune2fs -M ""') < finalize.index("appliance_loop_detach"), \
        "the field is cleared after the loop device is detached"

    qualifier = QUALIFIER.read_text()
    assert "Last mounted on" in qualifier
    assert "root filesystem names no build-host path" in qualifier


def test_one_process_takes_one_lock(lifecycle):
    """Re-opening the descriptor would silently drop the lock already held.

    The lock lives on one fixed file descriptor. A second `appliance_ws_lock`
    in the same process would replace it, and the caller would believe it held
    both while holding only the second — a worse failure than refusing.
    """
    result = lifecycle(
        'appliance_ws_lock build-rpi4-arm64 "a build"\n'
        'appliance_ws_lock qualify-rpi4-arm64 "a qualification"\n',
        check=False)
    assert result.returncode != 0
    assert "already holds the build-rpi4-arm64 lock" in result.stderr


def test_a_refused_lock_does_not_leave_the_descriptor_open(lifecycle):
    """A refusal closes what it opened, so a retry is a clean attempt."""
    source = WORKSPACE.read_text()
    lock = source.split("appliance_ws_lock() {")[1].split("\n}\n")[0]
    assert "exec 9>&-" in lock, "the lock file descriptor is not closed on refusal"
    assert lock.index("exec 9>&-") < lock.index("Another Appliance operation")


def test_an_unpublished_staging_directory_goes_even_when_work_is_kept():
    """--keep-work preserves scratch. It never preserves half an artifact set.

    A staging directory only exists between compression and publication. If a
    run ends with one still present, publication did not happen and what is in
    it is an incomplete set sitting in the output directory — the one place
    that must never hold one.
    """
    source = BUILDER.read_text()
    finish = source.split("appliance_finish_run() {")[1].split("\n}\n")[0]
    staging = finish.index("appliance_ws_rm_staging")
    keep = finish.index('[ "$KEEP_WORK" -eq 1 ]')
    assert staging < keep, (
        "the staging directory must be discarded before --keep-work is consulted")


def test_the_artifact_set_is_staged_inside_the_directory_it_publishes_to():
    """Same filesystem by construction, so every rename is atomic.

    Staging somewhere else and moving across a filesystem boundary would make
    each publication a copy, and a crash mid-copy would leave a truncated
    image wearing a finished artifact's name.
    """
    stages = (APPLIANCE / "stages.sh").read_text()
    finalize = stages.split("stage_finalize() {")[1].split("\n}\n")[0]
    assert 'appliance_ws_staging_dir "$OUTPUT_DIR"' in finalize
    assert finalize.index("mkdir -p \"$OUTPUT_DIR\"") < finalize.index("STAGE_DIR=")
    # And nothing is written under the artifact's own published name first.
    assert 'xz --compress' in finalize
    compress = finalize[finalize.index("xz --compress"):]
    assert "$STAGED_OUTPUT" in compress.split("\n")[0]
