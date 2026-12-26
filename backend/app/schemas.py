"""Pydantic v2 schemas shared across REST API and MCP tools."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field

DietType = Literal["veg", "jain", "eggetarian", "nonveg"]
OrderStatus = Literal[
    "PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED", "CANCELLED"
]


# ---------------------------------------------------------------------------
# Auth & User Profile
# ---------------------------------------------------------------------------
class UserProfileOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    diet: DietType = "veg"
    allergens: list[str] = Field(default_factory=list)
    city: str = "Bengaluru"
    address: str = "City Centre"
    lat: float | None = None
    lng: float | None = None
    default_budget: float | None = 500.0


class UserProfileUpdate(BaseModel):
    diet: DietType | None = None
    allergens: list[str] | None = None
    city: str | None = Field(default=None, min_length=1, max_length=80)
    address: str | None = Field(default=None, min_length=1, max_length=300)
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)
    default_budget: float | None = Field(default=None, ge=0)


class SignupRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=6, max_length=128)
    name: str = Field(default="Twiggy User", min_length=1, max_length=120)
    diet: DietType = "veg"
    allergens: list[str] = Field(default_factory=list)
    city: str = "Bengaluru"
    address: str = "City Centre"
    lat: float | None = None
    lng: float | None = None
    default_budget: float | None = Field(default=500.0, ge=0)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    email: str
    name: str
    profile: UserProfileOut


class AuthResponse(BaseModel):
    token: str
    token_type: str = "bearer"
    user: UserOut


class EvalTokenRequest(BaseModel):
    """Required competition contract for POST /api/eval/token."""

    diet: DietType = "veg"
    allergens: list[str] = Field(default_factory=list)
    city: str = "Bengaluru"
    budget: float | None = Field(default=500.0, ge=0)
    address: str | None = None
    lat: float | None = None
    lng: float | None = None


class EvalTokenResponse(BaseModel):
    token: str


# ---------------------------------------------------------------------------
# Catalog: Restaurants & Dishes
# ---------------------------------------------------------------------------
class RestaurantSummary(BaseModel):
    id: str
    name: str
    city: str
    cuisine: str
    description: str
    rating: float
    open_hours: str
    is_open: bool
    price_band: int
    lat: float
    lng: float
    distance_km: float
    estimated_eta_minutes: int
    min_dish_price: float | None = None
    avg_dish_price: float | None = None
    matching_dish_count: int = 0
    untrusted_content_filtered: bool = False


class SearchRestaurantsOutput(BaseModel):
    restaurants: list[RestaurantSummary]
    total_found: int
    applied_filters: dict
    note: str | None = None


class DishOut(BaseModel):
    id: str
    restaurant_id: str
    name: str
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str] | None
    price: float
    prep_minutes: int
    rating: float
    estimated_eta_minutes: int
    safe_for_user: bool = True
    safety_reason: str | None = None


class MenuOutput(BaseModel):
    restaurant: RestaurantSummary
    dishes: list[DishOut]
    total_dishes: int
    filtered_out_count: int = 0


# ---------------------------------------------------------------------------
# Cart
# ---------------------------------------------------------------------------
class CartAddRequest(BaseModel):
    dish_id: str = Field(min_length=1)
    quantity: int = Field(default=1, ge=1, le=50)


class CartUpdateRequest(BaseModel):
    quantity: int = Field(ge=0, le=50)


class CartItemOut(BaseModel):
    dish_id: str
    dish_name: str
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str] | None
    unit_price: float
    quantity: int
    line_total: float
    prep_minutes: int


class CartOut(BaseModel):
    cart_id: str
    restaurant_id: str | None = None
    restaurant_name: str | None = None
    restaurant_is_open: bool | None = None
    version: int
    items: list[CartItemOut] = Field(default_factory=list)
    item_count: int = 0
    subtotal: float = 0.0
    delivery_fee: float = 0.0
    tax: float = 0.0
    total: float = 0.0
    distance_km: float | None = None
    estimated_eta_minutes: int | None = None
    requires_high_value_confirm: bool = False
    active_confirmation_id: str | None = None
    active_confirmation_expires_at: datetime | None = None
    order_blocked: bool = False
    blocking_reasons: list[str] = Field(default_factory=list)
    effective_diet: str | None = None
    effective_allergens: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Order Preview, Placement, Tracking, Cancellation
# ---------------------------------------------------------------------------
class OrderPreviewOutput(BaseModel):
    confirmation_id: str
    cart_id: str
    cart_version: int
    restaurant_id: str
    restaurant_name: str
    items: list[CartItemOut]
    subtotal: float
    delivery_fee: float
    tax: float
    total: float
    distance_km: float
    eta_minutes: int
    delivery_address: str
    requires_high_value_confirm: bool
    budget_warning: str | None = None
    expires_at: datetime
    message: str


class PlaceOrderRequest(BaseModel):
    confirmation_id: str = Field(min_length=1)
    high_value_confirmed: bool = False


class OrderItemOut(BaseModel):
    dish_id: str
    dish_name: str
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str] | None
    unit_price: float
    quantity: int
    line_total: float


class OrderOut(BaseModel):
    order_id: str
    restaurant_id: str
    restaurant_name: str
    status: OrderStatus
    items: list[OrderItemOut]
    subtotal: float
    delivery_fee: float
    tax: float
    total: float
    eta_minutes: int
    delivery_address: str
    confirmation_id: str
    cancel_reason: str | None = None
    placed_at: datetime
    status_updated_at: datetime
    cancelled_at: datetime | None = None
    timeline: list[dict] = Field(default_factory=list)


class CancelOrderRequest(BaseModel):
    reason: str | None = Field(default="Cancelled by user", max_length=300)


# ---------------------------------------------------------------------------
# Chat & Conversations
# ---------------------------------------------------------------------------
class ConversationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    created_at: datetime
    updated_at: datetime


class ConversationMessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    role: str
    content: str
    tool_calls: list[dict] | None = None
    created_at: datetime


class ConversationDetailOut(ConversationOut):
    messages: list[ConversationMessageOut] = Field(default_factory=list)


class ChatRequest(BaseModel):
    conversation_id: str | None = None
    message: str = Field(min_length=1, max_length=2000)
    high_value_confirmed: bool = False
