# NodeGarden Appliance — local retry-convergence control plane (D4.3.1)

Status: qualified under real PID1, including the ratified per-boot manual-retry
cooldown (§5). The qualified implementation is commit `ea53cde`; see §8 for
the accepted qualification result.

D4.3.1 gives the appliance exactly one privileged recovery action:
**retry convergence now**, when, and only when, the convergence worker has
failed retryably in this boot and systemd is already waiting to retry it.
It is local only. No HTTP route, socket, Polkit rule or UI reaches it yet;
that is D4.4's to design. (Since D4.4.2.1 the retry bridge reaches it, without
changing it; see §9.)

## 1. Components

| Installed path | Source | Mode |
| --- | --- | --- |
| `/usr/lib/nodegarden-appliance/recovery/retry_convergence.py` | `scripts/appliance/recovery/retry_convergence.py` | root 0644 |
| `/usr/lib/systemd/system/nodegarden-appliance-retry-convergence.service` | `scripts/appliance/recovery/nodegarden-appliance-retry-convergence.service` | root 0644 |

One runtime path, created by the unit's `RuntimeDirectory=` and used by
nothing else: `/run/nodegarden-appliance-recovery/` (root 0700), holding
`retry-convergence.state` and `retry-convergence.lock` (§5).

Installed by `stage_install_firstboot` for the D3.4 first-boot and D3.5
hygiene profiles only. The unit has no `[Install]` section and no link of
any kind, so it is `static`: it runs only when explicitly started
(`systemctl start nodegarden-appliance-retry-convergence.service`, as root).

## 2. The helper

Argument-less. Any argument is refused (exit 2) before anything is read.
The target unit and both `systemctl` command lines are constants. No value it
reads ever becomes a command argument, a path or code.

It reads, afresh on every run:

1. the current volatile record `/run/nodegarden-appliance/status`, through
   the production D4.0 `status.read_record` (never `status.resolve`, never
   the persistent tier, never D4.1 JSON, never prior-boot history);
2. the kernel boot id;
3. `LoadState, ActiveState, SubState, Result, ExecMainStatus` of
   `nodegarden-appliance-converge.service`, with one `systemctl show`.

Then it evaluates the ratified D4.3.0 predicate (§3) and, on ALLOW, its own
per-boot manual-retry cooldown (§5). If both pass it runs exactly

    systemctl start --no-block --job-mode=fail -- nodegarden-appliance-converge.service

and nothing else. It never runs `restart` or `reset-failed`, never writes
status or history, and schedules nothing. The only thing it writes anywhere is
its cooldown reservation, in its own `/run` directory.

| Exit | Meaning |
| --- | --- |
| 0 | ALLOW; systemd accepted the start job |
| 1 | ALLOW; `systemctl start` failed — the reservation is kept |
| 2 | refused: unexpected arguments |
| 3 | DENY, or the limiter itself was unusable; nothing started |
| 4 | rate limited: authorized, but inside the 60 s manual cooldown |

This is a local exit contract, not a D4.4 API. A successful manual retry is a
SUCCESSFUL helper invocation: the unit is never left failed on purpose.

One decision line per run goes to stderr, and so to the journal.

## 3. Authorization predicate

Default DENY. ALLOW only if every condition holds.

Status (current volatile record only):

- present, and valid under the production D4.0 parser;
- `BOOT_ID` equals the live kernel boot id;
- `STATE=failed`, `RETRYABLE=true` (exactly), `SOURCE=converge`,
  `ACTION_REQUIRED=none`;
- `REASON` is `docker_unavailable` or `service_convergence_failed`.

`DETAIL` and timestamps are never consulted.

Live unit:

- `LoadState=loaded`;
- `ActiveState=activating` and `SubState=auto-restart` — waiting for the
  automatic retry, not running, not stopped, not failed;
- `Result=exit-code`;
- `ExecMainStatus` is neither 0 nor terminal (20, 21, 22, 23 — the unit's
  `RestartPreventExitStatus`).

A missing, unreadable or malformed input is DENY. A running worker is DENY:
`systemctl start` would be a harmless no-op there, but the helper must not
report a retry it did not initiate.

## 4. Ordering and races

Convergence itself stays systemd's to serialize: it never runs two workers
(D4.3.0 findings 4 and 7), so an interleaving can at worst turn the start into
a no-op on a worker that has just auto-restarted, and `--job-mode=fail` never
replaces a queued job.

Every run follows one order. Nothing after step 7 can turn a DENY into an
action, and nothing before step 8 can consume the cooldown.

1. refuse unexpected arguments — before anything is read;
2. read the current volatile record;
3. validate it with the production D4.0 parser;
4. check `BOOT_ID` against the live kernel boot id;
5. check `STATE`, `RETRYABLE`, `SOURCE`, `REASON`, `ACTION_REQUIRED`;
6. read live convergence-unit state (`systemctl show`);
7. re-read the record; it must be identical (the D4.3.0 snapshot guard);
8. take the exclusive limiter lock, non-blocking;
9. re-read the record once more under the lock; still identical;
10. read the cooldown reservation;
11. inside the window → `RATE_LIMITED`, and convergence is not called;
12. otherwise reserve the current monotonic reading;
13. issue the one ratified `systemctl start`;
14. release the lock (closing the descriptor; process exit releases it anyway).

The lock (`flock` on `retry-convergence.lock`) serializes helper invocations
and the cooldown state, nothing else. It is local, root-owned, volatile, not a
daemon, and emphatically not a second convergence lock. It is taken
non-blocking because a concurrent manual request IS a second manual action
inside the window: contention is a rate-limit denial, not a queue.

## 5. Rate limit — per-boot monotonic cooldown

**Contract.** At most one manual retry is *dispatched* every **60 seconds**,
per boot. The limiter is the helper's, not systemd's.

| Property | Value |
| --- | --- |
| Minimum interval | 60 s |
| Clock | `time.monotonic_ns()` — never wall clock, file mtime or status timestamps |
| State | `/run/nodegarden-appliance-recovery/retry-convergence.state` |
| Lock | `/run/nodegarden-appliance-recovery/retry-convergence.lock` (`flock`, non-blocking) |
| Lifetime | per boot; `/run` is tmpfs |
| Contents | `SCHEMA`, `BOOT_ID`, `MONOTONIC_NS` |
| `BOOT_ID` authority | the production `status.valid_field("BOOT_ID", …)` — one definition of the field, never a second copy of its shape |

State evaluation, all of it fail-closed:

| Reservation | Result |
| --- | --- |
| absent | no previous manual retry — may proceed |
| canonical `BOOT_ID` ≠ live boot id | stale per-boot state — may proceed; replaced by the action |
| valid, elapsed ≥ 60 s | may proceed |
| valid, elapsed < 60 s | `RATE_LIMITED`; convergence is not called |
| malformed | fail closed; no action; the file is left as found |
| noncanonical `BOOT_ID` | malformed, not stale — fail closed; no action; the file is left as found |
| monotonic reading in the future | fail closed; no action |

### Why not systemd's `StartLimit` on the helper unit

D4.3.0 recommended `StartLimitIntervalSec=60` / `StartLimitBurst=1` on the
helper unit (finding 8). The D4.3.1 source review disqualified it. Observed on
systemd 257.13 — the target version — with runtime-only static oneshot units,
`StartLimitIntervalSec=6`, `StartLimitBurst=1`:

| Unit outcome | Immediate 2nd/3rd start | After the interval |
| --- | --- | --- |
| exit 0 → `inactive/dead` (the ALLOW path) | **ran** (3 runs in about 1 s) | ran |
| exit 3 → `failed` (the DENY path) | refused, did not run | ran; no `reset-failed` needed |

The mechanism is garbage collection: an inactive, unreferenced unit is unloaded
and its in-memory start counter goes with it, while a failed unit stays loaded.
So the limiter held only on the path that never reaches convergence, and was
worthless on the one that does. That finding is kept, not hidden: it is why the
unit now sets `StartLimitIntervalSec=0`, so no second limiter can refuse a
start behind the cooldown's back. A start limiter is also the wrong shape for
this action — it counts *requests*, so denied requests would delay a later
legitimate retry.

### Why a successful action is not left failed

Leaving the helper unit failed after a successful retry would make the start
limiter hold, and was rejected: it would give the caller false failure
semantics, pollute systemd and journal state, complicate D4.4, and make a
working recovery action look broken to an operator. A successful manual retry
exits 0 and the unit ends `inactive/dead`, as a oneshot should.

### Why the cooldown lives in `/run`

The window is a property of *this boot*: a reboot is a new machine state, and
a device that has just rebooted must be able to ask for a retry immediately.
`/run` is tmpfs, so the state cannot outlive the boot even by accident, and
nothing persistent is ever written. `RuntimeDirectory=` with
`RuntimeDirectoryPreserve=yes` gives exactly the required lifetime: the
directory is *not* removed when the unit stops, so it survives a successful
exit, the unit going inactive, unit garbage collection and `daemon-reload`, and
is gone after reboot. `RuntimeDirectoryMode=0700` keeps it root-only, and the
helper re-checks that at every run — it refuses to use a limiter directory that
is not a directory owned by its own euid with no group or other bits, and
refuses to follow a symlink for the directory or any file in it. (`man
systemd.exec`, systemd 257.13; directive behaviour spot-checked on 257.13.
Reboot clearance is confirmed by the PID1 qualification, §8.)

### Why automatic retry is unaffected

The cooldown limits *manual* actions only. Automatic convergence retry is
`nodegarden-appliance-converge.service`'s own, through its unchanged
`Restart=on-failure` / `RestartSec=60s` / `RestartPreventExitStatus=20 21 22 23`.
D4.3.1 changes nothing about that unit, adds no timer and schedules nothing, so
a rate-limited or denied manual request can never strand convergence: the
automatic retry still fires. This limiter is not a retry scheduler.

### Why a denied request does not consume the cooldown

The cooldown limits actions, not requests. A DENY never reaches convergence, so
letting it consume the window would let a stream of unauthorized or ill-timed
requests delay the one legitimate retry an operator is entitled to. The limiter
is therefore consulted only after the whole predicate has already said ALLOW,
and a DENY never opens, creates or touches the limiter state at all.

### Why the reservation is taken before the action

If the helper started convergence and then died before recording the
reservation, the very next invocation would be free to start a second manual
retry — exactly what the limiter exists to prevent. So the reservation is
written first. The consequence is accepted and deliberate: if the reservation
is written and the `systemctl start` then fails, the reservation **stays**
(exit 1). That may defer another manual attempt by up to 60 s, while automatic
convergence retry remains available throughout. A reservation is never rolled
back.

## 6. Hardening

Root (starting a system unit is root's privilege), with an empty capability
bounding set, `NoNewPrivileges`, `ProtectSystem=strict` with the limiter
runtime directory as its only writable path (no `ReadWritePaths`),
`PrivateNetwork` and `AF_UNIX` only, no Docker socket, `Restart=no`, a 30 s
start timeout, and the same kernel, namespace and syscall restrictions as the
bootstrap service.

## 7. Boundaries

The D4.1 bootstrap status service is unchanged and stays read-only: GET and
HEAD only, one `systemctl show`, no write path, no new privilege, and no reach
into the limiter — it cannot read, create or clear the cooldown.

D4.2/D4.2.1 convergence semantics, the convergence unit and the status writer
are untouched. No daemon is introduced.

## 8. PID1 qualification

D4.3.1 v2 passed qualification on Debian 13 with systemd 257.13 running as
real PID1. The qualified implementation is commit `ea53cde`, and the qualified
worktree authority is
`86cabef3b4f03a54c42a5b3f860504b8d1f0a7f70bf2bec459fd86be27c2c657`
(`86cabef3...`). Qualification preserved the real 60-second timing; no timing
compression was used. Case H crossed a real reboot and confirmed that reboot
clears the per-boot cooldown state.

The complete A-J matrix passed. K1 and K2 passed, as did the concurrency,
bootstrap-readonly and systemd-verify checks. Product regressions were 0, and
the evidence seal verified. The accepted evidence is:

    ~/nodegarden-d4.3.1-evidence/86cabef3b4f03a54c42a5b3f860504b8d1f0a7f70bf2bec459fd86be27c2c657/20260924T072151Z

This documentation update is post-qualification only. It does not alter the
qualified production bytes.

## 9. D4.4.2.1 caller: the retry bridge

D4.4.2.1 adds one caller and changes nothing here. The unprivileged
`nodegarden-appliance-retry-bridge.service` (port 8091) runs exactly
`systemctl --no-ask-password start --job-mode=fail --
nodegarden-appliance-retry-convergence.service`. It is authorized by one
polkit rule for its own account, that unit and the `start` verb only. The
bridge implements no retry rule. It maps this helper's exit contract (§2) to
HTTP only when the unit's `InvocationID` changed across the start. The
first-boot page loads this module by path to call only the pure
`status_decision` and `unit_decision` for its advisory button, and never the
mutation path. The helper, its unit, its directory and its cooldown are
byte-for-byte unchanged, and so is the existing D4.3.1 test suite. See
[APPLIANCE_RETRY_BRIDGE.md](APPLIANCE_RETRY_BRIDGE.md).

The §8 qualification ran in a VM. There is no accepted D4.3.1 physical
Docker-failure injection. The physical `docker_unavailable` injection that
exercised this helper on a Pi (`systemctl mask --runtime --now docker.socket
docker.service`, then `systemctl restart --no-block
nodegarden-appliance-converge.service`) belongs to the D4.4.2 physical
qualification plan. There, convergence's journal line "Scheduled restart job
immediately on client request" is positive evidence of the manual retry path,
not an autonomous `RestartSec` retry. A completed helper invocation is
identified from journald `_SYSTEMD_INVOCATION_ID`, not from a later
`systemctl show`. See APPLIANCE_RETRY_BRIDGE.md §11.
