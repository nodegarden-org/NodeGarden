# NodeGarden Appliance — retry bridge and Try again (D4.4.2.1)

Status: **D4.4.2 COMPLETE.** Physically qualified on a Raspberry Pi 4 from
a frozen image, including one real-browser Try again (Firefox 155). §11
records the qualification, its scope and its evidence. D4.4.3 then closed
the lifecycle in tests and documentation only
(APPLIANCE_FIRST_BOOT_PRESENTATION.md §7).

D4.4.2.1 lets the first-boot page on port 8090 offer **Try again** while
convergence is failed and waiting for its automatic retry. The only thing it
can cause is the qualified D4.3.1 action: one start of
`nodegarden-appliance-retry-convergence.service`. That helper still decides,
from fresh evidence, whether a retry is allowed.

## 1. Components

| Installed path | Source | Owner and mode |
| --- | --- | --- |
| `/usr/lib/nodegarden-appliance/bridge/` | directory | `root:root 0755` |
| `/usr/lib/nodegarden-appliance/bridge/retry_bridge.py` | `scripts/appliance/recovery/retry_bridge.py` | `root:root 0644` |
| `/usr/lib/systemd/system/nodegarden-appliance-retry-bridge.service` | `scripts/appliance/recovery/` | `root:root 0644` |
| `/etc/systemd/system/multi-user.target.wants/nodegarden-appliance-retry-bridge.service` | symlink to the unit | |
| `/usr/lib/sysusers.d/nodegarden-appliance-retry-bridge.conf` | `scripts/appliance/recovery/nodegarden-appliance-retry-bridge.sysusers` | `root:root 0644` |
| `/usr/share/polkit-1/rules.d/60-nodegarden-appliance-retry-bridge.rules` | `scripts/appliance/recovery/` | `root:root 0644` |
| `/usr/lib/nodegarden-appliance/bootstrap/retry_action.py` | `scripts/appliance/bootstrap/retry_action.py` | `root:root 0644` |
| `/etc/passwd`, `/etc/group` | build-time materialized `nodegarden-retry-bridge` | allocated non-root system UID/GID, own primary group, home `/`, `nologin` |

The bridge has its own library directory, so the D4.3.1 directory
`/usr/lib/nodegarden-appliance/recovery/` still holds exactly
`retry_convergence.py`, and the D4.3.1 qualifier gate for it is unchanged.

Unchanged, byte for byte: `retry_convergence.py`
(`0f2973340b2d4828405a52b700f7d432629547b5e3b6f5f638e72a2e4ff384bd`), its unit
(`b23ce4ab7fd74643c09c9ce63e912cef4596640f3e74ee88b2b15d137ad924dc`), the
convergence unit and script, the D4.0 status reader and writer, the payload and
`identity.pin`.

## 2. Trust boundaries

```text
browser ──GET──▶ :8090 bootstrap (nodegarden-bootstrap, read-only, GET/HEAD)
   │                 renders Try again only when the helper's own pure
   │                 predicates say ALLOW over the page's evidence (advisory)
   │
   └─POST {}──▶ :8091 retry bridge (nodegarden-retry-bridge, no capability)
                     │  systemctl --no-ask-password start --job-mode=fail --
                     │      nodegarden-appliance-retry-convergence.service
                     ▼
                 PID1 ──polkit: this account, this unit, verb "start" only──▶ allowed
                     ▼
                 D4.3.1 helper (root oneshot): full predicate, lock, 60 s
                 per-boot cooldown, then its one ratified convergence start
```

- Port 8090 never executes `systemctl` beyond its existing `show`, never
  proxies the POST and never mutates anything. It still answers only GET and
  HEAD.
- The bridge is independent of Docker, the NodeGarden stack and convergence,
  so it answers precisely when they are unhealthy.
- The bridge implements **no retry rule**. Its limiter is spam control only
  (§6).

## 3. HTTP contract

`0.0.0.0:8091`, IPv4 only, HTTP/1.0, 3-second socket timeout, at most 8
concurrent connections. There's no request logging; each dispatch attempt
logs one line.

| Route | Methods | Anything else |
| --- | --- | --- |
| `/health` | `GET`, `HEAD` → `200 {"status":"ok"}` (bridge liveness only, no CORS) | `405`, `Allow: GET, HEAD` |
| `/api/retry` | `OPTIONS` (preflight), `POST` | `405`, `Allow: OPTIONS, POST` |
| any other path, including a query string or trailing slash | | `404` |

`http.server` itself collapses a leading `//` in the path to `/` before
routing; the request is then checked like any other.

**POST checks, in order.** Nothing is dispatched until every one passes.

1. Path, then method.
2. `Host`: exactly one; a product mDNS name (`nodegarden.local`,
   `nodegarden-N.local`, case-insensitive, the same pattern as the bootstrap
   page's `normal_ui_url`) or an IPv4 literal, with port `8091` spelled
   exactly. IPv6, no port, another port, a trailing dot and leading zeros are
   refused. → `403 forbidden`
3. `Origin`: exactly one, equal to `http://<normalized host>:8090`. Missing,
   `null`, `https`, another host or another port is refused. → `403`
4. `Sec-Fetch-Site`: if present and `cross-site` → `403`.
5. `X-NodeGarden-Request: retry-convergence`, exactly once. → `403`
6. `Content-Type: application/json`, optionally `; charset=utf-8`. → `415`
7. `Transfer-Encoding` present → `400`. `Content-Length` missing → `411`,
   malformed or repeated → `400`, over 64 bytes → `413` (the body is not read).
8. Body: a JSON text whose value is exactly the empty object. Any property,
   any other value, `NaN`, a BOM or invalid UTF-8 → `400`.

**Response schema.** Every non-204 response body is
`{"schema":"nodegarden-appliance-retry-bridge-1","result":"<result>"}`. The
possible results are `accepted`, `not_eligible`, `rate_limited`,
`start_failed`, `unavailable`, `forbidden`, `bad_request`, `not_found`,
`method_not_allowed`, `length_required`, `payload_too_large` and
`unsupported_media_type`. No request value is echoed.

**Every response** carries `Cache-Control: no-store`,
`X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`,
`Content-Security-Policy: default-src 'none'; frame-ancestors 'none'`,
`Cross-Origin-Resource-Policy: same-site` and `Vary: Origin`.

## 4. Host, Origin, CORS and CSRF

- No wildcard. `Access-Control-Allow-Origin` is sent only with the exact
  validated origin, only after Host and Origin pass, and never on a `403`.
  `Access-Control-Allow-Credentials` is never sent.
- An allowed preflight (`OPTIONS /api/retry` with an accepted Host/Origin,
  `Access-Control-Request-Method: POST`, and requested headers a subset of
  `content-type, x-nodegarden-request`) → `204` with
  `Access-Control-Allow-Origin: <origin>`,
  `Access-Control-Allow-Methods: POST`,
  `Access-Control-Allow-Headers: content-type, x-nodegarden-request`,
  `Access-Control-Max-Age: 60`. Any other preflight → `403` with no
  `Access-Control-*` header.
- A cross-site HTML form, `<img>`, `sendBeacon` or `no-cors` fetch cannot
  send `application/json` together with the custom header, so the server-side
  checks refuse it whatever the browser does with CORS. Browsers are not the
  security boundary.
- **Accepted threat.** A raw LAN client can forge `Host` and `Origin`. That is
  accepted: the only thing it can reach is the qualified helper, which allows
  only a pending, retryable, current-boot failure, at most once per 60 s.
- Direct IPv4 works: page `http://192.168.x.y:8090`, bridge
  `http://192.168.x.y:8091`. IPv6 is out of scope.

## 5. Dispatch and helper-result proof

The bridge runs three fixed argvs through `subprocess.run` with no shell, no
request input, `cwd=/`, `stdin` from `/dev/null` and the environment
`LC_ALL=C PATH=/usr/bin:/bin SYSTEMD_COLORS=0 SYSTEMD_IGNORE_CHROOT=1`:

1. `systemctl --no-ask-password show --no-pager --property=InvocationID -- <helper unit>`
   (5 s). If this fails, the bridge doesn't start anything and answers `503 unavailable`.
2. `systemctl --no-ask-password start --job-mode=fail -- <helper unit>` (40 s;
   the helper's `TimeoutStartSec` is 30 s). Synchronous: the helper is a
   oneshot, so this returns when it exits. It goes over the system bus, so
   polkit decides (§7). No `sudo`.
3. Only if (2) exits non-zero:
   `systemctl --no-ask-password show --no-pager --property=InvocationID,Result,ExecMainStatus -- <helper unit>`.

| Outcome | Response |
| --- | --- |
| (2) exits 0 | `202 accepted` |
| new `InvocationID`, `Result=exit-code`, exit 3 | `409 not_eligible` |
| new `InvocationID`, `Result=exit-code`, exit 4 | `429 rate_limited`, `Retry-After: 60` |
| new `InvocationID`, `Result=exit-code`, exit 1 | `503 start_failed` |
| new `InvocationID`, exit 2 or anything else, or `Result` not `exit-code` | `503 unavailable` |
| `InvocationID` unchanged or empty (polkit refused, systemd refused the job, old result) | `503 unavailable` |
| (1) or (3) unreadable or malformed, (2) timed out or could not run | `503 unavailable` |

A helper exit status is mapped **only** when the `InvocationID` changed across
the start, which proves a new helper invocation ran. An old failed invocation
is never re-reported. A successful oneshot may be garbage-collected afterwards,
which is why success is taken from the exit status of (2), not from a
property read.

`202` means only that the helper allowed the retry and systemd accepted the
convergence start job. It never means recovered, ready or healthy.

**Races, accepted.** If another caller (for example root at a shell) starts
the helper at the same moment, `--job-mode=fail` merges or refuses; a changed
`InvocationID` then proves that *a* new helper invocation ran, and its result
is the one reported. A third invocation between (2) and (3) could be the one
read. Both are harmless: the helper is the authority either way.

**`SYSTEMD_IGNORE_CHROOT=1` (retained deliberately).** `systemctl` treats
`start` as an online-only verb: when it believes it runs in a chroot it logs
"Running in chroot, ignoring command" and **exits 0 without doing anything**.
It decides that by comparing `/proc/1/root` with `/`, and
`ProtectProc=invisible` hides `/proc/1` from this unprivileged account. How an
unreadable `/proc/1` is treated has varied between systemd versions. A silent
no-op with exit 0 would become a false `202 accepted`, so the detection is
switched off. The physical qualification confirmed that a real `202`
produced a new helper invocation and a convergence start (§11).

## 6. Bridge limiter (spam control, not authority)

- A non-blocking in-process lock: a request while a dispatch is in flight →
  `429 rate_limited` (no `Retry-After`).
- At least 5 s between dispatch *attempts*, stamped before the attempt, so a
  failing dispatch counts too → `429 rate_limited`, `Retry-After: 5`.
- Refused requests (403/4xx) never consume the interval.
- In memory only; a bridge restart resets it. That is acceptable: the helper's
  60 s per-boot cooldown, untouched, is the retry limit.

## 7. polkit

`60-nodegarden-appliance-retry-bridge.rules`:

```js
polkit.addRule(function (action, subject) {
    if (subject.user === "nodegarden-retry-bridge") {
        if (action.id === "org.freedesktop.systemd1.manage-units" &&
            action.lookup("unit") === "nodegarden-appliance-retry-convergence.service" &&
            action.lookup("verb") === "start") {
            return polkit.Result.YES;
        }
        return polkit.Result.NO;
    }
});
```

- YES only for that account, that action, that unit and the `start` verb:
  exact strict equality, with no wildcard, regex, prefix match or group
  membership.
- Every other request **from the bridge account** is an explicit `NO`:
  `restart`, `stop`, `reload`, `try-restart`, any other unit (convergence,
  Docker, `reboot.target`, `shutdown.target`), any other action. No later rule
  can widen it.
- Every other subject falls through unhandled; the rule changes nothing for
  anyone else.
- polkit resolves `subject.user` from the files-backed account materialized at
  build time (the same reason the bootstrap service uses a static sysuser).
- `polkitd` (126) is in the locked base package set. The stage installs the
  rule into polkitd's vendor directory without changing that directory's owner
  or mode, and creates the directory `root:root 0755` only if it's absent.

## 8. systemd unit

`User=`/`Group=nodegarden-retry-bridge`, `NoNewPrivileges=yes`, empty
`CapabilityBoundingSet=` and `AmbientCapabilities=`, `ProtectSystem=strict`,
`ProtectHome`, `PrivateTmp`, `PrivateDevices`, `ProtectProc=invisible`,
`ProtectControlGroups`, `ProtectClock`, `ProtectHostname`,
`ProtectKernelTunables/Modules/Logs`, `RestrictNamespaces`,
`RestrictRealtime`, `RestrictSUIDSGID`, `LockPersonality`,
`MemoryDenyWriteExecute`, `RemoveIPC`, `SystemCallArchitectures=native`,
`SystemCallFilter=@system-service`, `SystemCallErrorNumber=EPERM`,
`RestrictAddressFamilies=AF_INET AF_UNIX`, `UMask=0077`, `TasksMax=16`,
`Restart=always`, `RestartSec=5s`, `StartLimitIntervalSec=0`,
`ExecStart=/usr/bin/python3 -I -B /usr/lib/nodegarden-appliance/bridge/retry_bridge.py`,
`WantedBy=multi-user.target`, `After=network.target systemd-sysusers.service`.

Deliberately absent: `PrivateNetwork` (it would remove the listener),
`IPAddressAllow`/`IPAddressDeny` (out of scope for D4.4.2.1), `AF_INET6`,
and any `Requires`/`Wants`/`After`/`Before`/`BindsTo` on Docker, nginx,
convergence or `network-online.target`.

Deviations and additions, documented:

- **`SystemCallErrorNumber=EPERM`** is added for parity with the bootstrap and
  helper units: a filtered syscall fails instead of killing the process.
- **`MAX_CONCURRENT_REQUESTS=8`** (the bootstrap uses 16) so that the listener,
  every request thread and one `systemctl` child fit inside `TasksMax=16`.
- `ProtectProc=invisible` is kept; its effect on `systemctl`'s chroot
  detection is handled by `SYSTEMD_IGNORE_CHROOT=1` (§5), not by dropping the
  directive.
- Whether `NoNewPrivileges`, `RestrictSUIDSGID` and the syscall filter leave
  the system-bus/polkit path working can't be proven from source. This
  pass found nothing in the start path that needs setuid, a capability or a
  syscall outside `@system-service`; §11 makes it a physical check.

## 9. The 8090 page: Try again

**Where the code lives.** Everything retry-aware on the page is in
`bootstrap/retry_action.py`. The unchanged D4.3.1 boundary tests
(`test_appliance_retry_convergence.py`) forbid `service.py` and `evidence.py`
from even naming the helper (`retry_convergence`/`retry-convergence`). The
spec requires both the predicate import and the header value
`retry-convergence`. `service.py` therefore loads `retry_action` as an
optional sibling module, and the new tests hold `retry_action.py` to the
same read-only boundary as the D4.3.1 tests hold the bootstrap service: it
runs no command, has no mutation verb and never touches the limiter.

**Advisory eligibility, from the helper itself.** `retry_action` loads the
installed helper by explicit path (`<root>/recovery/retry_convergence.py`,
beside `<root>/bootstrap/`) and calls only its pure `status_decision` and
`unit_decision` (with its `UnitState`), over the page's own evidence. It
applies them only to a current-boot `volatile` record resolved as the status
authority, because that is the only tier the helper reads. There is no second
rule, and a test asserts the advice equals the helper's decisions across a
record × unit-state matrix. Loading the module runs nothing and changes no
bytes. If it can't be loaded, the page offers no Try again and is
otherwise unchanged.

**When the button appears.** All must hold: the presentation is
`retryable_failure`; the advisory predicate says ALLOW (so the convergence
unit is `activating/auto-restart` with a non-terminal failed exit); the
request `Host` is exactly one valid `<mDNS name or IPv4>:8090`; and the
browser has `fetch` (the button is `display:none` until the retry script adds
`ng-can-retry` to the document). It never appears for terminal, persistent,
latched, derived, ready, starting, preparing or waiting states.

**CSP.** For a valid Host only, the page's CSP becomes
`script-src 'sha256-<PAGE_SCRIPT>' 'sha256-<retry SCRIPT>'` and
`connect-src 'self' http://<host>:8091`, and the page carries the retry
script and a `role=status` note. For any other Host, including a missing or
repeated one, the page keeps exactly the D4.4.1 CSP, script and markup, with
no bridge origin and no retry action. Every non-page response keeps the base
CSP. `form-action 'none'` and all other directives are unchanged; there's no
`unsafe-inline` for script. Both hashes are computed from the final script
bytes at import time.

**Behaviour.** The click disables the button and sets `aria-busy="true"`, then
POSTs `{}` to `http://<location.hostname>:8091/api/retry` with
`Content-Type: application/json`, `X-NodeGarden-Request: retry-convergence`,
`credentials: 'omit'`, `mode: 'cors'`, `redirect: 'error'` and a 45 s abort.

| Bridge answer | Page |
| --- | --- |
| `202` | note "Trying again…", immediate re-read of `/` |
| `409` | no note; immediate re-read (silent reconcile) |
| `429` | "NodeGarden is already trying again." |
| `503`, any other status, network failure, bridge down | "Couldn't request a retry right now. NodeGarden will still try again automatically." |

The script never renders a state: it writes only the note's text. Every
subsequent state comes from the server-rendered `GET /`. "Trying again…" is
browser-local presentation. It has no authoritative `recovering` state behind
it (APPLIANCE_FIRST_BOOT_PRESENTATION.md §7.4). The script asks the
existing refresh script for an immediate poll through a `ng-refresh` event.
A poll already in flight is followed by one more. Bridge unavailability never
becomes an appliance failure state, and the page works fully without 8091.
The note sits outside the swapped verdict region, and focus moves to it if
the button it replaced disappears while focused. Reduced motion, the
disclosure, keyboard focus and the responsive layout are unchanged (the
button is full-width on narrow screens, like the ready link).

## 10. Image integration

`stage_install_firstboot` (D3.4/D3.5 profiles only) checks every input and
refuses before touching the image if an input is missing. It also refuses if
the bridge account, sysusers config, polkit rule or enablement link already
exists, or if the rules path is a symlink or not a directory. It installs the
files in §1 and materializes the account with a second, separately named
invocation of the target's own `systemd-sysusers` (after the bootstrap one,
restoring the shadow database modes after each). It then checks the account
is unique, non-root, distinct from `nodegarden-bootstrap`, `/`/`nologin` and
free of supplementary groups, and enables the unit with an exact wants-link.

Stage 90 fails a D3.4/D3.5 build without the unit, the wants-link, the bridge
and `retry_action.py` files, the account or the rule. It fails a D3.2/D3.3
build that carries any of them.

`qualify-appliance-image.sh` adds a D4.4.2.1 level that checks:

- content hashes against source, and `root:root 0644` modes;
- the bridge directory holds exactly `retry_bridge.py`;
- `polkitd` is installed (`dpkg-query`);
- the rules directory is writable only by root/polkitd, and no other rule
  names the account;
- the account contract;
- the exact wants-link and offline `is-enabled`;
- the complete sandbox directive set, with no network filter and no stack
  dependency;
- the bind constants and the single helper unit name.

`systemd-analyze verify` covers the bridge unit with the others. The D4.3.1
level is unchanged.

## 11. Physical qualification (D4.4.2 closeout)

D4.4.2 was qualified on a Raspberry Pi 4 from one frozen image. Machine
evidence stays outside the repository and is identified here by seal.

**Image and source provenance.**

```text
COMPRESSED_SHA256   = 1bc1e635fccb06fe7ddb3e8891b84cf6155c81844b5d9c9340de1f4f27e6c0d0
UNCOMPRESSED_SHA256 = fe76c540c216df1312270377502f87edbf873bc16b042c7f5257714fe2a258c9
image-build source authority = 6b2afac2636e2092889e9d740f5f091e0e68267a61dfc93df88e03bbf1e8cbfd
image-build source tree      = 6f5baec8e691c6da37efe10bb02dc0621cae939e   (base a6c5535)
successor qualifier tree     = 3923ed56e27bb962e47edafb92110bfd3b26a0fa
```

The image was built from `6f5baec8`, not from the successor tree. The
successor tree changes only `scripts/appliance/qualify-appliance-image.sh`
(a host-side qualifier that is not installed in the image) and
`hub/tests/test_appliance_image_builder.py`. It fixes two qualifier defects
that stopped the first static run. All runtime files are byte-identical in
both trees, and the payload pin is unchanged. The successor qualifier passed
the frozen image with **304 PASS / 0 FAIL** (evidence seal
`9dc5cd6f0e39973a3cd35f1c1f711a2e6709b71723520be21b184dc0cdd0a431`).

**Failure injection.** The retryable `docker_unavailable` failure came from
the D4.4.2 physical qualification plan:

```text
systemctl mask --runtime --now docker.socket docker.service
systemctl restart --no-block nodegarden-appliance-converge.service
```

D4.3.1 qualified the helper's retry semantics in a VM
(APPLIANCE_RETRY_CONVERGENCE §8). There is no accepted D4.3.1 physical
Docker-failure run, and this injection is not one.

**Evidence model on systemd 257.**

- A successful oneshot helper may be unloaded by PID1 once it finishes. A
  later `systemctl show` then reports an empty `InvocationID` with default
  properties. The completed helper invocation, its success and its ALLOW line
  are therefore taken from journald: PID1's `INVOCATION_ID` and the helper
  process's `_SYSTEMD_INVOCATION_ID`. The bridge itself is unaffected (§5): it
  reads `InvocationID` immediately around its own start and takes success
  from the exit status of that start.
- `Scheduled restart job immediately on client request` in convergence's
  journal is **positive** evidence of the manual retry path. It is not an
  autonomous `RestartSec` retry.
- The helper writes ALLOW after its `systemctl start` request was accepted,
  so its journal stamp may trail PID1's client-request marker by a few
  milliseconds.

**AUTO_QB r1 (formal verdict FAIL, unchanged).** The first automated Q-B run
(evidence seal
`93cd28a2925a7740f6a1a864fe90f73d0a0e1c0eabc074ca23392656b3815390`) ended
`FAIL` on gates R2, R4 and R8. A sealed forensic replay of that evidence found
that the harness had read `systemctl show` after the helper was unloaded and
had treated the client-request marker as an autonomous restart. It classified
the run as `HARNESS_FALSE_NEGATIVE`, and the product path re-evaluated as
PASS. The r1 verdict and evidence were not amended.

**AUTO_QB r2 (PASS).** The harness-only fix r2 reproduced the same physical
product path with a formal PASS: `READY_AFTER_RETRY`, Q-C bridge limiter PASS,
product invariants PASS before and after, Docker restored.

**Browser Q-K (PASS).** Merged verdict PASS,
`QK_REASON=PI_TECHNICAL_PATH_PASS+OPERATOR_BROWSER_CONFIRMATION_PASS`, run
nonce `ac2cdb3766ed2e19ee82ff02343b1c47`, Firefox 155.0 on a LAN laptop. In
the retryable `docker_unavailable` state, Try again was visible and a human
clicked it exactly once. The page showed "Trying again…", the browser's
request reached :8091 and the bridge answered `202`. The polkit/helper path
ran, convergence retried immediately and reached authoritative READY, and the
normal page returned. The single :8091 peer was the laptop's own source
address, and the harness sent no retry request. Self-audit, product
invariants before and after, and the Docker restore all passed.

```text
Pi evidence seal       dc988c00b4c8965da4f83cb5284195ec1b3f33351295b3394f3512e51bb92346
operator evidence seal cdd5d80dde7ba8898288f140bdaf24d232e3c005e8350bced6ca2003d311e2dc
merged Q-K seal        bdcf66cdcacb50aef5f16428e4147d6c89e6b73c24bb89eed6d22b8bd93a3b69
```

**Final clean recheck.** The frozen image was reflashed, which removed the
qualification-only :8092 status listener. Raw readback matched `fe76c540…`.
A clean cold boot passed, `:8091/health` returned `200`, a valid retry in the
ready state returned `409 not_eligible`, and :8092 refused the connection. The
normal Ready "Open NodeGarden" link reached the Hub. A transient `404` seen while
Q-K was shutting down did not reproduce on the clean appliance and needs no
product action.

**Outcome.** No product defect was found and no image rebuild is required.
D4.4.2 is complete. D4.4.3 followed and changed no runtime or browser byte,
so this evidence remains the physical authority for the frozen image.

**Scope of the accepted evidence.** Before any image existed, this section
listed seven physical items. The accepted evidence covers them as follows:

| Item | Accepted evidence |
| --- | --- |
| 1. polkit + systemd: unprivileged `start` of the helper | Covered (AUTO_QB r2, Q-K). Refusal of the other verbs and units is not part of the recorded evidence. |
| 2. Dispatch outcomes on PID1 | `202` with a new helper invocation and a convergence start: covered. Ready-state `409`: covered. Helper-cooldown `429` on PID1: not recorded. |
| 3. Sandbox compatibility | The unit starts and dispatches under its full hardening: covered. `TasksMax=16` under concurrent load: not recorded. |
| 4. Independence from Docker and convergence | Covered: the bridge served the retry with Docker masked and convergence failed. |
| 5. Browsers | Firefox 155.0 only. Chromium, a phone browser and the full `nodegarden.local` × IPv4 matrix are not part of the accepted evidence. |
| 6. Base image polkit facts | Covered by the static qualifier and by polkit authorizing the real start. |
| 7. Bridge down | Not recorded. |

The D4.4.2 acceptance does not claim the items marked "not recorded". They
remain open physical checks for a later pass. Their owners are listed in
APPLIANCE_FIRST_BOOT_PRESENTATION.md §7.6.
