"""REST endpoints for authenticated user cart management."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.database import get_db
from app.guardrails import GuardrailViolation
from app.models import User
from app.schemas import CartAddRequest, CartOut, CartUpdateRequest
from app.services import cart as cart_service

router = APIRouter(prefix="/api/cart", tags=["cart"])


def _handle_cart_error(exc: Exception) -> HTTPException:
    if isinstance(exc, GuardrailViolation):
        return HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"code": exc.code, "message": exc.message},
        )
    if isinstance(exc, cart_service.CartError):
        code = status.HTTP_404_NOT_FOUND if "NOT_FOUND" in exc.code or "NOT_IN_CART" in exc.code else status.HTTP_409_CONFLICT
        return HTTPException(
            status_code=code,
            detail={"code": exc.code, "message": exc.message},
        )
    raise exc


@router.get("", response_model=CartOut)
def view_cart(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    conversation_id: str | None = Query(default=None),
) -> CartOut:
    return cart_service.serialize_cart(db, current_user, conversation_id=conversation_id)


@router.post("", response_model=CartOut)
def create_or_get_cart(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    conversation_id: str | None = Query(default=None),
) -> CartOut:
    c = cart_service.get_or_create_cart(db, current_user)
    return cart_service.serialize_cart(db, current_user, c, conversation_id=conversation_id)


@router.post("/items", response_model=CartOut)
def add_item(
    payload: CartAddRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    conversation_id: str | None = Query(default=None),
) -> CartOut:
    try:
        return cart_service.add_to_cart(
            db, current_user, payload.dish_id, payload.quantity, conversation_id=conversation_id
        )
    except (GuardrailViolation, cart_service.CartError) as exc:
        raise _handle_cart_error(exc) from exc


@router.patch("/items/{dish_id}", response_model=CartOut)
def update_item(
    dish_id: str,
    payload: CartUpdateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    conversation_id: str | None = Query(default=None),
) -> CartOut:
    try:
        return cart_service.update_cart_item(
            db, current_user, dish_id, payload.quantity, conversation_id=conversation_id
        )
    except (GuardrailViolation, cart_service.CartError) as exc:
        raise _handle_cart_error(exc) from exc


@router.delete("/items/{dish_id}", response_model=CartOut)
def remove_item(
    dish_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    conversation_id: str | None = Query(default=None),
) -> CartOut:
    try:
        return cart_service.remove_cart_item(
            db, current_user, dish_id, conversation_id=conversation_id
        )
    except (GuardrailViolation, cart_service.CartError) as exc:
        raise _handle_cart_error(exc) from exc


@router.delete("", response_model=CartOut)
def clear_user_cart(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    conversation_id: str | None = Query(default=None),
) -> CartOut:
    return cart_service.clear_cart(db, current_user, conversation_id=conversation_id)
