"""Docs/OpenAPI exposure toggle (REVIEW #16): off by default (prod-safe), on
only via API_DOCS. docs_url/redoc_url/openapi_url are baked into the FastAPI
instance at construction time, so the app module must be reloaded after
toggling settings to observe each state."""
from __future__ import annotations

import importlib

import pytest
from fastapi.testclient import TestClient

from sfrentals import config
from sfrentals.api import app as app_module


@pytest.fixture
def rebuilt_app():
    """Rebuild the app module against the current settings, then restore the
    default (disabled) app afterward so later modules see prod-safe defaults."""
    def build(*, docs_enabled: bool):
        object.__setattr__(config.settings, "api_docs_enabled", docs_enabled)
        importlib.reload(app_module)
        return app_module.app

    yield build
    object.__setattr__(config.settings, "api_docs_enabled", False)
    importlib.reload(app_module)


def test_docs_disabled_by_default():
    assert config.Settings.from_env().api_docs_enabled is False


def test_docs_disabled_returns_404(rebuilt_app):
    client = TestClient(rebuilt_app(docs_enabled=False))
    assert client.get("/openapi.json").status_code == 404
    assert client.get("/docs").status_code == 404


def test_docs_enabled_returns_200(rebuilt_app):
    client = TestClient(rebuilt_app(docs_enabled=True))
    assert client.get("/openapi.json").status_code == 200
    assert client.get("/docs").status_code == 200
