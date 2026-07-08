"""Tests for health endpoints. /healthz runs without any DB dependency."""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import create_app


def test_healthz_returns_200():
    client = TestClient(create_app())
    r = client.get("/healthz")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}
