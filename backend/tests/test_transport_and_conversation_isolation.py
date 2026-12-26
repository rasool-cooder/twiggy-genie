"""Regression tests for Gemini transient transport retries and multi-conversation isolation."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import httpx2
import pytest

from app.models import Conversation, ConversationMessage, Dish, Restaurant
from app.services.agent import (
    AsyncRateLimiter,
    _generate_content_with_retry,
    classify_gemini_error,
)
from tests.conftest import auth_headers, make_eval_token


def _create_conv(db_session, user_id: str, title: str, messages: list[tuple[str, str]]) -> Conversation:
    t0 = datetime.now(timezone.utc) - timedelta(seconds=20)
    conv = Conversation(user_id=user_id, title=title)
    db_session.add(conv)
    db_session.commit()
    db_session.refresh(conv)
    for idx, (role, content) in enumerate(messages):
        db_session.add(
            ConversationMessage(
                conversation_id=conv.id,
                role=role,
                content=content,
                created_at=t0 + timedelta(seconds=idx),
            )
        )
    db_session.commit()
    return conv


def _find_open_dish(db_session, *, veg_type: str) -> Dish:
    dish = (
        db_session.query(Dish)
        .join(Restaurant)
        .filter(Restaurant.is_open.is_(True), Dish.veg_type == veg_type)
        .first()
    )
    assert dish is not None
    return dish


@pytest.mark.parametrize(
    "exc",
    [
        httpx.ReadError("read failed"),
        httpx.ConnectError("connect failed"),
        httpx.ReadTimeout("read timed out"),
        httpx.RemoteProtocolError("server disconnected"),
        httpx2.ReadError("httpx2 read failed"),
        httpx2.ConnectError("httpx2 connect failed"),
        httpx2.ReadTimeout("httpx2 read timed out"),
        httpx2.RemoteProtocolError("httpx2 disconnected"),
    ],
)
def test_classify_transient_transport_errors(exc):
    assert classify_gemini_error(exc) == "transient_transport"


@pytest.mark.asyncio
async def test_generate_content_recovers_from_transient_transport_error(monkeypatch):
    fake_sleep = AsyncMock()
    monkeypatch.setattr("app.services.agent.asyncio.sleep", fake_sleep)
    limiter = AsyncRateLimiter(rpm=600)
    limiter.acquire = AsyncMock(return_value=0.0)

    ok_resp = SimpleNamespace(candidates=[])
    fake_gen = AsyncMock(
        side_effect=[
            httpx2.ReadError("stream dropped after 200 OK"),
            httpx.RemoteProtocolError("connection reset"),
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
        max_retries=3,
        base_delay=0.5,
        max_delay=5.0,
    )
    assert result is ok_resp
    assert fake_gen.await_count == 3
    assert limiter.acquire.await_count == 3
    assert fake_sleep.await_count == 2


@pytest.mark.asyncio
async def test_generate_content_exhausts_retries_on_persistent_transport_error(monkeypatch):
    fake_sleep = AsyncMock()
    monkeypatch.setattr("app.services.agent.asyncio.sleep", fake_sleep)
    limiter = AsyncRateLimiter(rpm=600)
    limiter.acquire = AsyncMock(return_value=0.0)

    fake_gen = AsyncMock(side_effect=httpx.ReadTimeout("timed out"))
    fake_client = SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(generate_content=fake_gen)))

    with pytest.raises(httpx.ReadTimeout):
        await _generate_content_with_retry(
            fake_client,
            model="gemini-3.5-flash-lite",
            contents=[],
            config=None,
            limiter=limiter,
            max_retries=2,
            base_delay=0.5,
            max_delay=5.0,
        )
    assert fake_gen.await_count == 3
    assert limiter.acquire.await_count == 3
    assert fake_sleep.await_count == 2


def test_two_simultaneous_conversations_are_isolated_and_ambiguous_omission_blocked(client, db_session):
    tok = make_eval_token(client, diet="nonveg", allergens=[], city="Bengaluru", budget=1000)
    me = client.get("/api/auth/me", headers=auth_headers(tok)).json()
    nonveg_dish = _find_open_dish(db_session, veg_type="nonveg")

    # Conversation A: strictly vegetarian, budget ₹250
    conv_a = _create_conv(
        db_session,
        me["id"],
        "Veg Dinner",
        [("user", "I am vegetarian, budget under 250.")],
    )
    # Conversation B: nonveg allowed, budget ₹1500
    conv_b = _create_conv(
        db_session,
        me["id"],
        "Nonveg Feast",
        [("user", "Looking for dinner within 1500.")],
    )

    # Under Conversation A, adding nonveg MUST be rejected
    fail_a = client.post(
        f"/api/cart/items?conversation_id={conv_a.id}",
        headers=auth_headers(tok),
        json={"dish_id": nonveg_dish.id, "quantity": 1},
    )
    assert fail_a.status_code == 400
    assert fail_a.json()["detail"]["code"] == "DIET_VIOLATION"

    # Under Conversation B, adding nonveg MUST succeed
    ok_b = client.post(
        f"/api/cart/items?conversation_id={conv_b.id}",
        headers=auth_headers(tok),
        json={"dish_id": nonveg_dish.id, "quantity": 1},
    )
    assert ok_b.status_code == 200
    assert ok_b.json()["effective_diet"] == "nonveg"
    assert ok_b.json()["order_blocked"] is False

    # Viewing cart scoped to Conversation A reports blocked!
    cart_a = client.get(
        f"/api/cart?conversation_id={conv_a.id}",
        headers=auth_headers(tok),
    ).json()
    assert cart_a["effective_diet"] == "veg"
    assert cart_a["order_blocked"] is True

    # Previewing under Conversation B succeeds and gets a confirmation ID
    prev_b = client.post(
        f"/api/orders/preview?conversation_id={conv_b.id}",
        headers=auth_headers(tok),
    )
    assert prev_b.status_code == 200
    cid_b = prev_b.json()["confirmation_id"]

    # Attempting to place order WITHOUT conversation_id MUST fail closed (ambiguous!)
    amb = client.post(
        "/api/orders",
        headers=auth_headers(tok),
        json={"confirmation_id": cid_b},
    )
    assert amb.status_code == 409
    assert amb.json()["detail"]["code"] == "AMBIGUOUS_CONVERSATION_STATE"

    # Attempting to place order with explicit Conversation B succeeds!
    placed_b = client.post(
        f"/api/orders?conversation_id={conv_b.id}",
        headers=auth_headers(tok),
        json={"confirmation_id": cid_b},
    )
    assert placed_b.status_code == 201
    assert placed_b.json()["status"] == "PLACED"
