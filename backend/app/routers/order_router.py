"""REST endpoints for order preview, atomic placement, tracking (with SSE), and cancellation."""

from __future__ import annotations

import asyncio
import json
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.auth import get_current_user, get_user_from_token
from app.database import SessionLocal, get_db
from app.guardrails import GuardrailViolation
from app.models import User
from app.schemas import CancelOrderRequest, OrderOut, OrderPreviewOutput, PlaceOrderRequest
from app.services import orders as order_service

router = APIRouter(prefix="/api/orders", tags=["orders"])


def _handle_order_error(exc: Exception) -> HTTPException:
    if isinstance(exc, GuardrailViolation):
        return HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"code": exc.code, "message": exc.message},
        )
    if isinstance(exc, order_service.OrderError):
        if exc.code in ("ORDER_NOT_FOUND", "CONFIRMATION_NOT_FOUND"):
            http_status = status.HTTP_404_NOT_FOUND
        elif exc.code == "CONFIRMATION_FORBIDDEN":
            http_status = status.HTTP_403_FORBIDDEN
        elif exc.code in (
            "CONFIRMATION_ALREADY_USED",
            "CONFIRMATION_INVALIDATED",
            "BUDGET_APPROVAL_NOT_ORDER_CONFIRMATION",
            "STALE_CONFIRMATION_INTENT_CHANGED",
            "STALE_CONFIRMATION_BUDGET_CHANGED",
            "STALE_CONFIRMATION_RESTRICTIONS_CHANGED",
            "ORDER_INTENT_MISMATCH",
            "AMBIGUOUS_CONVERSATION_STATE",
            "DUPLICATE_ORDER",
            "CART_MODIFIED",
            "TOTAL_MISMATCH",
            "ORDER_NOT_CANCELLABLE",
            "ORDER_ALREADY_CANCELLED",
        ):
            http_status = status.HTTP_409_CONFLICT
        else:
            http_status = status.HTTP_400_BAD_REQUEST
        return HTTPException(
            status_code=http_status,
            detail={"code": exc.code, "message": exc.message},
        )
    raise exc


@router.post("/preview", response_model=OrderPreviewOutput)
def preview_order_endpoint(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    conversation_id: str | None = Query(default=None),
) -> OrderPreviewOutput:
    try:
        return order_service.preview_order(db, current_user, conversation_id=conversation_id)
    except (GuardrailViolation, order_service.OrderError) as exc:
        raise _handle_order_error(exc) from exc


@router.post("", response_model=OrderOut, status_code=status.HTTP_201_CREATED)
def place_order_endpoint(
    payload: PlaceOrderRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    conversation_id: str | None = Query(default=None),
) -> OrderOut:
    try:
        return order_service.place_order(
            db,
            current_user,
            payload.confirmation_id,
            high_value_confirmed=payload.high_value_confirmed,
            conversation_id=conversation_id,
        )
    except (GuardrailViolation, order_service.OrderError) as exc:
        raise _handle_order_error(exc) from exc


@router.get("", response_model=list[OrderOut])
def list_orders(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> list[OrderOut]:
    return order_service.list_user_orders(db, current_user)


@router.get("/{order_id}", response_model=OrderOut)
def get_order(
    order_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> OrderOut:
    try:
        return order_service.serialize_order(db, current_user, order_id)
    except order_service.OrderError as exc:
        raise _handle_order_error(exc) from exc


@router.post("/{order_id}/cancel", response_model=OrderOut)
def cancel_order_endpoint(
    order_id: str,
    payload: CancelOrderRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> OrderOut:
    try:
        return order_service.cancel_order(db, current_user, order_id, payload.reason)
    except order_service.OrderError as exc:
        raise _handle_order_error(exc) from exc


@router.post("/{order_id}/advance", response_model=OrderOut)
def advance_order_endpoint(
    order_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> OrderOut:
    try:
        return order_service.advance_order_manual(db, current_user, order_id)
    except order_service.OrderError as exc:
        raise _handle_order_error(exc) from exc


@router.get("/{order_id}/stream")
async def stream_order_status(
    order_id: str,
    token: str | None = Query(default=None, description="Bearer JWT for EventSource clients"),
):
    """SSE stream pushing live order status updates until DELIVERED or CANCELLED."""
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing token query parameter for SSE stream.",
        )

    with SessionLocal() as db:
        user = get_user_from_token(token, db)
        user_id = user.id
        # Verify ownership immediately before starting stream
        try:
            order_service.serialize_order(db, user, order_id)
        except order_service.OrderError as exc:
            raise _handle_order_error(exc) from exc

    async def event_generator():
        last_status = None
        for _ in range(120):
            with SessionLocal() as db:
                u = db.get(User, user_id)
                if u is None:
                    break
                try:
                    data = order_service.serialize_order(db, u, order_id)
                except order_service.OrderError:
                    break
            if data.status != last_status:
                last_status = data.status
                yield f"event: status\ndata: {json.dumps(data.model_dump(mode='json'))}\n\n"
            if data.status in ("DELIVERED", "CANCELLED"):
                break
            await asyncio.sleep(3)

    return StreamingResponse(event_generator(), media_type="text/event-stream")
