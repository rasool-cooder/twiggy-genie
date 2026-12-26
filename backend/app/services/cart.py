"""Cart management service with mandatory guardrails and confirmation invalidation."""

from __future__ import annotations

from datetime import datetime, timezone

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
    is_dish_allowed_for_diet,
    is_dish_safe_for_allergens,
    normalize_allergens,
    normalize_diet,
    requires_high_value_confirmation,
    resolve_conversation_state,
    stricter_diet,
)
from app.models import (
    Cart,
    CartItem,
    Conversation,
    ConversationMessage,
    Dish,
    OrderConfirmation,
    Restaurant,
    User,
)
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


def get_active_session_constraints(
    db: Session, user: User, conversation_id: str | None = None
) -> ConversationConstraintState:
    """Resolve strictest diet, allergens, budget, and pending intent for the explicit conversation.

    When `conversation_id` is omitted and the user has multiple conversations with
    differing constraints/intents, merge the strictest safety restrictions across all
    conversations and mark `ambiguous_conversation=True` so order placement fails closed.
    """
    profile = user.profile
    base_diet = normalize_diet(profile.diet if profile else "veg")
    base_allergens = list(profile.allergens or []) if profile else []

    if conversation_id:
        conv = (
            db.query(Conversation)
            .filter(Conversation.id == conversation_id, Conversation.user_id == user.id)
            .first()
        )
        messages: list[tuple[str, str, datetime | None]] = []
        if conv is not None:
            rows = (
                db.query(ConversationMessage)
                .filter(ConversationMessage.conversation_id == conv.id)
                .order_by(ConversationMessage.created_at.asc())
                .all()
            )
            messages = [(r.role, r.content, ensure_utc(r.created_at)) for r in rows]
        return resolve_conversation_state(
            messages,
            profile_diet=base_diet,
            profile_allergens=base_allergens,
        )

    convs = (
        db.query(Conversation)
        .filter(Conversation.user_id == user.id)
        .order_by(Conversation.updated_at.desc())
        .all()
    )
    if not convs:
        return resolve_conversation_state([], profile_diet=base_diet, profile_allergens=base_allergens)

    if len(convs) == 1:
        rows = (
            db.query(ConversationMessage)
            .filter(ConversationMessage.conversation_id == convs[0].id)
            .order_by(ConversationMessage.created_at.asc())
            .all()
        )
        return resolve_conversation_state(
            [(r.role, r.content, ensure_utc(r.created_at)) for r in rows],
            profile_diet=base_diet,
            profile_allergens=base_allergens,
        )

    # Multiple conversations without an explicit conversation_id -> fail closed if they differ!
    states: list[ConversationConstraintState] = []
    for conv in convs:
        rows = (
            db.query(ConversationMessage)
            .filter(ConversationMessage.conversation_id == conv.id)
            .order_by(ConversationMessage.created_at.asc())
            .all()
        )
        states.append(
            resolve_conversation_state(
                [(r.role, r.content, ensure_utc(r.created_at)) for r in rows],
                profile_diet=base_diet,
                profile_allergens=base_allergens,
            )
        )

    merged_diet = base_diet
    merged_allergens = list(base_allergens)
    budgets: set[float | None] = set()
    diets: set[str] = set()
    intents: set[tuple[int | None, str | None]] = set()
    latest_intent_at: datetime | None = None
    latest_restriction_at: datetime | None = None
    latest_budget_change_at: datetime | None = None
    for st in states:
        merged_diet = stricter_diet(merged_diet, st.effective_diet)
        merged_allergens.extend(st.effective_allergens)
        budgets.add(st.active_budget_inr)
        diets.add(st.effective_diet)
        if st.pending_dish_phrase is not None or st.pending_quantity is not None:
            intents.add((st.pending_quantity, st.pending_dish_phrase))
        if st.latest_intent_at and (latest_intent_at is None or st.latest_intent_at > latest_intent_at):
            latest_intent_at = st.latest_intent_at
        if st.latest_restriction_at and (latest_restriction_at is None or st.latest_restriction_at > latest_restriction_at):
            latest_restriction_at = st.latest_restriction_at
        if st.latest_budget_change_at and (latest_budget_change_at is None or st.latest_budget_change_at > latest_budget_change_at):
            latest_budget_change_at = st.latest_budget_change_at

    non_none_budgets = [b for b in budgets if b is not None]
    tightest_budget = min(non_none_budgets) if non_none_budgets else None
    is_ambiguous = (
        len(diets) > 1
        or len(budgets) > 1
        or len(intents) > 1
        or any(st.budget_approved_only or st.budget_conflict_pending for st in states)
    )
    return ConversationConstraintState(
        effective_diet=merged_diet,
        effective_allergens=normalize_allergens(merged_allergens),
        explicit_diet=merged_diet if merged_diet != base_diet else None,
        active_budget_inr=tightest_budget,
        budget_conflict_pending=any(st.budget_conflict_pending for st in states),
        budget_approved_only=any(st.budget_approved_only for st in states),
        latest_intent_at=latest_intent_at,
        latest_restriction_at=latest_restriction_at,
        latest_budget_change_at=latest_budget_change_at,
        ambiguous_conversation=is_ambiguous,
    )


def find_cart_compatibility_issues(
    cart: Cart, constraints: ConversationConstraintState
) -> list[str]:
    """Check existing cart items against active diet, allergens, and open status."""
    reasons: list[str] = []
    if cart.restaurant is not None and not cart.restaurant.is_open:
        reasons.append(f"'{cart.restaurant.name}' is currently closed.")
    for ci in cart.items:
        dish = ci.dish
        if not is_dish_allowed_for_diet(dish.veg_type, dish.jain_friendly, constraints.effective_diet):
            reasons.append(
                f"'{dish.name}' ({dish.veg_type}) conflicts with your active '{constraints.effective_diet}' dietary restriction. "
                "Please remove or replace it before ordering."
            )
        safe_alg, conflicts = is_dish_safe_for_allergens(dish.allergens, constraints.effective_allergens)
        if not safe_alg:
            detail = "unknown allergen info" if conflicts == ["unknown_allergens"] else f"restricted allergen(s): {', '.join(conflicts)}"
            reasons.append(
                f"'{dish.name}' conflicts with your allergen restrictions ({detail}). "
                "Please remove or replace it before ordering."
            )
    return reasons


def serialize_cart(
    db: Session,
    user: User,
    cart: Cart | None = None,
    *,
    conversation_id: str | None = None,
) -> CartOut:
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

    constraints = get_active_session_constraints(db, user, conversation_id=conversation_id)
    blocking_reasons = find_cart_compatibility_issues(cart, constraints) if cart.items else []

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
        conf_created = ensure_utc(active_conf.created_at)
        stale_by_intent = (
            constraints.latest_intent_at is not None
            and conf_created is not None
            and conf_created < constraints.latest_intent_at
        )
        stale_by_restriction = (
            constraints.latest_restriction_at is not None
            and conf_created is not None
            and conf_created < constraints.latest_restriction_at
        )
        stale_by_budget = (
            constraints.latest_budget_change_at is not None
            and conf_created is not None
            and conf_created < constraints.latest_budget_change_at
        )
        if blocking_reasons or stale_by_intent or stale_by_restriction or stale_by_budget:
            invalidate_cart_confirmations(db, cart.id)
            db.commit()
        elif exp is not None and exp > now:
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
        order_blocked=bool(blocking_reasons),
        blocking_reasons=blocking_reasons,
        effective_diet=constraints.effective_diet,
        effective_allergens=constraints.effective_allergens,
    )


def add_to_cart(
    db: Session,
    user: User,
    dish_id: str,
    quantity: int = 1,
    *,
    max_total_inr: float | None = None,
    override_diet: str | None = None,
    override_allergens: list[str] | None = None,
    conversation_id: str | None = None,
) -> CartOut:
    """Validate guardrails (including optional explicit budget cap & active chat restrictions) and add a dish."""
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

    constraints = get_active_session_constraints(db, user, conversation_id=conversation_id)
    user_diet = override_diet or constraints.effective_diet
    user_allergens = override_allergens if override_allergens is not None else constraints.effective_allergens

    check_diet_guardrail(dish.name, dish.veg_type, dish.jain_friendly, user_diet)
    check_allergen_guardrail(dish.name, dish.allergens, user_allergens)

    # Enforce explicit pending dish & quantity intent at the cart mutation boundary.
    if constraints.pending_dish_phrase and not dish_matches_intent(dish.name, constraints.pending_dish_phrase):
        raise GuardrailViolation(
            "DISH_SUBSTITUTION_BLOCKED",
            f"Cannot add '{dish.name}' because you explicitly requested '{constraints.pending_dish_phrase}'. "
            "Never silently substitute a different dish. You may suggest alternatives, but ask for explicit "
            "approval before changing the requested dish.",
        )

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

    # Enforce explicit pending quantity at the cart mutation boundary (no silent 10 -> 8 downgrade).
    if constraints.pending_quantity is not None and new_qty != constraints.pending_quantity:
        if constraints.pending_dish_phrase or len(cart.items) == 0 or (
            existing_item is not None and len(cart.items) == 1
        ):
            req_fee, req_tax, req_total = compute_totals(round(float(dish.price) * constraints.pending_quantity, 2))
            req_sub = round(float(dish.price) * constraints.pending_quantity, 2)
            raise GuardrailViolation(
                "QUANTITY_SUBSTITUTION_BLOCKED",
                f"Cannot set cart quantity to {new_qty}x '{dish.name}' because you explicitly requested "
                f"{constraints.pending_quantity}x. Complete payable total for {constraints.pending_quantity}x "
                f"'{dish.name}' (₹{float(dish.price):.2f} each) is ₹{req_total:.2f} "
                f"(subtotal ₹{req_sub:.2f} + delivery ₹{req_fee:.2f} + tax ₹{req_tax:.2f}). "
                "Ask for explicit user approval before changing the requested quantity.",
            )

    # Calculate complete payable total (existing items + new qty + delivery + tax) BEFORE mutating cart.
    effective_budget = (
        min(float(max_total_inr), float(constraints.active_budget_inr))
        if max_total_inr is not None and constraints.active_budget_inr is not None
        else (max_total_inr if max_total_inr is not None else constraints.active_budget_inr)
    )
    if effective_budget is not None:
        projected_subtotal = 0.0
        for ci in cart.items:
            if ci.dish_id == dish.id:
                continue
            projected_subtotal += round(float(ci.dish.price) * ci.quantity, 2)
        projected_subtotal = round(projected_subtotal + round(float(dish.price) * new_qty, 2), 2)
        proj_fee, proj_tax, proj_total = compute_totals(projected_subtotal)
        check_budget_guardrail(
            proj_total,
            effective_budget,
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
    return serialize_cart(db, user, cart, conversation_id=conversation_id)


def update_cart_item(
    db: Session,
    user: User,
    dish_id: str,
    quantity: int,
    *,
    max_total_inr: float | None = None,
    conversation_id: str | None = None,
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
        constraints = get_active_session_constraints(db, user, conversation_id=conversation_id)
        check_diet_guardrail(dish.name, dish.veg_type, dish.jain_friendly, constraints.effective_diet)
        check_allergen_guardrail(dish.name, dish.allergens, constraints.effective_allergens)

        if constraints.pending_quantity is not None and quantity != constraints.pending_quantity:
            if constraints.pending_dish_phrase and dish_matches_intent(dish.name, constraints.pending_dish_phrase):
                req_sub = round(float(dish.price) * constraints.pending_quantity, 2)
                req_fee, req_tax, req_total = compute_totals(req_sub)
                raise GuardrailViolation(
                    "QUANTITY_SUBSTITUTION_BLOCKED",
                    f"Cannot change '{dish.name}' quantity to {quantity} because you explicitly requested "
                    f"{constraints.pending_quantity}x. Complete payable total for {constraints.pending_quantity}x "
                    f"is ₹{req_total:.2f} (subtotal ₹{req_sub:.2f} + delivery ₹{req_fee:.2f} + tax ₹{req_tax:.2f}). "
                    "Ask for explicit user approval before changing the requested quantity.",
                )

        effective_budget = (
            min(float(max_total_inr), float(constraints.active_budget_inr))
            if max_total_inr is not None and constraints.active_budget_inr is not None
            else (max_total_inr if max_total_inr is not None else constraints.active_budget_inr)
        )
        if effective_budget is not None:
            projected_subtotal = 0.0
            for ci in cart.items:
                if ci.dish_id == dish.id:
                    continue
                projected_subtotal += round(float(ci.dish.price) * ci.quantity, 2)
            projected_subtotal = round(projected_subtotal + round(float(dish.price) * quantity, 2), 2)
            proj_fee, proj_tax, proj_total = compute_totals(projected_subtotal)
            check_budget_guardrail(
                proj_total,
                effective_budget,
                subtotal=projected_subtotal,
                delivery_fee=proj_fee,
                tax=proj_tax,
                context_label=f"cart with {quantity}x '{dish.name}'",
            )

        existing_item.quantity = quantity

    cart.version += 1
    invalidate_cart_confirmations(db, cart.id)
    db.commit()
    return serialize_cart(db, user, cart, conversation_id=conversation_id)


def remove_cart_item(
    db: Session, user: User, dish_id: str, *, conversation_id: str | None = None
) -> CartOut:
    return update_cart_item(db, user, dish_id, quantity=0, conversation_id=conversation_id)


def clear_cart(db: Session, user: User, *, conversation_id: str | None = None) -> CartOut:
    cart = get_or_create_cart(db, user)
    db.query(CartItem).filter(CartItem.cart_id == cart.id).delete(synchronize_session=False)
    cart.restaurant_id = None
    cart.version += 1
    invalidate_cart_confirmations(db, cart.id)
    db.commit()
    return serialize_cart(db, user, cart, conversation_id=conversation_id)
