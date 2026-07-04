"""CORS allow-list (REVIEW P2): configured via settings.cors_origins / CORS_ORIGINS,
not a wildcard. allow_origins is baked into the FastAPI instance at construction
time, so the app module must be reloaded after toggling settings (see
test_docs_gate.py for the same pattern)."""
from __future__ import annotations

import importlib

import pytest
from fastapi.testclient import TestClient

from sfrentals import config
from sfrentals.api import app as app_module


def test_default_cors_origins_are_dev_origins():
    assert config.Settings.from_env().cors_origins == (
        "http://localhost:5173",
        "http://localhost:8080",
    )


def test_cors_origins_env_parses_comma_separated(monkeypatch):
    monkeypatch.setenv("CORS_ORIGINS", "https://sfrentals.example, https://staging.example ")
    assert config.Settings.from_env().cors_origins == (
        "https://sfrentals.example",
        "https://staging.example",
    )


@pytest.fixture
def rebuilt_app():
    """Rebuild the app module against the current settings, then restore the
    default origins afterward so later modules see prod-safe defaults."""
    default = config.Settings.from_env().cors_origins

    def build(*, cors_origins: tuple[str, ...]):
        object.__setattr__(config.settings, "cors_origins", cors_origins)
        importlib.reload(app_module)
        return app_module.app

    yield build
    object.__setattr__(config.settings, "cors_origins", default)
    importlib.reload(app_module)


def test_preflight_allows_configured_origin(rebuilt_app):
    client = TestClient(rebuilt_app(cors_origins=("https://sfrentals.example",)))
    r = client.options(
        "/health",
        headers={
            "Origin": "https://sfrentals.example",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert r.headers["access-control-allow-origin"] == "https://sfrentals.example"


def test_preflight_rejects_unconfigured_origin(rebuilt_app):
    client = TestClient(rebuilt_app(cors_origins=("https://sfrentals.example",)))
    r = client.options(
        "/health",
        headers={
            "Origin": "https://evil.example",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert "access-control-allow-origin" not in r.headers
