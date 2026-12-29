"""WiFi bootstrap credentials, checked against what an ESP32 can hold.

These two strings are written into the node's provisioning partition and are
the only way it will ever reach the hub. A node flashed with credentials it
cannot store comes back with nothing to show for it: no serial output the user
will see, no MQTT, just a board that never appears. So the limits are enforced
here, before the erase, and they are the real ones.

    SSID       1..32 bytes    IEEE 802.11 SSID element
    passphrase 8..63 bytes    WPA/WPA2 personal, or empty for an open network

Bytes, not characters: the ESP32 stores UTF-8, so an SSID of emoji or umlauts
runs out of room sooner than its length suggests.

Not checked, deliberately: whether the network exists, whether it is 2.4 GHz,
or whether the password is right. The hub cannot see the user's air, and a
guess dressed as validation would be worse than no check at all. The 2.4 GHz
constraint is real — classic ESP32 has no 5 GHz radio — so it is surfaced as
guidance in the UI, never as a rejection here.

Nothing in this module logs a password.
"""

from __future__ import annotations

from fastapi import HTTPException

SSID_MAX_BYTES = 32
PASSWORD_MIN_BYTES = 8
PASSWORD_MAX_BYTES = 63


class WifiValidationError(ValueError):
    """A credential the node could not store. Carries a field and a message."""

    def __init__(self, field: str, message: str):
        super().__init__(message)
        self.field = field
        self.message = message


def _encoded_length(value: str) -> int | None:
    """UTF-8 byte length, or None if the string cannot be encoded at all."""
    try:
        return len(value.encode("utf-8"))
    except (UnicodeEncodeError, AttributeError):
        return None


def check_ssid(ssid: str) -> None:
    if not isinstance(ssid, str) or not ssid.strip():
        raise WifiValidationError(
            "wifi_ssid", "Enter the name of your WiFi network.")

    length = _encoded_length(ssid)
    if length is None:
        raise WifiValidationError(
            "wifi_ssid", "That network name contains characters the Node "
                         "cannot store.")
    if length > SSID_MAX_BYTES:
        raise WifiValidationError(
            "wifi_ssid",
            f"That network name is too long for a Node to store "
            f"({length} of {SSID_MAX_BYTES} bytes).")


def check_password(password: str) -> None:
    # An empty password is a deliberate choice: open networks exist, and the
    # node stores an empty passphrase fine.
    if password is None or password == "":
        return
    if not isinstance(password, str):
        raise WifiValidationError(
            "wifi_password", "Enter the password for your WiFi network.")

    length = _encoded_length(password)
    if length is None:
        raise WifiValidationError(
            "wifi_password", "That password contains characters the Node "
                             "cannot store.")
    if length < PASSWORD_MIN_BYTES:
        raise WifiValidationError(
            "wifi_password",
            "A WiFi password is at least 8 characters. Leave it empty only "
            "if the network has no password.")
    if length > PASSWORD_MAX_BYTES:
        raise WifiValidationError(
            "wifi_password",
            f"That password is too long for a Node to store "
            f"({length} of {PASSWORD_MAX_BYTES} bytes).")


def validate_wifi_credentials(ssid: str, password: str) -> None:
    """Refuse credentials no node could use. Raises HTTPException(422)."""
    try:
        check_ssid(ssid)
        check_password(password)
    except WifiValidationError as exc:
        # The message names the field and never echoes the value, so a
        # password cannot reach a log or a response body by way of an error.
        raise HTTPException(422, detail={
            "error": "invalid_wifi_credentials",
            "field": exc.field,
            "message": exc.message,
        })
