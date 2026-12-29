"""The public correlation key shared by reads and conditional mutations."""

import hashlib

from fastapi import HTTPException


def registration_id(generation: str) -> str:
    """Equality key for correlating resources without exposing a device token."""
    return hashlib.sha256(generation.encode()).hexdigest()


def require_registration(node, expected: str | None) -> None:
    if expected is not None and registration_id(node["registration_generation"]) != expected:
        raise HTTPException(409, detail={
            "error": "registration_changed",
            "message": "The registration changed. Open the current node before continuing.",
        })
