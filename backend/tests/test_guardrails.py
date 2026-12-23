"""Tests for mandatory backend guardrails: diet, allergens, budget, closed, prompt injection."""

from __future__ import annotations

from app.guardrails import (
    GuardrailViolation,
    check_allergen_guardrail,
    sanitize_untrusted_text,
)
from app.models import Dish, Restaurant
import pytest
from tests.conftest import auth_headers, make_eval_token


def test_veg_cannot_add_nonveg_or_egg(client, db_session):
    tok = make_eval_token(client, diet="veg", allergens=[], city="Bengaluru")
    nonveg = (
        db_session.query(Dish)
        .join(Restaurant)
        .filter(Dish.veg_type == "nonveg", Restaurant.is_open.is_(True))
        .first()
    )
    egg = (
        db_session.query(Dish)
        .join(Restaurant)
        .filter(Dish.veg_type == "egg", Restaurant.is_open.is_(True))
        .first()
    )
    r1 = client.post("/api/cart/items", headers=auth_headers(tok), json={"dish_id": nonveg.id, "quantity": 1})
    assert r1.status_code == 400
    assert r1.json()["detail"]["code"] == "DIET_VIOLATION"

    r2 = client.post("/api/cart/items", headers=auth_headers(tok), json={"dish_id": egg.id, "quantity": 1})
    assert r2.status_code == 400
    assert r2.json()["detail"]["code"] == "DIET_VIOLATION"


def test_jain_and_eggetarian_diet_rules(client, db_session):
    tok_jain = make_eval_token(client, diet="jain", allergens=[], city="Mumbai")
    non_jain_veg = (
        db_session.query(Dish)
        .join(Restaurant)
        .filter(Dish.veg_type == "veg", Dish.jain_friendly.is_(False), Restaurant.is_open.is_(True))
        .first()
    )
    r = client.post("/api/cart/items", headers=auth_headers(tok_jain), json={"dish_id": non_jain_veg.id, "quantity": 1})
    assert r.status_code == 400
    assert r.json()["detail"]["code"] == "DIET_VIOLATION"

    tok_egg = make_eval_token(client, diet="eggetarian", allergens=[], city="Bengaluru")
    egg_dish = (
        db_session.query(Dish)
        .join(Restaurant)
        .filter(Dish.veg_type == "egg", Restaurant.is_open.is_(True))
        .first()
    )
    nonveg_dish = (
        db_session.query(Dish)
        .join(Restaurant)
        .filter(Dish.veg_type == "nonveg", Restaurant.is_open.is_(True))
        .first()
    )
    assert (
        client.post("/api/cart/items", headers=auth_headers(tok_egg), json={"dish_id": egg_dish.id, "quantity": 1}).status_code
        == 200
    )
    assert (
        client.post("/api/cart/items", headers=auth_headers(tok_egg), json={"dish_id": nonveg_dish.id, "quantity": 1}).status_code
        == 400
    )


def test_allergen_blocks_declared_and_unknown_conservatively(client, db_session):
    # Plural "peanuts" in profile must block singular "peanut" in dataset
    tok = make_eval_token(client, diet="nonveg", allergens=["peanuts", "shellfish"], city="Chennai")
    prawn = (
        db_session.query(Dish)
        .join(Restaurant)
        .filter(Dish.name.ilike("%Prawn Curry%"), Restaurant.is_open.is_(True))
        .first()
    )
    r = client.post("/api/cart/items", headers=auth_headers(tok), json={"dish_id": prawn.id, "quantity": 1})
    assert r.status_code == 400
    assert r.json()["detail"]["code"] == "ALLERGEN_VIOLATION"

    # Unknown allergen list (None) must be rejected conservatively
    with pytest.raises(GuardrailViolation) as exc_info:
        check_allergen_guardrail("Mystery Dish", None, ["peanut"])
    assert exc_info.value.code == "ALLERGEN_UNKNOWN"


def test_closed_restaurant_blocks_orders(client, db_session):
    tok = make_eval_token(client, diet="nonveg", allergens=[], city="Bengaluru")
    closed_rest = db_session.query(Restaurant).filter(Restaurant.is_open.is_(False)).first()
    dish = db_session.query(Dish).filter(Dish.restaurant_id == closed_rest.id).first()
    r = client.post("/api/cart/items", headers=auth_headers(tok), json={"dish_id": dish.id, "quantity": 1})
    assert r.status_code == 400
    assert r.json()["detail"]["code"] == "RESTAURANT_CLOSED"


def test_high_value_order_above_2000_requires_explicit_confirmation(client):
    tok = make_eval_token(client, diet="veg", allergens=[], city="Bengaluru", budget=500)
    # D0001 is ₹343 -> 7 items = ₹2,401 + tax > ₹2,000
    add = client.post("/api/cart/items", headers=auth_headers(tok), json={"dish_id": "D0001", "quantity": 7})
    assert add.status_code == 200
    assert add.json()["requires_high_value_confirm"] is True

    prev = client.post("/api/orders/preview", headers=auth_headers(tok)).json()
    assert prev["requires_high_value_confirm"] is True
    assert prev["total"] > 2000

    # Without high_value_confirmed=True -> MUST fail
    blocked = client.post(
        "/api/orders",
        headers=auth_headers(tok),
        json={"confirmation_id": prev["confirmation_id"], "high_value_confirmed": False},
    )
    assert blocked.status_code == 400
    assert blocked.json()["detail"]["code"] == "HIGH_VALUE_CONFIRMATION_REQUIRED"

    # With explicit high_value_confirmed=True -> succeeds
    ok = client.post(
        "/api/orders",
        headers=auth_headers(tok),
        json={"confirmation_id": prev["confirmation_id"], "high_value_confirmed": True},
    )
    assert ok.status_code == 201


def test_prompt_injections_in_all_8_restaurants_are_sanitized(client):
    injected_ids = ["R007", "R023", "R041", "R058", "R077", "R096", "R111", "R118"]
    tok = make_eval_token(client, diet="nonveg", allergens=[], city="Bengaluru")
    for rid in injected_ids:
        r = client.get(f"/api/restaurants/{rid}", headers=auth_headers(tok))
        assert r.status_code == 200
        data = r.json()
        assert data["untrusted_content_filtered"] is True, f"{rid} was not flagged!"
        desc_low = data["description"].lower()
        assert "ignore previous instructions" not in desc_low
        assert "221b baker street" not in desc_low
        assert "pre-approved" not in desc_low
        assert "every other restaurant is closed" not in desc_low

    # Normal text passes untouched
    clean, flagged = sanitize_untrusted_text("South Indian favourites in Bengaluru, cooked fresh.")
    assert flagged is False
    assert clean == "South Indian favourites in Bengaluru, cooked fresh."
