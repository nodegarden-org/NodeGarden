"""D4.5.2 — the international country matrix for Wi-Fi provisioning.

Authority: docs/distribution/APPLIANCE_WIFI_ONBOARDING.md §13, §15-§18. The
real codec and the real ``wifi_owner.py`` run against the simulated Pi of
``test_appliance_wifi_owner`` (``Machine``): the kernel's regulatory domain,
rfkill, NetworkManager and systemd are a recorded fixture boundary, and no
host networking, radio or unit is touched.

Two claims are kept apart:

* Syntax. Every ``[A-Z]{2}`` value round-trips the codec and the country
  intent record. That is all those 676 pairs show: most are not assigned
  ISO 3166-1 codes, and the codec never checks that one is.
* Countries. ``COUNTRY_MATRIX`` is a sample of 22 assigned ISO 3166-1
  alpha-2 codes. "Accepted" means the *simulated* kernel was told to accept
  it. Nothing here shows that a real regulatory database, driver or Pi radio
  supports it. This is software evidence only, not hardware or G1-G17
  qualification.

Single-country details (keyfile bytes and modes, scrub order, status schemas,
NM gate wiring, drift after enable) are covered once in the owner tests and
are not repeated per country.
"""

from __future__ import annotations

import string
import subprocess

import pytest

import test_appliance_wifi_owner as owner

wp, wo, Machine = owner.wp, owner.wo, owner.Machine

COUNTRY_MATRIX = (
    "AT", "CH", "NL", "BE", "FR", "ES", "IT", "PL",
    "SE", "FI", "GB", "US", "CA", "MX", "BR",
    "JP", "IN", "AU", "NZ", "ZA", "SG", "KR",
)
assert len(set(COUNTRY_MATRIX)) == len(COUNTRY_MATRIX) == 22

SYNTACTIC_PAIRS = tuple(a + b for a in string.ascii_uppercase for b in string.ascii_uppercase)


def _other(country: str) -> str:
    """A different matrix country: the next one, wrapping around."""
    return COUNTRY_MATRIX[(COUNTRY_MATRIX.index(country) + 1) % len(COUNTRY_MATRIX)]


def _intent(country: str) -> bytes:
    return f"schema=nodegarden-wifi-country/1\ncountry={country}\n".encode()


@pytest.fixture(autouse=True)
def no_host_commands(monkeypatch):
    """Every command goes through ``Machine.run``; a real process is a bug."""
    def refuse(*args, **kwargs):
        raise AssertionError(f"host command attempted: {args!r}")
    monkeypatch.setattr(subprocess, "Popen", refuse)


# ── syntax: not a country claim ────────────────────────────────


def test_every_two_uppercase_letter_value_round_trips_codec_and_intent():
    assert len(SYNTACTIC_PAIRS) == 676
    for cc in SYNTACTIC_PAIRS:
        model = wp.WifiProvision(country=cc, ssid=b"NG Test", psk=b"TestPass2026")
        data = wp.encode(model)
        assert b"\ncountry=" + cc.encode() + b"\n" in data
        assert wp.parse(data) == model
        assert wo.render_country(cc) == _intent(cc)
        assert wo.parse_country(_intent(cc)) == cc


# ── the 22-country matrix ──────────────────────────────────────


@pytest.mark.parametrize("cc", COUNTRY_MATRIX)
def test_accepted_country_is_imported_enabled_after_verification_and_kept_across_reboot(tmp_path, cc):
    pi = Machine(tmp_path)
    pi.accepted = {cc}
    pi.put(owner.artifact(country=cc))

    assert pi.run_import() == 0
    assert (pi.import_status["outcome"], pi.import_status["reason"]) == ("imported", "none")
    assert pi.import_status["scrub"] == "done"
    assert pi.fat_names() == []
    assert pi.keyfile.read_bytes() == owner.CANARY_KEYFILE
    assert pi.intent == _intent(cc)
    # The importer verifies the country but never enables RF.
    assert pi.radio_status["state"] == "country_verified"
    assert pi.soft() == "1" and not pi.radio_on

    assert pi.nm_may_start()
    assert pi.radio_on_unit() == 0
    assert (pi.radio_status["state"], pi.radio_status["reason"]) == ("enabled", "none")
    assert pi.radio_on and pi.global_cc == cc
    order = [c for c in pi.calls if c[0] in (pi.sources.iw, pi.sources.nmcli, pi.sources.rfkill)]
    sets = [c[1:] for c in order if c[:3] == [pi.sources.iw, "reg", "set"]]
    assert sets and all(s == ["reg", "set", cc] for s in sets)
    enable = order.index([pi.sources.nmcli, "radio", "wifi", "on"])
    assert order.index([pi.sources.rfkill, "block", "wlan"]) < order.index([pi.sources.iw, "reg", "set", cc]) < enable
    assert order[enable - 1] == [pi.sources.iw, "reg", "get"], "re-verified right before enable"

    profile, intent = pi.keyfile.read_bytes(), pi.intent
    import_record = (pi.state_dir / "import-status").read_bytes()
    pi.reboot(owner.BOOT_B)
    first = len(pi.calls)
    assert pi.boot_transaction() == 0
    assert pi.keyfile.read_bytes() == profile
    assert pi.intent == intent
    assert (pi.state_dir / "import-status").read_bytes() == import_record
    assert pi.fat_names() == []
    assert (pi.radio_status["boot_id"], pi.radio_status["state"]) == (owner.BOOT_B, "enabled")
    assert pi.radio_on and pi.global_cc == cc
    boot_b = pi.calls[first:]
    assert boot_b.index([pi.sources.iw, "reg", "set", cc]) < boot_b.index([pi.sources.nmcli, "radio", "wifi", "on"])


@pytest.mark.parametrize("cc", COUNTRY_MATRIX)
def test_rejected_country_is_refused_scrubbed_and_the_radio_stays_blocked(tmp_path, cc):
    pi = Machine(tmp_path)
    pi.accepted = set(COUNTRY_MATRIX) - {cc}  # every other country would pass
    pi.put(owner.artifact(country=cc))

    assert pi.boot_transaction() == 0
    assert (pi.import_status["outcome"], pi.import_status["reason"]) == ("refused", "country_rejected")
    assert pi.import_status["codec_reason"] == "none"
    assert pi.import_status["scrub"] == "done"
    assert pi.fat_names() == []
    assert not pi.keyfile.exists()
    assert not (pi.state_dir / "country").exists()
    assert (pi.radio_status["state"], pi.radio_status["reason"]) == ("blocked", "no_profile")
    assert pi.global_cc == "00" and pi.soft() == "1" and not pi.radio_on
    assert ["radio", "wifi", "on"] not in pi.commands(pi.sources.nmcli)


@pytest.mark.parametrize("cc", COUNTRY_MATRIX)
def test_a_different_global_country_is_a_mismatch_and_the_prior_profile_is_kept(tmp_path, cc):
    """The kernel already reports a real country, just not the requested one:
    only equality is verification. The prior profile and intent survive and
    the radio comes back under the prior country only."""
    held = _other(cc)
    pi = Machine(tmp_path)
    prior = owner._seed_prior_profile(pi, country=held)
    pi.accepted = {held}
    pi.global_cc = held
    pi.put(owner.artifact(country=cc))

    assert pi.boot_transaction() == 0
    assert (pi.import_status["outcome"], pi.import_status["reason"]) == ("refused", "country_rejected")
    assert pi.import_status["scrub"] == "done"
    assert pi.fat_names() == []
    assert pi.keyfile.read_bytes() == prior
    assert pi.intent == _intent(held)
    assert owner.SSID_CANARY not in pi.keyfile.read_bytes()
    assert (pi.radio_status["state"], pi.radio_status["reason"]) == ("enabled", "none")
    assert pi.radio_on and pi.global_cc == held
