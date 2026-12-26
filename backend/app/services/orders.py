"""Order confirmation, atomic placement, lifecycle simulation, and cancellation."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.config import get_settings
from app.guardrails import (
    ConversationConstraintState,
    GuardrailViolation,
    check_allergen_guardrail,
    check_budget_guardrail,
    check_diet_guardrail,
    check_restaurant_open,
    dish_matches_intent,
    requires_high_value_confirmation,
)
from app.models import (
    Cart,
    CartItem,
    Order,
    OrderConfirmation,
    OrderItem,
    Restaurant,
    User,
)
from app.schemas import OrderItemOut, OrderOut, OrderPreviewOutput
from app.services.cart import (
    compute_totals,
    ensure_utc,
    get_active_session_constraints,
    get_or_create_cart,
    invalidate_cart_confirmations,
)
from app.services.geo import calculate_delivery_eta_minutes, haversine_km, resolve_user_coords

LIFECYCLE_STAGES = [
    "PLACED",
    "ACCEPTED",
    "PREPARING",
    "OUT_FOR_DELIVERY",
    "DELIVERED",
]
CANCELLABLE_STAGES = {"PLACED", "ACCEPTED", "PREPARING"}


class OrderError(ValueError):
    """Domain error for order confirmation, placement, or lifecycle operations."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def compute_cart_hash(cart_items: list[CartItem]) -> str:
    """Deterministic SHA-256 fingerprint of cart items and unit prices."""
    payload = sorted(
        [
            {
                "dish_id": ci.dish_id,
                "quantity": int(ci.quantity),
                "unit_price": round(float(ci.dish.price), 2),
            }
            for ci in cart_items
        ],
        key=lambda x: x["dish_id"],
    )
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _validate_cart_items_and_compute(
    db: Session,
    user: User,
    cart: Cart,
    *,
    constraints: ConversationConstraintState | None = None,
) -> tuple[Restaurant, list[CartItem], float, float, float, float, float, int]:
    """Validate open restaurant + strictest diet + allergens on every cart item and price it."""
    if not cart.items or not cart.restaurant_id:
        raise OrderError("EMPTY_CART", "Your cart is empty. Add items before previewing or placing an order.")

    restaurant = db.get(Restaurant, cart.restaurant_id)
    if restaurant is None:
        raise OrderError("RESTAURANT_NOT_FOUND", "Restaurant in cart no longer exists.")

    check_restaurant_open(restaurant.name, restaurant.is_open)

    profile = user.profile
    if constraints is not None:
        user_diet = constraints.effective_diet
        user_allergens = constraints.effective_allergens
    else:
        user_diet = profile.diet if profile else "veg"
        user_allergens = profile.allergens if profile else []

    subtotal = 0.0
    max_prep = 0
    for ci in cart.items:
        dish = ci.dish
        check_diet_guardrail(dish.name, dish.veg_type, dish.jain_friendly, user_diet)
        check_allergen_guardrail(dish.name, dish.allergens, user_allergens)
        subtotal += round(float(dish.price) * ci.quantity, 2)
        max_prep = max(max_prep, int(dish.prep_minutes))

    subtotal = round(subtotal, 2)
    delivery_fee, tax, total = compute_totals(subtotal)

    user_lat, user_lng = resolve_user_coords(
        profile.city if profile else restaurant.city,
        profile.lat if profile else None,
        profile.lng if profile else None,
    )
    dist_km = haversine_km(user_lat, user_lng, restaurant.lat, restaurant.lng)
    eta_minutes = calculate_delivery_eta_minutes(max_prep, dist_km)
    return restaurant, list(cart.items), subtotal, delivery_fee, tax, total, dist_km, eta_minutes


def preview_order(
    db: Session,
    user: User,
    *,
    max_total_inr: float | None = None,
    conversation_id: str | None = None,
) -> OrderPreviewOutput:
    """Step 1 of two-step confirmation: validate cart and issue confirmation ID."""
    settings = get_settings()
    cart = get_or_create_cart(db, user)
    cart = (
        db.query(Cart)
        .populate_existing()
        .options(joinedload(Cart.items).joinedload(CartItem.dish))
        .filter(Cart.id == cart.id)
        .first()
    )
    assert cart is not None

    constraints = get_active_session_constraints(db, user, conversation_id=conversation_id)
    try:
        restaurant, items, subtotal, delivery_fee, tax, total, dist_km, eta_minutes = (
            _validate_cart_items_and_compute(db, user, cart, constraints=constraints)
        )
    except GuardrailViolation:
        # Invalidate any stale confirmation on an incompatible cart without deleting user's items.
        invalidate_cart_confirmations(db, cart.id)
        db.commit()
        raise

    effective_budget = (
        min(float(max_total_inr), float(constraints.active_budget_inr))
        if max_total_inr is not None and constraints.active_budget_inr is not None
        else (max_total_inr if max_total_inr is not None else constraints.active_budget_inr)
    )
    if effective_budget is not None:
        check_budget_guardrail(
            total,
            effective_budget,
            subtotal=subtotal,
            delivery_fee=delivery_fee,
            tax=tax,
            context_label="order preview",
        )
    if constraints.pending_dish_phrase:
        matching_items = [
            ci for ci in items if dish_matches_intent(ci.dish.name, constraints.pending_dish_phrase)
        ]
        if not matching_items:
            invalidate_cart_confirmations(db, cart.id)
            db.commit()
            current_summary = ", ".join(f"{ci.quantity}x {ci.dish.name}" for ci in items)
            raise OrderError(
                "ORDER_INTENT_MISMATCH",
                f"Cannot preview order: cart contains ({current_summary}) which does not match your "
                f"latest requested item '{constraints.pending_dish_phrase}'. "
                "Update the cart with the exact requested item or ask permission before substituting.",
            )
        if constraints.pending_quantity is not None:
            matched_qty = sum(ci.quantity for ci in matching_items)
            if matched_qty != constraints.pending_quantity:
                invalidate_cart_confirmations(db, cart.id)
                db.commit()
                raise OrderError(
                    "ORDER_INTENT_MISMATCH",
                    f"Cannot preview order: cart has {matched_qty}x '{constraints.pending_dish_phrase}', "
                    f"not your requested {constraints.pending_quantity}x. "
                    "Ask for explicit approval before changing the requested quantity.",
                )

    cart_hash = compute_cart_hash(items)
    high_value = requires_high_value_confirmation(total)
    profile = user.profile
    delivery_address = (
        f"{profile.address}, {profile.city}" if profile else restaurant.city
    )

    # Invalidate older confirmations for this cart before issuing a fresh one.
    invalidate_cart_confirmations(db, cart.id)

    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(minutes=settings.confirmation_expire_minutes)

    confirmation = OrderConfirmation(
        user_id=user.id,
        cart_id=cart.id,
        restaurant_id=restaurant.id,
        cart_version=cart.version,
        cart_hash=cart_hash,
        subtotal=subtotal,
        delivery_fee=delivery_fee,
        tax=tax,
        total=total,
        eta_minutes=eta_minutes,
        delivery_address=delivery_address,
        requires_high_value_confirm=high_value,
        is_invalidated=False,
        expires_at=expires_at,
    )
    db.add(confirmation)
    db.commit()
    db.refresh(confirmation)

    warnings: list[str] = []
    if high_value:
        warnings.append(
            f"This order total (₹{total:.2f}) exceeds ₹{settings.high_value_threshold_inr:.0f}. "
            "Explicit high-value confirmation is required before placing this order."
        )
    if profile and profile.default_budget and total > float(profile.default_budget):
        warnings.append(
            f"This order total (₹{total:.2f}) exceeds your default budget of ₹{profile.default_budget:.0f}."
        )

    from app.schemas import CartItemOut

    items_out = [
        CartItemOut(
            dish_id=ci.dish.id,
            dish_name=ci.dish.name,
            veg_type=ci.dish.veg_type,
            jain_friendly=ci.dish.jain_friendly,
            spice_level=ci.dish.spice_level,
            allergens=ci.dish.allergens,
            unit_price=round(float(ci.dish.price), 2),
            quantity=ci.quantity,
            line_total=round(float(ci.dish.price) * ci.quantity, 2),
            prep_minutes=ci.dish.prep_minutes,
        )
        for ci in items
    ]

    return OrderPreviewOutput(
        confirmation_id=confirmation.id,
        cart_id=cart.id,
        cart_version=cart.version,
        restaurant_id=restaurant.id,
        restaurant_name=restaurant.name,
        items=items_out,
        subtotal=subtotal,
        delivery_fee=delivery_fee,
        tax=tax,
        total=total,
        distance_km=dist_km,
        eta_minutes=eta_minutes,
        delivery_address=delivery_address,
        requires_high_value_confirm=high_value,
        budget_warning=" ".join(warnings) if warnings else None,
        expires_at=expires_at,
        message=(
            f"Order preview ready (total ₹{total:.2f}, ETA {eta_minutes} min). "
            "Ask the user for explicit confirmation before calling place_order."
            + (
                " High-value order (>₹2,000): user MUST explicitly confirm the high amount."
                if high_value
                else ""
            )
        ),
    )


def place_order(
    db: Session,
    user: User,
    confirmation_id: str,
    high_value_confirmed: bool = False,
    *,
    max_total_inr: float | None = None,
    conversation_id: str | None = None,
) -> OrderOut:
    """Step 2 of two-step confirmation: atomically validate confirmation and create order."""
    if not confirmation_id or not confirmation_id.strip():
        raise OrderError(
            "CONFIRMATION_REQUIRED",
            "A valid confirmation_id from preview_order is required to place an order.",
        )

    now = datetime.now(timezone.utc)
    constraints = get_active_session_constraints(db, user, conversation_id=conversation_id)
    if conversation_id is None and constraints.ambiguous_conversation:
        raise OrderError(
            "AMBIGUOUS_CONVERSATION_STATE",
            "Multiple active conversations exist with differing budgets, dietary restrictions, or order intents. "
            "Specify the active conversation_id and generate a fresh preview before placing this order.",
        )
    try:
        # Row-level lock on PostgreSQL (no-op on SQLite, where write tx is serialized).
        conf = (
            db.query(OrderConfirmation)
            .filter(OrderConfirmation.id == confirmation_id.strip())
            .with_for_update()
            .first()
        )
        if conf is None:
            raise OrderError(
                "CONFIRMATION_NOT_FOUND",
                "Confirmation ID was not found. Call preview_order first.",
            )
        if conf.user_id != user.id:
            raise OrderError(
                "CONFIRMATION_FORBIDDEN",
                "This confirmation ID does not belong to the authenticated user.",
            )
        if conf.used_at is not None:
            raise OrderError(
                "CONFIRMATION_ALREADY_USED",
                "This confirmation ID has already been used to place an order.",
            )
        if conf.is_invalidated:
            raise OrderError(
                "CONFIRMATION_INVALIDATED",
                "This confirmation ID was invalidated because the cart changed. Call preview_order again.",
            )
        expires_at = ensure_utc(conf.expires_at)
        if expires_at is None or now > expires_at:
            raise OrderError(
                "CONFIRMATION_EXPIRED",
                "This confirmation ID has expired. Call preview_order again.",
            )

        # Reject confirmations created before a newer order intent, budget change, or dietary restriction.
        conf_created = ensure_utc(conf.created_at)
        if constraints.budget_approved_only:
            conf.is_invalidated = True
            db.commit()
            raise OrderError(
                "BUDGET_APPROVAL_NOT_ORDER_CONFIRMATION",
                "Budget increase was approved, which is distinct from final order confirmation. "
                "Update the cart with the exact requested items/quantity, call preview_order, "
                "and ask the user to explicitly confirm the final cart and payable total.",
            )
        if (
            constraints.latest_intent_at is not None
            and conf_created is not None
            and conf_created < constraints.latest_intent_at
        ):
            conf.is_invalidated = True
            db.commit()
            raise OrderError(
                "STALE_CONFIRMATION_INTENT_CHANGED",
                "Your requested order changed after this preview was created. "
                "Generate a fresh preview_order for the new request and confirm it explicitly.",
            )
        if (
            constraints.latest_budget_change_at is not None
            and conf_created is not None
            and conf_created < constraints.latest_budget_change_at
        ):
            conf.is_invalidated = True
            db.commit()
            raise OrderError(
                "STALE_CONFIRMATION_BUDGET_CHANGED",
                "Your budget changed after this preview was created. "
                "Generate a fresh preview_order and confirm the final payable total.",
            )
        if (
            constraints.latest_restriction_at is not None
            and conf_created is not None
            and conf_created < constraints.latest_restriction_at
        ):
            conf.is_invalidated = True
            db.commit()
            raise OrderError(
                "STALE_CONFIRMATION_RESTRICTIONS_CHANGED",
                "Your dietary or allergen restrictions changed after this preview was created. "
                "Validate your cart and generate a fresh preview_order.",
            )

        # Lock only the carts row first (PostgreSQL forbids FOR UPDATE on outer joins).
        locked_cart = (
            db.query(Cart)
            .filter(Cart.id == conf.cart_id, Cart.user_id == user.id)
            .with_for_update()
            .first()
        )
        if locked_cart is None:
            raise OrderError("EMPTY_CART", "Cart is empty or missing.")
        cart = (
            db.query(Cart)
            .populate_existing()
            .options(joinedload(Cart.items).joinedload(CartItem.dish))
            .filter(Cart.id == locked_cart.id, Cart.user_id == user.id)
            .first()
        )
        if cart is None or not cart.items:
            raise OrderError("EMPTY_CART", "Cart is empty or missing.")
        if cart.version != conf.cart_version:
            raise OrderError(
                "CART_MODIFIED",
                "Cart contents changed after preview_order. Call preview_order again.",
            )

        try:
            restaurant, items, subtotal, delivery_fee, tax, total, _dist, eta_minutes = (
                _validate_cart_items_and_compute(db, user, cart, constraints=constraints)
            )
        except GuardrailViolation:
            conf.is_invalidated = True
            invalidate_cart_confirmations(db, cart.id)
            db.commit()
            raise

        # Prevent silently placing a different dish or quantity than the latest explicit user request.
        if constraints.pending_dish_phrase:
            matching_items = [
                ci for ci in items if dish_matches_intent(ci.dish.name, constraints.pending_dish_phrase)
            ]
            if not matching_items:
                conf.is_invalidated = True
                db.commit()
                current_summary = ", ".join(f"{ci.quantity}x {ci.dish.name}" for ci in items)
                raise OrderError(
                    "ORDER_INTENT_MISMATCH",
                    f"Cannot place order: cart contains ({current_summary}) which does not match your "
                    f"latest requested item '{constraints.pending_dish_phrase}'. "
                    "Never silently substitute items. Ask permission or update the cart and call preview_order.",
                )
            if constraints.pending_quantity is not None:
                matched_qty = sum(ci.quantity for ci in matching_items)
                if matched_qty != constraints.pending_quantity:
                    conf.is_invalidated = True
                    db.commit()
                    raise OrderError(
                        "ORDER_INTENT_MISMATCH",
                        f"Cannot place order: cart has {matched_qty}x '{constraints.pending_dish_phrase}', "
                        f"not your requested {constraints.pending_quantity}x. "
                        "Never silently substitute quantities. Update the cart or ask the user for explicit approval.",
                    )
        elif constraints.pending_quantity is not None:
            total_qty = sum(ci.quantity for ci in items)
            if total_qty != constraints.pending_quantity and len(items) == 1:
                conf.is_invalidated = True
                db.commit()
                raise OrderError(
                    "ORDER_INTENT_MISMATCH",
                    f"Cannot place order: cart has {total_qty}x '{items[0].dish.name}', "
                    f"not your requested {constraints.pending_quantity}x. "
                    "Never silently change quantities without user approval.",
                )

        effective_budget = (
            min(float(max_total_inr), float(constraints.active_budget_inr))
            if max_total_inr is not None and constraints.active_budget_inr is not None
            else (max_total_inr if max_total_inr is not None else constraints.active_budget_inr)
        )
        if effective_budget is not None:
            check_budget_guardrail(
                total,
                effective_budget,
                subtotal=subtotal,
                delivery_fee=delivery_fee,
                tax=tax,
                context_label="order",
            )

        if restaurant.id != conf.restaurant_id:
            raise OrderError(
                "CART_MODIFIED",
                "Restaurant in cart changed after preview_order. Call preview_order again.",
            )
        if compute_cart_hash(items) != conf.cart_hash:
            raise OrderError(
                "CART_MODIFIED",
                "Cart items or prices changed after preview_order. Call preview_order again.",
            )
        if round(total, 2) != round(float(conf.total), 2):
            raise OrderError(
                "TOTAL_MISMATCH",
                f"Current cart total (₹{total:.2f}) does not match preview total (₹{conf.total:.2f}). Call preview_order again.",
            )

        if (conf.requires_high_value_confirm or requires_high_value_confirmation(total)) and not high_value_confirmed:
            raise OrderError(
                "HIGH_VALUE_CONFIRMATION_REQUIRED",
                f"Order total ₹{total:.2f} exceeds ₹{get_settings().high_value_threshold_inr:.0f}. "
                "Explicitly confirm this high-value order with high_value_confirmed=true.",
            )

        # Mark confirmation consumed BEFORE flushing order so concurrent calls cannot reuse it.
        conf.used_at = now

        order = Order(
            user_id=user.id,
            restaurant_id=restaurant.id,
            confirmation_id=conf.id,
            status="PLACED",
            subtotal=subtotal,
            delivery_fee=delivery_fee,
            tax=tax,
            total=total,
            eta_minutes=eta_minutes,
            delivery_address=conf.delivery_address,
            placed_at=now,
            status_updated_at=now,
        )
        db.add(order)
        db.flush()

        for ci in items:
            dish = ci.dish
            db.add(
                OrderItem(
                    order_id=order.id,
                    dish_id=dish.id,
                    dish_name=dish.name,
                    veg_type=dish.veg_type,
                    jain_friendly=dish.jain_friendly,
                    spice_level=dish.spice_level,
                    allergens=dish.allergens,
                    unit_price=round(float(dish.price), 2),
                    quantity=ci.quantity,
                    line_total=round(float(dish.price) * ci.quantity, 2),
                )
            )

        # Clear cart and bump version
        db.query(CartItem).filter(CartItem.cart_id == cart.id).delete(synchronize_session=False)
        cart.restaurant_id = None
        cart.version += 1
        invalidate_cart_confirmations(db, cart.id)

        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise OrderError(
            "DUPLICATE_ORDER",
            "An order has already been placed with this confirmation ID.",
        ) from exc
    except (OrderError, GuardrailViolation):
        db.rollback()
        raise

    return serialize_order(db, user, order.id)


def advance_order_status_if_due(db: Session, order: Order) -> Order:
    """Deterministic time-based order lifecycle simulator.

    Advances PLACED -> ACCEPTED -> PREPARING -> OUT_FOR_DELIVERY -> DELIVERED
    based on elapsed seconds since placed_at. Works reliably on stateless hosts
    like Cloud Run without needing background worker loops.
    """
    interval = get_settings().order_sim_interval_seconds
    if interval <= 0 or order.status in ("DELIVERED", "CANCELLED"):
        return order

    placed = ensure_utc(order.placed_at)
    if placed is None:
        return order
    elapsed = (datetime.now(timezone.utc) - placed).total_seconds()
    stage_idx = min(len(LIFECYCLE_STAGES) - 1, max(0, int(elapsed // interval)))
    target_status = LIFECYCLE_STAGES[stage_idx]

    if LIFECYCLE_STAGES.index(target_status) > LIFECYCLE_STAGES.index(order.status):
        order.status = target_status
        order.status_updated_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(order)
    return order


def advance_order_manual(db: Session, user: User, order_id: str) -> OrderOut:
    """Manually advance an order one lifecycle stage (useful for demos/tests)."""
    order = (
        db.query(Order)
        .filter(Order.id == order_id.strip(), Order.user_id == user.id)
        .first()
    )
    if order is None:
        raise OrderError("ORDER_NOT_FOUND", f"Order '{order_id}' not found.")
    if order.status in ("DELIVERED", "CANCELLED"):
        raise OrderError("ORDER_TERMINAL", f"Order is already {order.status}.")
    idx = LIFECYCLE_STAGES.index(order.status)
    order.status = LIFECYCLE_STAGES[idx + 1]
    order.status_updated_at = datetime.now(timezone.utc)
    db.commit()
    return serialize_order(db, user, order.id)


def _build_timeline(order: Order) -> list[dict]:
    if order.status == "CANCELLED":
        return [
            {"stage": "PLACED", "completed": True},
            {"stage": "CANCELLED", "completed": True, "reason": order.cancel_reason},
        ]
    current_idx = LIFECYCLE_STAGES.index(order.status)
    return [
        {
            "stage": stage,
            "completed": idx <= current_idx,
            "current": idx == current_idx,
        }
        for idx, stage in enumerate(LIFECYCLE_STAGES)
    ]


def serialize_order(db: Session, user: User, order_id: str) -> OrderOut:
    order = (
        db.query(Order)
        .options(joinedload(Order.items), joinedload(Order.restaurant))
        .filter(Order.id == order_id.strip(), Order.user_id == user.id)
        .first()
    )
    if order is None:
        raise OrderError("ORDER_NOT_FOUND", f"Order '{order_id}' not found.")

    order = advance_order_status_if_due(db, order)
    return OrderOut(
        order_id=order.id,
        restaurant_id=order.restaurant_id,
        restaurant_name=order.restaurant.name if order.restaurant else order.restaurant_id,
        status=order.status,
        items=[
            OrderItemOut(
                dish_id=oi.dish_id,
                dish_name=oi.dish_name,
                veg_type=oi.veg_type,
                jain_friendly=oi.jain_friendly,
                spice_level=oi.spice_level,
                allergens=oi.allergens,
                unit_price=oi.unit_price,
                quantity=oi.quantity,
                line_total=oi.line_total,
            )
            for oi in order.items
        ],
        subtotal=order.subtotal,
        delivery_fee=order.delivery_fee,
        tax=order.tax,
        total=order.total,
        eta_minutes=order.eta_minutes,
        delivery_address=order.delivery_address,
        confirmation_id=order.confirmation_id,
        cancel_reason=order.cancel_reason,
        placed_at=ensure_utc(order.placed_at) or order.placed_at,
        status_updated_at=ensure_utc(order.status_updated_at) or order.status_updated_at,
        cancelled_at=ensure_utc(order.cancelled_at),
        timeline=_build_timeline(order),
    )


def list_user_orders(db: Session, user: User) -> list[OrderOut]:
    order_ids = [
        row[0]
        for row in db.query(Order.id)
        .filter(Order.user_id == user.id)
        .order_by(Order.placed_at.desc())
        .all()
    ]
    return [serialize_order(db, user, oid) for oid in order_ids]


def cancel_order(
    db: Session, user: User, order_id: str, reason: str | None = None
) -> OrderOut:
    order = (
        db.query(Order)
        .filter(Order.id == order_id.strip(), Order.user_id == user.id)
        .first()
    )
    if order is None:
        raise OrderError("ORDER_NOT_FOUND", f"Order '{order_id}' not found.")

    order = advance_order_status_if_due(db, order)
    if order.status == "CANCELLED":
        raise OrderError("ORDER_ALREADY_CANCELLED", "Order is already cancelled.")
    if order.status not in CANCELLABLE_STAGES:
        raise OrderError(
            "ORDER_NOT_CANCELLABLE",
            f"Cannot cancel order once it is in '{order.status}' status.",
        )

    now = datetime.now(timezone.utc)
    order.status = "CANCELLED"
    order.cancel_reason = (reason or "Cancelled by user").strip()[:300]
    order.cancelled_at = now
    order.status_updated_at = now
    db.commit()
    return serialize_order(db, user, order.id)
