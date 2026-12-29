#!/usr/bin/env python3
"""build-lock.py — assemble an appliance-inputs/v1 dependency lock.

Called by acquire-appliance-dependencies.sh once the transaction has been
resolved and every .deb has been downloaded. It never talks to the network:
everything it needs is already on disk, put there by APT under a signature it
validated.

THE TRUST CHAIN THIS FILE ENFORCES
----------------------------------
A package object is admitted to the lock only if its bytes can be traced back
to signed repository metadata:

    InRelease            signed by a keyring, validated by APT
      └─ Packages index  hash recorded in that InRelease
           └─ stanza     names a SHA256
                └─ .deb  whose bytes hash to exactly that SHA256

The last link is checked HERE, independently of APT, by hashing the file that
was actually downloaded and looking it up in the parsed indices. A .deb whose
hash appears in no signed index is refused — which is the difference between
"we verified this package" and "we computed a hash of whatever arrived".
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import inputs  # noqa: E402
import pgp  # noqa: E402

LISTS = "var/lib/apt/lists"


# ── Small filesystem helpers ───────────────────────────────────
# The builder image carries python3-minimal, which has no shutil and no
# tarfile. Rather than grow the build environment for two convenience
# functions — and D3.6.2, not this pass, is where the builder is frozen —
# the three operations actually needed are written out here, and archive
# reading is left to the dpkg and tar binaries that are already the right
# tools for it.


def copy_file(src: Path, dst: Path) -> None:
    with open(src, "rb") as fin, open(dst, "wb") as fout:
        for chunk in iter(lambda: fin.read(1 << 20), b""):
            fout.write(chunk)


def remove_tree(path: Path) -> None:
    if not path.exists():
        return
    for root, dirs, files in os.walk(path, topdown=False):
        for name in files:
            os.unlink(os.path.join(root, name))
        for name in dirs:
            os.rmdir(os.path.join(root, name))
    os.rmdir(path)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ── Signed repository metadata ─────────────────────────────────


def clearsigned_body(text: str) -> str:
    """The signed payload of an InRelease file.

    An InRelease is a CLEARSIGNED document: PGP armor headers, a blank line,
    the actual Release fields, then the signature block. Parsing it as plain
    RFC822 reads the armor header as the first stanza and finds no Suite at
    all — which is exactly the kind of "verified something, just not the
    thing" this pass exists to remove.
    """
    if "-----BEGIN PGP SIGNED MESSAGE-----" not in text:
        return text
    after_header = text.split("\n\n", 1)
    body = after_header[1] if len(after_header) > 1 else text
    return body.split("-----BEGIN PGP SIGNATURE-----", 1)[0]


def parse_stanzas(text: str):
    for block in text.split("\n\n"):
        block = block.strip("\n")
        if not block:
            continue
        fields, key = {}, None
        for line in block.split("\n"):
            if line[:1] in (" ", "\t") and key:
                fields[key] += "\n" + line
            elif ":" in line:
                key, _, value = line.partition(":")
                fields[key] = value.strip()
        yield fields, block


# The repositories a NodeGarden Appliance may be built from, and the key that
# authorizes each. There is deliberately NO DEFAULT: a repository whose vendor
# is not named here is refused rather than silently recorded as Debian's.
# Attributing an unknown mirror to Debian's keyring would put a provenance
# claim in the lock that nothing checked — the exact failure a supply-chain
# lock exists to prevent.
KEY_FOR_VENDOR = {
    "debian": "debian-archive-keyring",
    "debian-security": "debian-archive-keyring",
    "raspberrypi": "raspberrypi-archive-keyring",
    "docker": "docker-release-ce-deb",
}

# Host → vendor. Matched on the WHOLE host, never on a prefix: a host called
# ``docker-mirror.example.com`` is not Docker, and a rule that decided by
# leading substring would hand it Docker's trust.
VENDOR_BY_HOST = {
    "deb.debian.org": "debian",
    "archive.raspberrypi.com": "raspberrypi",
    "download.docker.com": "docker",
}

# The namespace an unrecognized host is named in. Every trusted vendor above
# is a bare slug, so the ``:`` here is what makes an unknown value STRUCTURALLY
# unable to be one: slugifying a host on its own is not enough, because a
# mirror called ``docker`` — or ``debian.security``, which normalizes to
# ``debian-security`` — would slugify straight onto a trusted namespace and
# collect that vendor's signing key. The host is still slugified after the
# prefix, so the refusal names the mirror it refused.
UNKNOWN_VENDOR_PREFIX = "unknown:"


def vendor_for(list_name: str) -> str:
    """Which upstream a list file came from.

    Derived once, here, and used for BOTH the repository id and the signing
    key. Deriving trust by re-parsing the id afterwards is how a vendor and
    its keyring come to disagree.

    A host that is not in VENDOR_BY_HOST is named in the unknown namespace and
    can never compare equal to a KEY_FOR_VENDOR key, so signing_key_for below
    refuses it however the host happens to spell itself.
    """
    stem = list_name[: -len("_InRelease")]
    host, _, rest = stem.partition("_")
    vendor = VENDOR_BY_HOST.get(host)
    if vendor is None:
        return UNKNOWN_VENDOR_PREFIX + re.sub(r"[^a-z0-9]+", "-", host)
    path = rest.rsplit("_dists_", 1)[0] if "_dists_" in rest else ""
    if vendor == "debian" and path == "debian-security":
        vendor = "debian-security"
    return vendor


def signing_key_for(rid: str, vendor: str) -> str:
    """Which declared key authorized a repository's packages.

    Fails closed. There is no default branch on purpose: the only way for a
    repository to reach the lock is for somebody to have decided, in
    KEY_FOR_VENDOR above, which key vouches for it.
    """
    if vendor not in KEY_FOR_VENDOR:
        raise SystemExit(
            f"repository {rid!r} comes from an unrecognized vendor {vendor!r}, "
            "so which key authorized its packages is not established. It is "
            "refused rather than attributed to Debian's keyring by default. "
            "Add it to KEY_FOR_VENDOR in scripts/appliance/deps/build-lock.py "
            "only as a deliberate trust decision."
        )
    return KEY_FOR_VENDOR[vendor]


def repo_id_for(list_name: str) -> str:
    """A stable, readable id derived from the list filename APT itself chose.

    The filename encodes host, path and suite, so it is unique by
    construction and traceable back to the exact URI without guessing.
    """
    stem = list_name[: -len("_InRelease")]
    _, _, rest = stem.partition("_")
    suite = rest.rsplit("_dists_", 1)[-1] if "_dists_" in rest else rest
    return f"{vendor_for(list_name)}-{suite}"


def requested_suite(list_name: str) -> str:
    stem = list_name[: -len("_InRelease")]
    return stem.rsplit("_dists_", 1)[-1] if "_dists_" in stem else stem


def collect_repositories(lists_dir: Path):
    """Every repository APT validated, indexed by the files it authorized."""
    repos, index_owner = {}, {}
    for inrelease in sorted(lists_dir.glob("*_InRelease")):
        rid = repo_id_for(inrelease.name)
        text = clearsigned_body(inrelease.read_text(encoding="utf-8", errors="replace"))
        fields = next(parse_stanzas(text))[0]
        prefix = inrelease.name[: -len("InRelease")]
        # `suite` is what the sources entry actually asks for — the name in
        # the URI — because that is what a build reproduces. Upstream's own
        # Suite (Debian calls trixie "stable") is recorded beside it rather
        # than instead of it.
        repos[rid] = {
            "id": rid,
            "origin": fields.get("Origin", ""),
            "label": fields.get("Label", ""),
            "suite": requested_suite(inrelease.name),
            "upstream_suite": fields.get("Suite", ""),
            "codename": fields.get("Codename", ""),
            "components": fields.get("Components", ""),
            "architectures": fields.get("Architectures", ""),
            "release_file": "InRelease",
            "release_sha256": sha256_file(inrelease),
            "release_bytes": inrelease.stat().st_size,
            "_prefix": prefix,
            "_vendor": vendor_for(inrelease.name),
            "indices": [],
        }
    for pkg_index in sorted(lists_dir.glob("*_Packages")):
        owner = None
        for rid, repo in repos.items():
            if pkg_index.name.startswith(repo["_prefix"]):
                if owner is None or len(repos[owner]["_prefix"]) < len(repo["_prefix"]):
                    owner = rid
        if owner is None:
            continue
        index_owner[pkg_index] = owner
    return repos, index_owner


def load_index_records(index_owner):
    """(name, version, arch) and sha256 → the signed stanza that declared it."""
    by_ident, by_sha = {}, {}
    for path, rid in index_owner.items():
        text = path.read_text(encoding="utf-8", errors="replace")
        for fields, block in parse_stanzas(text):
            name = fields.get("Package")
            version = fields.get("Version")
            arch = fields.get("Architecture")
            digest = fields.get("SHA256")
            if not (name and version and arch and digest):
                continue
            record = {
                "fields": fields,
                "stanza": block,
                "repository": rid,
                "index": path.name,
            }
            by_ident.setdefault((name, version, arch), record)
            by_sha.setdefault(digest, record)
    return by_ident, by_sha


# ── Source and licence provenance ──────────────────────────────


def source_package(fields) -> str:
    """Debian policy: Source is absent when it equals the binary name, and
    may carry its own version in parentheses."""
    raw = fields.get("Source", "").strip()
    if not raw:
        return fields.get("Package", "")
    return raw.split(" ", 1)[0]


def copyright_evidence(deb: Path, name: str):
    """Where the package's own licence statement lives, and what it says.

    NOT a legal conclusion — a pointer, a hash and the licence short names the
    file declares, so a later redistribution review has something exact to
    review instead of a package list.

    A package whose /usr/share/doc is a symlink into another package carries
    no copyright file of its own; that absence is recorded rather than
    guessed at, because "we did not find one" and "there is not one" are
    different facts to a reviewer.
    """
    try:
        unpack = subprocess.Popen(
            ["dpkg-deb", "--fsys-tarfile", str(deb)],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except FileNotFoundError:
        return None
    try:
        extract = subprocess.run(
            ["tar", "-xO", "--wildcards", f"*usr/share/doc/{name}/copyright"],
            stdin=unpack.stdout, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except FileNotFoundError:
        unpack.kill(); unpack.wait()
        return None
    if unpack.stdout is not None:
        unpack.stdout.close()
    unpack.wait()
    data = extract.stdout
    if extract.returncode != 0 or not data:
        return None
    text = data.decode("utf-8", errors="replace")
    licences = sorted({
        m.group(1).strip()
        for m in re.finditer(r"^License:\s*(.+)$", text, re.MULTILINE)
    })
    return {
        "path": f"/usr/share/doc/{name}/copyright",
        "sha256": hashlib.sha256(data).hexdigest(),
        "bytes": len(data),
        "declared_licenses": licences[:24],
    }


# ── Object store ───────────────────────────────────────────────


def promote(deb: Path, store: Path, digest: str) -> int:
    """Content-addressed, verified on the way in and re-verified on any reuse.

    Bytes land on a temporary name and are promoted with an atomic rename, so
    a killed acquisition can never leave a half-written file under a hash
    that claims to describe it.
    """
    dest_dir = store / "sha256" / digest[:2]
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / digest
    if dest.exists():
        if sha256_file(dest) == digest and dest.stat().st_size == deb.stat().st_size:
            # Re-assert the read-only mode rather than assuming it survived.
            # A trusted object that something made writable is still trusted —
            # its bytes just re-verified — but leaving it writable would let a
            # single missed invariant persist silently across every later run.
            os.chmod(dest, 0o444)
            return dest.stat().st_size
        dest.unlink()
    tmp = dest_dir / f".incoming.{os.getpid()}.{digest[:16]}"
    copy_file(deb, tmp)
    if sha256_file(tmp) != digest:
        tmp.unlink()
        raise SystemExit(f"object {digest} did not survive the copy into the store")
    os.chmod(tmp, 0o444)
    os.replace(tmp, dest)
    return dest.stat().st_size


# ── Plan parsing ───────────────────────────────────────────────

INST_RE = re.compile(r"^Inst (\S+) (?:\[([^\]]+)\] )?\(([^\s)]+)")
REMV_RE = re.compile(r"^Remv (\S+) \[([^\]]+)\]")


def parse_plan(text: str, arch: str):
    install, upgrade, remove = {}, {}, {}
    for line in text.splitlines():
        m = INST_RE.match(line)
        if m:
            name, previous, version = m.group(1), m.group(2), m.group(3)
            pkg_arch = arch
            tail = line.rsplit("[", 1)[-1].rstrip("])")
            if tail in ("all",):
                pkg_arch = "all"
            entry = {"name": name, "architecture": pkg_arch, "version": version}
            (upgrade if previous else install)[name] = entry
            continue
        m = REMV_RE.match(line)
        if m:
            remove[m.group(1)] = {"name": m.group(1), "architecture": arch,
                                  "version": m.group(2)}
    return install, upgrade, remove


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", required=True)
    ap.add_argument("--root-mnt", required=True, type=Path)
    ap.add_argument("--archives", required=True, type=Path)
    ap.add_argument("--work", required=True, type=Path)
    ap.add_argument("--store", required=True, type=Path)
    ap.add_argument("--metadata-out", required=True, type=Path)
    ap.add_argument("--base-manifest", required=True, type=Path)
    ap.add_argument("--final-manifest", required=True, type=Path)
    ap.add_argument("--plan", required=True, type=Path)
    ap.add_argument("--base-sha256-compressed", required=True)
    ap.add_argument("--base-sha256-decompressed", required=True)
    ap.add_argument("--base-image-file", required=True)
    ap.add_argument("--architecture", required=True)
    ap.add_argument("--codename", required=True)
    ap.add_argument("--docker-key-sha256", required=True)
    ap.add_argument("--docker-key-fingerprint", required=True)
    ap.add_argument("--docker-keyring-path", required=True)
    ap.add_argument("--docker-uri", required=True)
    ap.add_argument("--debian-keyring-sha256", required=True)
    ap.add_argument("--raspi-keyring-sha256", required=True)
    ap.add_argument("--requests", required=True,
                    help="stage:pkg,pkg;stage:pkg,pkg — the explicit requests, in order")
    ap.add_argument("--pin-source", default="none")
    ap.add_argument("--lock-out", required=True, type=Path)
    ap.add_argument("--base-manifest-out", required=True, type=Path)
    ap.add_argument("--final-manifest-out", required=True, type=Path)
    args = ap.parse_args()

    lists_dir = args.root_mnt / LISTS
    repos, index_owner = collect_repositories(lists_dir)
    by_ident, by_sha = load_index_records(index_owner)

    # ── Objects ────────────────────────────────────────────────
    objects, used_repos, total_bytes = [], set(), 0
    debs = sorted(args.archives.glob("*.deb"))
    if not debs:
        raise SystemExit("no .deb objects were downloaded")

    for deb in debs:
        digest = sha256_file(deb)
        record = by_sha.get(digest)
        if record is None:
            raise SystemExit(
                f"{deb.name} hashes to {digest}, which appears in no signed "
                "repository index. It is refused: a package object is trusted "
                "because signed metadata declared its hash, never because a "
                "hash was computed after it was downloaded."
            )
        fields = record["fields"]
        name = fields["Package"]
        declared_size = int(fields["Size"])
        actual_size = deb.stat().st_size
        if declared_size != actual_size:
            raise SystemExit(
                f"{name}: signed index declares {declared_size} bytes but the "
                f"downloaded object is {actual_size}"
            )
        promote(deb, args.store, digest)
        total_bytes += actual_size
        used_repos.add(record["repository"])
        obj = {
            "name": name,
            "architecture": fields["Architecture"],
            "version": fields["Version"],
            "filename": Path(fields["Filename"]).name,
            "size": actual_size,
            "sha256": digest,
            "source_package": source_package(fields),
            "repository": record["repository"],
            "index": record["index"],
            "section": fields.get("Section", ""),
            "priority": fields.get("Priority", ""),
            "installed_size_kb": int(fields.get("Installed-Size", 0) or 0),
            "upstream_pool_path": fields["Filename"],
            "stanza": record["stanza"],
        }
        licence = copyright_evidence(deb, name)
        if licence:
            obj["copyright"] = licence
        objects.append(obj)

    # ── Preserved signed metadata ──────────────────────────────
    # The exact bytes APT validated, kept outside Git as evidence. The lock
    # records their hashes; this is what those hashes are hashes OF.
    meta_root = args.metadata_out / args.target
    remove_tree(meta_root)
    for rid in sorted(used_repos):
        repo = repos[rid]
        dest = meta_root / rid
        dest.mkdir(parents=True, exist_ok=True)
        copy_file(lists_dir / f"{repo['_prefix']}InRelease", dest / "InRelease")
    for path, rid in sorted(index_owner.items(), key=lambda kv: kv[0].name):
        if rid not in used_repos:
            continue
        if not any(o["index"] == path.name for o in objects):
            continue
        repos[rid]["indices"].append({
            "path": path.name[len(repos[rid]["_prefix"]):],
            "sha256": sha256_file(path),
            "bytes": path.stat().st_size,
        })
        copy_file(path, meta_root / rid / path.name[len(repos[rid]["_prefix"]):])

    # ── Keys ───────────────────────────────────────────────────
    keys = [
        {
            "id": "docker-release-ce-deb",
            "fingerprint": args.docker_key_fingerprint,
            "fingerprints": [args.docker_key_fingerprint],
            "sha256": args.docker_key_sha256,
            "uid": "Docker Release (CE deb) <docker@docker.com>",
            "source": "reviewed-in-repository",
            "path": "scripts/appliance/deps/keys/docker-linux-debian.asc",
            "installed_at": args.docker_keyring_path,
            "note": "Frozen reviewed input. The build never fetches this key.",
        },
        {
            "id": "debian-archive-keyring",
            "fingerprint": "",
            "sha256": args.debian_keyring_sha256,
            "uid": "Debian archive keyring",
            "source": "pinned-base-image",
            "path": "/usr/share/keyrings/debian-archive-keyring.pgp",
            "installed_at": "/usr/share/keyrings/debian-archive-keyring.pgp",
            "note": "Ships inside the SHA256-pinned base image; fixed by that pin.",
        },
        {
            "id": "raspberrypi-archive-keyring",
            "fingerprint": "",
            "sha256": args.raspi_keyring_sha256,
            "uid": "Raspberry Pi archive keyring",
            "source": "pinned-base-image",
            "path": "/usr/share/keyrings/raspberrypi-archive-keyring.pgp",
            "installed_at": "/usr/share/keyrings/raspberrypi-archive-keyring.pgp",
            "note": "Ships inside the SHA256-pinned base image; fixed by that pin.",
        },
    ]
    repositories = []
    for rid in sorted(used_repos):
        repo = dict(repos[rid])
        prefix = repo.pop("_prefix")
        vendor = repo.pop("_vendor")
        repo["signed_by"] = signing_key_for(rid, vendor)
        repo["uri"] = args.docker_uri if vendor == "docker" else _uri_from_prefix(prefix)
        repo["indices"] = sorted(repo["indices"], key=lambda i: i["path"])
        repositories.append(repo)

    # Fingerprints of the two base-image keyrings, computed from the bytes
    # inside the pinned base image. A keyring holds several keys; all of them
    # are recorded, because any of them could have signed the metadata.
    for key in keys:
        if key["source"] != "pinned-base-image":
            continue
        found = pgp.primary_fingerprints(args.root_mnt / key["path"].lstrip("/"))
        if not found:
            raise SystemExit(f"{key['path']} in the base image holds no public key")
        key["fingerprint"] = found[0]
        key["fingerprints"] = sorted(found)

    # ── Transaction shape ──────────────────────────────────────
    install, upgrade, remove = parse_plan(
        args.plan.read_text(encoding="utf-8"), args.architecture)
    obj_arch = {o["name"]: o["architecture"] for o in objects}
    for table in (install, upgrade, remove):
        for name, entry in table.items():
            if name in obj_arch:
                entry["architecture"] = obj_arch[name]

    requests = []
    for order, chunk in enumerate(args.requests.split(";"), 1):
        stage, _, names = chunk.partition(":")
        requests.append({
            "order": order,
            "stage": stage,
            "packages": sorted(n for n in names.split(",") if n),
            "options": ["--no-install-recommends"],
        })

    requested = {n for r in requests for n in r["packages"]}
    frozen = {o["name"] for o in objects}
    base_versions = {}
    for line in args.base_manifest.read_text(encoding="utf-8").splitlines():
        name, arch, version = line.split("\t")
        base_versions[name] = version
    satisfied_by_base = sorted(
        n for n in requested - frozen if n in base_versions
    )
    unexplained = sorted(requested - frozen - set(satisfied_by_base))
    if unexplained:
        raise SystemExit(
            "requested packages are neither frozen nor present in the base: "
            + ", ".join(unexplained)
        )

    final_text = args.final_manifest.read_text(encoding="utf-8")
    base_text = args.base_manifest.read_text(encoding="utf-8")

    lock = {
        "schema": inputs.SCHEMA,
        "target": args.target,
        "base": {
            "image_file": args.base_image_file,
            "sha256_compressed": args.base_sha256_compressed,
            "sha256_decompressed": args.base_sha256_decompressed,
            "debian_codename": args.codename,
            "package_state_sha256": inputs.manifest_hash(base_text),
            "package_count": len(base_text.splitlines()),
            "manifest_file": args.base_manifest_out.name,
        },
        "apt": {
            "architecture": args.architecture,
            "keys": keys,
            "repositories": repositories,
            "transaction": {
                "requests": requests,
                "pin_source": args.pin_source,
                "satisfied_by_base": satisfied_by_base,
                "expected": {
                    "install": sorted(install.values(), key=lambda e: e["name"]),
                    "upgrade": sorted(upgrade.values(), key=lambda e: e["name"]),
                    "remove": sorted(remove.values(), key=lambda e: e["name"]),
                },
                "objects": objects,
                "object_count": len(objects),
                "object_bytes": total_bytes,
            },
        },
        "final_state": {
            "package_state_sha256": inputs.manifest_hash(final_text),
            "package_count": len(final_text.splitlines()),
            "manifest_file": args.final_manifest_out.name,
        },
    }

    errors = inputs.validate(lock)
    if errors:
        print("the assembled lock does not validate:", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    args.lock_out.write_text(inputs.dump(lock), encoding="utf-8")
    args.base_manifest_out.write_text(base_text, encoding="utf-8")
    args.final_manifest_out.write_text(final_text, encoding="utf-8")

    print(f"objects={len(objects)} bytes={total_bytes} "
          f"repositories={len(repositories)} digest={inputs.digest(lock)}")
    return 0


def _uri_from_prefix(prefix: str) -> str:
    stem = prefix.rstrip("_")
    stem = stem.rsplit("_dists_", 1)[0]
    parts = stem.split("_")
    return "http://" + parts[0] + "/" + "/".join(parts[1:])


if __name__ == "__main__":
    sys.exit(main())
