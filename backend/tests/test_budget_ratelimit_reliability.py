"""Regression tests for budget enforcement, Gemini rate limiting/retries, and async MCP."""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
from pathlib import Path
import socket
import sys
import threading
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
import pytest
import uvicorn

from app import mcp_server
from app.guardrails import (
    GuardrailViolation,
    extract_explicit_budget_inr,
    max_subtotal_for_total_budget,
    resolve_conversation_budget_inr,
)
from app.main import create_app
from app.models import Dish, User
from app.services import cart as cart_service
from app.services import orders as order_service
from app.services.agent import (
    AsyncRateLimiter,
    GeminiQuotaExhaustedError,
    _generate_content_with_retry,
    classify_gemini_error,
    extract_retry_delay_seconds,
)
from tests.conftest import auth_headers, make_eval_token


def test_extract_and_preserve_explicit_budget_across_turns():
    assert extract_explicit_budget_inr("order something spicy under 300") == 300.0
    assert extract_explicit_budget_inr("vegetarian dinner below ₹350 please") == 350.0
    assert extract_explicit_budget_inr("dessert within Rs. 150") == 150.0
    assert extract_explicit_budget_inr("order 10 paneer biryanis for the office") is None

    assert resolve_conversation_budget_inr(["order spicy under 300", "make it two"]) == 300.0
    assert resolve_conversation_budget_inr(["under 300", "actually max budget 400"]) == 400.0
    assert resolve_conversation_budget_inr(["under 150", "okay exceed budget and add it"]) is None


def test_max_subtotal_for_total_budget_math():
    sub_300 = max_subtotal_for_total_budget(300.0)
    _, _, total_300 = cart_service.compute_totals(sub_300)
    assert total_300 <= 300.0
    assert sub_300 == pytest.approx(257.14, abs=0.02)

    sub_150 = max_subtotal_for_total_budget(150.0)
    _, _, total_150 = cart_service.compute_totals(sub_150)
    assert total_150 <= 150.0

    sub_600 = max_subtotal_for_total_budget(600.0)
    fee_600, _, total_600 = cart_service.compute_totals(sub_600)
    assert fee_600 == 0.0
    assert total_600 <= 600.0


def test_cart_and_orders_enforce_complete_payable_budget(client, db_session):
    tok = make_eval_token(client, diet="veg", allergens=[], city="Bengaluru", budget=500)
    me = client.get("/api/auth/me", headers=auth_headers(tok)).json()
    user = db_session.get(User, me["id"])

    tricky_dish = (
        db_session.query(Dish)
        .filter(Dish.veg_type == "veg", Dish.price >= 260, Dish.price <= 295)
        .first()
    )
    if tricky_dish is None:
        tricky_dish = db_session.query(Dish).filter(Dish.id == "D0001").first()
        assert tricky_dish is not None
        _, _, one_total = cart_service.compute_totals(tricky_dish.price)
        budget_cap = round(one_total - 5.0, 2)
    else:
        budget_cap = 300.0

    with pytest.raises(GuardrailViolation) as exc_info:
        cart_service.add_to_cart(db_session, user, tricky_dish.id, 1, max_total_inr=budget_cap)
    assert exc_info.value.code == "BUDGET_EXCEEDED"
    assert cart_service.serialize_cart(db_session, user).item_count == 0

    cheap_dish = (
        db_session.query(Dish)
        .filter(Dish.veg_type == "veg", Dish.price <= 200)
        .order_by(Dish.price.asc())
        .first()
    )
    assert cheap_dish is not None
    _, _, one_cheap_total = cart_service.compute_totals(cheap_dish.price)
    _, _, two_cheap_total = cart_service.compute_totals(cheap_dish.price * 2)
    tight_cap = round((one_cheap_total + two_cheap_total) / 2, 2)

    added = cart_service.add_to_cart(db_session, user, cheap_dish.id, 1, max_total_inr=tight_cap)
    assert added.item_count == 1

    with pytest.raises(GuardrailViolation) as exc_qty:
        cart_service.update_cart_item(db_session, user, cheap_dish.id, 2, max_total_inr=tight_cap)
    assert exc_qty.value.code == "BUDGET_EXCEEDED"
    assert cart_service.serialize_cart(db_session, user).item_count == 1

    too_low = round(one_cheap_total - 1.0, 2)
    with pytest.raises(GuardrailViolation) as exc_prev:
        order_service.preview_order(db_session, user, max_total_inr=too_low)
    assert exc_prev.value.code == "BUDGET_EXCEEDED"

    prev = order_service.preview_order(db_session, user, max_total_inr=tight_cap)
    with pytest.raises(GuardrailViolation) as exc_place:
        order_service.place_order(db_session, user, prev.confirmation_id, max_total_inr=too_low)
    assert exc_place.value.code == "BUDGET_EXCEEDED"


def test_mcp_budget_header_enforced_without_tool_arg(client, db_session):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(create_app(), host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{port}"
    for _ in range(50):
        try:
            if httpx.get(f"{base_url}/health", timeout=0.5).status_code == 200:
                break
        except Exception:
            time.sleep(0.1)

    try:
        tok = httpx.post(
            f"{base_url}/api/eval/token",
            json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500},
            timeout=10,
        ).json()["token"]
        dish = db_session.query(Dish).filter(Dish.id == "D0001").first()
        assert dish is not None
        _, _, one_total = cart_service.compute_totals(dish.price)
        strict_cap = round(one_total - 1.0, 2)

        async def _call():
            http_client = httpx.AsyncClient(
                headers={
                    "Authorization": f"Bearer {tok}",
                    mcp_server.MAX_BUDGET_HEADER: f"{strict_cap:.2f}",
                },
                timeout=20.0,
            )
            async with http_client:
                async with streamable_http_client(f"{base_url}/mcp", http_client=http_client) as (r, w, _):
                    async with ClientSession(r, w) as session:
                        await session.initialize()
                        return await session.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 1})

        res = asyncio.run(_call())
        assert res.isError
        assert "BUDGET_EXCEEDED" in str(res.content)
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def test_classify_gemini_errors_and_retry_delay():
    daily_err = RuntimeError(
        "429 RESOURCE_EXHAUSTED: Quota exceeded for metric generate_content_free_tier_requests PerDay"
    )
    rpm_err = RuntimeError(
        "429 RESOURCE_EXHAUSTED: Rate limit exceeded. {'retryDelay': '12s'}"
    )
    srv_err = RuntimeError("503 UNAVAILABLE: overloaded")
    not_found = RuntimeError("404 NOT_FOUND: model not found")

    assert classify_gemini_error(daily_err) == "daily_quota_exhausted"
    assert classify_gemini_error(rpm_err) == "rate_limit"
    assert classify_gemini_error(srv_err) == "transient_server"
    assert classify_gemini_error(not_found) == "other"

    assert extract_retry_delay_seconds(rpm_err) == 12.0
    assert extract_retry_delay_seconds(RuntimeError("Please retry in 7.5s.")) == 7.5

    hdr_err = RuntimeError("429")
    hdr_err.response = SimpleNamespace(headers={"Retry-After": "9"})
    assert extract_retry_delay_seconds(hdr_err) == 9.0


@pytest.mark.asyncio
async def test_async_rate_limiter_enforces_spacing():
    limiter = AsyncRateLimiter(rpm=120, window_seconds=60.0)  # 0.5s spacing
    await limiter.acquire()
    waited = await limiter.acquire()
    assert waited >= 0.35


@pytest.mark.asyncio
async def test_generate_content_retries_temporary_429_but_not_daily_quota(monkeypatch):
    fake_sleep = AsyncMock()
    monkeypatch.setattr("app.services.agent.asyncio.sleep", fake_sleep)
    limiter = AsyncRateLimiter(rpm=600)
    limiter.acquire = AsyncMock(return_value=0.0)
    limiter.record_backoff = AsyncMock()

    ok_resp = SimpleNamespace(candidates=[])
    fake_gen = AsyncMock(
        side_effect=[
            RuntimeError("429 RESOURCE_EXHAUSTED: retryDelay: '3s'"),
            ok_resp,
        ]
    )
    fake_client = SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(generate_content=fake_gen)))
    result = await _generate_content_with_retry(
        fake_client,
        model="gemini-3.5-flash-lite",
        contents=[],
        config=None,
        limiter=limiter,
        max_retries=2,
        base_delay=1.0,
        max_delay=10.0,
    )
    assert result is ok_resp
    assert fake_gen.await_count == 2
    assert limiter.acquire.await_count == 2
    limiter.record_backoff.assert_awaited_once()
    fake_sleep.assert_awaited_once()

    daily_gen = AsyncMock(
        side_effect=RuntimeError("429 RESOURCE_EXHAUSTED: generate_requests_per_day PerDay limit: 0")
    )
    daily_client = SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(generate_content=daily_gen)))
    with pytest.raises(GeminiQuotaExhaustedError):
        await _generate_content_with_retry(
            daily_client,
            model="gemini-3.5-flash-lite",
            contents=[],
            config=None,
            limiter=limiter,
            max_retries=3,
            base_delay=1.0,
            max_delay=10.0,
        )
    assert daily_gen.await_count == 1


def test_all_mcp_tools_are_async_coroutines():
    for name in (
        "search_restaurants",
        "get_menu",
        "add_to_cart",
        "view_cart",
        "preview_order",
        "place_order",
        "track_order",
        "cancel_order",
    ):
        fn = getattr(mcp_server, name)
        assert inspect.iscoroutinefunction(fn), f"MCP tool {name} must be async def"


@pytest.mark.asyncio
async def test_run_mcp_tool_logs_duration_and_redacts_secrets(caplog):
    fake_key = "AIzaSyFAKEKEY1234567890abcdefg"
    with caplog.at_level(logging.WARNING, logger="app.mcp_server"):
        def _boom():
            raise ValueError(f"failed with ?key={fake_key}")

        with pytest.raises(ValueError):
            await mcp_server._run_mcp_tool("search_restaurants", _boom)

    assert "search_restaurants" in caplog.text
    assert fake_key not in caplog.text
    assert "[REDACTED]" in caplog.text


def test_eval_report_separates_failure_categories_and_saves_atomically(tmp_path):
    eval_dir = Path(__file__).resolve().parents[2] / "evaluations"
    if str(eval_dir) not in sys.path:
        sys.path.insert(0, str(eval_dir))
    import run_evals

    rows = [
        {"id": 1, "status": "pass", "passed": True, "violations": [], "tool_call_count": 3, "latency_ms": 1000.0, "estimated_cost_usd": 0.001},
        {"id": 2, "status": "constraint_violation", "passed": False, "violations": ["BUDGET_EXCEEDED:315.6>300"], "tool_call_count": 4, "latency_ms": 1200.0, "estimated_cost_usd": 0.002},
        {"id": 3, "status": "quota_exhausted", "passed": False, "violations": [], "tool_call_count": 0, "latency_ms": 200.0, "estimated_cost_usd": 0.0},
        {"id": 4, "status": "rate_limited", "passed": False, "violations": [], "tool_call_count": 1, "latency_ms": 500.0, "estimated_cost_usd": 0.0},
        {"id": 5, "status": "timeout", "passed": False, "violations": [], "tool_call_count": 2, "latency_ms": 120000.0, "estimated_cost_usd": 0.0},
        {"id": 6, "status": "task_failure", "passed": False, "violations": [], "tool_call_count": 1, "latency_ms": 800.0, "estimated_cost_usd": 0.0},
    ]
    report = run_evals._build_report(mode="full", model="gemini-3.5-flash-lite", results=rows)
    assert report["intents_evaluated"] == 6
    assert report["passed"] == 1
    assert report["constraint_violations"] == 1
    assert report["constraint_violation_intents"] == 1
    assert report["quota_errors"] == 1
    assert report["rate_limit_errors"] == 1
    assert report["timeouts"] == 1
    assert report["task_failures"] == 1
    assert report["total_estimated_cost_usd"] == 0.003

    out = tmp_path / "report.json"
    run_evals._save_report_atomic(out, report)
    loaded = json.loads(out.read_text(encoding="utf-8"))
    assert loaded["intents_evaluated"] == 6
    assert not (tmp_path / "report.json.tmp").exists()
