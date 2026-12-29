"""The Hub reports the release version it was installed as.

Support and upgrade questions start with "which version is this?". The answer
has to come from the same release contract the installer pinned — the root
VERSION file, carried through .env and Compose as NODEGARDEN_VERSION — rather
than from a constant someone has to remember to bump.

The Hub version is not the ESP32 firmware version. Nodes report their own.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi import FastAPI

from nodegarden.api.health import router as health_router
from nodegarden.version import UNKNOWN_VERSION, hub_version
from test_journal_api import ASGITestClient


REPO_ROOT = Path(__file__).resolve().parents[2]


class _Reachable:
    """A component that answers every health probe positively."""

    is_connected = True

    def check_health(self):
        return True


class _Unreachable:
    is_connected = False

    def check_health(self):
        return False


def _app(*, mqtt=None, influxdb=None) -> FastAPI:
    app = FastAPI()
    app.include_router(health_router)
    app.state.db = _Reachable()
    app.state.mqtt = mqtt or _Reachable()
    app.state.influxdb = influxdb or _Reachable()
    return app


@pytest.fixture
def pinned_version(monkeypatch):
    monkeypatch.setenv("NODEGARDEN_VERSION", "0.1.0-alpha.1")
    return "0.1.0-alpha.1"


def test_health_reports_the_installed_version(pinned_version):
    with ASGITestClient(_app()) as client:
        response = client.request("GET", "/api/health")
    assert response.status_code == 200
    body = response.json()
    assert body["version"] == pinned_version
    assert body["status"] == "healthy"


def test_version_derives_from_the_release_contract(monkeypatch):
    """Whatever the installer pinned is what the Hub reports."""
    monkeypatch.setenv("NODEGARDEN_VERSION", "0.1.0-alpha.9")
    assert hub_version() == "0.1.0-alpha.9"


def test_version_matches_the_repository_version_file(monkeypatch):
    version = (REPO_ROOT / "VERSION").read_text().strip()
    monkeypatch.setenv("NODEGARDEN_VERSION", version)
    with ASGITestClient(_app()) as client:
        body = client.request("GET", "/api/health").json()
    assert body["version"] == version


@pytest.mark.parametrize("value", ["", "   "])
def test_unpinned_version_is_reported_as_unknown_not_invented(value, monkeypatch):
    monkeypatch.setenv("NODEGARDEN_VERSION", value)
    assert hub_version() == UNKNOWN_VERSION


def test_missing_version_variable_is_reported_as_unknown(monkeypatch):
    monkeypatch.delenv("NODEGARDEN_VERSION", raising=False)
    assert hub_version() == UNKNOWN_VERSION


def test_existing_health_fields_are_not_broken(pinned_version):
    """Adding the version must not disturb the frontend status badge."""
    with ASGITestClient(_app()) as client:
        body = client.request("GET", "/api/health").json()
    assert set(body) == {
        "status", "version", "components", "degraded_reasons", "timestamp",
    }
    assert body["components"] == {
        "sqlite": "ok", "mqtt": "connected", "influxdb": "ok",
    }
    assert body["degraded_reasons"] == []


def test_version_is_reported_even_when_the_hub_is_degraded(pinned_version):
    """The version is exactly what support needs while something is wrong."""
    app = _app(mqtt=_Unreachable())
    with ASGITestClient(app) as client:
        response = client.request("GET", "/api/health")
    body = response.json()
    assert response.status_code == 200
    assert body["status"] == "degraded"
    assert body["version"] == pinned_version
    assert body["degraded_reasons"] == ["mqtt_disconnected"]


def test_compose_passes_the_pinned_version_into_the_hub():
    compose = (REPO_ROOT / "docker-compose.yml").read_text()
    assert "NODEGARDEN_VERSION: ${NODEGARDEN_VERSION:-}" in compose


def test_hub_version_is_not_the_firmware_version():
    """Two different version contracts that must not be conflated."""
    source = (REPO_ROOT / "hub" / "nodegarden" / "version.py").read_text()
    assert "firmware" in source.lower()
    assert "fw_version" not in source
