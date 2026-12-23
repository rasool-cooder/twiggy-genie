"""REST endpoints for restaurant search, details, and menus."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.database import get_db
from app.guardrails import GuardrailViolation
from app.models import User
from app.schemas import MenuOutput, RestaurantSummary, SearchRestaurantsOutput
from app.services import catalog

router = APIRouter(prefix="/api/restaurants", tags=["catalog"])


@router.get("", response_model=SearchRestaurantsOutput)
def list_restaurants(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    query: str | None = Query(default=None),
    city: str | None = Query(default=None),
    cuisine: str | None = Query(default=None),
    diet: str | None = Query(default=None),
    jain_only: bool = Query(default=False),
    max_price: float | None = Query(default=None, ge=0),
    min_rating: float | None = Query(default=None, ge=0, le=5),
    min_spice: int | None = Query(default=None, ge=0, le=5),
    max_spice: int | None = Query(default=None, ge=0, le=5),
    exclude_allergens: str | None = Query(
        default=None, description="Comma-separated allergens to exclude"
    ),
    max_eta_minutes: int | None = Query(default=None, ge=1),
    open_only: bool = Query(default=False),
    limit: int = Query(default=20, ge=1, le=50),
) -> SearchRestaurantsOutput:
    allergens_list = (
        [a.strip() for a in exclude_allergens.split(",") if a.strip()]
        if exclude_allergens
        else None
    )
    try:
        return catalog.search_restaurants(
            db,
            current_user,
            query=query,
            city=city,
            cuisine=cuisine,
            diet=diet,
            jain_only=jain_only,
            max_price=max_price,
            min_rating=min_rating,
            min_spice=min_spice,
            max_spice=max_spice,
            exclude_allergens=allergens_list,
            max_eta_minutes=max_eta_minutes,
            open_only=open_only,
            limit=limit,
        )
    except GuardrailViolation as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=exc.message) from exc


@router.get("/{restaurant_id}", response_model=RestaurantSummary)
def get_restaurant(
    restaurant_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> RestaurantSummary:
    rest = catalog.get_restaurant_detail(db, current_user, restaurant_id)
    if rest is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Restaurant '{restaurant_id}' not found.",
        )
    return rest


@router.get("/{restaurant_id}/menu", response_model=MenuOutput)
def get_restaurant_menu(
    restaurant_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    query: str | None = Query(default=None),
    veg_type: str | None = Query(default=None),
    jain_only: bool = Query(default=False),
    safe_only: bool = Query(default=False),
    max_price: float | None = Query(default=None, ge=0),
    min_spice: int | None = Query(default=None, ge=0, le=5),
    max_spice: int | None = Query(default=None, ge=0, le=5),
    max_eta_minutes: int | None = Query(default=None, ge=1),
) -> MenuOutput:
    menu = catalog.get_menu(
        db,
        current_user,
        restaurant_id,
        query=query,
        veg_type=veg_type,
        jain_only=jain_only,
        safe_only=safe_only,
        max_price=max_price,
        min_spice=min_spice,
        max_spice=max_spice,
        max_eta_minutes=max_eta_minutes,
    )
    if menu is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Restaurant '{restaurant_id}' not found.",
        )
    return menu
