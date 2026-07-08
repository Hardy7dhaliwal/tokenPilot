"""Unit tests for pricing helpers (no DB)."""
from __future__ import annotations

from app.core.pricing import compute_cost, get_price


def test_compute_gpt4o_mini():
    c_in, c_out, total = compute_cost("gpt-4o-mini", input_tokens=1000, output_tokens=500)
    # 1000/1000 * 0.00015 = 0.00015
    # 500/1000 * 0.0006  = 0.0003
    # total = 0.00045
    assert abs(c_in - 0.00015) < 1e-6
    assert abs(c_out - 0.0003) < 1e-6
    assert abs(total - 0.00045) < 1e-6


def test_compute_ollama_is_free():
    c_in, c_out, total = compute_cost("ollama/llama3.1", input_tokens=1000, output_tokens=500)
    assert c_in == 0.0
    assert c_out == 0.0
    assert total == 0.0


def test_compute_unknown_model_is_zero():
    c_in, c_out, total = compute_cost("some-unseen-model", input_tokens=1000, output_tokens=500)
    assert c_in == 0.0
    assert c_out == 0.0
    assert total == 0.0


def test_compute_with_no_tokens():
    c_in, c_out, total = compute_cost("gpt-4o-mini", None, None)
    assert c_in == 0.0
    assert c_out == 0.0
    assert total == 0.0


def test_get_price_strips_provider_prefix():
    p = get_price("openai/gpt-4o-mini")
    assert p is not None
    assert p["provider"] == "openai"
    p2 = get_price("gpt-4o-mini")
    assert p2 is not None
    assert p == p2
