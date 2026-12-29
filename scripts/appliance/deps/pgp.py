#!/usr/bin/env python3
"""pgp.py — read the identity of an OpenPGP public key, with no GnuPG.

    scripts/appliance/deps/pgp.py fingerprint KEYFILE

WHY NOT JUST RUN gpg
--------------------
Because the answer to "which key authorized these packages" should not depend
on a tool being installed in whatever container the acquisition happens to run
in. The fingerprint of an OpenPGP key is a defined function of its own bytes;
computing it here makes the builder environment smaller rather than larger,
and makes the same answer available on any machine with Python.

This reads key identity ONLY. It does not verify signatures — APT does that,
against these keyrings, using its own OpenPGP implementation. Nothing here is
a substitute for that.

RFC 4880 §12.2 (v4) and RFC 9580 §5.5.4 (v6):

    v4 fingerprint = SHA1  (0x99 || 2-octet body length || packet body)
    v6 fingerprint = SHA256(0x9b || 4-octet body length || packet body)
"""

from __future__ import annotations

import base64
import hashlib
import sys
from pathlib import Path

TAG_PUBLIC_KEY = 6


def dearmor(data: bytes) -> bytes:
    """Accept either an ASCII-armored key or raw packet bytes."""
    if not data.lstrip().startswith(b"-----BEGIN"):
        return data
    out, in_body, seen_blank = [], False, False
    for line in data.split(b"\n"):
        stripped = line.strip()
        if stripped.startswith(b"-----BEGIN"):
            in_body, seen_blank = True, False
            continue
        if stripped.startswith(b"-----END"):
            break
        if not in_body:
            continue
        if not seen_blank:
            # Armor headers run until the first blank line.
            if not stripped:
                seen_blank = True
            elif b":" in stripped:
                continue
            else:
                seen_blank = True
                out.append(stripped)
            continue
        if stripped.startswith(b"="):      # CRC24 checksum ends the block
            break
        out.append(stripped)
    return base64.b64decode(b"".join(out))


def packets(data: bytes):
    """Yield (tag, body) for each OpenPGP packet, old or new format."""
    i, n = 0, len(data)
    while i < n:
        header = data[i]
        if not header & 0x80:
            raise ValueError(f"not an OpenPGP packet header at offset {i}: {header:#04x}")
        i += 1
        if header & 0x40:                                   # new format
            tag = header & 0x3F
            first = data[i]; i += 1
            if first < 192:
                length = first
            elif first < 224:
                length = ((first - 192) << 8) + data[i] + 192; i += 1
            elif first == 255:
                length = int.from_bytes(data[i:i + 4], "big"); i += 4
            else:
                raise ValueError("partial body lengths are not supported in keyrings")
        else:                                               # old format
            tag = (header >> 2) & 0x0F
            length_type = header & 0x03
            if length_type == 0:
                length = data[i]; i += 1
            elif length_type == 1:
                length = int.from_bytes(data[i:i + 2], "big"); i += 2
            elif length_type == 2:
                length = int.from_bytes(data[i:i + 4], "big"); i += 4
            else:
                raise ValueError("indeterminate packet lengths are not supported")
        yield tag, data[i:i + length]
        i += length


def fingerprint_of_packet(body: bytes) -> str:
    version = body[0]
    if version == 4:
        prefix = b"\x99" + len(body).to_bytes(2, "big")
        return hashlib.sha1(prefix + body).hexdigest().upper()
    if version == 6:
        prefix = b"\x9b" + len(body).to_bytes(4, "big")
        return hashlib.sha256(prefix + body).hexdigest().upper()
    raise ValueError(f"unsupported public key packet version {version}")


def primary_fingerprints(path: Path) -> list[str]:
    """Every primary public key in the file, in the order it stores them."""
    data = dearmor(path.read_bytes())
    return [fingerprint_of_packet(body)
            for tag, body in packets(data) if tag == TAG_PUBLIC_KEY]


def primary_fingerprint(path: Path) -> str:
    found = primary_fingerprints(path)
    if not found:
        raise ValueError(f"{path} contains no OpenPGP public key packet")
    return found[0]


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) != 2 or argv[0] != "fingerprint":
        print(__doc__.strip(), file=sys.stderr)
        return 2
    try:
        print(primary_fingerprint(Path(argv[1])))
    except (OSError, ValueError) as exc:
        print(f"cannot read key identity: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
