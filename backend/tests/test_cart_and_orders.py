"""Tests for cart mutations, confirmation security, duplicate prevention, and order lifecycle."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.models import OrderConfirmation
from tests.conftest import auth_headers, make_eval_token


def test_confirmation_invalidated_when_cart_changes(client):
    tok = make_eval_token(client, diet="veg", allergens=[], city="Bengaluru")
    client.post("/api/cart/items", headers=auth_headers(tok), json={"dish_id": "D0001", "quantity": 1})

    prev1 = client.post("/api/orders/preview", headers=auth_headers(tok)).json()
    cid1 = prev1["confirmation_id"]

    # Mutate cart -> cid1 must be invalidated
    client.patch("/api/cart/items/D0001", headers=auth_headers(tok), json={"quantity": 2})

    fail = client.post("/api/orders", headers=auth_headers(tok), json={"confirmation_id": cid1})
    assert fail.status_code == 409
    assert fail.json()["detail"]["code"] in ("CONFIRMATION_INVALIDATED", "CART_MODIFIED")

    # Fresh preview succeeds
    prev2 = client.post("/api/orders/preview", headers=auth_headers(tok)).json()
    assert prev2["confirmation_id"] != cid1
    ok = client.post("/api/orders", headers=auth_headers(tok), json={"confirmation_id": prev2["confirmation_id"]})
    assert ok.status_code == 201


def test_invalid_expired_and_reused_confirmation_ids(client, db_session):
    tok = make_eval_token(client, diet="veg", allergens=[], city="Bengaluru")
    client.post("/api/cart/items", headers=auth_headers(tok), json={"dish_id": "D0001", "quantity": 1})

    # Non-existent confirmation ID
    missing = client.post("/api/orders", headers=auth_headers(tok), json={"confirmation_id": "cfm_fake"})
    assert missing.status_code == 404

    # Expired confirmation ID
    prev = client.post("/api/orders/preview", headers=auth_headers(tok)).json()
    conf = db_session.get(OrderConfirmation, prev["confirmation_id"])
    conf.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    db_session.commit()

    exp = client.post("/api/orders", headers=auth_headers(tok), json={"confirmation_id": prev["confirmation_id"]})
    assert exp.status_code == 400
    assert exp.json()["detail"]["code"] == "CONFIRMATION_EXPIRED"

    # Reused confirmation ID (duplicate order prevention)
    prev_ok = client.post("/api/orders/preview", headers=auth_headers(tok)).json()
    placed1 = client.post("/api/orders", headers=auth_headers(tok), json={"confirmation_id": prev_ok["confirmation_id"]})
    assert placed1.status_code == 201

    placed2 = client.post("/api/orders", headers=auth_headers(tok), json={"confirmation_id": prev_ok["confirmation_id"]})
    assert placed2.status_code == 409
    assert placed2.json()["detail"]["code"] == "CONFIRMATION_ALREADY_USED"


def test_order_lifecycle_and_cancellation_rules(client):
    tok = make_eval_token(client, diet="veg", allergens=[], city="Bengaluru")
    client.post("/api/cart/items", headers=auth_headers(tok), json={"dish_id": "D0001", "quantity": 1})
    cid = client.post("/api/orders/preview", headers=auth_headers(tok)).json()["confirmation_id"]
    order = client.post("/api/orders", headers=auth_headers(tok), json={"confirmation_id": cid}).json()
    oid = order["order_id"]
    assert order["status"] == "PLACED"

    # Advance through lifecycle
    for expected in ["ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]:
        nxt = client.post(f"/api/orders/{oid}/advance", headers=auth_headers(tok))
        assert nxt.status_code == 200
        assert nxt.json()["status"] == expected

    # Cannot cancel once DELIVERED
    cant = client.post(f"/api/orders/{oid}/cancel", headers=auth_headers(tok), json={"reason": "Too late"})
    assert cant.status_code == 409

    # New order CAN be cancelled in PLACED state
    client.post("/api/cart/items", headers=auth_headers(tok), json={"dish_id": "D0001", "quantity": 1})
    cid2 = client.post("/api/orders/preview", headers=auth_headers(tok)).json()["confirmation_id"]
    order2 = client.post("/api/orders", headers=auth_headers(tok), json={"confirmation_id": cid2}).json()
    cancelled = client.post(
        f"/api/orders/{order2['order_id']}/cancel",
        headers=auth_headers(tok),
        json={"reason": "Changed mind"},
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "CANCELLED"


def test_place_order_never_combines_for_update_with_outer_join(client, db_session):
    """PostgreSQL forbids FOR UPDATE on the nullable side of an OUTER JOIN."""
    from sqlalchemy import event
    from sqlalchemy.dialects import postgresql

    from app.models import User
    from app.services import orders as order_service

    tok = make_eval_token(client, diet="veg", allergens=[], city="Bengaluru")
    client.post("/api/cart/items", headers=auth_headers(tok), json={"dish_id": "D0001", "quantity": 1})
    cid = client.post("/api/orders/preview", headers=auth_headers(tok)).json()["confirmation_id"]
    me = client.get("/api/auth/me", headers=auth_headers(tok)).json()
    user = db_session.get(User, me["id"])

    pg_sqls: list[str] = []

    def _capture_pg_sql(execute_state):
        if execute_state.is_select:
            compiled = str(execute_state.statement.compile(dialect=postgresql.dialect()))
            pg_sqls.append(compiled)

    event.listen(db_session, "do_orm_execute", _capture_pg_sql)
    try:
        placed = order_service.place_order(db_session, user, cid)
    finally:
        event.remove(db_session, "do_orm_execute", _capture_pg_sql)

    assert placed.status == "PLACED"
    for sql in pg_sqls:
        upper = sql.upper()
        assert not ("FOR UPDATE" in upper and "OUTER JOIN" in upper), sql
    assert any("FROM CARTS" in s.upper() and "FOR UPDATE" in s.upper() for s in pg_sqls)
