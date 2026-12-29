# NodeGarden Appliance — Wi-Fi onboarding authority (D4.5)

Status: **D4.5.1, D4.5.2a-1, D4.5.2a-2, D4.5.2a-3 and D4.5.2a-4 implemented
in source. The Closed-Alpha onboarding contract (§14–§21) is frozen.
Physical qualification under §21 remains open.** The
qualification tooling record (private record)
documents an image readback and a stop during the r7 layout check.
The I3-B VM results (private record)
cover tooling only. The G12 stop condition (private record)
applies before any W4/W5 attempt. The risk decision, final tooling identity
and separate campaign authorization remain open. The ownership snapshot
in §2 predates the importer and radio owner. Source-only statements in
implementation records describe those milestones.

This document is the tracked D4.5
authority. It records what D4.5.0 discovered, the product and security
decisions taken from it, and the prerequisite work D4.5.1 landed so that a
guided Wi-Fi onboarding component can later be built without breaking the
address a garden already runs on.

**Current canonical Closed-Alpha design (§14):** Wi-Fi is provisioned at
flash time. A guided NodeGarden SD-prep tool writes the v1 artifact (§13) to
the boot FAT; a root-owned importer on the Pi imports it before
NetworkManager starts, establishes the regulatory country before any RF is
enabled, and scrubs the artifact. There is **no setup access point** in
Closed Alpha. Recovery is Ethernet, or re-running the SD-prep tool. Sections
§7 and §9 below describe the setup-AP path as it was investigated; where they
conflict with §14–§21, §14–§21 govern for Closed Alpha.

D4.5.2a-1 establishes the boot-FAT Linux access boundary (§12) before any
flash-time Wi-Fi artifact or importer exists. This is source implementation
only: no new appliance image or physical/runtime qualification is claimed.

D4.5.2a-2 defines the version-1 flash-time Wi-Fi provisioning artifact and a
pure codec for it (§13). It reads no file and changes no network, radio or
image state; import, NetworkManager and radio ownership come later.

D4.5.1 changes no radio state and adds no service. Nothing in it turns Wi-Fi
on, and the physical behaviour of the current appliance image is unchanged,
because no setup access point exists yet.

The D4.5.2 authority freeze (§14–§21) changes documentation only. It adds no
importer, unit, tool, marker file or image change; those are D4.5.2a-3 and
D4.5.2a-4 (§20). D4.5.2a-4 adds the SD-prep tool and the boot-FAT
capability marker the builder writes (§19.4), in source only.

## 1. Purpose of D4.5

An appliance that has never seen a network is a dead end today. It boots,
convergence cannot find a LAN address, and the installer waits — correctly
and indefinitely — for one to appear. The owner has no way to tell the
appliance which Wi-Fi network to join, because every path that could have
carried that instruction is deliberately closed (§4).

D4.5 exists to close that dead end: a first-time owner with no Ethernet cable
must be able to get the appliance onto their home Wi-Fi. D4.5 does **not**
exist to manage networking in general.

## 2. Current network ownership

Frozen from the D4.5.0 discovery of the shipped image:

| Function | Owner |
| --- | --- |
| Network configuration and radio state | NetworkManager 1.52.1-1+rpt4 |
| Wi-Fi supplicant | `wpa_supplicant`, driven by NetworkManager |
| DHCP client | NetworkManager's internal client |
| DHCP/DNS for shared or AP mode | `dnsmasq`, spawned by NetworkManager |
| mDNS / `.local` | `avahi-daemon` |
| LAN address selection for NodeGarden | `install.sh` (§6) |
| READY | convergence / current-boot status only (D4.4) |

**NetworkManager remains the OS network authority.** No NodeGarden component
may become a second network manager. Specifically, D4.5 will not introduce
`hostapd`, will not take ownership of a standalone `dnsmasq`, and will not
introduce `iwd`.

Wi-Fi currently has no product owner. D4.5 gives it exactly one.

## 3. The shipped image, as verified

The distributable image has, and must continue to have after D4.5.1:

- `rfkill` `default_state=0`;
- NetworkManager `WirelessEnabled=false`;
- no saved wlan rfkill state **in the distributable image**;
- no Wi-Fi profile in `/etc/NetworkManager/system-connections`;
- no legacy `wpa_supplicant.conf`;
- no `hostapd` service;
- no standalone `dnsmasq` service;
- no `iwd`;
- `/etc/netplan` empty (D4.5.0 physical manifest);
- cloud-init and `userconfig` deliberately disabled.

D4.5.1 does not change any of these image-build facts. It adds a hygiene
assertion for the `/etc/netplan` one (§8), which was previously unchecked.

The absence of a saved wlan rfkill state is **not a post-boot invariant**.
D4.5.1a physical qualification showed that the qualified cold boot created
the runtime persistence entry `platform-fe300000.mmcnr:wlan` while Wi-Fi
remained
soft-blocked and disabled in NetworkManager. `systemd-rfkill` persistence is
therefore observed runtime state, not NodeGarden product authority.

### 3.1 Radio state is outside D4.5.1b ownership

NodeGarden does not own radio state in this stage. The image contains
upstream Raspberry Pi OS radio-off configuration; absence of saved WLAN
rfkill state describes that image only. It does not establish why the radio
remains off after boot and must not be enforced as a runtime invariant.

The authoritative D4.5.1a observations and sealed Q1 **REVIEW** are recorded
in §9.2. `systemd-rfkill` created a WLAN persistence entry while `wlan0`
remained soft-blocked and NetworkManager reported `WirelessEnabled=false`.
It must not be masked or disabled. Global country `00` / DFS-UNSET and
phy#0 country `99` / DFS-UNSET did not establish the requested country `DE`.
Explicit regulatory-country ownership remains deferred to later Wi-Fi work
and r2 Q4.

D4.5.1b observes LAN candidates only. It does not enable Wi-Fi, unblock
rfkill, create profiles or APs, set a regulatory country, add onboarding
services, or touch nftables. Its qualification is source-only; it neither
rebuilds the image nor revises the sealed physical verdict.

## 4. Provisioning paths that stay closed

- **cloud-init / Raspberry Pi Imager customisation remains disabled.** It is
  not the NodeGarden onboarding path, and re-enabling it would reintroduce a
  seed surface that D3.5 hygiene exists to keep out of the image.
  The Closed-Alpha flash-time artifact (§14) is not that path: it is one
  narrowly defined data file (§13), written only by the NodeGarden SD-prep
  tool (§19) and consumed only by the NodeGarden importer (§16). No
  Raspberry Pi OS legacy FAT provisioning file (`ssh`, `ssh.txt`,
  `userconf.txt`, `wpa_supplicant.conf`, `user-data`, `meta-data`,
  `network-config`, `firstrun.sh`) is created by the tool or honoured by the
  importer.
- **No new first-boot-complete marker.** D4.4 already owns first-boot
  lifecycle state; onboarding must not add a parallel one.
- **Changing Wi-Fi later, from the normal Hub, is out of scope for D4.5**
  (W14). D4.5 covers first-time onboarding only. An appliance that has
  already joined a network and wants to move to a different one is a separate
  piece of work with its own authority.

## 5. Owner boundaries

- Guided Wi-Fi onboarding will have **one** owner component.
- Convergence stays ignorant of Wi-Fi implementation details. It asks whether
  the appliance is network-usable (§6); it never asks how.
- **READY remains owned solely by convergence / current-boot status.**
  Onboarding never writes READY and never gates it.
- Internet access must not be required for local NodeGarden readiness. A
  garden on a LAN with no upstream is a working garden.

## 6. "Network-usable", defined

The appliance is network-usable when `install.sh` can name exactly one
unambiguous IPv4 LAN address for it — the address ESP32 nodes will be flashed
with and the address the Hub UI is reached at.

A candidate address qualifies only if all of the following hold:

1. it is on a global-scope IPv4 interface;
2. the address is routable-ish: not `0.0.0.0/8`, not loopback, not
   `169.254.0.0/16` link-local, not multicast or above;
3. the interface is not virtual or overlay infrastructure — `lo`, `docker*`,
   `br-*`, `veth*`, `virbr*`, `tailscale*`, `wg*`, `tun*`, `tap*`, `zt*`,
   `nebula*`, `podman*`, `cni*`, `flannel*`;
4. **the interface is not the NodeGarden setup interface (§7).**

If a default route exists, the lowest-metric non-excluded interface carrying
a candidate decides; the result must still be a single address. With no
default route, exactly one candidate overall is accepted. Anything else is
ambiguous, and an ambiguous appliance waits rather than guessing.

Ethernet and normal Wi-Fi **station** mode are both fully valid sources of a
network-usable address. `wlan0` in station mode is a first-class LAN
interface and is never excluded.

### 6.1 Selection and reachability are different questions (D4.5.1b)

The paragraph above describes **seed selection**: can exactly one address be
named for `HUB_ADDRESS`. Later-boot READY asks a different and weaker
question: is there at least one valid current-boot LAN candidate, as well as
a healthy local runtime stack.

D4.5.1b gates later-boot READY on one snapshot from `list_hub_candidates`,
never on `detect_hub_address` succeeding. Route preference can select an
address even when several candidates exist; that selection is not current
multi-interface truth. Two or more candidates pass the LAN gate regardless
of routes. This observation does not prove client-to-appliance connectivity.
HUB seed provenance and correction remain deferred.

The initial LAN gate precedes stack convergence. Health checks then run,
followed by another LAN observation immediately before READY. If LAN has
disappeared, convergence waits and repeats health after LAN returns. The
fresh installer path is unchanged.

### 6.2 `.appliance-network` v1 cannot describe a dual-homed appliance

A deliberate, documented limitation rather than an oversight.

Schema `nodegarden-appliance-network/1` admits exactly two shapes. `ready`
requires a usable IPv4 in `hub_address`; `waiting_for_network` requires
`hub_address` to be **empty** and carries a reason from
`{no_lan_address, ambiguous_lan_address}`. There is no way to say *"the LAN
is usable but no single address was selected."*

Both available encodings of that state are wrong:

* `ready` is refused by the reader without a usable IPv4, and choosing just
  one of several candidates would conceal the current multi-interface state;
* `waiting_for_network` / `ambiguous_lan_address` is representable, but its
  presentation copy tells the user setup is waiting for them to unplug a
  cable, which is **false** here because convergence proceeds to READY.

So on a later boot with two or more candidates, convergence writes **no**
record. A previous boot's record stays on disk and the reader refuses it as
`stale_boot_id`. An obsolete current-boot record from an earlier poll or
convergence invocation is removed, so a zero-to-many transition cannot keep
telling the user to wait for a connection. With either stale or absent
network evidence, the presentation uses its generic starting copy until
READY; it does not introduce `ambiguous_lan_address`.

With zero candidates, the installer writer records
`waiting_for_network` / `no_lan_address`; with exactly one, it records
`ready` / `resolved` and that snapshot's address. This auxiliary writer
retains its existing best-effort behavior. Appliance status is authoritative
and remains published only by convergence. Attempts count observations
within one worker invocation, and `waiting_since` stays fixed at the start
of that invocation's LAN gate; both restart with a new invocation.

The cost is that current-boot observability is lost in exactly the case where
the record has nothing true to say. Zero-candidate observability — the case
that matters, and the one that was broken — is fully restored.

A future schema could represent candidate count separately from a selected
address. That requires coordinated reader, presentation, and contract work
and is deferred; D4.5.1b retains schema v1.

### 6.3 The provisioning seed is not current LAN truth (D4.5.1c)

Two values, two meanings, two owners. Conflating them is the mistake this
section exists to prevent.

| | Current LAN truth | Provisioning seed |
| --- | --- | --- |
| What | can anything reach this appliance now | which address new nodes are flashed with |
| Where | `.appliance-network` | `HUB_ADDRESS` / `HUB_BASE_URL` in `.env` |
| Scope | boot-scoped, recomputed every boot | persisted, changes rarely and deliberately |
| Owner | D4.5.1b, convergence | `install.sh` |
| Gates READY | yes | **no** |

The seed goes stale when DHCP moves the appliance. Existing nodes survive
that — they hold their own NVS copy and self-heal through mDNS — but every
node flashed *afterwards* gets an address that no longer exists. D4.5.1c
lets NodeGarden repair that, and nothing else.

#### Why a mode flag alone is not enough

The binding invariant is:

> An operator who edits `HUB_ADDRESS` in `.env` with an editor, knowing
> nothing about any companion file, must never have that edit silently
> overwritten.

A `mode=auto|pinned` flag cannot deliver it: the operator does not know to
change the flag, so an edit would leave `auto` in place and be overwritten on
the next boot. So the record binds **both** an explicit mode **and the last
value NodeGarden actually wrote**. The value binding is what makes the
mechanism self-arming — any edit makes `.env` disagree with the record, and
disagreement means operator-owned, permanently, with no action required from
the operator.

#### The record

`$BASE/.hub-seed-provenance`, root-owned `0600`, schema
`nodegarden-hub-seed-provenance/1`. Deliberately **not** inside `.env`:
`.env` is chowned to the container-runtime account, which must not be able to
forge provenance for the file it owns.

It is **data**. A closed key allow-list, a fixed key order, bounded size;
parsed with a `while read` loop, never `source`d and never `eval`d, so it
cannot execute a command whoever wrote it. Any refusal — unknown key,
duplicate, reordering, bad value, symlink, oversize — is treated exactly like
an absent record.

```
schema mode mode_source managed_address managed_base_url
managed_base_url_derived managed_http_port managed_utc
pending_address pending_base_url pending_utc
```

#### Modes, and how one is chosen

`auto` is created **only** when the installer derived the address itself on
an unattended run. Everything else is `pinned`, and a seed whose ownership
cannot be proven records nothing at all.

| Origin | Mode | Why |
| --- | --- | --- |
| explicit `HUB_ADDRESS` | `pinned` | operator intent |
| explicit `HUB_BASE_URL` | `pinned` | operator intent, even if the address was derived |
| chosen at the prompt | `pinned` | a human picked it |
| derived, unattended | `auto` | NodeGarden's own value |
| preserved, ownership not provable | *nothing recorded* | cannot prove we wrote it |

The last row is the conservative legacy rule. Writing `pinned` there would
record a guess as a fact; absence already means "not auto-correctable", so
nothing is written. An appliance upgraded from a pre-D4.5.1c version is
therefore never auto-corrected until an installer run derives a seed afresh.
Ownership is not provable when the record is absent or refused, names a
different address (an operator edit), or carries an unresolved journal.

A re-run that preserves an address whose ownership **is** provable may still
change the URL, so the record follows it:

| URL on that re-run | Record |
| --- | --- |
| explicit `HUB_BASE_URL` | rewritten as `pinned` / `explicit_override`, URL marked not derived |
| re-derived (e.g. `HTTP_PORT` changed) | URL and port refreshed, marked derived; mode unchanged |
| preserved | untouched |

The re-derived case refreshes only NodeGarden's own metadata. It never
promotes `pinned` to `auto`, and without it a later correction would move the
address but strand the URL on the dead one.

#### Correction preconditions

All six must hold. Any failure declines, and declining is normal:

1. provenance parses under the known schema;
2. `mode == auto`;
3. `.env HUB_ADDRESS` still equals `managed_address` (no operator edit);
4. `managed_address` is **absent** from the current candidate set;
5. there is **exactly one** candidate;
6. no unresolved journal.

Candidates come from `list_hub_candidates` — one snapshot, used for both
questions 4 and 5, because enumerating twice could mix two different networks
into one decision. The `ng-*` setup-interface exclusion is inherited, not
restated. Zero candidates and two-or-more candidates both decline: choosing
between two is a decision, and this code does not make decisions.

`HUB_BASE_URL` moves only while it is still demonstrably the URL NodeGarden
derived — flagged `managed_base_url_derived=true`, equal to
`managed_base_url`, and equal to `http://<managed_address>:<managed_http_port>`.
A custom origin (https, a reverse proxy, a different host) is preserved and
the address is corrected around it.

#### Crash journal

Updating `.env` and the provenance record is one logical transaction across
two files, so the record carries its own journal:

1. **prepare** — write provenance with `pending_*` set, `managed_*` unchanged;
2. **apply** — rewrite only the two seed lines in `.env`;
3. **commit** — write provenance with `managed_*` advanced, `pending_*` cleared.

Every write is temp file → `chmod` → `sync --data` → `mv -fT` → `sync --data`
on the directory, so content is durable before the rename and the directory
entry after it.

Recovery compares `.env` against the journal:

| `.env HUB_ADDRESS` | Meaning | Action |
| --- | --- | --- |
| `pending_address` | apply landed, commit lost | finish the commit |
| `managed_address` | apply never happened | abandon the intent |
| neither | a human intervened mid-flight | **unresolved** — never correct again |

Without the journal, a crash between apply and commit is indistinguishable
from an operator edit and the seed would pin itself forever. The unresolved
case stays unresolved on purpose: the journal is not silently cleared, so no
further automatic correction can run until a human resolves it.

#### Where it runs

A single oneshot step inside the later-boot convergence path, after the LAN
gate (so a candidate set exists) and before `converge_installed_stack` (so
`docker compose up -d` recreates the hub with the corrected `.env` in the
same run). The worker owns none of the decision — every refusal belongs to
`install.sh` — publishes no status, and a declined or failed review never
affects READY.

### 6.4 Provenance note — the r1 install.sh source pin

| | `install.sh` SHA-256 |
| --- | --- |
| Historical r1 source pin (D4.5.1a kit) | `f87d4e916709b601f5f02336a8d708c61896bcce9038ab9bb40eb94ab81a8690` |
| D4.5.1c post-r1 source baseline | `c3fde8faed9a9ecbf6da1bd9d0ea041edfbbda243b18c958ae6af526208765c6` |

D4.5.1c is the first pass after r1 to modify `install.sh`, and it does so
intentionally. The r1 source pin therefore no longer matches current source and
**must not be used to qualify this or any later source**.

The r1 physical Q0/Q1 evidence remains valid **only** for the source and image
it actually measured: the frozen D4.4.2 image, its radio state, and the
installer functions at the r1 pin above. It is historical evidence. It is not
rewritten, and it does not qualify the source this pass produces.

The D4.5.1c baseline above is **source provenance only**: the exact bytes of
`install.sh` this pass produced, against which later source qualification can
be pinned. It is **not** a claim of physical qualification. No image has been
built from it, and no physical test has run against it.

## 7. The setup-interface contract (D4.5.1)

### 7.1 The latent defect this closes

Before D4.5.1, `install.sh` considered every non-virtual wlan IPv4 address
when selecting the permanent `HUB_ADDRESS`. If a setup access point were
brought up — NetworkManager's shared mode defaults to `10.42.0.1` — that
address could become the **only** LAN candidate on an appliance that has not
yet joined a home network. The result would be:

```text
HUB_ADDRESS=10.42.0.1
```

written permanently into `.env`, and ESP32 nodes subsequently flashed with a
setup-only address that ceases to exist the moment onboarding finishes.

`detect_wifi_ssid` had the mirror-image defect: its NetworkManager query was
device-agnostic, so the temporary NodeGarden setup SSID could be recorded as
`HUB_WIFI_SSID` and then prefilled into every node flash.

**No setup AP may be implemented until these assumptions are corrected.**
D4.5.1 corrects them, which is what unblocks D4.5.2.

### 7.2 The contract

The authority for "this is the setup network" is the **interface identity**.

- Not the IP address. `10.42.0.1` is merely NetworkManager's shared-mode
  default; it is a coincidence of implementation, not a contract, and a home
  LAN is free to use `10.42.0.0/24`.
- Not the SSID. An SSID is user-visible text. Matching `NodeGarden-Setup-*`
  would make a naming convention load-bearing and would let any neighbouring
  access point influence NodeGarden's own configuration.

| Item | Value |
| --- | --- |
| Default setup interface | `ng-setup0` |
| Override variable | `NODEGARDEN_SETUP_INTERFACE` |
| Accepted override form | `ng-` + 1–11 of `[A-Za-z0-9_-]` |
| Invalid override | warned about, default used |

Implemented in `install.sh` as `nodegarden_setup_interface` and
`is_nodegarden_setup_interface`, and consumed by
`is_excluded_hub_interface`, which already gates both address enumeration
and default-route selection.

The override namespace is reserved rather than free-form on purpose: no value
of `NODEGARDEN_SETUP_INTERFACE` can name `wlan0`, `eth0` or `end0`, so the
exclusion can never be turned into a mechanism that suppresses a real LAN
interface.

### 7.3 What this requires of the future onboarding owner

> **Amended by the D4.5.2 authority freeze.** Closed Alpha has no setup AP
> (§14). This subsection now binds only the deferred authenticated setup-AP
> recovery (D4.5.2b, §20). The §7.2 exclusion stays in force as a defensive
> invariant: the Closed-Alpha importer creates no `ng-*` interface, and the
> interface identity rule must still hold when D4.5.2b is designed.

The onboarding component **must run its access point on its own dedicated
interface** — for example a virtual AP interface created alongside `wlan0` —
and that interface must be named `ng-setup0` (or another `ng-`-prefixed name
it passes to the installer via `NODEGARDEN_SETUP_INTERFACE`).

It must **not** switch `wlan0` itself into AP mode. `wlan0` is the station
interface whose address and SSID are legitimately NodeGarden's answer; an
onboarding component that reuses it makes the two states indistinguishable to
any interface-based rule, and there is no safe alternative rule.

This is the one explicit identity the onboarding component owes the
installer. Everything else about the access point — channel, band, lifetime,
teardown — remains the onboarding owner's business and is deliberately not
frozen here.

### 7.4 Consequences, stated

- The setup interface is never a `HUB_ADDRESS` candidate, including when it
  is the only IPv4 address present and including when it carries the
  lowest-metric default route.
- The setup interface's SSID is never `HUB_WIFI_SSID`.
- **Setup AP alone is not readiness.** An appliance with only the setup
  interface up has no valid LAN candidate, so `hub_address_wait_reason`
  reports `no_lan_address` and the existing `await_hub_address` wait
  behaviour applies — unchanged, unbounded, and safe to leave running. That
  is the correct state: the owner is mid-onboarding, not done.
- Ethernet behaviour is unchanged. Normal `wlan0` station behaviour is
  unchanged. The Docker/veth/Tailscale exclusions are unchanged.

## 8. Image hygiene: `/etc/netplan` (D4.5.1)

D3.5 hygiene rejected persisted network identity in
`/etc/NetworkManager/system-connections` and in legacy `wpa_supplicant`
material, but netplan — a third way a network identity can persist into an
image — was unchecked.

The D4.5.0 physical manifest showed `/etc/netplan` empty, so the appliance
adopts the simpler and more deterministic of the two available invariants:

> **Writable `/etc/netplan` is absent, or contains no regular files and no
> symlinks, in the distributable image.**

Two keys in `appliance_hygiene_check` enforce this:

| Key | Asserts |
| --- | --- |
| `netplan-config` | `/etc/netplan` is absent or holds no file or symlink |
| `netplan-credentials` | no `access-points`, `password`, `auth`, `psk`, `ssid` or `wifis` key under `/etc/netplan` |

`netplan-credentials` is redundant while the empty-directory rule holds. It
is kept as a separate key so that relaxing that rule later cannot silently
reopen the credential leak the check exists to catch.

Scope is precise. The **upstream renderer material under `/usr/lib/netplan`
is package-owned, expected and deliberately not inspected.** The target is
writable, persistent image configuration in `/etc/netplan` only. Nothing
outside that directory is scanned by either key, and hygiene only rejects —
it does not delete netplan configuration, so a real defect cannot be masked
by the sanitiser.

## 9. Security decision — open setup AP is not accepted

The D4.5.0 proposal of an **open** setup access point carrying the owner's
home Wi-Fi credentials over plain HTTP **is not accepted as the NodeGarden
onboarding contract, and must not be implemented.**

An open access point broadcasts an unauthenticated, unencrypted network. Any
device in radio range can join it, and the owner's home Wi-Fi passphrase
would cross that network in cleartext to an endpoint the owner has no way to
authenticate. A one-time onboarding window does not make that acceptable:
the credential it leaks is long-lived, and it is the credential to the
network every other device in the home trusts.

### 9.1 Feasibility gate before D4.5.2

Before D4.5.2 there will be a small **physical security/capability spike** on
real hardware to evaluate encrypted setup-network options, primarily:

- **OWE** (Opportunistic Wireless Encryption), and
- **WPA3-SAE**.

The spike must establish what the Pi's radio, its driver and NetworkManager
1.52 actually support in AP mode, and what a first-time owner's phone can be
relied upon to join. Its outcome decides the onboarding transport.

**D4.5.1 is deliberately independent of that decision.** The setup-interface
contract in §7 is about interface identity and holds unchanged whichever
encrypted transport is selected — and holds even if the spike concludes that
no acceptable wireless transport exists and onboarding must take another form
entirely.

AP implementation details that still depend on the spike are **not** frozen
in this document.

> **Outcome (recorded by the D4.5.2 authority freeze).** The spike ran as
> D4.5.1a and D4.5.2 r2–r7 (§9.3). No authenticated encrypted setup network
> was proven on this stack. The onboarding transport for Closed Alpha is
> therefore not wireless: it is the flash-time artifact (§14). This
> subsection is kept unchanged above as the historical gate.

### 9.2 D4.5.1a physical baseline result

The first physical capability spike ran on 2026-10-01 against the frozen
D4.4.2 appliance image. It is **instrumented physical-spike evidence, not
release evidence**.

The external Q0 baseline passed. The Q1 tooling, evidence collection, product
invariants and leak/security checks also passed, but the sealed Q1 product
verdict is deliberately retained as `REVIEW` with
`RADIO_OFF_FACTS_MISMATCH`. That verdict is not rewritten after analysis.

The mismatch was narrow: the static expectation that no saved wlan rfkill
state would exist after boot was false. The real Pi created
`platform-fe300000.mmcnr:wlan`. All other measured radio-off facts remained
consistent with Wi-Fi being disabled:

- `wlan0` existed and was NetworkManager-managed;
- wlan was soft-blocked and not hard-blocked;
- NetworkManager reported `WirelessEnabled=false` both through its state file
  and D-Bus;
- `wlan0` was not connected;
- no Wi-Fi connection profile existed;
- no `ng-*` setup interface existed;
- the measured tuple was stable across the Q1 observation window.

In that qualified boot, the frozen image did **not** have the qualification
country `DE` already authoritative. `iw reg get` reported
global country `00` and `phy#0` country `99`, both `DFS-UNSET`.

These findings freeze the following inputs for the next capability pass:

1. `systemd-rfkill` is runtime persistence, not a NodeGarden configuration
   owner. D4.5 must not treat absence of its saved wlan file as a post-boot
   invariant.
2. The future Wi-Fi owner must deliberately establish the configured
   regulatory country before intentionally enabling RF; it must not infer that
   the frozen image already provides the requested country.
3. The next physical pass must qualify the real ordering and persistence
   semantics of regulatory-country selection, rfkill and NetworkManager radio
   enable/disable before D4.5.2 relies on them.
4. The sealed Q1 `REVIEW` remains the historical evidence for this discovery;
   later qualification may supersede the design assumption but must not rewrite
   the old verdict.

The SD was reflashed after Q1 and raw readback again matched the frozen
uncompressed image exactly, with no qualification overlay present.

### 9.3 D4.5.2 capability spike results (r2–r7) and forensic consolidation

The D4.5.2 capability kits r2–r7 ran on the same hardware between 2026-10-02
and 2026-10-05: Pi 4, CYW43455 (`brcmfmac`), Raspberry Pi OS Trixie,
NetworkManager 1.52.1. A forensic consolidation followed on 2026-10-05. All of
it is **instrumented physical-spike evidence, not release evidence**. The
kits, sealed archives and forensic package stay untracked. They are cited
here by name and hash, and they are not rewritten.

| Stage | Result | Frozen fact |
| --- | --- | --- |
| Q3 (r6) | PASS | NetworkManager can own a dedicated `ng-setup0` |
| Q4 (r6) | PASS | the safe sequence is RF blocked → `iw reg set DE` → verify the **global** country is `DE` → NetworkManager Wi-Fi on → verify `DE` is retained. `REG_PERSISTS_ACROSS_BOOT=NO`. `RF_ENABLED_AT_BOOT_BEFORE_COUNTRY=YES` once NetworkManager has persisted `WirelessEnabled=true` (`ENABLED_PERSISTS_NM_STATE=YES`). `NM_ENABLE_UNBLOCKS_RFKILL=YES`: NetworkManager enabling Wi-Fi, including at its own start, clears the wlan rfkill soft block, so that block alone does not keep RF off once NetworkManager starts with `WirelessEnabled=true` (§16.2 S7). `phy#0` still reports `99` after the set |
| Q5 (r6) | PASS | a root `0600` keyfile `wpa-psk` station associated and got DHCP IPv4 with `DE` set before enable; enabling the radio through NetworkManager needed no separate rfkill unblock |
| Q6 (r7) | PASS | AP+STA on `ng-setup0` works; effective concurrency is **same channel only** |
| Q7 (r7) | collect PASS, `Q7_OWE_AP_CAPABILITY=INCONCLUSIVE` | the OWE AP activated and held, but no station was ever recorded as authorized, and there is no RF AKM/PMF capture |
| Q8 (r7) | collect PASS | SAE **AP**: `UNSUPPORTED` / `STACK_REFUSED`. SAE **station**: `SUPPORTED` |

| Evidence | SHA-256 |
| --- | --- |
| Q4 archive `d452-r6-q4-physical-20261004T102633Z.tar.xz` | `57ead7d71f572f2010780ace1474e5b9028f2dac5ad7d2f69db90e55eb6f884e` |
| Q5 archive `d452-r6-q5-physical-20261004T120230Z.tar.xz` | `582624baf49bb680fbe54a8182963dbdfa628b9a97c752ec68582be150a59875` |
| Q6 archive `d452-r7-q6-physical-20261005T171508Z.tar.xz` | `7ceb8f88656cd3a4383b34902220b1e89c18211bbc70358818d926742e4a9aef` |
| Q7 collect evidence seal | `6eb013c5e2dddce180c7d9bbf785bfc810e4c9c3282dc1ba607d1a2a7ce8b6a8` |
| Q8 archive `d452-r7-q8-physical-20261005T181827Z.tar.xz` | `a82075c9d00e1e3135e75be7617edfb1f4e69c613d0748f6e0b31ad2b5fe7d8e` |

The forensic consolidation concluded **FAIL_SECURITY → redesign**:

- The D4.5.1a review decision D4 (`REVIEW_DECISIONS.md`, sha256
  `616d1a7fdbc01e2fbedcdc4ff3a2cd7d6611c0bdc6ba47d8abcf14372a28e7e0`) supersedes the runbook's PASS_A/PASS_B. OWE alone never
  freezes a credential transport, because it encrypts without authenticating
  the AP. OWE is also not allowed as a fallback when SAE fails.
- The only authenticated candidate, an SAE setup AP, is refused by this stack.
- No leaks or credential residue were found in any stage.
- No further physical run is needed to take the decision.

The redesign is §14. It needs no new physical run before implementation. The
physical gate after implementation is §21.

## 10. D4.5.1 scope

In scope, and complete:

1. this authority document;
2. the setup-interface identity contract (§7.2);
3. `HUB_ADDRESS` candidate and default-route selection exclude it (§7.4);
4. `HUB_WIFI_SSID` detection excludes it, per interface, never by SSID text;
5. the `/etc/netplan` hygiene gap (§8);
6. tests for all of the above.

Explicitly **not** in D4.5.1 source scope: any setup AP, enabling Wi-Fi,
unblocking rfkill, NetworkManager profiles, the onboarding agent or web
service, any new systemd unit, any nftables rule, or an image rebuild.

The subsequent D4.5.1a physical spike (§9.2) qualifies the baseline needed for
that future work; it does not retroactively add radio mutation to D4.5.1.

D4.5.1 alters no D4.4 status semantics, no READY semantics and no retry
behaviour. The final D4.5 image is rebuilt later, after onboarding is
implemented.

## 11. Where the contract is asserted

| Contract | Source | Test |
| --- | --- | --- |
| Setup interface identity and override namespace | `install.sh` | `hub/tests/test_installer_network_env.py` |
| `HUB_ADDRESS` excludes the setup interface | `install.sh` | `hub/tests/test_installer_network_env.py` |
| `HUB_WIFI_SSID` excludes the setup interface | `install.sh` | `hub/tests/test_installer_network_env.py` |
| Setup-only state means no LAN candidate | `install.sh` | `hub/tests/test_installer_network_env.py` |
| `/etc/netplan` hygiene | `scripts/appliance/hygiene.sh` | `hub/tests/test_appliance_hygiene.py` |
| Seed provenance schema, modes and parser (§6.3) | `install.sh` | `hub/tests/test_installer_hub_seed_provenance.py` |
| Correction preconditions and operator-edit detection (§6.3) | `install.sh` | `hub/tests/test_installer_hub_seed_provenance.py` |
| Crash journal and recovery (§6.3) | `install.sh` | `hub/tests/test_installer_hub_seed_provenance.py` |
| Seed review runs after the LAN gate, before compose (§6.3) | `scripts/appliance/firstboot/nodegarden-appliance-converge` | `hub/tests/test_appliance_firstboot.py` |
| Seed review owns no decision and no status (§6.3) | same | `hub/tests/test_appliance_firstboot.py` |
| Later-boot READY requires a LAN candidate (§6.1) | `scripts/appliance/firstboot/nodegarden-appliance-converge` | `hub/tests/test_appliance_firstboot.py` |
| Setup-AP-only is not readiness on a later boot | same | `hub/tests/test_appliance_firstboot.py` |
| Two candidates are ready and write no record (§6.2) | same | `hub/tests/test_appliance_firstboot.py` |
| Current-boot `.appliance-network` on a later boot | same | `hub/tests/test_appliance_firstboot.py` |
| Convergence enumerates no addresses of its own | same | `hub/tests/test_appliance_firstboot.py` |
| The network-wait page is reachable on a later boot | same | `hub/tests/test_appliance_first_boot_lifecycle.py` |
| Boot-FAT precondition, exact options rewrite and postcondition (§12) | `scripts/appliance/boot-fat.py`, called by `scripts/appliance/stages.sh` | `hub/tests/test_appliance_image_builder.py` |
| Wi-Fi provisioning artifact v1 grammar, framing, values and canonical encoding (§13) | `scripts/appliance/provisioning/wifi_provision.py` | `hub/tests/test_appliance_wifi_provision.py` |
| Closed-Alpha authority freeze: frozen names/paths, runtime prefix = hardened mount, codec stays location-free and v1 `wpa-psk`-only, reason-code vocabulary, superseded decisions recorded (§14–§21) | this document, `scripts/appliance/boot-fat.py`, `scripts/appliance/provisioning/wifi_provision.py` | `hub/tests/test_appliance_wifi_onboarding_contract.py` |
| Importer, radio fence, country owner, keyfile, records, T1–T8 recovery, radio enable (§16–§18) | `scripts/appliance/wifi/wifi_owner.py` | `hub/tests/test_appliance_wifi_owner.py` |
| Unit directives and dependency graph (§16.2) | `scripts/appliance/wifi/nodegarden-wifi-{import,radio}.service` | `hub/tests/test_appliance_wifi_owner.py` |
| Builder install/enable, prepared-not-installed and qualifier hash binding (§20 a-3) | `scripts/appliance/stages.sh`, `scripts/appliance/qualify-appliance-image.sh` | `hub/tests/test_appliance_image_builder.py`, `hub/tests/test_appliance_firstboot.py` |
| Hygiene: no artifact/residue, profile or Wi-Fi state; `WirelessEnabled=false`; `rfkill default_state=0` (§20 a-3, §21 G1) | `scripts/appliance/hygiene.sh` | `hub/tests/test_appliance_hygiene.py` |

## 12. Boot-FAT Linux access boundary (D4.5.2a-1)

Future flash-time provisioning may temporarily place a secret-bearing
artifact on the FAT boot partition before first boot. FAT has no Unix
ownership bits of its own. The appliance builder must therefore establish
root-only access through the Linux mount before that provisioning path is
implemented.

### 12.1 Fail-closed image transformation

The builder accepts exactly one active `/boot/firmware` entry with these
six logical fields:

```text
PARTUUID=<measured-boot-PARTUUID> /boot/firmware vfat defaults 0 2
```

The identifier must be valid (a DOS partition identifier or GPT partition
UUID) and match the actual FAT boot partition discovered by `blkid` in the
working image. It is not a hardcoded historical PTUUID. The exact source
spelling is retained. Whitespace and comments are allowed and preserved;
the six fields themselves must match exactly.

`stage_inspect_layout` checks this precondition while the root filesystem
is mounted read-only, before expansion or any writable image mount.
`stage_mount_image` rechecks it and changes only the options field to:

```text
PARTUUID=<same-measured-boot-PARTUUID> /boot/firmware vfat defaults,uid=0,gid=0,fmask=0177,dmask=0077 0 2
```

Both stages use the same build-time helper, `scripts/appliance/boot-fat.py`.
It rejects a missing or duplicate active boot entry, malformed field count,
wrong mountpoint, filesystem type, source, dump/pass fields or options.
A syntactically valid PARTUUID naming a different partition also fails.
`defaults,ro`, `defaults,uid=0`, `umask=0077` and even already hardened
options are refused as unexpected upstream state. This is an exact upstream
transformation, not an idempotent repair of arbitrary images.

The helper preserves comments, unrelated entries and formatting byte for
byte. After writing, it reads the file back and asserts exactly one boot
entry with the original source, `vfat`, the exact hardened options, dump `0`
and pass `2`; it also checks that no other bytes changed. Finalization
rechecks the logical postcondition after package installation and hygiene,
before unmounting and compression. Any failure aborts the build.

### 12.2 Permission semantics and threat model

The required options are exactly
`defaults,uid=0,gid=0,fmask=0177,dmask=0077`. Files must appear as `0600`
`root:root`; directories must appear as `0700` `root:root`. The separate
file mask removes execute bits as well as all group/other access. Using only
`umask=0077` would derive executable file permissions on vfat and does not
satisfy this contract. No ACL mechanism is added.

This boundary protects future FAT-resident provisioning secrets against
ordinary unprivileged local processes/users after Linux boots: they must
not be able to read protected files or traverse protected directories.

It does **not** protect against:

- physical removal of the SD card and reading the FAT on another machine;
- forensic recovery from flash media after deletion;
- privileged/root compromise.

Physical possession is outside this threat model. Future secret scrubbing is
a separate lifecycle concern; this pass establishes Linux runtime access
control for the mount only. The scrub lifecycle is now frozen in §17 and §18.

### 12.3 Source scope and preserved invariants

This pass adds no provisioning artifact, parser, credential importer,
NetworkManager keyfile, regulatory-country selection, Wi-Fi/rfkill or
`WirelessEnabled` mutation, AP/recovery mode, recovery credentials, setup
interface, `hostapd`, standalone `dnsmasq`, `iwd`, or nftables/iptables
functionality. D4.5.2a-2 provisioning libraries and the D4.5.2a-3 Wi-Fi owner
remain future work. NetworkManager remains the sole intended network owner;
no Wi-Fi RF activation is introduced.

The dormant upstream `pi` placeholder is unchanged. No universal Linux
password or SSH credentials are introduced; SSH stays disabled, userconfig
suppressed and cloud-init disabled. Distributable images still require
`/etc/machine-id` to contain `uninitialized` and `/var/lib/dbus/machine-id`
to be absent. D4.5.1b READY/current-LAN and D4.5.1c HUB seed semantics are
unchanged. Neither `install.sh` nor convergence is modified. The final
D4.5.1c `install.sh` SHA-256 remains:

```text
c3fde8faed9a9ecbf6da1bd9d0ea041edfbbda243b18c958ae6af526208765c6
```

### 12.4 Future rebuilt-image/r2 runtime evidence

Source tests execute the real helper against temporary fstab fixtures and
exercise the builder wiring with mount operations replaced by test doubles.
They do not prove actual kernel mount permissions or physical boot behavior.
The frozen D4.4.2 image, r1 qualification kit and Q0/Q1 evidence remain
unchanged; this pass performs no Q2–Q8 or rebuilt product qualification.

A future rebuilt-image/r2 physical qualification must collect all of:

1. `/proc/self/mountinfo` or an equivalent kernel-backed source identifying
   the actual `/boot/firmware` vfat mount and demonstrating its effective
   ownership/mask semantics. A mountinfo parser must identify the mountpoint
   in the fields before the `-` separator, account for optional fields, and
   read filesystem type, source and superblock options after that separator.
   Per-mount options and filesystem/superblock options are distinct; do not
   assume a fixed absolute field number for the latter. Interpret octal
   masks semantically rather than requiring fstab's textual formatting.
2. Root-visible `stat` evidence for a representative FAT file and directory:
   file mode `0600`, directory mode `0700`, both UID/GID `0:0` (`root:root`).
3. Actual access attempts by an ordinary non-root identity proving both
   failure to read a protected boot-FAT file and failure to traverse a
   protected boot-FAT directory/path. Record the identity, attempted paths
   and denial results; root must separately prove that those targets exist.

`/etc/fstab` text alone is never runtime security evidence. These physical
checks remain required and have **not** been performed by D4.5.2a-1.

## 13. Flash-time Wi-Fi provisioning artifact v1 (D4.5.2a-2)

D4.5.2a-2 defines which bytes are a valid flash-time Wi-Fi provisioning
artifact and implements a pure codec for them:
`scripts/appliance/provisioning/wifi_provision.py`. This is **source only**.
The codec is not installed into the image, nothing calls it, and no physical
or runtime qualification is claimed. It is not
`hub/nodegarden/flash/wifi.py`, which serves node firmware flashing and is no
authority for appliance provisioning.

### 13.1 Pure library boundary

Inputs are artifact bytes or in-memory values; outputs are a validated
`WifiProvision` or canonical artifact bytes. The codec opens no file, reads
no environment variable, runs no process, uses no network, logs and prints
nothing, and mutates no system state. It imports only `base64`, `re` and
`dataclasses`. Credentials therefore never reach argv, the environment, a
journal, a status record or evidence through this library.

### 13.2 Grammar

```text
schema=nodegarden-wifi-provision/1
country=<COUNTRY>
ssid_b64=<BASE64>
security=wpa-psk
psk_b64=<BASE64>
```

- The first line is exactly `schema=nodegarden-wifi-provision/1`. A first
  line beginning `schema=` with any other value is `unsupported_schema`; a
  schema line elsewhere is `schema_not_first`; none at all is
  `missing_schema`.
- `country`, `ssid_b64`, `security` and `psk_b64` each appear exactly once,
  in any order after the schema line. Unknown keys (including any case or
  whitespace variant) and duplicates are refused. There are no optional
  fields: no hidden flag, priority, addressing, BSSID, channel, interface,
  recovery or AP settings.
- Each line is split on its **first** `=`. Keys are exact ASCII.
- No comments, sections, blank lines or empty keys.

### 13.3 Byte framing

The parser takes `bytes` (or `bytearray`), never `str`, and reads framing
before interpreting anything:

| Rule | Reason code |
| --- | --- |
| 1..4096 bytes in total | `empty`, `oversize` |
| Every terminator LF, or every terminator CRLF (normalised to LF) | `bare_cr`, `mixed_line_endings` |
| Every line terminated, the last included | `unterminated` |
| At most 32 lines | `too_many_lines` |
| At most 1024 bytes per line, terminator excluded | `line_too_long` |
| Line content printable ASCII `0x20..0x7E` only | `control_byte`, `non_ascii` |

The final terminator is mandatory so that an artifact truncated on a Base64
quantum boundary — which could still decode to a different, valid-looking
credential — is refused rather than accepted. Arbitrary octets travel only
inside Base64.

### 13.4 Values

**Base64** (`ssid_b64`, `psk_b64`): standard RFC 4648 alphabet, correct
padding, no whitespace or trailing data (`invalid_base64`), and canonical:
re-encoding the decoded bytes must reproduce the field exactly
(`noncanonical_base64`). No alternate spelling of the same bytes is accepted.

**SSID**: an octet string of 1..32 bytes (`invalid_ssid_length`). Every byte
value is permitted, including NUL and bytes that are not UTF-8. The SSID is
never normalised, trimmed, case-folded or decoded as text; the model keeps
the exact bytes, so a later NetworkManager integration can preserve the
on-air SSID.

**Country**: exactly two uppercase ASCII letters, `[A-Z]{2}`
(`invalid_country`). It is required and explicit; it is never inferred from
timezone, locale, IP geolocation, router, GPS or browser. The codec only
validates and carries it. Whether a given code is accepted by the kernel
regulatory database is a D4.5.2a-3 / physical-qualification concern.

**Security**: exactly `wpa-psk` (`unsupported_security`). Open, WEP, SAE,
WPA3, transition and every other spelling are refused, never reinterpreted.

**PSK**: exactly one WPA-PSK form (`invalid_psk`):

- a passphrase of 8..63 bytes, every byte printable ASCII `0x20..0x7E`; or
- exactly 64 ASCII hexadecimal characters (`0-9`, `a-f`, `A-F`), the
  textual form of a raw 256-bit PSK.

Anything else is refused, including 64 printable non-hex characters, tabs,
CR/LF, NUL, DEL, non-ASCII and arbitrary binary. The validated bytes are kept
exactly; nothing is case-normalised, derived or hashed.

### 13.5 Fail-closed parsing

Checks run framing → schema → line syntax → keys → values. The first defect
refuses the **whole** artifact with `ProvisionError`; no partially parsed
model or field is ever returned. `ProvisionError.code` is one of a fixed,
registered set of reason codes, `field` is an allow-listed field name or
`None`, and `line` is a line number or `None`. The artifact is data: it is
never sourced, evaluated or handed to a shell.

### 13.6 Secret safety

- `WifiProvision` is a frozen, slotted value whose construction validates
  every field with the same rules the parser uses; direct construction
  cannot produce an invalid model, and `ssid`/`psk` must be immutable
  `bytes`.
- `repr` and `str` show the country and security mode, the SSID by length
  only, and the PSK as `<redacted>`.
- Refusal messages are built only from the reason code, field name and line
  number. They never contain the PSK, its Base64, the SSID, a rejected line,
  or even an unknown key's spelling, and are never chained to an exception
  carrying input.
- Tests prove a synthetic canary is absent from `repr`, `str`, refusal
  messages, exception arguments and rendered tracebacks.

### 13.7 Canonical encoder

`encode(model)` revalidates the model and returns the one canonical artifact:
the schema line, then `country`, `ssid_b64`, `security`, `psk_b64` in that
order, canonical Base64, each line terminated by exactly one LF, no CR, and
nothing after the final LF. The returned bytes necessarily contain the
credential; the encoder returns them and does nothing else with them.

`parse(encode(model)) == model` for every valid model, and
`encode(parse(canonical)) == canonical` byte for byte. Valid CRLF input and
any field order canonicalise to the same LF bytes.

### 13.8 Scope and deferred work

D4.5.2a-2 adds no FAT path or filename, no `/boot/firmware` scan, no file
read, write, removal, permission change, scrub or fsync, no rejection or
importer state, no NetworkManager keyfile or profile, no `nmcli`/D-Bus, no
Wi-Fi enablement, rfkill or regulatory-domain change, no interface, no
recovery or AP, no systemd unit, and no change to convergence, READY,
`install.sh`, the D4.5.2a-1 boot-FAT boundary, or the image builder.

Deferred:

- **D4.5.2a-3 / later**: the artifact's FAT location and discovery, actual
  import, NetworkManager profile creation, regulatory-domain application,
  rfkill/NM radio state, FAT secret scrubbing, and intent/state ownership.
- **r2 / Q8**: SAE/WPA3, capability-gated.
- **D4.5.2b**: recovery/AP.

> **Updated by the D4.5.2 authority freeze.** The FAT location and the import,
> radio, scrub and state contracts are now frozen in §15–§18, for D4.5.2a-3 to
> implement. Q8 has run (§9.3). SAE works as a station, but the v1 grammar
> above is **unchanged** and still accepts only `wpa-psk`. A WPA3-only
> (SAE-only) home network therefore needs a future artifact version and is
> deferred (§14.4). D4.5.2b is deferred until after Closed Alpha (§20).

## 14. Closed-Alpha onboarding contract (D4.5.2 authority freeze)

Human decisions were approved on 2026-10-05 after the forensic consolidation
in §9.3. They are recorded here. §14–§21 are the canonical Closed-Alpha
design, and D4.5.2a-3 and D4.5.2a-4 implement them. This freeze changes only
documentation and contract tests.

### 14.1 Approved decisions

1. Standard Wi-Fi onboarding for Closed Alpha is **flash-time / SD-prep
   provisioning**.
2. Closed Alpha requires **no setup AP**.
3. Closed-Alpha recovery is **Ethernet**, or **re-running the NodeGarden
   SD-prep tool** to place a new artifact.
4. Authenticated setup-AP recovery is **deferred** (D4.5.2b, §20).
5. The v1 provisioning grammar (§13) is **unchanged**.
6. The SD-prep tool is a **CLI-first guided** tool (§19).
7. Invalid or truncated artifacts are **scrubbed after classification**.
8. Status records carry **reason codes only**. No SSID or password is ever
   persisted in them.
9. The FAT filenames are `nodegarden-wifi-provision` and `nodegarden-boot.id`
   (§15).
10. FAT-root paths and Pi runtime paths are documented separately (§15).
11. WPA3-only home networks are **not** claimed for v1 (§14.4).
12. Hidden SSIDs are **deferred**.
13. Open, OWE and SAE setup-AP credential onboarding are **not** part of the
    Closed-Alpha path.

Four further decisions arose during the freeze and were approved on the same
day:

14. Before NetworkManager starts, `WirelessEnabled=false` is ensured on every
    boot by an atomic, surgical update of that one field. The importer does
    not own or regenerate `NetworkManager.state` (§16.3, I1).
15. `/nodegarden-wifi-provision.partial` is the approved FAT staging name. It
    is never an import source. It may hold secret material after an
    interrupted host-side write, so it is secret residue and is logically
    scrubbed whenever found (§15, §17.1).
16. A country other than `DE` is accepted only when the running kernel
    verifies the requested regulatory domain. **Implementation-capable** means
    kernel-verified country values; **physically qualified for Closed Alpha**
    means `DE` only (§14.4).
17. The existing installer behaviour that records `HUB_WIFI_SSID` in `.env`
    is approved. The SSID is not treated as a password or credential. The
    onboarding status records nevertheless stay reason-code-only and never
    contain the SSID (§16.7, §16.8).

One further decision arose in the D4.5.2a-3 review, once Q4's
`NM_ENABLE_UNBLOCKS_RFKILL=YES` was applied to the importer:

18. Wi-Fi provisioning failures do not block Ethernet. Loss of certainty over
    NetworkManager ownership/order is a network-stack invariant failure. To
    preserve the country-before-RF guarantee, the NetworkManager service is
    not permitted to start for that boot. The latter is not classified as a
    Wi-Fi provisioning failure (§16.2 S3, S7).

### 14.2 Superseded and amended decisions

The earlier decisions are amended, not erased. Their text stays where it
was, and their evidence stays sealed.

| Earlier decision | Status for Closed Alpha |
| --- | --- |
| §9.1: a physical spike decides the encrypted setup-network transport | **Resolved** (§9.3). No authenticated wireless transport was proven, so onboarding takes "another form entirely", as §9.1 already allowed. |
| D4.5.1a `REVIEW_DECISIONS.md` **D5**: per-install setup code delivered via FAT, retained root-only, reused to authenticate a later Wi-Fi recovery AP; "a scheme that destroys the only copy on the Pi after first boot is not sufficient" | **Superseded for Closed Alpha.** D5 was explicitly conditional ("applies only if SAE proof succeeds"). Q8 measured the SAE AP as `UNSUPPORTED` / `STACK_REFUSED`, so the condition failed. Closed Alpha generates no setup code and retains no AP credential. The "not sufficient" clause served AP-based recovery, which Closed Alpha replaces with Ethernet and SD re-prep, so the scrubbed FAT copy is the intended design. D5's governing principle is **retained** and is the basis of §19: only a guided, NodeGarden-generated artifact, never "open the boot partition and edit a config file". D5 may be revisited for D4.5.2b. |
| `REVIEW_DECISIONS.md` **D4**: OWE alone never freezes the credential transport | **Unchanged, still in force.** OWE has no role in Closed Alpha. |
| `REVIEW_DECISIONS.md` **D2**: required AP client matrix | **Not applicable to Closed Alpha**, since no AP exists. Retained for D4.5.2b. |
| §7.3: the onboarding owner runs its AP on `ng-setup0` | **Amended** to bind only D4.5.2b. The §7.2 exclusion stays in force. |
| §13.8: deferred FAT location, import and scrub; D4.5.2b recovery/AP | **Updated**: frozen in §15–§18; D4.5.2b deferred post-Closed-Alpha. |
| `APPLIANCE_FIRST_BOOT_PRESENTATION.md`: "D4.5's Wi-Fi onboarding replaces the `waiting_for_network` next step"; D4.5 owns "AP/captive portal behavior" | **Amended** there: Closed Alpha has no AP or captive portal, and the page offers no Wi-Fi entry. |

`REVIEW_DECISIONS.md` is untracked qualification authority and is not edited.
This section is its tracked amendment.

### 14.3 Standard path and recovery

| Situation | Closed-Alpha path |
| --- | --- |
| First setup, Ethernet available | Flash, boot. No artifact needed; Wi-Fi stays off (§16.5). |
| First setup, Wi-Fi only | Flash, run the SD-prep tool (§19), insert, boot. The importer imports on that boot (§16). |
| Wrong password, changed router, moved home | Power off, run the SD-prep tool again on the same card, boot. Import runs on **any** boot (§16.3). Or connect Ethernet. |
| Invalid or truncated artifact | Refused, scrubbed, prior profile kept (§17). Re-run the tool, or use Ethernet. |
| Country cannot be verified | Wi-Fi stays off for that boot (fail closed). Ethernet still works (§16.5). |

### 14.4 Support boundaries

| Item | Closed Alpha |
| --- | --- |
| WPA2-PSK home networks (`security=wpa-psk`: 8–63-byte passphrase or 64-hex raw PSK), including WPA2/WPA3 transition networks joined as WPA2-PSK | **Supported** |
| Regulatory country | Required and explicit in the artifact, never inferred. **Implementation-capable:** any codec-valid country value that the running kernel verifies as the global regulatory domain (§16.3); any other value is refused (`country_rejected`) or fails closed (`country_unverified`). **Physically qualified for Closed Alpha: `DE` only.** No other country is claimed as physically qualified. |
| WPA3-only (SAE-only) home networks | **Deferred.** SAE works as a station (Q8), but v1 cannot express it, and v1 is not extended silently. A WPA3-only network does not associate under v1. Support needs a future artifact version, a codec change and its own physical proof. |
| Hidden SSIDs | **Deferred.** v1 has no hidden flag, and the profile is written with `hidden=false`. |
| Enterprise (802.1X), WEP, open home networks | Not supported (§13.4). |
| Setup AP of any kind (open, OWE, SAE, PSK) | **Not in Closed Alpha.** No `ng-*` interface is created. |
| OWE | Not used. |
| SAE AP | Not used (stack-refused). |
| Changing Wi-Fi later from the Hub UI | **Deferred** (W14, §4). SD re-prep is the Closed-Alpha way to change networks. |
| Multiple saved Wi-Fi networks | Not supported. NodeGarden owns exactly one profile. |
| SD-prep host | Linux is the qualified Closed-Alpha host. Other hosts are unqualified (§19.1). |
| Band and channel | Not restricted by the profile. Qualification evidence is what §21 records; nothing beyond it is claimed. |

## 15. File names and paths

FAT-root paths are relative to the root of the FAT filesystem itself,
wherever a host happens to mount it. Runtime paths are where the Pi sees the
same file under its hardened `/boot/firmware` mount (§12).

| Item | FAT-root path | Pi runtime path | Written by | Lifetime |
| --- | --- | --- | --- | --- |
| Provisioning artifact | `/nodegarden-wifi-provision` | `/boot/firmware/nodegarden-wifi-provision` | SD-prep tool only | until the importer logically scrubs it (§17) |
| NodeGarden boot-FAT capability marker | `/nodegarden-boot.id` | `/boot/firmware/nodegarden-boot.id` | image builder only | permanent; never written by the importer or the tool; not a device or media identity (§19.3) |
| SD-prep staging file | `/nodegarden-wifi-provision.partial` | `/boot/firmware/nodegarden-wifi-provision.partial` | SD-prep tool only | transient; never an import source; secret residue, logically scrubbed whenever found |

Rules:

- The names are exact lowercase ASCII and live at the FAT root only. There
  are no subdirectories, globs or alternative spellings. vfat name lookup is
  case-insensitive, so a case variant resolves to the same entry; the
  importer still opens only the exact name.
- Only a regular file is accepted. Anything else at the artifact name is
  refused as `artifact_unreadable` and is not followed.
- The staging name exists only so that the tool's FAT write can be atomic
  (§19.2). It is **never an import source**, whatever it contains. After an
  interrupted host-side write it may hold some or all of a credential, so it
  is treated as **secret residue**: whenever the importer finds it, the
  importer logically scrubs it (§17.1) without reading it as input, and
  records `partial_artifact` when no artifact accompanies it.
- macOS AppleDouble companions (`/._nodegarden-wifi-provision`,
  `/._nodegarden-wifi-provision.partial`) are residue too. They are logically
  scrubbed and never read as input.

Pi-side state (root:root throughout):

| Path | Mode | Content |
| --- | --- | --- |
| `/etc/NetworkManager/system-connections/` | `0700` | NetworkManager's keyfile directory, made root-only by the image builder; the importer narrows a looser one to `0700` before a commit (§16.9) |
| `/etc/NetworkManager/system-connections/nodegarden-wifi.nmconnection` | `0600` | the single NodeGarden-owned NM profile (§16.6) |
| `/var/lib/nodegarden-appliance/wifi/.nodegarden-wifi.nmconnection.tmp` | `0600` | keyfile staging only, created `O_EXCL` in the root-only Wi-Fi state directory, which NetworkManager does not scan, then renamed across on the same filesystem (§17.1) |
| `/var/lib/nodegarden-appliance/wifi/` | `0700` | NodeGarden Wi-Fi state directory |
| `…/wifi/country` | `0600` | country intent, schema `nodegarden-wifi-country/1`, non-secret |
| `…/wifi/country-pending` | `0600` | pending country intent and **pair guard** (§17.2 T5), same schema, non-secret; exists only while a profile commit is unresolved; never a staging file, so I0 never deletes it |
| `…/wifi/journal` | `0600` | scrub-pending journal (§17), non-secret |
| `…/wifi/import-status` | `0600` | last import outcome (§16.7), reason codes only |
| `/run/nodegarden-appliance/wifi/radio-status` | `0600` | current-boot radio outcome (§16.7), reason codes only |
| `/run/nodegarden-appliance/wifi/nm-permit` | `0600` | NetworkManager's start permit for the current boot (§16.2 S7): empty, its existence is the permit |
| `/run/nodegarden-appliance/wifi/nm-hold` | `0600` | network-owner hold for the rest of the boot (§16.2 S7, §16.7), reason code only |
| `/var/lib/NetworkManager/NetworkManager.state` | unchanged (preserved) | **owned by NetworkManager, not NodeGarden.** Only the one field `[main] WirelessEnabled` is ensured `false`, surgically and atomically, and only while NM is not running (§16.3, I1) |

## 16. Importer and radio owner (D4.5.2a-3)

### 16.1 Ownership

D4.5.2a-3 is the **one** Wi-Fi owner component (§5). It owns:

- reading, classifying and scrubbing the FAT artifact;
- the one NodeGarden NM keyfile;
- the country intent;
- applying the country on every boot;
- the per-boot decision to enable the radio.

It does not own NetworkManager's association, supplicant, DHCP or DNS, and it
does not own READY, LAN truth, `install.sh`, the D4.4 lifecycle, accounts,
SSH or `machine-id`.

**NetworkManager remains the sole network owner.** The importer writes its
own keyfile, and surgically ensures the single `WirelessEnabled` field in
NM's state file, only while NM is not running. While NM runs, the radio is switched only through NM (`nmcli radio
wifi`). The importer never starts `wpa_supplicant`, a DHCP client,
`hostapd`, `dnsmasq` or `iwd`, and it never creates an interface. The only
non-NM radio operations are reading and setting the regulatory country
(`iw reg`) and the rfkill soft block, exactly as in the Q4 sequence.

### 16.2 Units and ordering (not implemented in this pass)

This section separates two things:

- **§16.2.1** is the **required semantics**. They are frozen, and D4.5.2a-3
  must meet every one.
- **§16.2.2** is the **concrete unit directives currently selected** to
  implement them.

D4.5.2a-3 may change a directive only if every requirement in §16.2.1 still
holds, and only with source tests that show it holds. A change to §16.2.1
itself is an authority change. The exact unit file text belongs to
D4.5.2a-3.

#### 16.2.1 Required semantics (normative)

| # | Requirement |
| --- | --- |
| S1 | **Boot FAT first.** The importer reads FAT only after the hardened `/boot/firmware` mount is established, and it verifies that mount itself before any read or scrub. |
| S2 | **Importer before NetworkManager owns Wi-Fi.** The importer completes (or fails, or times out) before NetworkManager starts, on every boot and in every transaction that starts NM. A later NM restart in the same boot does not re-import. |
| S3 | **Wi-Fi provisioning failures never block Ethernet.** No Wi-Fi provisioning outcome (no artifact; an invalid, truncated or partial artifact; bad credential input; a rejected or unverifiable country; a profile commit failure; a boot-FAT or scrub problem), and no internal error, crash, hang or timeout after the S7 permit was issued, prevents NetworkManager or `network-pre.target` from being reached, and the delay the importer can add to NM is bounded. A network-owner invariant failure (S7) is not a Wi-Fi provisioning failure. |
| S4 | **Fail closed on RF.** The radio fence is the importer's first mutating action and does not depend on FAT or the artifact; only withdrawing its own NetworkManager start permit, or recording a hold (S7), may come first. RF is enabled only after a current-boot `country_verified` result. A failed, timed-out or absent importer leaves RF blocked. |
| S5 | **Radio enable only through NetworkManager**, only while NM runs, and a clean NM stop or shutdown leaves NM's persisted radio state off. |
| S6 | **Convergence unchanged.** No new ordering edge to or from convergence; READY stays convergence's. |
| S7 | **NetworkManager starts only once ownership is established.** NetworkManager clears the wlan rfkill soft block when it starts with `WirelessEnabled=true` (§9.3 Q4: `NM_ENABLE_UNBLOCKS_RFKILL=YES`, `RF_ENABLED_AT_BOOT_BEFORE_COUNTRY=YES`), so that block alone cannot keep RF off. NetworkManager may start in a boot only after the importer has found it provably inactive and has ensured its persisted `WirelessEnabled=false`. Loss of certainty over NetworkManager ownership/order is a network-stack invariant failure. To preserve the country-before-RF guarantee, the NetworkManager service is not permitted to start for that boot. This is not a Wi-Fi provisioning failure (S3); it intentionally leaves Ethernet unavailable for that boot. The importer's exit status alone is not the mechanism. |
| S8 | **RF blocked before NodeGarden userspace.** Every wlan rfkill device is soft-blocked by the kernel when it registers, and no boot component that runs before the importer's fence can lift that block: a restore of saved rfkill state restores "blocked", or, if that cannot be proven, does not run. The importer's fence (§16.3 I1.2–I1.3) remains in force as the second, independent block. (D4.5.2 RF first-boot hardening, §16.2.4.) |

#### 16.2.2 Selected unit directives (current implementation choice)

**`nodegarden-wifi-import.service`** runs before NetworkManager:

```ini
[Unit]
# Default dependencies stay on: After=sysinit.target basic.target.
After=local-fs.target boot-firmware.mount systemd-rfkill.service
Before=network-pre.target NetworkManager.service nodegarden-wifi-radio.service
Wants=network-pre.target
# Deliberately absent: Requires=, BindsTo=, Requisite=, RequiresMountsFor=,
# OnFailure= towards anything, and any Condition*= that could skip the fence.

[Service]
Type=oneshot
RemainAfterExit=yes
TimeoutStartSec=90s
Restart=no
UMask=0077
LimitCORE=0
StandardInput=null

[Install]
WantedBy=NetworkManager.service multi-user.target
```

**`nodegarden-wifi-radio.service`** runs after NetworkManager:

```ini
[Unit]
After=NetworkManager.service nodegarden-wifi-import.service
Requisite=NetworkManager.service
PartOf=NetworkManager.service

[Service]
Type=oneshot
RemainAfterExit=yes
TimeoutStartSec=30s
Restart=no
StandardInput=null
# ExecStart enables the radio only under §16.4.
# ExecStop runs `nmcli radio wifi off` (best effort).

[Install]
WantedBy=NetworkManager.service
```

**`NetworkManager.service.d/nodegarden-wifi-gate.conf`**, a vendor drop-in in
`/usr/lib/systemd/system/`, is NetworkManager's start gate (S7):

```ini
[Unit]
ConditionPathExists=/run/nodegarden-appliance/wifi/nm-permit
ConditionPathExists=!/run/nodegarden-appliance/wifi/nm-hold
```

#### 16.2.3 How the selected directives meet the semantics

| Requirement | How |
| --- | --- |
| S1 Boot FAT available first | `After=boot-firmware.mount`. The fstab entry has no `nofail`, so a failed FAT mount already fails `local-fs.target` upstream. The importer still checks `/proc/self/mountinfo` itself before reading (§16.3, I2). |
| S2 Importer runs before NetworkManager owns Wi-Fi | `Before=NetworkManager.service network-pre.target`. `WantedBy=NetworkManager.service` puts the importer in every transaction that starts NM. `RemainAfterExit=yes` means a later NM restart in the same boot does not re-import. |
| S3 A Wi-Fi provisioning failure never prevents NM or Ethernet | NM has only `Wants=` + ordering on the importer. `Before=` is satisfied by completion **or failure**, so the importer's exit status never decides whether NM starts. The only gate is S7's permit, which the importer issues in I1, right after `WirelessEnabled=false` holds and before any FAT, artifact, country or profile work; no later outcome withdraws it. There is no `Requires=`/`BindsTo=`/`Requisite=` from NM or `network-pre.target` to the importer, the importer has no mount `Requires=`, every classified outcome exits 0, and `TimeoutStartSec` bounds the worst-case NM delay. |
| S4 RF stays blocked if the country cannot be verified | The fence (I1) is the importer's first mutating action, independent of FAT and artifact. The radio unit enables only on a current-boot `country_verified` record (§16.4). A failed, timed-out or absent importer leaves no such record. |
| S5 Radio enable goes through NM | It happens in `nodegarden-wifi-radio.service`, ordered after NM and `Requisite=` on it. `PartOf=` propagates NM stop/restart, so a clean NM stop or shutdown persists `WirelessEnabled=false` via `ExecStop`. |
| S6 Convergence is unchanged | No new edge to or from `nodegarden-appliance-converge.{service,timer}`. Convergence keeps observing the LAN through the D4.5.1b gate. `wlan0` in station mode is an ordinary LAN candidate (§6). |
| S8 RF blocked before NodeGarden userspace | §16.2.4: rfkill `default_state=0`, effective in every installed kernel, blocks each wlan device at registration; systemd-rfkill's `ExecStartPre=` drop-in proves every saved wlan state "blocked" before each start, and a failed proof stops that start before any restore. |
| S7 NM starts only once ownership is established | The drop-in's two `ConditionPathExists=` are evaluated when NM's start job runs, which is after the importer's job: `Before=NetworkManager.service`, and `WantedBy=NetworkManager.service` puts the importer in every transaction that starts NM. A start without the permit, or with a hold, is skipped: NM stays inactive, and the radio unit, `Requisite=` on NM, does not run. A failed importer is pulled into every later NM start of the boot and finds its hold first (§16.3 I0), so no later start passes. Both files are on the `/run` tmpfs, so each boot decides afresh. An importer that never ran, or stopped before I1.1 completed, issued no permit. |

#### 16.2.4 RF blocked before NodeGarden userspace (S8)

*D4.5.2 RF first-boot hardening, after the physical r8 `rf.country_order`
`REVIEW` (`pre_country_unblock_window_before_importer_exit`). That sealed
verdict is historical evidence and is not rewritten here.*

Two boot components act on the wlan rfkill state before the importer's fence
runs:

1. **The kernel, at device registration.** rfkill is a loadable module on the
   Raspberry Pi kernels (`CONFIG_RFKILL=m`), and the image's upstream
   `/etc/modprobe.d/rfkill_default.conf` sets `options rfkill
   default_state=0`, so the global wlan default is "blocked" when cfg80211
   registers the device. Linux `rfkill_register()` allocates the device
   zero-initialised (soft-unblocked), broadcasts `RFKILL_OP_ADD` with that
   state, and only then runs the scheduled sync that applies the global
   "blocked" default and broadcasts a `CHANGE` (soft=1). The driver's
   `set_block` is never called with "unblocked" on this path, and every
   userspace read or write of the device (sysfs, opening `/dev/rfkill`, a
   `/dev/rfkill` write) applies that sync first. An already-open
   `/dev/rfkill` reader therefore always sees ADD soft=0 followed by CHANGE
   soft=1 for a newly registered wlan device. This is the earliest point at
   which RF state can be enforced on a stock kernel; no userspace or boot
   configuration can make that ADD event carry soft=1. The image hygiene
   (`rfkill-default-blocked`) asserts the default is **effective**: rfkill
   is a module (not in `modules.builtin`) in every installed kernel; among
   the `modprobe.d` files kmod reads, at least one sets `default_state=0`
   and none sets another value; no `install rfkill` replaces the load; and
   `cmdline.txt` sets no other `rfkill.default_state`. A kernel command-line
   `rfkill.default_state=0` is **not** added: on a modular rfkill it is
   equivalent to the `modprobe.d` option, and `cmdline.txt` stays untouched
   (§19).

   *Source caveat.* The registration order above was read from
   `net/rfkill/core.c` on the Raspberry Pi `rpi-6.18.y` branch tip. That
   file is byte-identical to stable Linux `v6.18.34` (sha256
   `235898ce…ddae`), and the newest `rpi-6.18.y` commit touching it is the
   stable backport `a8c26800e022`, already in `v6.18.34`. The exact
   `6.18.34+rpt1` source package (`linux_6.18.34.orig.tar.xz`, sha256
   `640c4732…d760`) was **not** inspected, so this is not an exact-source
   proof. The operative evidence is runtime: the §21 observer records
   `/sys/module/rfkill/parameters/default_state` and the event order on the
   qualified Pi itself.
2. **`systemd-rfkill`, restoring saved state.** At each device's
   registration `ADD` it restores the value it saved for that device, from
   `/var/lib/systemd/rfkill/<ID_PATH>:wlan`, or `/var/lib/systemd/rfkill/wlan`
   for a device without an `ID_PATH` (systemd 257 `load_state`). After a
   Wi-Fi-enabled shutdown or a power cut that value is "unblocked" (§9.3 Q4:
   `SAVED_WLAN_RFKILL_AFTER_ENABLED_SHUTDOWN=0`). On a first boot there is no
   entry yet, and systemd-rfkill writes the registration `ADD`'s own soft=0
   as the saved value immediately, so even a power cut seconds after the
   first boot leaves "unblocked" saved. A restore of "unblocked" would lift
   the block at the driver before the importer runs.

**The fix: an `ExecStartPre=` on systemd-rfkill itself.** NodeGarden's only
change to systemd-rfkill is one vendor drop-in. It runs the Wi-Fi owner's
`rfkill-saved-block` step before **every** start of the service, however it
is started (socket activation by an rfkill event, or any other job). Every
restore happens in some start's `ExecStart`, so every restore is preceded by
the step in that same start:

**`systemd-rfkill.service.d/nodegarden-wifi-rfkill-saved.conf`**, in
`/usr/lib/systemd/system/`:

```ini
[Unit]
After=systemd-remount-fs.service
[Service]
ExecStartPre=/usr/bin/python3 -I -B /usr/lib/nodegarden-appliance/wifi/wifi_owner.py rfkill-saved-block
```

The step exits 0 only once it has **proven** every saved wlan entry is the
exact blocked file:

- an entry that is already the exact `root:root`, not group/other-writable,
  single-link regular file `1\n` is kept unchanged;
- any other regular file (`0`, empty, unparseable, oversize, another
  `parse_boolean` spelling, wrong owner or mode, hard-linked) is replaced by
  that file with the §17.1 primitive: temp file, `fsync`, `rename` over the
  entry (never through it), directory `fsync`;
- a wlan entry that is not a regular file (symlink, directory, FIFO, device)
  is **refused**, before anything is written. It is neither followed nor
  repaired;
- an untrusted directory (not a real directory, not root-owned, or group- or
  other-writable) is refused;
- after the replacement every wlan entry is re-read, and anything that is
  not the exact blocked file is refused.

Other radio types and systemd's own atomic-write temporaries are left alone.
A missing directory holds nothing to restore. (systemd creates it through
`StateDirectory=` before `ExecStartPre=` runs.)

**Failure semantics.** Any refusal, I/O error, atomic-replace failure or
unexpected exception exits non-zero, and the journal gets one `REFUSED`
reason line. By `systemd.service(5)`, a failing `ExecStartPre=` without a `-`
prefix stops the start: `ExecStart` does not run, so **nothing is restored**.
The service is `failed` for that start. The socket keeps `/dev/rfkill`
readable and triggers the service again. Each retry runs the proof again.
Once the default start limit is hit (5 starts in 10 s), the socket also
fails with `service-start-limit-hit`, and systemd-rfkill does not run for
the rest of the boot. That is the whole effect:

- No unit depends on `systemd-rfkill.{service,socket}` beyond ordering. The
  importer is only `After=` it. Neither unit, nor the drop-in, has a
  failure or start-limit action. The static qualifier checks both on the
  image.
- Ethernet, NetworkManager, the importer and boot therefore proceed, and the
  system reports `degraded`.
- The kernel's default block holds, and the importer's fence (§16.3 I1)
  establishes the normal fail-closed state independently.
- No rfkill state is saved for the rest of that boot. The next boot runs the
  proof again before its first restore.
- A wlan device that registers again mid-boot is restored "blocked" at most,
  never "unblocked", until the radio owner's next enable.

systemd-rfkill's own unit, `ExecStart` and sandbox are unchanged. It is still
never masked or disabled (§3.1). A successful start restores "blocked", and
it later saves whatever NetworkManager's radio enable sets.

*Why not a separate unit.* An earlier draft ran the step in its own oneshot,
pulled in by `Wants=` and `After=`. That design was **fail-open**:
`Wants=` lets systemd-rfkill start, and restore, even when the step failed.
`Requires=` would stop a start whose proof failed, but a `RemainAfterExit`
oneshot proves once per boot, not before each start. A later restore could
then read a value saved after the proof. `ExecStartPre=` ties the proof to
each start, with no unit of its own. The shipped systemd 257 unit (`Type=notify`,
`NoNewPrivileges=yes`, `StateDirectory=systemd/rfkill`, no
`ProtectSystem`/`ReadOnlyPaths`) leaves `/var/lib/systemd/rfkill` writable to
the root `ExecStartPre=`. Nothing made it unsuitable.

*Why not `systemd.restore_state=0`.* That kernel command-line switch is
upstream-supported. It disables every systemd-rfkill restore (and
systemd-backlight's), but it is rejected here:

- it is not wlan-only: Bluetooth and every other radio would lose their saved
  state;
- it lives in `cmdline.txt` on the user-writable boot FAT, which NodeGarden
  does not otherwise modify (§19), rather than in the root-owned `/usr`;
- it does not change the kernel's registration `ADD`.

The targeted drop-in is preferred.

The resulting order on every boot is:

1. kernel default (blocked);
2. systemd-rfkill's `ExecStartPre=` proof, then its restore (blocked), or no
   restore at all;
3. the importer's fence and country (§16.3);
4. NetworkManager on its permit (S7);
5. the radio unit, the only enable (§16.4).

The static qualifier holds the drop-in to its source and requires it to be
systemd-rfkill's only drop-in. The image hygiene asserts the effective
kernel default.

**Qualification interpretation (tooling decision).** The §21 observer stamps
each rfkill event when it reads it, not when the kernel queues it. Without a
rule, the registration pair of (1) reads as a short `pre_importer` unblock
window, whose measured length is the observer's read spacing. The r8
`REVIEW` was exactly that, and the sealed verdict stays as historical
evidence. The tooling's `rf.country_order` classifier therefore reads one
such `ADD` as "blocked" (`kernel_default_block_registration`) only when all
of these hold:

- the observer recorded exactly one `default_state` of `0` before the ADD;
- the ADD is live (not the initial enumeration), wlan, soft=0, and the first
  event seen for its index;
- the next event for that index is a wlan CHANGE soft=1;
- nothing in between can be or report an unblock or a radio enable.

Only that ADD is reinterpreted. The CHANGE and every later event, any
systemd-rfkill restore included, go through the unchanged rules. Each
accepted pair, and each wlan `ADD` soft=0 that did not qualify (with its
reason), is listed in the `rf-country.json` evidence. The ADD-to-CHANGE
spacing is never treated as a physical duration.

§21 G6 is unchanged. Its clean-shutdown and power-cut boots remain required
physical tests. They are the boots where a saved "unblocked" state exists.
Their journal is expected to show the step's
`saved wlan rfkill state blocked: … replaced=` line before systemd-rfkill's
restore.

### 16.3 Importer sequence (every boot)

The importer runs on every boot, not only the first. It uses no D4.4
first-boot state and adds no first-boot marker (§4).

- **I0 Preconditions and network ownership (§16.2 S7).** Read the current
  `boot_id`. If an earlier run of this boot recorded `nm-hold` (or the run
  directory cannot be trusted to show that it did not), stay held with the
  recorded reason. Otherwise read NetworkManager's unit state. Only a
  successful query answering `inactive` or `failed` lets I1–I4 run. If
  NetworkManager is active, activating, deactivating, reloading or
  refreshing, the reason is `nm_already_active`; if the query fails, times
  out or answers anything else, it is `nm_state_unknown`. Unknown ownership
  is never permission to mutate. Either is a **network-owner invariant
  failure**, not a Wi-Fi provisioning failure. The importer withdraws any
  `nm-permit` and records `nm-hold` with that reason, so NetworkManager does
  not start for the rest of the boot. It then applies only the rfkill block
  of I1 (steps 2–3), records `blocked` with that reason, and changes nothing
  else: no `NetworkManager.state` write, no profile, intent or journal
  change, no FAT read or scrub (the artifact is preserved as the redo input
  for a later boot), and no `country_verified` record. It exits 3.
  Otherwise, withdraw any permit an earlier run of this boot issued; then,
  after I1.1, ensure the state directories exist with the §15 modes and
  delete stale staging files (the keyfile's `.nodegarden-wifi.nmconnection.tmp`
  and the other state-dir temporaries).
- **I1 Radio fence.** This is the first mutating step, and it does not
  depend on FAT or the artifact.
  1. Ensure `[main] WirelessEnabled=false` in
     `/var/lib/NetworkManager/NetworkManager.state`. NetworkManager owns this
     file; the importer neither owns nor regenerates it. The update is
     **surgical**:
     - If the field already reads `false`, nothing is written.
     - Otherwise only that field's value is changed: the key is added to
       `[main]`, or `[main]` is added, if missing. Every other byte stays as
       it was: unrelated keys (for example `NetworkingEnabled`,
       `WWANEnabled`), other groups, comments, ordering, and the file's mode
       and owner.
     - The write is atomic: temp file in the same directory, `fsync`,
       `rename`, directory `fsync` (§17.1).
     - If the file is absent, it is created as exactly `[main]` +
       `WirelessEnabled=false`, root:root `0644`, because NM defaults to
       enabled without it.
     - If the file cannot be parsed as a key file, it is **not** rewritten.
       The importer records `fence_failed`, still applies the rfkill block
       (step 2), and the radio is not enabled this boot.
     - Once the field reads `false`, and before any other step, the importer
       issues NetworkManager's start permit `nm-permit` (S7). If the field
       cannot be ensured (unparseable, oversize or not a regular file, or an
       I/O error), no permit is issued and NetworkManager does not start this
       boot: it would start on its own persisted state and could lift the
       rfkill block (Q4). No hold is recorded, since ownership was never in
       doubt; a later run of the boot that can ensure the field issues the
       permit. The rest of the importer runs as usual.
  2. Wait a bounded time (≤ 20 s) for the wlan rfkill device, then apply the
     rfkill soft block.
  3. The block must be in force when I4 ends. `systemd-rfkill` may restore
     a saved unblocked state (`SAVED_WLAN_RFKILL_AFTER_ENABLED_SHUTDOWN=0`,
     §9.3), so D4.5.2a-3 must re-assert or re-verify the block after that
     restore. `systemd-rfkill` itself is never masked or disabled (§3.1).
     Since §16.2.4 the saved wlan state is proven "blocked" before any
     restore, or systemd-rfkill does not run; this re-assertion stays as the
     independent second block.
  4. No wlan rfkill device by the deadline is `rfkill_unavailable`: no
     Wi-Fi this boot, fence state still written.
- **I2 Import transaction (§17).** It runs when the artifact, its staging or
  AppleDouble residue, or a journal is present. Before reading anything,
  the importer verifies through `/proc/self/mountinfo` that
  `/boot/firmware` is a vfat mount with the §12 ownership and masks. If
  not, nothing is read or scrubbed: outcome `skipped`, reason
  `fat_unhardened` or `fat_unavailable`.
- **I3 Country.** This runs only when the NodeGarden keyfile exists.
  0. If the pair guard `country-pending` exists, or its absence cannot be
     established, the profile has no committed intent: an interrupted T5
     that this boot could not redo (§17.2, §17.3) leaves neither intent
     provably the keyfile's. Record `country_missing`; RF stays blocked.
     The guard and the keyfile are kept, and a later boot with a valid
     artifact resolves them. `country_missing` here means that no
     trustworthy effective country exists for the profile, even though a
     well-formed `country` file may exist (§16.7).
  1. Read the committed country intent.
  2. With RF still blocked, run `iw reg set <CC>`.
  3. Verify the **global** regulatory domain reports `<CC>`. `phy#0` may
     report `99`; the check is the global country, as in Q4.
  4. On success, record `country_verified`. Otherwise record
     `country_missing` or `country_unverified`, and RF stays blocked.
  5. With no NodeGarden keyfile, record `no_profile`. Wi-Fi stays off, which
     is the D4.5.1a baseline.
- **I4 Exit.** Confirm the fence still holds and write `radio-status`. Exit 0
  for every classified outcome; an unexpected internal error exits 1. An
  import transaction left unresolved (§16.5, §17.2: the keyfile rename's
  durability unconfirmed, or the pair guard neither withdrawn nor cleared
  durably) also exits 1, on the same fail-closed path: RF re-blocked, no
  `radio-status` and no new `import-status` for the boot, the artifact
  kept. It is a known condition, deliberately not a classified outcome,
  so the status vocabularies stay unchanged. An earlier boot's
  `import-status` stays as it was, under that boot's `boot_id`, and is
  never this boot's result (§16.7).
  Either way NM starts next, on the permit issued in I1.1. Exit 3 means, and
  is the only status that means, that no permit was issued (an I0 hold, or
  I1.1 could not ensure the field) and NM does not start this boot.

### 16.4 Radio enable (after NetworkManager)

`nodegarden-wifi-radio.service` acts only if `radio-status` for the
**current** `boot_id` is `country_verified`, the NodeGarden keyfile exists,
and NetworkManager's gate is open: `nm-permit` exists and `nm-hold` does not
(§16.2 S7). A pair guard beside the keyfile (§17.2) is `country_missing`
here too: the unit applies the rfkill block and records it, and never
enables.

1. Re-verify that the global country equals the intent.
2. Run `nmcli radio wifi on`.
3. Re-verify that the global country is retained.

On success the state is `enabled`, and NM autoconnects the profile with its
default retry policy. If the country is not retained, the unit runs `nmcli
radio wifi off`, applies the rfkill block and records `country_lost`. An NM
error records `enable_failed`, with the radio left off.

In any other case the unit changes nothing, and RF stays blocked by the
fence. `ExecStop` turns the radio off through NM, so NM persists
`WirelessEnabled=false` on clean shutdown. After a power cut, I1 restores it
before NM next starts.

### 16.5 Failure semantics

| Condition | Wi-Fi this boot | NetworkManager / Ethernet | Profile and intent |
| --- | --- | --- | --- |
| No artifact, no profile | off (blocked) | starts normally | none |
| Valid artifact, country verified | imported, enabled after NM | starts normally | replaced atomically |
| Invalid / truncated / partial artifact | prior profile used as normal | starts normally | **prior kept** byte for byte |
| Artifact country not verifiable | prior profile, if any, under the prior country | starts normally | **prior kept** |
| Committed country not verifiable on a later boot | off (blocked) | starts normally | kept, retried next boot |
| Boot FAT missing or not hardened | prior profile as normal; no read, no scrub | starts normally | kept |
| Commit I/O failure before the keyfile rename | prior profile as normal | starts normally | **prior kept** (the keyfile rename never ran; this attempt's pair guard withdrawn durably; the committed intent was never touched) |
| Commit unresolved: keyfile renamed but its directory `fsync` failed; pair guard not withdrawn or not committed durably; or a redo's commit failure beside an earlier boot's guard | off (blocked; no `country_verified` record; importer exits 1) | starts normally | renamed profile, if any, not acknowledged; pair guard kept; **artifact kept** as redo input, no new import record; the next boot with the artifact redoes the pair with the same UUID |
| Pair guard present and no usable redo input this boot (boot FAT missing or not hardened; artifact absent, refused or country-rejected) | off (`country_missing`) | starts normally | keyfile and guard kept; retried on every boot; a valid artifact resolves the pair (§17.3). A refused or country-rejected artifact is no redo input and is scrubbed as usual; a valid one is kept until its commit completes |
| Scrub failure | per import outcome | starts normally | per import outcome. Reported as `scrub=failed` and retried on every boot, also when the pathname is gone but the FAT root `fsync` or `syncfs` failed. Never an accepted steady state (§17.3). |
| Persistent sync failure (the FAT, or the root filesystem under T5) | per row above: scrub failure, or commit unresolved | starts normally | a fail-closed error condition on every boot it lasts, never a success: `scrub=failed` with the journal kept, or exit 1 with `import unresolved` logged and the artifact kept. Diagnostics are the reason-coded records and log lines only, never input or credentials (§16.7). The boot FAT may still hold the artifact, so such a Pi cannot pass G9 (§21) |
| Importer crash, hang or timeout after I1.1 | off (no `country_verified` record) | starts after the bound (permit already issued) | kept |
| Importer absent, or crash, hang or timeout before I1.1 completed | off | **not started this boot** (no permit, §16.2 S7) | kept |
| `NetworkManager.state` cannot be ensured `WirelessEnabled=false` | off (`fence_failed`) | **not started this boot** (no permit, §16.2 S7) | per import outcome |
| NetworkManager active, or its state unknown, when the importer runs | off (rfkill-blocked) | **not started this boot** (`nm-hold`, §16.2 S7); an NM already running is not stopped, but does not start again | kept; the artifact is neither read nor scrubbed and is imported on a later boot |
| NM fails to start | off | (NM's own failure) | kept |

The **not started** rows are network-owner invariant failures (§14.1
decision 18), not Wi-Fi provisioning failures; Ethernet is unavailable for
that boot by design. Every other row starts NetworkManager normally.

A valid artifact always replaces the profile. Association is not tested
before commit, because nothing pre-NM can test it. A wrong password
therefore yields an imported profile that fails to associate; recovery is
§14.3. The importer never falls back to an older profile, and NodeGarden
keeps exactly one.

### 16.6 The NodeGarden NetworkManager profile

There is exactly one file, written only by the importer:

```ini
[connection]
id=nodegarden-wifi
uuid=<kept from the current NodeGarden keyfile if valid, else a new random v4>
type=wifi
interface-name=wlan0
autoconnect=true
permissions=

[wifi]
mode=infrastructure
ssid=<the SSID octets as decimal bytes, each followed by ';'>
hidden=false

[wifi-security]
key-mgmt=wpa-psk
psk=<the validated PSK, keyfile-escaped>
psk-flags=0

[ipv4]
method=auto

[ipv6]
method=auto
```

- **SSID.** The exact §13 octets, never decoded, trimmed or normalised. The
  decimal byte-list form is unambiguous for every byte value. D4.5.2a-3 must
  prove that NM reads back the exact octets (§21).
- **PSK.** The exact validated bytes. Every `\` is written as `\\` and every
  space as `\s`, so that GKeyFile returns the original bytes, including
  leading and trailing spaces. Other printable ASCII is written literally.
  A 64-hex raw PSK is written as is. The PSK never passes through argv,
  `nmcli` or D-Bus.
- **Bindings.** The profile is bound to `wlan0`, never to an `ng-*`
  interface. It is a system profile (`permissions=` empty, `psk-flags=0`).
- **NM defaults.** Addressing is NM's default DHCP/SLAAC behaviour, as for
  Ethernet. There is no static address, BSSID, channel, band, MAC policy or
  priority.
- **Stable UUID.** Keeping the UUID makes replacement idempotent: re-importing
  the same artifact produces byte-identical keyfile bytes.
- **Other profiles.** Profiles not written by the importer are outside this
  contract and are never edited or deleted. The distributable image ships
  none (§3).

### 16.7 Status records and reason codes

Both records are closed-schema `key=value` data. Keys come in a fixed order
and are written atomically, as the other appliance records are. They are
never sourced or evaluated. Neither record contains an SSID, PSK, country,
BSSID, IP address, artifact bytes, Base64, or any digest of artifact bytes.

**`import-status`**, schema `nodegarden-wifi-import-status/1`, keys
`schema boot_id utc outcome reason codec_reason scrub`:

| Key | Values |
| --- | --- |
| `outcome` | `imported`, `refused`, `skipped` |
| `reason` | `none`, `invalid_artifact`, `partial_artifact`, `artifact_unreadable`, `country_rejected`, `commit_failed`, `fat_unavailable`, `fat_unhardened` |
| `codec_reason` | `none`, or exactly one registered §13 `REASONS` code when `reason=invalid_artifact` |
| `scrub` | `done`, `resumed`, `failed`, `not_attempted` |

Its `boot_id` names the boot whose import the outcome describes; a resumed
scrub keeps the journaled boot's. A boot that writes no new record (no
FAT names, an unresolved transaction, §16.3 I4, or an internal error)
leaves the earlier record in place. A record whose `boot_id` is not the current boot's is
never evidence of an import on the current boot, and no record of an
earlier boot is ever read as current-boot success. The radio decisions
use only the current boot's `radio-status` (§16.4), which I0 deletes
before the import runs. `scrub=done` and `scrub=resumed` are written only
after the FAT root `fsync` and `syncfs` succeeded (§17.1).

**`radio-status`**, schema `nodegarden-wifi-radio-status/1`, is boot-scoped.
Its keys are `schema boot_id utc state reason`:

| Key | Values |
| --- | --- |
| `state` | `blocked`, `country_verified`, `enabled` |
| `reason` | `none` (with `country_verified`/`enabled`), or for `blocked`: `no_profile`, `country_missing`, `country_unverified`, `rfkill_unavailable`, `fence_failed`, `nm_already_active`, `nm_state_unknown`, `nm_unavailable`, `enable_failed`, `country_lost` |

`country_missing` means that the profile has no trustworthy effective
country: the committed intent is absent or invalid, or a pair guard
(§17.2) leaves it unproven. It never says by itself that the `country`
file is absent, and no reader infers that from it.

**`nm-hold`**, schema `nodegarden-wifi-nm-hold/1`, is boot-scoped too, in
the same `/run` directory. Its keys are `schema utc reason`, and `reason` is
`nm_already_active` or `nm_state_unknown`. Its existence, not its content,
holds NetworkManager (§16.2 S7); one that cannot be read still holds.
`nm-permit` is an empty file.

The two status records are diagnostics. **They do not gate or write READY** (§5),
they add no state to the D4 status contract, and they change no presentation
copy. Surfacing them in the UI is later work.

### 16.8 Unchanged neighbours

- READY, the LAN gate and `.appliance-network` (§6.1, §6.2).
- `install.sh` and the D4.5.1c seed review (§6.3). A Wi-Fi-only fresh install
  selects the `wlan0` address through the existing rules.
- D4.4 lifecycle and status contract.
- `machine-id` handling.
- Absence of accounts and passwords, SSH disabled, cloud-init and userconfig
  disabled.

One pre-existing behaviour is kept, and is **approved** (§14.1, decision 17):
`install.sh` may record the connected station SSID as `HUB_WIFI_SSID` in
`.env` to prefill node flashing (§7.1). The SSID is not treated as a password
or credential, and `.env` never contains the PSK. The onboarding status
records (§16.7) nevertheless remain reason-code-only and never contain the
SSID.

**Derived copies of `HUB_WIFI_SSID` (approved 2026-10-09, after the r9
`L2-W1-FIRST-WIFI-a1` forensic review).** `docker-compose.yml` passes the
value into the hub container's environment (`HUB_WIFI_SSID:
${HUB_WIFI_SSID:-}`), where `hub/nodegarden/flash/api.py` reads it for the
flash-page prefill. The container runtime therefore holds the same
environment entry, `HUB_WIFI_SSID=<ssid>`. These copies are a mechanical
consequence of the approved prefill and are approved as part of
`HUB_WIFI_SSID`:

| Store | Path |
| --- | --- |
| Docker container configuration | `/var/lib/docker/containers/<id>/config.v2.json` |
| containerd metadata (the container's OCI spec) | `/var/lib/containerd/io.containerd.metadata.v1.bolt/meta.db` |
| containerd runtime bundle spec | `/run/containerd/io.containerd.runtime.v2.task/moby/<id>/config.json` |
| environment of a process inside a Docker container | `/proc/<pid>/environ` |

The approval is exact. A copy is derived only when it is one complete
`HUB_WIFI_SSID=<ssid>` entry, framed as its store frames an environment entry
(a JSON string, or a NUL-terminated `environ` string), at one of these paths;
for `/proc`, only in a process whose cgroup is one Docker container. Any
other SSID copy in the same files, any other encoding, and any copy
elsewhere (other Docker or containerd files, other processes, journal
entries) remains an undeclared local copy and is REVIEW under G10. The PSK is
never part of this approval: a PSK form outside the keyfile remains a finding
wherever it is. Whole-card raw hits on these files' blocks remain
`FORENSIC_REVIEW` observations (§21 G9).

Appliance Mode installer output never carries the SSID. `install.sh
--mode=appliance` runs under the converge service, whose stdout and stderr go
to the journal, so its Hub network summary reports `Node WiFi: (set, not
shown)`, as `install.log` and `nodegarden-report` already do. The Host Mode
summary, shown to the person running the installer, is unchanged.

### 16.9 Implementation record (D4.5.2a-3)

Source only; no image was rebuilt and nothing in §21 has run. Choices made
inside the frozen semantics, each pinned by a source test:

- **Layout.** `wifi_owner.py` with the fixed argv words `import`,
  `radio-on`, `radio-off`, installed to `/usr/lib/nodegarden-appliance/wifi/`.
  It loads the canonical codec (installed unchanged to
  `/usr/lib/nodegarden-appliance/provisioning/`) by sibling path. The
  builder creates no state directory: `/var/lib/nodegarden-appliance/wifi`
  and `/run/nodegarden-appliance/wifi` are created at runtime in I0.
- **Units.** The §16.2.2 directives verbatim, including NetworkManager's
  gate drop-in. Additive only:
  `NoNewPrivileges=yes` (both), `UMask=0077` and `LimitCORE=0` (radio unit),
  `TimeoutStopSec=15s` (radio unit). The importer deliberately has no
  filesystem or device namespacing, because a namespace that fails to set
  up would skip the fence.
- **Fence persistence.** `rfkill block wlan` is applied at once (type-wide)
  and again when the device appears. The block is then re-asserted until it
  has held for 2 s and `systemd-rfkill.service` is idle, bounded by 15 s.
  A block that never stays in force is `fence_failed`. I4 re-checks.
- **NetworkManager query (review decision 3).** Three-valued. Inactive is
  a successful `systemctl show` answering `inactive` or `failed`; active is
  `active`, `activating`, `deactivating`, `reloading` or `refreshing`;
  everything else (a failed or timed-out query, `maintenance`, an empty or
  unrecognised answer) is unknown. Only inactive runs I1–I4. Active
  (`nm_already_active`) and unknown (`nm_state_unknown`) both get the
  bounded rfkill fence of I1, hold NetworkManager for the rest of the boot,
  and make no other mutation (§16.3 I0).
- **Network-owner gate (review, after Q4).** Q4 measured
  `NM_ENABLE_UNBLOCKS_RFKILL=YES` and `RF_ENABLED_AT_BOOT_BEFORE_COUNTRY=YES`.
  An earlier revision let NetworkManager start after an unknown state query
  with `NetworkManager.state` untouched, so NetworkManager could restore
  `WirelessEnabled=true` and lift the block before a country was verified.
  The gate is a drop-in, `NetworkManager.service.d/nodegarden-wifi-gate.conf`,
  with `ConditionPathExists=` on `nm-permit` and on the absence of `nm-hold`.
  It is not an exit status: a `Requires=` on the importer would also hold NM
  on internal errors after the fence. The permit is issued right after
  `WirelessEnabled=false` holds, so only an active or unknown
  NetworkManager, an unfenceable `NetworkManager.state`, or an importer that
  never ran or stopped before that point keeps NM down. The radio unit also
  requires the open gate. A held boot exits 3.
- **Same-boot NetworkManager restart.** `radio-off`, after a successful
  `nmcli radio wifi off`, returns a current-boot `enabled` record to
  `country_verified`. A restart then re-runs §16.4 in full: re-verify,
  enable, re-verify. No other state is ever upgraded. Approved in review
  (decision 2): only a current-boot record is rewritten; a failed
  `nmcli radio wifi off` leaves `enabled` as it is, so it is never
  downgraded to `country_verified`; the re-enable still needs the
  NodeGarden profile and every §16.4 gate.
- **Commit failure inside T5 (D4.5.2 I1, decisions D1, D2, D14; supersedes
  the D4.5.2a-3 restore-or-remove rollback).** The new intent no longer
  replaces the committed one before the keyfile. It is renamed to the pair
  guard `country-pending` and made durable; the keyfile is renamed and made
  durable; only then does the guard become the committed `country`. If the
  keyfile rename fails, the guard is removed and that removal made durable,
  even when removing the keyfile's staging file failed. If the removal fails,
  or the keyfile's directory `fsync` fails, or the guard cannot be committed
  durably, the import is unresolved: exit 1 on the fail-closed path, the
  artifact kept, and the guard keeps I3 and the radio unit off the pair
  until a boot redoes it. A guard an earlier boot left is never withdrawn by
  a later attempt, because that boot's keyfile rename may have happened. A
  potentially inconsistent pair is therefore never used, including on boots
  without the FAT.
- **Journal.** Schema `nodegarden-wifi-import-journal/1`, keys
  `schema boot_id state outcome reason codec_reason`. A redone T8 takes
  `boot_id` from the journal and records `scrub=resumed`.
- **Keyfile directory and staging (review decision 1).** Upstream ships
  `/etc/NetworkManager/system-connections` `0755`; the builder makes it
  `root:root` `0700`. NetworkManager runs as root and owns the directory, so
  it reads and writes there unchanged. Before each commit the importer
  requires the directory to be root-owned and not group- or
  other-writable, and narrows its group and mode to root and `0700` if
  needed; it never widens them, and touches the directory on no other boot.
  The keyfile is staged as `.nodegarden-wifi.nmconnection.tmp` in
  `/var/lib/nodegarden-appliance/wifi/` (`0700`), never in a directory
  NetworkManager scans, created `0600` with `O_CREAT|O_EXCL|O_NOFOLLOW`, and
  renamed across into place; both directories are then `fsync`ed. That
  rename is atomic only within one filesystem, which the Pi's single ext4
  root filesystem provides; the importer checks it and otherwise refuses
  with `commit_failed` before staging anything.

## 17. Power-loss and idempotency model

### 17.1 Durability primitives

- **ext4 (rootfs).** Every committed file is written as follows:
  1. open a temp in the same directory with `O_CREAT|O_EXCL|O_NOFOLLOW` and
     mode `0600`. The NM keyfile is the one exception: its temp is opened
     in the Wi-Fi state directory on the same filesystem (§15), so nothing
     NetworkManager scans ever holds a partial keyfile;
  2. write, `fchmod` to the file's contracted mode (§15: `0600`, except
     `NetworkManager.state`, which keeps its existing mode), `fchown 0:0`,
     then `fsync` the file;
  3. `rename` it over the final name, then `fsync` the directory (for the
     keyfile, the target directory and then the state directory).

  A reader therefore sees either the complete old file or the complete new
  one, never a torn keyfile. A failed directory `fsync` is never read as a
  durable commit: after the keyfile's rename it leaves the import
  unresolved (§16.5, §17.2).
- **FAT logical scrub.** "Scrub" in this document always means a **logical
  scrub**: removal of the secret from the *live* filesystem. It is **not**
  guaranteed secure physical erasure. For each of the artifact, the staging
  file and AppleDouble residue:
  1. open the existing file without truncation and overwrite the live
     file contents, for their full length, with `0x00`;
  2. `fsync` the file;
  3. `unlink` it;
  4. `fsync` the FAT root directory, then `syncfs`;
  5. verify the pathname is absent (`lstat` → `ENOENT`). A pathname that is
     still present is `scrub=failed`. So is a failed `fsync` or `syncfs` in
     step 4, even if the pathname is absent: the journal stays, and the
     next boot records `scrub=resumed`.

  On FAT and flash media, the overwrite does not guarantee that the old
  bytes are gone from the medium. The SD controller's wear levelling and
  remapping (NAND/FTL), FAT cluster reuse, and forensic recovery from the
  physical card are **outside the threat model** (§12.2). Qualification
  checks residue on both the live filesystem and the raw partition (§21,
  G9).

  Any partial zero-overwrite puts a NUL byte into the content, which §13.3
  always refuses (`control_byte`, or `unterminated`). A torn scrub therefore
  can never parse as a valid, different credential.
- **The artifact as redo log.** Until T6 the FAT artifact is unchanged, and
  re-running the import from it is deterministic. The UUID is kept and the
  bytes are identical, so every step before T6 is redone rather than
  recovered.

### 17.2 Transaction steps

| Step | Action |
| --- | --- |
| T1 detected | regular file at the runtime artifact path, on a verified hardened mount |
| T2 parsed | one bounded read (≤ `MAX_ARTIFACT_BYTES` + 1) into memory; §13 `parse` exactly once; no re-read between validation and use |
| T3 country intent validated | with RF fenced: `iw reg set <CC>`, verify global `<CC>`. Failure → `country_rejected`, skip to T6. |
| T4 profile staged | staging keyfile and staging country intent written and `fsync`ed, both in the Wi-Fi state directory (§17.1) |
| T5 profile committed | T5a: rename the staged intent to the pair guard `country-pending`, `fsync` the state directory. T5b: rename the keyfile into place, `fsync` the keyfile directory, then the state directory. T5c: rename `country-pending` over `country`, `fsync` the state directory. |
| T6 scrub-pending durable | `journal` committed: `state=scrub_pending`, `outcome`, `reason`, `codec_reason`, `boot_id`; no secret, no digest |
| T7 artifact logically scrubbed | FAT logical scrub (§17.1) of the artifact and any residue, ending with verified pathname absence |
| T8 scrub state cleared | `import-status` committed from the journal, then `journal` unlinked and directory `fsync`ed |

A refusal at T2 (`invalid_artifact`, `artifact_unreadable`), or a
staging-only or residue-only FAT (`partial_artifact`), skips T3–T5 and
continues at T6. A commit I/O failure at T4, at T5a, or at T5b's rename is
`commit_failed`, also continuing at T6, once this attempt's guard is
removed and that removal is `fsync`ed. The committed intent is never
touched before T5c, so the prior pair is intact. A failed state-directory
`fsync` inside T5b is not a commit failure: it covers only the removal
of the keyfile's staging name, which a later I0 deletes if it reappears,
and T5c's own `fsync` of that directory decides the commit.

**The pair guard.** While `country-pending` exists, the committed intent is
not known to belong to the keyfile beside it. The guard is durable before
the keyfile can change (T5a) and is cleared, by becoming the committed
intent, only after the keyfile's rename is durable (T5c). Every directory
entry it orders is made durable by its own directory's `fsync`, so the
guard does not rely on one directory's entries reaching disk before
another's. I3 and the radio unit treat a guard as `country_missing`
(§16.3, §16.4).

**Unresolved commit.** The import stops before T6, keeps the artifact as the
redo input, records no import outcome and exits 1 on the fail-closed path
(§16.3 I4, §16.5) when:

- the keyfile directory `fsync` after T5b fails (the rename may revert on a
  power cut while the guard is durable);
- T5c's rename or its `fsync` fails;
- this attempt's guard cannot be removed, or its removal not `fsync`ed,
  after T5b's rename failed;
- any commit failure happens while a guard from an earlier boot is present.
  That guard is never withdrawn by a later attempt, because the keyfile
  rename it covers may have happened.

A refused or country-rejected artifact cannot resolve a guard. It is
scrubbed as usual, and Wi-Fi stays off until a valid artifact is imported.

### 17.3 Power loss between steps

On every boot, the importer resolves this table before I3 runs, so the
country and radio decisions only ever see a consistent pair. When a boot
cannot resolve it (no FAT, no hardened FAT, or no valid artifact), the pair
guard keeps I3 at `country_missing`, and Wi-Fi stays off while Ethernet
starts.

| Power lost after … before … | State found on next boot | Resolution |
| --- | --- | --- |
| (none) … T1 | prior profile and intent; artifact on FAT | normal import |
| T1 … T2 | same | redo from T1 |
| T2 … T3 | same (parse was memory only) | redo |
| T3 … T4 | same (kernel country is volatile) | redo |
| T4 … T5 | prior profile and intent, stale staging files | I0 deletes staging files; redo |
| inside T5: guard durable, keyfile not renamed | **prior** profile and intent, guard (new intent); artifact on FAT | redo completes T5 before I3. Without the FAT or a valid artifact: `country_missing` until it returns |
| inside T5: keyfile renamed, its directory not synced | prior **or** new profile, prior intent, guard; artifact on FAT | as the row above; the guard means neither keyfile is trusted |
| inside T5: keyfile durable, guard not committed | **new** profile, prior intent, guard; artifact on FAT | as the row above |
| inside T5c: guard renamed, directory not synced | new profile; the new intent as `country`, or still as the guard | either the new pair (consistent) or the row above |
| T5 … T6 | **new** profile and intent; no guard; artifact on FAT; no journal | redo: same UUID, byte-identical commit, continue |
| T6 … T7 | new state; journal `scrub_pending`; artifact intact | artifact parses: re-import (idempotent), then scrub |
| inside T7: partially zeroed | journal; torn artifact | parser refuses it: keep the journaled outcome, `scrub=resumed`, scrub again |
| inside T7: unlinked, directory not synced | journal; artifact zeroed or absent | as the two rows above |
| T7 … T8 | journal; no artifact or residue | T8: commit `import-status`, unlink `journal` |
| inside T8: status written, journal not unlinked | journal; status present | rewrite the identical status, unlink `journal` |

Invariants:

- **The keyfile on disk is always the complete prior or the complete new
  profile.** A reboot ends with the prior valid profile, the newly valid
  profile, or a safe re-import or scrub continuation.
- **No country decision on an unresolved pair.** Without a pair guard, the
  committed intent is the one committed with the keyfile beside it. With a
  guard, neither I3 nor the radio unit uses the pair (`country_missing`),
  on any boot, until a commit completes T5c.
- **A present, parseable artifact is always input.** If the owner replaced it
  after a power cut, the new artifact is imported. While a journal exists, a
  present artifact that the parser refuses is residue: the journaled outcome
  stands. This is indistinguishable from fresh garbage written mid-scrub,
  and both lead to the same safe state.
- **No plaintext artifact is an accepted steady state.** Every boot that sees
  an artifact handles it. A failed scrub is reported (`scrub=failed`) and
  retried on every boot, and §21 fails on any residue.
- **Residual risk.** FAT metadata is not journaled. A power cut *during* the
  FAT unlink can leave a FAT inconsistency, which the upstream boot-time
  `fsck` of `/boot/firmware` (fstab pass 2) normally repairs. Overwriting in
  place allocates nothing, and the scrub makes a single unlink per file, so
  the window is minimal. The Closed-Alpha remedy for an unbootable card is
  reflashing. The §21 power-cut test targets T5–T7, not the unlink itself.

## 18. Credential handling

- **Inputs.** SSID and PSK enter only through the SD-prep tool's interactive
  prompts (§19) and the FAT artifact. They never pass through argv,
  environment variables, config files, stdin pipes, subprocess command lines,
  `nmcli` arguments or D-Bus calls. The only argument passed to `iw` is the
  country.
- **No logging.** The tool writes no log. The importer's journal output, unit
  messages and exceptions carry only reason codes, field names and line
  numbers (§13.6). Nothing logs or echoes artifact bytes.
- **Status.** Reason codes only (§16.7).
- **At rest on the Pi.** The PSK exists at rest only in the root:root `0600`
  NM keyfile. The SSID is in the same keyfile and, by approved existing
  behaviour, in `HUB_WIFI_SSID` and its approved derived container-runtime
  copies (§16.8); it is not treated as a credential,
  and it is never in an onboarding record. The keyfile's transient staging file is `0600`, created exclusively in
  the root-only Wi-Fi state directory (never in a directory NetworkManager
  scans), and deleted on failure or at the next I0. The keyfile's directory
  is `root:root` `0700`. The
  journal, the intent and both status records are secret-free. The importer
  runs with `LimitCORE=0`. Process memory and swap are not otherwise
  claimed.
- **On FAT.** While present, the artifact is root-only `0600` through the §12
  mount. It is logically scrubbed (§17.1) after **every** classified
  handling: valid, invalid, truncated, partial or country-rejected. The
  staging file and AppleDouble companions are secret residue and are
  logically scrubbed whenever found. Nothing is scrubbed when the mount
  cannot be verified. A logical scrub removes the secret from the live
  filesystem only. It is **not** a guarantee of secure physical erasure, and
  NAND/FTL wear-levelling remanence and forensic recovery from the card
  remain outside the threat model (§12.2).
- **Never touched.** `machine-id`, user accounts and passwords, SSH
  enablement, `authorized_keys`, cloud-init and userconfig.
- **Qualification evidence.** It uses dedicated qualification-only canary
  credentials, never a real household network. Evidence records the keyfile's
  path, mode, owner, keys and the PSK's presence and length, never its
  value. FAT and leak scans record their results and hashes, not the
  secret.

## 19. SD-prep tool and boot-FAT capability marker (D4.5.2a-4)

### 19.1 The tool

`nodegarden-sd-prep` is a guided Python 3 CLI that imports the canonical
codec `scripts/appliance/provisioning/wifi_provision.py`. It uses that file
directly, not a copy. D4.5.2a-4 decides its packaging. The qualified
Closed-Alpha host is Linux; other host platforms are not claimed until
separately proven.

- **Invocation.** `nodegarden-sd-prep <FAT-root>`. argv carries only that
  path (plus `--help` and `--version`). There are no credential or country
  options, no environment input and no config file. The tool refuses to run
  without a terminal for its prompts.
- **Target check.** `<FAT-root>` must be the root of a mounted FAT
  filesystem (on Linux, checked through `/proc/self/mountinfo`, fstype
  `vfat`/`msdos`).
- **Capability-marker check (§19.3).** The marker must be present, a regular
  file, at most 256 bytes, and byte-exact. It must declare
  `provisioning=nodegarden-wifi-provision/1`. Anything else is refused:
  an arbitrary FAT volume, or an older NodeGarden image without the importer,
  which would never import or scrub the artifact. The check proves
  compatibility, not which card or Pi this is, and it authenticates nothing.
- **Prompts.**
  1. Country: two letters, with no default and no inference from locale,
     timezone or network.
  2. SSID: visible input, UTF-8, 1–32 bytes, never trimmed. The tool shows
     the byte length.
  3. PSK: entered twice without echo.

  The values are validated by constructing `WifiProvision`, and refusals
  print codec reason codes only.
- **Replacement.** If an artifact is already present, the tool asks for
  confirmation to replace it. It never reads the existing artifact.
- **Encoding.** `encode(model)`, then a self-check that `parse(bytes) ==
  model`.
- **Output.** The PSK is never printed. Only the country and the SSID byte
  length are shown. The tool ends with an instruction to eject the card.

### 19.2 Atomic FAT write

1. Remove any stale `nodegarden-wifi-provision.partial`.
2. Create it exclusively, write the canonical bytes and `fsync` it.
3. Rename it over `nodegarden-wifi-provision` and `fsync` the FAT root
   directory.
4. `syncfs` where available.
5. On failure, remove the staging file (best effort) and report.

A host crash can still leave a staging file, or an artifact without its
final LF. The staging file may then hold secret material. The importer
treats it as secret residue and logically scrubs it without ever importing
it (§15). The codec refuses the truncated artifact (`unterminated`), which
is then scrubbed like any refused artifact. The user edits no file, and the tool
writes nothing else on FAT: no marker change, no `config.txt` or
`cmdline.txt` change, no legacy Raspberry Pi OS file (§4) and no extended
attributes.

The tool creates no host-side temp file, log, cache, config or history
entry. Secret buffers are cleared on a best-effort basis; a Python runtime
gives no guarantee about interned strings or swap, and none is claimed.

### 19.3 The NodeGarden boot-FAT capability marker

`/nodegarden-boot.id` (runtime `/boot/firmware/nodegarden-boot.id`) is the
**NodeGarden boot-FAT capability marker**. Despite the `.id` in its approved
filename, it is **not** a device, card or media identity. It is exactly
these three LF-terminated ASCII lines:

```text
schema=nodegarden-boot-fat-capability/1
product=nodegarden-appliance
provisioning=nodegarden-wifi-provision/1
```

Frozen semantics:

- **Clone-safe.** It is byte-identical in every compatible image, meaning
  every image that carries the same provisioning capability. It carries no
  per-device, per-card or per-build value: no serial, version, hostname, MAC
  or `machine-id`. Flashing one image to many cards yields identical markers
  (§12, D3.5).
- **Non-secret.** Anyone may read it. It carries nothing to protect.
- **Not unique** per Pi, and **not unique** per SD card. It never
  identifies, tracks or distinguishes a device or a card.
- **Purpose: compatibility only.** It proves that a FAT volume belongs to a
  NodeGarden image whose importer understands
  `nodegarden-wifi-provision/1`. That stops the prep tool from writing
  provisioning artifacts onto arbitrary FAT volumes, or onto older NodeGarden
  images without the importer, where the plaintext would never be imported
  or scrubbed.
- **Not an authentication mechanism.** It can be copied or forged trivially,
  and nothing trusts it for security. It protects the user from mistakes,
  not from an adversary.
- The image builder writes it only into images that contain the D4.5.2a-3
  importer. Hygiene asserts its exact bytes and the absence of an artifact,
  staging file or AppleDouble residue on the distributable FAT.
- The Pi never writes, scrubs or depends on it.
- A future artifact version needs a new capability line. The tool refuses
  unknown marker schemas.

### 19.4 Implementation record (D4.5.2a-4)

Source only; no image was rebuilt and nothing in §21 has run. Choices made
inside §19.1–§19.3, each pinned by a source test:

- **Packaging.** Three files in `scripts/appliance/provisioning/`: the tool
  `nodegarden-sd-prep` (executable, `#!/usr/bin/python3 -IB`), the canonical
  codec `wifi_provision.py` beside it, which the tool loads by sibling path,
  and the canonical marker `nodegarden-boot.id`. On the qualified Linux host
  the tool runs from a NodeGarden source checkout or source archive as
  `scripts/appliance/provisioning/nodegarden-sd-prep <FAT-root>`. Publishing
  it next to the image for end users belongs to the end-user download
  documentation (D5). The tool is not installed into the appliance image.
- **Marker.** `stage_install_firstboot` copies `nodegarden-boot.id` byte for
  byte to the FAT root, for the D3.4 first-boot and D3.5 hygiene profiles
  only (the profiles with the importer), and refuses a marker that is
  already there. The prepared-not-installed assertions require it byte-exact
  in those images and absent from D3.2/D3.3 images. Hygiene
  (`boot-fat-marker`) and the qualifier compare it with the same file. The
  tool derives the bytes it expects from the codec's `SCHEMA`, so it never
  writes an artifact version the card does not declare.
- **Target check.** The path itself must not be a symlink (`O_NOFOLLOW`).
  Its canonical path must be the mount point of the topmost mount there in
  `/proc/self/mountinfo`: fstype `vfat` or `msdos`, mount root `/` (no bind
  mount of a subdirectory), the device of the opened directory, and `rw`.
  Every later step is relative to that directory descriptor. The marker is
  opened `O_NOFOLLOW|O_NONBLOCK` and must be a regular file.
- **Refusals.** Fixed codes with fixed text: for example `not_fat_root`,
  `marker_missing`, `marker_incompatible` (this marker schema, another
  capability or product), `marker_unknown_schema` (anything else). A codec
  refusal prints its codec reason code with a fixed hint. Nothing is written
  after a refusal, and command-line arguments are never echoed. Exit 0
  written, 1 refused, 2 usage, 130 interrupted.
- **Prompts.** Input is read from the terminal one byte at a time into a
  bytearray, which is cleared after use (best effort). Country: no default,
  no trimming or case folding. SSID: valid UTF-8, never trimmed, shown back
  only as a byte count. Password: both entries inside one echo-off span
  (`TCSAFLUSH`), restored on every exit, including end of input, Ctrl-C,
  `SIGTERM` and `SIGHUP`. Three attempts per question.
- **Replacement.** An existing artifact is only `stat`ed, never opened, and
  is replaced only after `yes` or `y`. The marker and the artifact name are
  checked again just before the write; an artifact that appeared meanwhile
  needs the same confirmation.
- **No host files.** `-IB` and `sys.dont_write_bytecode`: no environment,
  user site or bytecode cache. No readline history, temp file or log.

## 20. D4.5.2 decomposition and roadmap

D4.5.2 no longer depends on building a setup AP before Closed Alpha.

| Item | Status | Content |
| --- | --- | --- |
| D4.5.2a-1 | **done** (`2134e9a`) | boot-FAT root-only mount boundary (§12) |
| D4.5.2a-2 | **done** (`7e3ab4b`) | pure v1 provisioning codec (§13) |
| D4.5.2a-3 | **implemented in source**, not physically qualified | importer and country/radio owner (§15–§18): both units, keyfile writer, journal and status records, builder install/enable, hygiene (no artifact, profile, Wi-Fi state or residue in the image; `WirelessEnabled=false`), source tests |
| D4.5.2a-4 | **implemented in source**, not physically qualified | SD-prep tool and boot-FAT capability marker (§19; the "FAT identity marker" of earlier planning, renamed because it identifies no device or card): builder writes the marker, hygiene asserts it, source tests |
| D4.5.2 Closed-Alpha physical qualification | after a-3 and a-4, on a rebuilt image | §21 |
| D4.5.2b authenticated setup-AP recovery | **deferred, post-Closed-Alpha** | must satisfy `REVIEW_DECISIONS.md` D4 and §7. Needs a newly proven authenticated transport, because the SAE AP is refused on this stack and OWE alone is not acceptable. |
| Artifact v2 (WPA3-only/SAE station, hidden SSID) | deferred, unscheduled | codec, tool, importer and physical proof |
| Wi-Fi change from the Hub UI | deferred (W14) | separate authority |

No D4.5.3 is defined by this document.

## 21. Post-implementation physical qualification gate

This gate runs after D4.5.2a-3 and D4.5.2a-4 are implemented and the image is
rebuilt. Release evidence remains a separate decision. Every item is
required. An unavailable item is `NOT_TESTED`, never inferred as PASS.

| # | Check |
| --- | --- |
| G1 | **Image hygiene.** On the distributable image: marker bytes exact; no artifact, staging file or residue on FAT; no NodeGarden keyfile, Wi-Fi state or intent; `system-connections` `root:root` `0700`; NetworkManager's start-gate drop-in equal to its source; `WirelessEnabled=false`; `rfkill default_state=0`; `machine-id` `uninitialized`; SSH disabled. |
| G2 | **Ethernet-only / no-artifact baseline.** READY via Ethernet. `radio-status` is `blocked`/`no_profile`. wlan soft-blocked, `WirelessEnabled=false`, no Wi-Fi profile, no `import-status`. `nm-permit` present, no `nm-hold`. |
| G3 | **Real SD-prep artifact.** Produced by the real tool on the qualified host against the rebuilt image's FAT, with marker verification, using a controlled upstream (`REVIEW_DECISIONS.md` D3) and canary credentials. The canary includes an SSID with a space and `;`, and a PSK with a space, `\` and `#`. |
| G4 | **Boot-FAT mount-mask proof.** All three §12.4 items, with the artifact present before import. |
| G5 | **Exact NM profile.** Path, `root:root`, `0600`, in a `root:root` `0700` `system-connections`, exact key set and values (§16.6), SSID octets read back from NM equal the artifact's, `psk-flags=0`, no other Wi-Fi profile, no staging residue. The PSK value itself is not recorded. |
| G6 | **Country before RF.** A kernel and journal timeline shows the global country `DE` verified while wlan is soft-blocked, before NM's radio enable, on: a fresh import boot; a boot after a clean Wi-Fi-enabled shutdown; and a boot after a power cut with NM having persisted `WirelessEnabled=true`. The fence holds through any `systemd-rfkill` restore. |
| G7 | **Association + DHCP** on `wlan0` from the controlled upstream. |
| G8 | **READY with the correct HUB address.** Wi-Fi only, no Ethernet: a fresh install selects the `wlan0` DHCP address as `HUB_ADDRESS`; `.appliance-network` is `ready`; no `ng-*` interface. |
| G9 | **FAT logical-scrub and residue proof.** On the Pi, the live filesystem shows every scrubbed pathname absent. After shutdown, a lab-host readback of the mounted FAT shows no artifact, staging file or residue. A raw scan of the FAT partition and of the whole card image finds none of the canary's SSID, PSK or Base64 forms; a raw hit is reported as a finding, never waived. The product must also have confirmed the scrub: an `import-status` with `scrub=failed`, a remaining `journal`, or an unresolved commit (§16.5) fails G9, whatever the scans show. The gate claims logical removal only: it does not prove, and no result is read as, physical erasure below the SD controller (§17.1). |
| G10 | **Canary / leak scans.** The PSK canary is absent everywhere except the NM keyfile: journal, `/var/log`, `/run`, status records, journal file, intent, `.env`, evidence bundles. The SSID canary is absent everywhere except the keyfile and the pre-existing `HUB_WIFI_SSID` (§16.8), including only its exactly framed derived container-runtime copies listed there; the installer's Appliance Mode output, and so the converge journal, never carries it. |
| G11 | **Multiple cold boots** (≥ 3) with the profile. Each boot has a separate operator power-removal attestation (at least 10 s fully unpowered), bound to the preceding and resulting boot and its sealed observation. Every boot independently proves a completed observer timeline, country before RF, NM gate and pre-start persisted false, association and DHCP, Wi-Fi-only READY, unchanged keyfile/UUID/country intent, the exact retained import record with no new import, and no pending transaction. Comparison provenance names the sealed predecessor or immediately previous boot of this attempt. Three boot IDs alone are insufficient. |
| G12 | **Wrong PSK, then re-provision.** Real SD-prep artifacts bind the controlled canary and exact imported replacement profile, retaining its UUID. On W4, the controlled AP remains available (independent successful correct-client checks before and after); a bounded current-boot observation proves an actual association attempt for the wrong profile, no association or DHCP, and Ethernet-disconnected READY waiting. A specific WRONG_KEY string is not required. A second W4 boot retains the wrong profile and proves Ethernet READY plus operator Hub reachability. W5 re-provisions the same card and controlled AP with the original correct canary; its new boot associates, obtains DHCP and reaches Wi-Fi-only READY. A second power-removed W5 boot proves retention without re-import. Incomplete telemetry or unavailable AP is not proof of wrong-password behavior. |
| G13 | **Invalid / truncated artifact.** With a working profile present, a truncated tool artifact and a malformed one are each refused with their codec reason; the profile is byte-identical afterwards; the artifact is scrubbed; Wi-Fi still works. A codec-valid but kernel-unverifiable country is bound to the actual tool artifact and controlled requested input, then `country_rejected`, with the prior profile and intent kept and the rejected country never observed as globally verified. |
| G14 | **Power cut between profile commit and scrub.** Using a qualification-only fault hook absent from the product image, cut power at T5→T6 and T6→T7. The next boot completes import and scrub, the profile is valid and not torn, and the records are correct. |
| G15 | **Country failure and verified recovery.** W11 deliberately invalidates the committed intent on the bound image/card; that boot keeps the exact mutated intent and prior keyfile/UUID, never enables Wi-Fi, has a completed blocked-RF timeline and reaches Ethernet READY. Before W12 restores the exact original intent, it proves W11 did not delete, replace or silently repair the mutation. W12 is a new boot: country verifies before RF enable, association and DHCP succeed, Wi-Fi-only READY is current, keyfile/UUID are retained and no pending transaction remains. Both boots require complete bound observations and NM gate checks. Missing or failing W12 prevents G15 PASS even when W11 blocked correctly. |
| G16 | **No AP, no client matrix.** No `ng-*` interface, no AP-mode profile, no `hostapd`, standalone `dnsmasq` or `iwd`. The `REVIEW_DECISIONS.md` D2 AP client matrix is not part of this gate. |
| G17 | **Identity invariants.** `machine-id` unchanged by import boots, no new account or password, SSH disabled. |

The gate's evidence follows §18. Earlier spike evidence (§9.2, §9.3) is not
re-run and not rewritten.
