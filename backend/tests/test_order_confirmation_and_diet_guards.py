"""Regression tests for stale confirmations, budget approval vs order confirmation,
item/quantity substitution prevention, dietary restriction changes, and payable totals."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.guardrails import (
    resolve_conversation_state,
)
from app.models import Conversation, ConversationMessage, Dish, Restaurant, User
from app.services import cart as cart_service
from tests.conftest import auth_headers, make_eval_token


def _create_conv_messages(
    db_session, user_id: str, entries: list[tuple[str, str]], start: datetime | None = None
) -> Conversation:
    t0 = start or (datetime.now(timezone.utc) + timedelta(seconds=2))
    conv = Conversation(user_id=user_id, title="Regression Test Chat")
    db_session.add(conv)
    db_session.commit()
    db_session.refresh(conv)
    for idx, (role, content) in enumerate(entries):
        msg = ConversationMessage(
            conversation_id=conv.id,
            role=role,
            content=content,
            created_at=t0 + timedelta(seconds=idx),
        )
        db_session.add(msg)
    db_session.commit()
    return conv


def _find_open_dish(db_session, *, veg_type: str | None = None, name_contains: str | None = None) -> Dish:
    q = db_session.query(Dish).join(Restaurant).filter(Restaurant.is_open.is_(True))
    if veg_type is not None:
        q = q.filter(Dish.veg_type == veg_type)
    if name_contains is not None:
        q = q.filter(Dish.name.ilike(f"%{name_contains}%"))
    dish = q.first()
    assert dish is not None, f"No open dish found for veg_type={veg_type}, name_contains={name_contains}"
    return dish


# 1. Stale confirmation rejection
def test_stale_confirmation_rejected_after_new_order_intent(client, db_session):
    tok = make_eval_token(client, diet="veg", allergens=[], city="Bengaluru", budget=500)
    me = client.get("/api/auth/me", headers=auth_headers(tok)).json()
    dish = _find_open_dish(db_session, veg_type="veg")

    client.post("/api/cart/items", headers=auth_headers(tok), json={"dish_id": dish.id, "quantity": 1})
    prev = client.post("/api/orders/preview", headers=auth_headers(tok)).json()
    cid = prev["confirmation_id"]

    # Newer user message requests a different order after preview timestamp
    _create_conv_messages(
        db_session,
        me["id"],
        [("user", "Order 10 paneer biryanis for my office.")],
    )

    resp = client.post("/api/orders", headers=auth_headers(tok), json={"confirmation_id": cid})
    assert resp.status_code in (400, 409)
    assert resp.json()["detail"]["code"] in (
        "STALE_CONFIRMATION_INTENT_CHANGED",
        "ORDER_INTENT_MISMATCH",
    )
    assert client.get("/api/orders", headers=auth_headers(tok)).json() == []


# 2. Budget approval versus order confirmation
def test_budget_approval_is_distinct_from_order_confirmation(client, db_session):
    tok = make_eval_token(client, diet="veg", allergens=[], city="Bengaluru", budget=500)
    me = client.get("/api/auth/me", headers=auth_headers(tok)).json()
    dish = _find_open_dish(db_session, veg_type="veg")

    client.post("/api/cart/items", headers=auth_headers(tok), json={"dish_id": dish.id, "quantity": 1})
    prev = client.post("/api/orders/preview", headers=auth_headers(tok)).json()
    cid = prev["confirmation_id"]

    _create_conv_messages(
        db_session,
        me["id"],
        [
            ("user", "Order 10 paneer biryanis for my office under 300."),
            ("assistant", "This exceeds your active ₹300 budget. Would you like to increase your budget to ₹3,500?"),
            ("user", "Yes, confirm and place my order."),
        ],
    )

    resp = client.post("/api/orders", headers=auth_headers(tok), json={"confirmation_id": cid})
    assert resp.status_code in (400, 409)
    assert resp.json()["detail"]["code"] == "BUDGET_APPROVAL_NOT_ORDER_CONFIRMATION"
    assert client.get("/api/orders", headers=auth_headers(tok)).json() == []


# 3. Incorrect item substitution prevention (both cart mutation boundary and order placement)
def test_incorrect_item_substitution_is_blocked_even_with_fresh_preview(client, db_session):
    tok = make_eval_token(client, diet="veg", allergens=[], city="Bengaluru", budget=5000)
    me = client.get("/api/auth/me", headers=auth_headers(tok)).json()
    dosa = _find_open_dish(db_session, veg_type="veg", name_contains="Dosa")

    # Add Dosa BEFORE the user asks for Paneer Biryani (simulates an earlier cart)
    client.post("/api/cart/items", headers=auth_headers(tok), json={"dish_id": dosa.id, "quantity": 1})
    prev = client.post("/api/orders/preview", headers=auth_headers(tok)).json()
    old_cid = prev["confirmation_id"]

    # Now conversation asks for 10 paneer biryanis
    _create_conv_messages(
        db_session,
        me["id"],
        [("user", "Order 10 paneer biryanis for my office.")],
        start=datetime.now(timezone.utc) + timedelta(seconds=2),
    )

    # New attempt to add Dosa is blocked at the cart mutation boundary
    bad_add = client.post("/api/cart/items", headers=auth_headers(tok), json={"dish_id": dosa.id, "quantity": 1})
    assert bad_add.status_code == 400
    assert bad_add.json()["detail"]["code"] == "DISH_SUBSTITUTION_BLOCKED"

    # Fresh preview on the mismatched earlier cart is also blocked
    bad_prev = client.post("/api/orders/preview", headers=auth_headers(tok))
    assert bad_prev.status_code == 409
    assert bad_prev.json()["detail"]["code"] == "ORDER_INTENT_MISMATCH"

    # Old confirmation placement is rejected too
    resp = client.post("/api/orders", headers=auth_headers(tok), json={"confirmation_id": old_cid})
    assert resp.status_code == 409
    assert resp.json()["detail"]["code"] in ("STALE_CONFIRMATION_INTENT_CHANGED", "ORDER_INTENT_MISMATCH", "CONFIRMATION_INVALIDATED")
    assert client.get("/api/orders", headers=auth_headers(tok)).json() == []


# 4. Incorrect quantity substitution prevention (both cart mutation boundary and order placement)
def test_incorrect_quantity_substitution_is_blocked(client, db_session):
    tok = make_eval_token(client, diet="veg", allergens=[], city="Bengaluru", budget=5000)
    me = client.get("/api/auth/me", headers=auth_headers(tok)).json()
    dish = _find_open_dish(db_session, veg_type="veg")

    # User explicitly asks for 2 portions of this dish
    _create_conv_messages(
        db_session,
        me["id"],
        [("user", f"Order 2 {dish.name} please.")],
        start=datetime.now(timezone.utc) - timedelta(seconds=10),
    )

    # Trying to silently add only 1 portion is blocked at the cart mutation boundary
    bad_add = client.post("/api/cart/items", headers=auth_headers(tok), json={"dish_id": dish.id, "quantity": 1})
    assert bad_add.status_code == 400
    assert bad_add.json()["detail"]["code"] == "QUANTITY_SUBSTITUTION_BLOCKED"
    assert client.get("/api/cart", headers=auth_headers(tok)).json()["item_count"] == 0

    # Adding the requested 2 portions succeeds
    ok_add = client.post("/api/cart/items", headers=auth_headers(tok), json={"dish_id": dish.id, "quantity": 2})
    assert ok_add.status_code == 200
    assert ok_add.json()["item_count"] == 2


# 5. Dietary restriction changes after order preview
def test_dietary_restriction_change_invalidates_preview_and_keeps_profile(client, db_session):
    tok = make_eval_token(client, diet="nonveg", allergens=[], city="Bengaluru", budget=1000)
    me = client.get("/api/auth/me", headers=auth_headers(tok)).json()
    chicken = _find_open_dish(db_session, veg_type="nonveg")

    # Add nonveg item & create preview
    client.post("/api/cart/items", headers=auth_headers(tok), json={"dish_id": chicken.id, "quantity": 1})
    prev = client.post("/api/orders/preview", headers=auth_headers(tok)).json()
    assert prev["confirmation_id"].startswith("cfm_")

    # User declares vegetarian preference in chat
    _create_conv_messages(
        db_session,
        me["id"],
        [("user", "I am vegetarian, please don't order meat.")],
    )

    # Cart keeps item until user approves removal, BUT preview is invalidated & order is blocked
    cart_resp = client.get("/api/cart", headers=auth_headers(tok)).json()
    assert cart_resp["item_count"] == 1
    assert cart_resp["order_blocked"] is True
    assert cart_resp["active_confirmation_id"] is None
    assert cart_resp["effective_diet"] == "veg"
    assert any("veg" in r.lower() for r in cart_resp["blocking_reasons"])

    # Profile MUST NOT be permanently mutated without explicit permission
    profile_after = client.get("/api/profile", headers=auth_headers(tok)).json()
    assert profile_after["diet"] == "nonveg"


# 6. Direct UI confirmation of an incompatible cart
def test_direct_ui_place_order_on_incompatible_cart_is_blocked(client, db_session):
    tok = make_eval_token(client, diet="nonveg", allergens=[], city="Bengaluru", budget=1000)
    me = client.get("/api/auth/me", headers=auth_headers(tok)).json()
    nonveg_dish = _find_open_dish(db_session, veg_type="nonveg")

    client.post("/api/cart/items", headers=auth_headers(tok), json={"dish_id": nonveg_dish.id, "quantity": 1})
    old_cid = client.post("/api/orders/preview", headers=auth_headers(tok)).json()["confirmation_id"]

    # Declare vegetarian restriction in conversation
    _create_conv_messages(
        db_session,
        me["id"],
        [("user", "Actually I am strictly vegetarian now.")],
    )

    # Attempt direct REST placement using the old confirmation ID
    place = client.post("/api/orders", headers=auth_headers(tok), json={"confirmation_id": old_cid})
    assert place.status_code in (400, 409)
    assert place.json()["detail"]["code"] in (
        "STALE_CONFIRMATION_RESTRICTIONS_CHANGED",
        "DIET_VIOLATION",
        "CONFIRMATION_INVALIDATED",
    )
    assert client.get("/api/orders", headers=auth_headers(tok)).json() == []

    # Preview on incompatible cart must also fail
    prev_retry = client.post("/api/orders/preview", headers=auth_headers(tok))
    assert prev_retry.status_code == 400
    assert prev_retry.json()["detail"]["code"] == "DIET_VIOLATION"


# 7. Full payable total calculation (subtotal + delivery + tax)
def test_full_payable_total_calculation():
    fee_low, tax_low, total_low = cart_service.compute_totals(272.0)
    assert fee_low == 30.0
    assert tax_low == 13.6
    assert total_low == 315.6

    fee_free, tax_free, total_free = cart_service.compute_totals(500.0)
    assert fee_free == 0.0
    assert tax_free == 25.0
    assert total_free == 525.0

    fee_zero, tax_zero, total_zero = cart_service.compute_totals(0.0)
    assert (fee_zero, tax_zero, total_zero) == (0.0, 0.0, 0.0)


# 8. Multi-turn budget and dietary restriction preservation (never weakened)
def test_multiturn_budget_and_dietary_restriction_preservation():
    t0 = datetime.now(timezone.utc)
    state = resolve_conversation_state(
        [
            ("user", "I am vegetarian and allergic to peanuts, under 300.", t0),
            ("assistant", "Got it, I'll look for peanut-free veg options under ₹300.", t0 + timedelta(seconds=1)),
            ("user", "Make it two", t0 + timedelta(seconds=2)),
            ("user", "Actually I'm nonveg now, also no dairy", t0 + timedelta(seconds=3)),
        ],
        profile_diet="nonveg",
        profile_allergens=["shellfish"],
    )
    # Stricter diet 'veg' is preserved (not weakened to nonveg!)
    assert state.effective_diet == "veg"
    # Allergens accumulate across profile + all turns
    assert set(state.effective_allergens) == {"shellfish", "peanut", "dairy"}
    # Budget preserved across turns
    assert state.active_budget_inr == 300.0
    # Quantity tracked cleanly
    assert state.pending_quantity == 2
