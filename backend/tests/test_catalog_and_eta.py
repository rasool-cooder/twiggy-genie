"""Tests for restaurant search filters, menu retrieval, and ETA calculation."""

from __future__ import annotations

from app.services.geo import calculate_delivery_eta_minutes, haversine_km
from tests.conftest import auth_headers, make_eval_token


def test_eta_uses_prep_plus_distance_travel():
    short_dist = haversine_km(12.9716, 77.5946, 12.9800, 77.6000)
    long_dist = haversine_km(12.9716, 77.5946, 13.0800, 77.6800)
    assert long_dist > short_dist
    eta_short = calculate_delivery_eta_minutes(15, short_dist)
    eta_long = calculate_delivery_eta_minutes(15, long_dist)
    assert eta_short >= 20
    assert eta_long > eta_short


def test_search_filters_and_menu_safety_annotations(client):
    token = make_eval_token(client, diet="veg", allergens=["peanut"], city="Bengaluru", budget=500)

    # Search spicy veg dishes under ₹350, no peanuts, open only
    r = client.get(
        "/api/restaurants",
        headers=auth_headers(token),
        params={
            "city": "Bengaluru",
            "max_price": 350,
            "min_spice": 3,
            "open_only": True,
        },
    )
    assert r.status_code == 200
    data = r.json()
    assert data["total_found"] > 0
    for rest in data["restaurants"]:
        assert rest["city"] == "Bengaluru"
        assert rest["is_open"] is True
        assert rest["estimated_eta_minutes"] > 0
        assert rest["matching_dish_count"] >= 1

    # Menu of R001 preserves exact IDs and annotates unsafe non-veg dish D0002
    menu_resp = client.get("/api/restaurants/R001/menu", headers=auth_headers(token))
    assert menu_resp.status_code == 200
    menu = menu_resp.json()
    assert menu["restaurant"]["id"] == "R001"
    assert menu["total_dishes"] == 25
    by_id = {d["id"]: d for d in menu["dishes"]}
    assert by_id["D0001"]["safe_for_user"] is True
    assert by_id["D0002"]["safe_for_user"] is False  # Chettinad Chicken (nonveg)
    assert "veg" in by_id["D0002"]["safety_reason"]


def test_jain_search_only_returns_jain_friendly(client):
    token = make_eval_token(client, diet="jain", allergens=[], city="Mumbai", budget=600)
    r = client.get(
        "/api/restaurants",
        headers=auth_headers(token),
        params={"city": "Mumbai", "jain_only": True, "open_only": True},
    )
    assert r.status_code == 200
    data = r.json()
    assert data["total_found"] > 0

    first_id = data["restaurants"][0]["id"]
    menu = client.get(
        f"/api/restaurants/{first_id}/menu",
        headers=auth_headers(token),
        params={"safe_only": True},
    ).json()
    assert len(menu["dishes"]) > 0
    for dish in menu["dishes"]:
        assert dish["veg_type"] == "veg"
        assert dish["jain_friendly"] is True
