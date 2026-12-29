<!-- GENERATED — do not edit by hand.
     Regenerate with:
       scripts/appliance/deps/inputs.py licence-inventory \
           scripts/appliance/deps/rpi4-arm64.inputs.json \
           > docs/distribution/APPLIANCE_DEPENDENCY_LICENSING.md
-->

# Appliance dependency licensing — LEGAL REVIEW REQUIRED

**This is an inventory, not a legal conclusion, and not a clearance.**

It exists so that a later redistribution review has exact facts to work
from: which third-party binaries a NodeGarden Appliance image would
carry, which source package each came from, which signed repository
authorized it, and where the package's own licence statement is. Nothing
here asserts that any of it may be redistributed.

Nothing in this pass publishes a `.deb`, a source package, or an image.
The D2 public gate remains frozen.

## What is inventoried

The **13 binary packages** the frozen dependency transaction
installs on top of the pinned Raspberry Pi OS base image.

**The base image's own packages are NOT inventoried here.** The pinned
base already carries 632 packages, and
redistributing Raspberry Pi OS itself is a separate question with its own
answer. This file covers only what NodeGarden's build adds.

- Lock: `rpi4-arm64.inputs.json`
- Lock digest: `5af58b688264068a86c6978579edd0355a533e34944a6f22baafd6b6ff4cb866`
- Base image: `2026-06-18-raspios-trixie-arm64-lite.img.xz`

## Review groups

### no-copyright-file (3)

Ships NO /usr/share/doc/<package>/copyright at all. Debian Policy expects one; these packages come from a third-party repository that does not provide it. The licence must be established from upstream rather than from the package. REVIEW REQUIRED, and this is the group to resolve first.

| Binary package | Version | Source package | Repository | Declared licences | Copyright file |
| --- | --- | --- | --- | --- | --- |
| `docker-ce` | `5:29.7.2-1~debian.13~trixie` | `docker-ce` | Docker (docker-trixie) | — | **absent** |
| `docker-ce-cli` | `5:29.7.2-1~debian.13~trixie` | `docker-ce` | Docker (docker-trixie) | — | **absent** |
| `docker-compose-plugin` | `5.5.0-1~debian.13~trixie` | `docker-compose-plugin` | Docker (docker-trixie) | — | **absent** |

### copyleft-declared (6)

Declares a reciprocal licence. Binary redistribution of these normally carries a source-availability obligation. REVIEW REQUIRED before any image containing them is published.

| Binary package | Version | Source package | Repository | Declared licences | Copyright file |
| --- | --- | --- | --- | --- | --- |
| `chrony` | `4.6.1-3+deb13u2` | `chrony` | Debian (debian-trixie) | GPL-2, GPL-2+, RSA-MD | `/usr/share/doc/chrony/copyright` |
| `iptables` | `1.8.11-2` | `iptables` | Debian (debian-trixie) | Artistic, GPL-2, GPL-2+, custom | `/usr/share/doc/iptables/copyright` |
| `libip4tc2` | `1.8.11-2` | `iptables` | Debian (debian-trixie) | Artistic, GPL-2, GPL-2+, custom | `/usr/share/doc/libip4tc2/copyright` |
| `libip6tc2` | `1.8.11-2` | `iptables` | Debian (debian-trixie) | Artistic, GPL-2, GPL-2+, custom | `/usr/share/doc/libip6tc2/copyright` |
| `liblzma5` | `5.8.1-1+deb13u1` | `xz-utils` | Debian (debian-trixie) | 0BSD, Different licenses apply to different files in this… | `/usr/share/doc/liblzma5/copyright` |
| `xz-utils` | `5.8.1-1+deb13u1` | `xz-utils` | Debian (debian-trixie) | 0BSD, Different licenses apply to different files in this… | `/usr/share/doc/xz-utils/copyright` |

### copyright-file-not-machine-readable (2)

Ships a copyright file that is not DEP-5, so no licence short name could be read from it mechanically. The file itself is present and hashed below. REVIEW REQUIRED by reading it.

| Binary package | Version | Source package | Repository | Declared licences | Copyright file |
| --- | --- | --- | --- | --- | --- |
| `avahi-utils` | `0.8-16` | `avahi` | Debian (debian-trixie) | — | `/usr/share/doc/avahi-utils/copyright` |
| `libavahi-client3` | `0.8-16` | `avahi` | Debian (debian-trixie) | — | `/usr/share/doc/libavahi-client3/copyright` |

### permissive-declared (1)

Declares only permissive terms. Redistribution normally requires preserving notices. REVIEW REQUIRED to confirm notice handling.

| Binary package | Version | Source package | Repository | Declared licences | Copyright file |
| --- | --- | --- | --- | --- | --- |
| `containerd.io` | `2.3.3-1~debian.13~trixie` | `containerd.io` | Docker (docker-trixie) | Apache-2.0 | `/usr/share/doc/containerd.io/copyright` |

### unclassified (1)

REVIEW REQUIRED.

| Binary package | Version | Source package | Repository | Declared licences | Copyright file |
| --- | --- | --- | --- | --- | --- |
| `pigz` | `2.8-1+b1` | `pigz` | Debian (debian-trixie) | This software is provided 'as-is', without any express or… | `/usr/share/doc/pigz/copyright` |

## Source package roll-up

What a source-availability obligation would actually be measured in:
distinct SOURCE packages, not binaries. Several binaries here come from
one source.

| Source package | Binary packages | Repository |
| --- | --- | --- |
| `avahi` | `avahi-utils`, `libavahi-client3` | Debian (debian-trixie) |
| `chrony` | `chrony` | Debian (debian-trixie) |
| `containerd.io` | `containerd.io` | Docker (docker-trixie) |
| `docker-ce` | `docker-ce`, `docker-ce-cli` | Docker (docker-trixie) |
| `docker-compose-plugin` | `docker-compose-plugin` | Docker (docker-trixie) |
| `iptables` | `iptables`, `libip4tc2`, `libip6tc2` | Debian (debian-trixie) |
| `pigz` | `pigz` | Debian (debian-trixie) |
| `xz-utils` | `liblzma5`, `xz-utils` | Debian (debian-trixie) |

## Where the bytes and the statements are

Every frozen object is content-addressed in the local object store, and
every copyright file that exists is hashed in the lock. A reviewer can
read the exact statement that shipped, rather than a licence name
somebody transcribed.

| Binary package | .deb SHA256 | Copyright SHA256 |
| --- | --- | --- |
| `avahi-utils` | `ed96882de1c24c600f262d4a6d57ea87aea970f16373c9a801b0064ee472e2f2` | `66849d0ab7cbf0d770e40e00276ed8d264ed8974c0e064fb12814c0f80430c5d` |
| `chrony` | `efae2e04c60f675126b0251c391f7df23e87e8c776445516a282f5b7bba4769a` | `b2218e4bf9bcf2ab72394b6f207fe080efb3781088487f97efe5ffd6b8396892` |
| `containerd.io` | `b9463ea0a35f2c17b0020b188e1afa52dd0378f68e09d881bb365a767b5467f0` | `75117cb25ae194921521e457ddd0575f29a2e1ba14de1b075f3b92dcc5b98671` |
| `docker-ce` | `20fcd8dc1cc176236bf3be0c5a70a3c656f240f6dc4072d10fac50f7a4d7b093` | — (no copyright file) |
| `docker-ce-cli` | `6bb694f01789b9869e99e34df3492104c0150d12df93192034db5f88cf0f7c8c` | — (no copyright file) |
| `docker-compose-plugin` | `a229d690cab07152778531900f402ea169216cd16f30f422a7e284a7f5496d9f` | — (no copyright file) |
| `iptables` | `441a3c4b202f83cb1c2609c9eff768229ce991c2f49bea37416168028bc23e95` | `1f222344466008db3d978986ddf49e088473c807073d5d36a0d0768c54effd95` |
| `libavahi-client3` | `aad7c1a4f0e8b9131881ebdd61150bb9e15f11534aafe4877e61fefc266f1586` | `66849d0ab7cbf0d770e40e00276ed8d264ed8974c0e064fb12814c0f80430c5d` |
| `libip4tc2` | `e2d86b0b1b5d06b529cf60f3876970b02c1ae1147555bfcf1c5b17bfdae992ca` | `1f222344466008db3d978986ddf49e088473c807073d5d36a0d0768c54effd95` |
| `libip6tc2` | `3ab7581ae06d0b7109ec60907a063ef167446e492f30918dcb20faed810d172d` | `1f222344466008db3d978986ddf49e088473c807073d5d36a0d0768c54effd95` |
| `liblzma5` | `6a7b98005f84fc26d66a45e432f70d0793646a734f8c44cd1626b3ffa8edd7c6` | `d755588e2d89d7845d0d4e718ac45d49ae9fc53cec4540af105963c20598f9d7` |
| `pigz` | `c0a856c49f9a7eba26977dce80439340aa143bef3db92f4b8278ee5e3ee54a1d` | `7058cd1d1ed788f2aa89b8ebac790350c4b249129275ba9502796c52d3c9db0d` |
| `xz-utils` | `07b6145c6c934d744c712c252b293ce506d427ea127c7f77b711c518aead54b3` | `d755588e2d89d7845d0d4e718ac45d49ae9fc53cec4540af105963c20598f9d7` |

## What still has to happen

Before any Appliance image is published:

1. Resolve the `no-copyright-file` group from upstream sources.
2. Decide how source availability is offered for the copyleft group.
3. Decide how notices are preserved for the permissive group.
4. Answer the separate question of redistributing Raspberry Pi OS itself.

None of the above is answered by this pass, and none of it is a blocker
for internal qualification builds, which are not published.
