"""Camera fetch-target policy for Closed Alpha IPv4 nodes."""

from __future__ import annotations

from ipaddress import IPv4Address, ip_address


class UnsafeCameraAddress(ValueError):
    """The value is not an operational local Camera IPv4 target."""


def normalize_camera_ipv4(value: object) -> str:
    """Return a normalized bounded local IPv4 address or raise.

    Accepted Runtime Status is the address authority.  This policy adds a
    conservative Closed-Alpha boundary: global/public, unspecified, loopback,
    link-local, multicast, reserved, and limited-broadcast targets are refused.
    Exact interface/subnet matching is intentionally not attempted here because
    container routing is not the LAN authority.
    """
    if not isinstance(value, str):
        raise UnsafeCameraAddress("camera address must be an IPv4 string")
    try:
        parsed = ip_address(value)
    except ValueError as exc:
        raise UnsafeCameraAddress("camera address is invalid") from exc
    if not isinstance(parsed, IPv4Address):
        raise UnsafeCameraAddress("camera address must be IPv4")
    if (
        parsed.is_unspecified
        or parsed.is_loopback
        or parsed.is_link_local
        or parsed.is_multicast
        or parsed.is_reserved
        or not parsed.is_private
    ):
        raise UnsafeCameraAddress("camera address is not an allowed local target")
    return str(parsed)
