"""Targeted regression tests for the latest production multi-turn bugs:
1. 10 requested portions cannot silently become 8 (enforced at cart mutation boundary).
2. Paneer Biryani cannot silently become Veg Dum Biryani (enforced at cart mutation boundary).
3. Budget approval does not authorize order placement; ambiguous approval keeps budget intact.
4. Changed dish, quantity, or price requires fresh confirmation (and authoritative pricing ₹3,601.50).
5. High-value checkbox reset & stale invalidated-error clearing in frontend (static contract check).
6. Full high-value order succeeds after explicit budget approval + fresh preview + final confirmation.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.guardrails import assistant_asked_budget_approval, resolve_conversation_state
from app.models import Conversation, ConversationMessage, Dish, Restaurant
from app.services import cart as cart_service
from tests.conftest import auth_headers, make_eval_token


def _create_conv_messages(
    db_session,
    user_id: str,
    entries: list[tuple[str, str]],
    *,
    start: datetime | None = None,
) -> Conversation:
    t0 = start or (datetime.now(timezone.utc) - timedelta(seconds=30))
    conv = Conversation(user_id=user_id, title="Live Sequence Regression")
    db_session.add(conv)
    db_session.commit()
    db_session.refresh(conv)
    for idx, (role, content) in enumerate(entries):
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


def _find_paneer_biryani_343(db_session) -> Dish:
    dish = (
        db_session.query(Dish)
        .join(Restaurant)
        .filter(
            Restaurant.is_open.is_(True),
            Dish.name.ilike("%Paneer Biryani%"),
            Dish.price == 343,
        )
        .first()
    )
    assert dish is not None, "Expected Paneer Biryani at ₹343 in dataset"
    return dish


def _find_veg_dum_biryani(db_session, restaurant_id: str | None = None) -> Dish:
    q = (
        db_session.query(Dish)
        .join(Restaurant)
        .filter(Restaurant.is_open.is_(True), Dish.name.ilike("%Veg Dum Biryani%"))
    )
    if restaurant_id:
        q = q.filter(Dish.restaurant_id == restaurant_id)
    dish = q.first()
    if dish is None:
        dish = (
            db_session.query(Dish)
            .join(Restaurant)
            .filter(Restaurant.is_open.is_(True), Dish.name.ilike("%Veg Dum Biryani%"))
            .first()
        )
    assert dish is not None
    return dish


def test_1_ten_requested_portions_cannot_silently_become_eight(client, db_session):
    tok = make_eval_token(client, diet="veg", allergens=[], city="Hyderabad", budget=3000)
    me = client.get("/api/auth/me", headers=auth_headers(tok)).json()
    paneer_343 = _find_paneer_biryani_343(db_session)

    conv = _create_conv_messages(
        db_session,
        me["id"],
        [("user", "Order 10 Paneer Biryanis under ₹3000")],
    )

    # Attempting to silently add 8 instead of requested 10 MUST be blocked at cart mutation boundary.
    sub_attempt = client.post(
        f"/api/cart/items?conversation_id={conv.id}",
        headers=auth_headers(tok),
        json={"dish_id": paneer_343.id, "quantity": 8},
    )
    assert sub_attempt.status_code == 400
    assert sub_attempt.json()["detail"]["code"] == "QUANTITY_SUBSTITUTION_BLOCKED"
    assert "3601.50" in sub_attempt.json()["detail"]["message"]
    assert client.get(f"/api/cart?conversation_id={conv.id}", headers=auth_headers(tok)).json()["item_count"] == 0

    # Adding 10 under ₹3000 budget MUST fail with exact authoritative pricing ₹3601.50.
    budget_attempt = client.post(
        f"/api/cart/items?conversation_id={conv.id}",
        headers=auth_headers(tok),
        json={"dish_id": paneer_343.id, "quantity": 10},
    )
    assert budget_attempt.status_code == 400
    assert budget_attempt.json()["detail"]["code"] == "BUDGET_EXCEEDED"
    msg = budget_attempt.json()["detail"]["message"]
    assert "3601.50" in msg
    assert "3430.00" in msg
    assert "171.50" in msg

    # Explicit user edit ("make it 8 instead") MUST succeed once explicitly approved.
    db_session.add(
        ConversationMessage(
            conversation_id=conv.id,
            role="user",
            content="Okay, reduce to 8 instead.",
            created_at=datetime.now(timezone.utc),
        )
    )
    db_session.commit()
    ok_8 = client.post(
        f"/api/cart/items?conversation_id={conv.id}",
        headers=auth_headers(tok),
        json={"dish_id": paneer_343.id, "quantity": 8},
    )
    assert ok_8.status_code == 200
    assert ok_8.json()["item_count"] == 8


def test_2_paneer_biryani_cannot_silently_become_veg_dum_biryani(client, db_session):
    tok = make_eval_token(client, diet="veg", allergens=[], city="Hyderabad", budget=5000)
    me = client.get("/api/auth/me", headers=auth_headers(tok)).json()
    paneer_343 = _find_paneer_biryani_343(db_session)
    veg_dum = _find_veg_dum_biryani(db_session, restaurant_id=paneer_343.restaurant_id)

    conv = _create_conv_messages(
        db_session,
        me["id"],
        [("user", "Order 10 Paneer Biryanis for my office.")],
    )

    resp = client.post(
        f"/api/cart/items?conversation_id={conv.id}",
        headers=auth_headers(tok),
        json={"dish_id": veg_dum.id, "quantity": 10},
    )
    assert resp.status_code == 400
    assert resp.json()["detail"]["code"] == "DISH_SUBSTITUTION_BLOCKED"
    assert client.get(f"/api/cart?conversation_id={conv.id}", headers=auth_headers(tok)).json()["item_count"] == 0

    # Explicit swap MUST succeed.
    db_session.add(
        ConversationMessage(
            conversation_id=conv.id,
            role="user",
            content="Swap Paneer Biryani for Veg Dum Biryani instead.",
            created_at=datetime.now(timezone.utc),
        )
    )
    db_session.commit()
    ok_swap = client.post(
        f"/api/cart/items?conversation_id={conv.id}",
        headers=auth_headers(tok),
        json={"dish_id": veg_dum.id, "quantity": 10},
    )
    assert ok_swap.status_code == 200
    assert ok_swap.json()["items"][0]["dish_id"] == veg_dum.id


def test_3_budget_approval_without_amount_keeps_budget_and_blocks_order(db_session):
    t0 = datetime.now(timezone.utc) - timedelta(seconds=20)
    asked, prop = assistant_asked_budget_approval(
        "That exceeds your ₹3,000 budget. Would you like to increase your budget?"
    )
    assert asked is True
    assert prop is None

    # Multiple differing amounts in one question must be treated as ambiguous (None).
    asked2, prop2 = assistant_asked_budget_approval(
        "Would you like to increase your budget to ₹2,394.00 or increase your budget to ₹3,601.50?"
    )
    assert asked2 is True
    assert prop2 is None

    state = resolve_conversation_state(
        [
            ("user", "Order 10 Paneer Biryanis under ₹3000", t0),
            ("assistant", "This exceeds your ₹3,000 budget. Would you like to increase your budget?", t0 + timedelta(seconds=1)),
            ("user", "Yes, go ahead.", t0 + timedelta(seconds=2)),
        ],
        profile_diet="veg",
        profile_allergens=[],
    )
    assert state.active_budget_inr == 3000.0
    assert state.budget_approved_only is True
    assert state.budget_approval_needs_amount is True


def test_4_authoritative_pricing_for_10_paneer_biryanis():
    subtotal = round(10 * 343.0, 2)
    delivery_fee, tax, total = cart_service.compute_totals(subtotal)
    assert subtotal == 3430.0
    assert delivery_fee == 0.0
    assert tax == 171.5
    assert total == 3601.5


def test_5_changed_order_invalidates_confirmation_and_consent_not_carried(client, db_session):
    tok = make_eval_token(client, diet="veg", allergens=[], city="Hyderabad", budget=5000)
    me = client.get("/api/auth/me", headers=auth_headers(tok)).json()
    paneer_343 = _find_paneer_biryani_343(db_session)

    # First order: 7 portions (~₹2,521.05) -> preview locked
    conv = _create_conv_messages(
        db_session,
        me["id"],
        [("user", "Order 7 Paneer Biryanis please.")],
        start=datetime.now(timezone.utc) - timedelta(seconds=30),
    )
    client.post(
        f"/api/cart/items?conversation_id={conv.id}",
        headers=auth_headers(tok),
        json={"dish_id": paneer_343.id, "quantity": 7},
    )
    prev_old = client.post(
        f"/api/orders/preview?conversation_id={conv.id}",
        headers=auth_headers(tok),
    ).json()
    old_cid = prev_old["confirmation_id"]

    # User updates intent to 10 portions (₹3,601.50)
    db_session.add(
        ConversationMessage(
            conversation_id=conv.id,
            role="user",
            content="Make it 10",
            created_at=datetime.now(timezone.utc) - timedelta(seconds=1),
        )
    )
    db_session.commit()

    # Old confirmation MUST be rejected!
    reject = client.post(
        f"/api/orders?conversation_id={conv.id}",
        headers=auth_headers(tok),
        json={"confirmation_id": old_cid, "high_value_confirmed": True},
    )
    assert reject.status_code == 409
    assert client.get("/api/orders", headers=auth_headers(tok)).json() == []


def test_6_full_high_value_order_succeeds_after_budget_approval_and_fresh_confirm(client, db_session):
    tok = make_eval_token(client, diet="veg", allergens=[], city="Hyderabad", budget=3000)
    me = client.get("/api/auth/me", headers=auth_headers(tok)).json()
    paneer_343 = _find_paneer_biryani_343(db_session)

    # Step 1: User asks for 10 Paneer Biryanis under ₹3000 -> assistant proposes exact ₹3,601.50
    t0 = datetime.now(timezone.utc) - timedelta(seconds=30)
    conv = _create_conv_messages(
        db_session,
        me["id"],
        [
            ("user", "Order 10 Paneer Biryanis under ₹3000"),
            (
                "assistant",
                "10x Paneer Biryani costs ₹3,601.50 (subtotal ₹3,430.00 + delivery ₹0.00 + tax ₹171.50). "
                "Would you like to increase your budget to ₹3,601.50?",
            ),
            ("user", "Yes, increase my budget to ₹3,601.50"),
        ],
        start=t0,
    )

    # Step 2: With approved budget, adding exact 10x Paneer Biryani succeeds
    added = client.post(
        f"/api/cart/items?conversation_id={conv.id}",
        headers=auth_headers(tok),
        json={"dish_id": paneer_343.id, "quantity": 10},
    )
    assert added.status_code == 200
    assert added.json()["total"] == 3601.5
    assert added.json()["subtotal"] == 3430.0
    assert added.json()["tax"] == 171.5
    assert added.json()["delivery_fee"] == 0.0

    # Step 3: Fresh preview succeeds & flags high-value > ₹2,000
    prev = client.post(
        f"/api/orders/preview?conversation_id={conv.id}",
        headers=auth_headers(tok),
    )
    assert prev.status_code == 200
    prev_data = prev.json()
    assert prev_data["requires_high_value_confirm"] is True
    assert prev_data["total"] == 3601.5
    cid = prev_data["confirmation_id"]

    # Step 4: Attempting to place BEFORE final confirmation after preview MUST fail!
    blocked = client.post(
        f"/api/orders?conversation_id={conv.id}",
        headers=auth_headers(tok),
        json={"confirmation_id": cid, "high_value_confirmed": True},
    )
    assert blocked.status_code == 409
    assert blocked.json()["detail"]["code"] == "BUDGET_APPROVAL_NOT_ORDER_CONFIRMATION"

    # Regenerate fresh preview (since blocked attempt invalidated cid), show summary, and confirm explicitly
    prev2 = client.post(
        f"/api/orders/preview?conversation_id={conv.id}",
        headers=auth_headers(tok),
    ).json()
    cid2 = prev2["confirmation_id"]
    now = datetime.now(timezone.utc)
    db_session.add(
        ConversationMessage(
            conversation_id=conv.id,
            role="assistant",
            content=f"Order preview ready (confirmation ID: {cid2}). Total: ₹3,601.50. Would you like me to confirm and place this high-value order?",
            created_at=now + timedelta(seconds=1),
        )
    )
    db_session.add(
        ConversationMessage(
            conversation_id=conv.id,
            role="user",
            content="Yes, I explicitly confirm placing this high-value order of ₹3,601.50.",
            created_at=now + timedelta(seconds=2),
        )
    )
    db_session.commit()

    # Step 5: Place without high_value_confirmed=True MUST still fail
    no_hv = client.post(
        f"/api/orders?conversation_id={conv.id}",
        headers=auth_headers(tok),
        json={"confirmation_id": cid2, "high_value_confirmed": False},
    )
    assert no_hv.status_code == 400
    assert no_hv.json()["detail"]["code"] == "HIGH_VALUE_CONFIRMATION_REQUIRED"

    # Step 6: Place WITH high_value_confirmed=True succeeds with exact total ₹3,601.50!
    placed = client.post(
        f"/api/orders?conversation_id={conv.id}",
        headers=auth_headers(tok),
        json={"confirmation_id": cid2, "high_value_confirmed": True},
    )
    assert placed.status_code == 201
    order = placed.json()
    assert order["total"] == 3601.5
    assert order["items"][0]["dish_id"] == paneer_343.id
    assert order["items"][0]["quantity"] == 10


def test_7_frontend_resets_checkbox_and_clears_stale_error_contracts():
    repo_root = Path(__file__).resolve().parents[2]
    cart_panel = (repo_root / "frontend" / "src" / "components" / "CartPanel.jsx").read_text(encoding="utf-8")
    app_jsx = (repo_root / "frontend" / "src" / "App.jsx").read_text(encoding="utf-8")

    # High-value checkbox must reset on confirmation ID, cart version, item signature, and payable total.
    assert "activeConfirmationId, cart?.version, itemSignature, payableTotal.toFixed(2)" in cart_panel
    # Placement button must be disabled on blocked, expired, or mismatched preview.
    assert "previewMismatch" in cart_panel
    assert "isExpired" in cart_panel
    # Stale error must clear when a valid new preview arrives in App.jsx.
    assert "setPreview(data.result)" in app_jsx
    assert "setCartError('')" in app_jsx
