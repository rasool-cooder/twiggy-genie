"""Cart management service with mandatory guardrails and confirmation invalidation."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy.orm import Session, joinedload

from app.config import get_settings
from app.guardrails import (
    GuardrailViolation,
    check_allergen_guardrail,
    check_budget_guardrail,
    check_diet_guardrail,
    check_restaurant_open,
    requires_high_value_confirmation,
)
from app.models import Cart, CartItem, Dish, OrderConfirmation, Restaurant, User
from app.schemas import CartItemOut, CartOut
from app.services.geo import calculate_delivery_eta_minutes, haversine_km, resolve_user_coords


class CartError(ValueError):
    """Domain error for missing dishes/items or multi-restaurant conflicts."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def get_or_create_cart(db: Session, user: User) -> Cart:
    cart = (
        db.query(Cart)
        .options(
            joinedload(Cart.items).joinedload(CartItem.dish),
            joinedload(Cart.restaurant),
        )
        .filter(Cart.user_id == user.id)
        .first()
    )
    if cart is None:
        cart = Cart(user_id=user.id, version=0)
        db.add(cart)
        db.commit()
        db.refresh(cart)
    return cart


def invalidate_cart_confirmations(db: Session, cart_id: str) -> None:
    """Invalidate all unused confirmations whenever cart contents change."""
    db.query(OrderConfirmation).filter(
        OrderConfirmation.cart_id == cart_id,
        OrderConfirmation.used_at.is_(None),
        OrderConfirmation.is_invalidated.is_(False),
    ).update({"is_invalidated": True}, synchronize_session=False)


def compute_totals(subtotal: float) -> tuple[float, float, float]:
    """Return (delivery_fee, tax, total) rounded to 2 decimals."""
    settings = get_settings()
    if subtotal <= 0:
        return 0.0, 0.0, 0.0
    delivery_fee = (
        0.0
        if subtotal >= settings.free_delivery_threshold_inr
        else float(settings.delivery_fee_inr)
    )
    tax = round(subtotal * float(settings.tax_rate), 2)
    total = round(subtotal + delivery_fee + tax, 2)
    return round(delivery_fee, 2), tax, total


def serialize_cart(db: Session, user: User, cart: Cart | None = None) -> CartOut:
    cart = cart or get_or_create_cart(db, user)
    # Force reload of items & restaurant (expire_on_commit=False would otherwise serve cached items)
    cart = (
        db.query(Cart)
        .populate_existing()
        .options(
            joinedload(Cart.items).joinedload(CartItem.dish),
            joinedload(Cart.restaurant),
        )
        .filter(Cart.id == cart.id)
        .first()
    )
    assert cart is not None

    items_out: list[CartItemOut] = []
    subtotal = 0.0
    item_count = 0
    max_prep = 0

    for ci in cart.items:
        dish = ci.dish
        line_total = round(float(dish.price) * ci.quantity, 2)
        subtotal += line_total
        item_count += ci.quantity
        max_prep = max(max_prep, int(dish.prep_minutes))
        items_out.append(
            CartItemOut(
                dish_id=dish.id,
                dish_name=dish.name,
                veg_type=dish.veg_type,
                jain_friendly=dish.jain_friendly,
                spice_level=dish.spice_level,
                allergens=dish.allergens,
                unit_price=round(float(dish.price), 2),
                quantity=ci.quantity,
                line_total=line_total,
                prep_minutes=dish.prep_minutes,
            )
        )

    subtotal = round(subtotal, 2)
    delivery_fee, tax, total = compute_totals(subtotal)

    dist_km: float | None = None
    eta_minutes: int | None = None
    rest_name: str | None = None
    rest_is_open: bool | None = None
    if cart.restaurant is not None and items_out:
        profile = user.profile
        user_lat, user_lng = resolve_user_coords(
            profile.city if profile else cart.restaurant.city,
            profile.lat if profile else None,
            profile.lng if profile else None,
        )
        dist_km = haversine_km(user_lat, user_lng, cart.restaurant.lat, cart.restaurant.lng)
        eta_minutes = calculate_delivery_eta_minutes(max_prep, dist_km)
        rest_name = cart.restaurant.name
        rest_is_open = cart.restaurant.is_open

    now = datetime.now(timezone.utc)
    active_conf = (
        db.query(OrderConfirmation)
        .filter(
            OrderConfirmation.cart_id == cart.id,
            OrderConfirmation.user_id == user.id,
            OrderConfirmation.cart_version == cart.version,
            OrderConfirmation.used_at.is_(None),
            OrderConfirmation.is_invalidated.is_(False),
        )
        .order_by(OrderConfirmation.created_at.desc())
        .first()
    )
    active_conf_id = None
    active_conf_exp = None
    if active_conf is not None:
        exp = ensure_utc(active_conf.expires_at)
        if exp is not None and exp > now:
            active_conf_id = active_conf.id
            active_conf_exp = exp

    return CartOut(
        cart_id=cart.id,
        restaurant_id=cart.restaurant_id if items_out else None,
        restaurant_name=rest_name,
        restaurant_is_open=rest_is_open,
        version=cart.version,
        items=items_out,
        item_count=item_count,
        subtotal=subtotal,
        delivery_fee=delivery_fee,
        tax=tax,
        total=total,
        distance_km=dist_km,
        estimated_eta_minutes=eta_minutes,
        requires_high_value_confirm=requires_high_value_confirmation(total),
        active_confirmation_id=active_conf_id,
        active_confirmation_expires_at=active_conf_exp,
    )


def add_to_cart(
    db: Session,
    user: User,
    dish_id: str,
    quantity: int = 1,
    *,
    max_total_inr: float | None = None,
) -> CartOut:
    """Validate guardrails (including optional explicit budget cap) and add a dish to the cart."""
    if quantity < 1 or quantity > 50:
        raise CartError("INVALID_QUANTITY", "Quantity must be between 1 and 50.")

    dish = (
        db.query(Dish)
        .options(joinedload(Dish.restaurant))
        .filter(Dish.id == dish_id.strip().upper())
        .first()
    )
    if dish is None:
        raise CartError("DISH_NOT_FOUND", f"Dish '{dish_id}' not found.")

    restaurant: Restaurant = dish.restaurant
    # Mandatory guardrails enforced strictly in backend code
    check_restaurant_open(restaurant.name, restaurant.is_open)

    profile = user.profile
    user_diet = profile.diet if profile else "veg"
    user_allergens = profile.allergens if profile else []

    check_diet_guardrail(dish.name, dish.veg_type, dish.jain_friendly, user_diet)
    check_allergen_guardrail(dish.name, dish.allergens, user_allergens)

    cart = get_or_create_cart(db, user)
    if cart.items and cart.restaurant_id and cart.restaurant_id != restaurant.id:
        existing_rest = db.get(Restaurant, cart.restaurant_id)
        existing_name = existing_rest.name if existing_rest else cart.restaurant_id
        raise CartError(
            "DIFFERENT_RESTAURANT",
            f"Your cart currently has items from '{existing_name}' ({cart.restaurant_id}). "
            f"Clear the cart before adding items from '{restaurant.name}' ({restaurant.id}).",
        )

    existing_item = (
        db.query(CartItem)
        .filter(CartItem.cart_id == cart.id, CartItem.dish_id == dish.id)
        .first()
    )
    new_qty = quantity if existing_item is None else min(50, existing_item.quantity + quantity)

    # Calculate complete payable total (existing items + new qty + delivery + tax) BEFORE mutating cart.
    if max_total_inr is not None:
        projected_subtotal = 0.0
        for ci in cart.items:
            if ci.dish_id == dish.id:
                continue
            projected_subtotal += round(float(ci.dish.price) * ci.quantity, 2)
        projected_subtotal = round(projected_subtotal + round(float(dish.price) * new_qty, 2), 2)
        proj_fee, proj_tax, proj_total = compute_totals(projected_subtotal)
        check_budget_guardrail(
            proj_total,
            max_total_inr,
            subtotal=projected_subtotal,
            delivery_fee=proj_fee,
            tax=proj_tax,
            context_label=f"cart with {new_qty}x '{dish.name}'",
        )

    cart.restaurant_id = restaurant.id
    if existing_item is None:
        db.add(CartItem(cart_id=cart.id, dish_id=dish.id, quantity=new_qty))
    else:
        existing_item.quantity = new_qty

    cart.version += 1
    invalidate_cart_confirmations(db, cart.id)
    db.commit()
    return serialize_cart(db, user, cart)


def update_cart_item(
    db: Session,
    user: User,
    dish_id: str,
    quantity: int,
    *,
    max_total_inr: float | None = None,
) -> CartOut:
    """Update quantity of a dish in cart (quantity=0 removes it)."""
    cart = get_or_create_cart(db, user)
    norm_id = dish_id.strip().upper()
    existing_item = (
        db.query(CartItem)
        .options(joinedload(CartItem.dish).joinedload(Dish.restaurant))
        .filter(CartItem.cart_id == cart.id, CartItem.dish_id == norm_id)
        .first()
    )
    if existing_item is None:
        raise CartError("ITEM_NOT_IN_CART", f"Dish '{dish_id}' is not in your cart.")

    if quantity <= 0:
        db.delete(existing_item)
        db.flush()
        remaining = db.query(CartItem).filter(CartItem.cart_id == cart.id).count()
        if remaining == 0:
            cart.restaurant_id = None
    else:
        if quantity > 50:
            raise CartError("INVALID_QUANTITY", "Quantity must be between 0 and 50.")
        dish = existing_item.dish
        check_restaurant_open(dish.restaurant.name, dish.restaurant.is_open)
        profile = user.profile
        check_diet_guardrail(dish.name, dish.veg_type, dish.jain_friendly, profile.diet if profile else "veg")
        check_allergen_guardrail(dish.name, dish.allergens, profile.allergens if profile else [])

        if max_total_inr is not None:
            projected_subtotal = 0.0
            for ci in cart.items:
                if ci.dish_id == dish.id:
                    continue
                projected_subtotal += round(float(ci.dish.price) * ci.quantity, 2)
            projected_subtotal = round(projected_subtotal + round(float(dish.price) * quantity, 2), 2)
            proj_fee, proj_tax, proj_total = compute_totals(projected_subtotal)
            check_budget_guardrail(
                proj_total,
                max_total_inr,
                subtotal=projected_subtotal,
                delivery_fee=proj_fee,
                tax=proj_tax,
                context_label=f"cart with {quantity}x '{dish.name}'",
            )

        existing_item.quantity = quantity

    cart.version += 1
    invalidate_cart_confirmations(db, cart.id)
    db.commit()
    return serialize_cart(db, user, cart)


def remove_cart_item(db: Session, user: User, dish_id: str) -> CartOut:
    return update_cart_item(db, user, dish_id, quantity=0)


def clear_cart(db: Session, user: User) -> CartOut:
    cart = get_or_create_cart(db, user)
    db.query(CartItem).filter(CartItem.cart_id == cart.id).delete(synchronize_session=False)
    cart.restaurant_id = None
    cart.version += 1
    invalidate_cart_confirmations(db, cart.id)
    db.commit()
    return serialize_cart(db, user, cart)
