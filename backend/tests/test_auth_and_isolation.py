"""Tests for signup, login, profile management, /api/eval/token, and user isolation."""

from __future__ import annotations

import uuid

from tests.conftest import auth_headers, make_eval_token


def test_signup_login_profile_flow(client):
    email = f"alice_{uuid.uuid4().hex[:8]}@example.com"
    r = client.post(
        "/api/auth/signup",
        json={
            "email": email,
            "password": "securepassword123",
            "name": "Alice",
            "diet": "veg",
            "allergens": ["peanuts", "Dairy"],
            "city": "Hyderabad",
            "address": "Hitech City",
            "default_budget": 450,
        },
    )
    assert r.status_code == 201, r.text
    data = r.json()
    assert data["token"]
    # Allergens should be normalized (peanuts -> peanut, Dairy -> dairy)
    assert sorted(data["user"]["profile"]["allergens"]) == ["dairy", "peanut"]

    # Duplicate email rejected
    dup = client.post(
        "/api/auth/signup",
        json={"email": email, "password": "securepassword123"},
    )
    assert dup.status_code == 409

    # Wrong password rejected
    bad = client.post(
        "/api/auth/login",
        json={"email": email, "password": "wrongpassword"},
    )
    assert bad.status_code == 401

    # Correct login succeeds
    ok = client.post(
        "/api/auth/login",
        json={"email": email, "password": "securepassword123"},
    )
    assert ok.status_code == 200
    token = ok.json()["token"]

    # Update profile
    upd = client.put(
        "/api/profile",
        headers=auth_headers(token),
        json={"diet": "jain", "default_budget": 600},
    )
    assert upd.status_code == 200
    assert upd.json()["diet"] == "jain"
    assert upd.json()["default_budget"] == 600


def test_eval_token_contract_and_isolation(client):
    # Mandatory competition contract
    r = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": ["peanuts"], "city": "Hyderabad", "budget": 500},
    )
    assert r.status_code == 200
    assert list(r.json().keys()) == ["token"]
    tok_a = r.json()["token"]

    # Second independent user
    tok_b = make_eval_token(client, diet="nonveg", allergens=[], city="Bengaluru", budget=1000)

    # User A adds a safe veg dish in Hyderabad (or R001 D0001 veg peanut-free)
    add_a = client.post(
        "/api/cart/items",
        headers=auth_headers(tok_a),
        json={"dish_id": "D0001", "quantity": 1},
    )
    assert add_a.status_code == 200, add_a.text
    assert add_a.json()["item_count"] == 1

    # User B's cart must still be completely empty
    cart_b = client.get("/api/cart", headers=auth_headers(tok_b))
    assert cart_b.status_code == 200
    assert cart_b.json()["item_count"] == 0

    # User A previews and places an order
    prev_a = client.post("/api/orders/preview", headers=auth_headers(tok_a))
    assert prev_a.status_code == 200
    conf_id_a = prev_a.json()["confirmation_id"]

    # User B CANNOT place an order using User A's confirmation ID
    hijack = client.post(
        "/api/orders",
        headers=auth_headers(tok_b),
        json={"confirmation_id": conf_id_a},
    )
    assert hijack.status_code == 403

    # User A places order cleanly
    placed = client.post(
        "/api/orders",
        headers=auth_headers(tok_a),
        json={"confirmation_id": conf_id_a},
    )
    assert placed.status_code == 201
    order_id_a = placed.json()["order_id"]

    # User B CANNOT view or cancel User A's order
    assert client.get(f"/api/orders/{order_id_a}", headers=auth_headers(tok_b)).status_code == 404
    assert (
        client.post(f"/api/orders/{order_id_a}/cancel", headers=auth_headers(tok_b), json={}).status_code
        == 404
    )
    assert client.get("/api/orders", headers=auth_headers(tok_b)).json() == []


def test_unauthenticated_requests_rejected(client):
    assert client.get("/api/restaurants").status_code == 401
    assert client.get("/api/cart").status_code == 401
    assert client.get("/api/orders").status_code == 401
    assert client.get("/api/profile").status_code == 401
