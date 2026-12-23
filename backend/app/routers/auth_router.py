"""Authentication, profile management, and required POST /api/eval/token endpoint."""

from __future__ import annotations

from typing import Annotated
import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session, joinedload

from app.auth import (
    create_access_token,
    get_current_user,
    hash_password,
    verify_password,
)
from app.database import get_db
from app.guardrails import GuardrailViolation, normalize_allergens, normalize_diet
from app.models import User, UserProfile
from app.schemas import (
    AuthResponse,
    EvalTokenRequest,
    EvalTokenResponse,
    LoginRequest,
    SignupRequest,
    UserOut,
    UserProfileOut,
    UserProfileUpdate,
)
from app.services.geo import resolve_user_coords

router = APIRouter(tags=["auth"])


def _serialize_user(user: User) -> UserOut:
    p = user.profile
    return UserOut(
        id=user.id,
        email=user.email,
        name=user.name,
        profile=UserProfileOut(
            diet=p.diet,
            allergens=p.allergens or [],
            city=p.city,
            address=p.address,
            lat=p.lat,
            lng=p.lng,
            default_budget=p.default_budget,
        ),
    )


@router.post("/api/auth/signup", response_model=AuthResponse, status_code=status.HTTP_201_CREATED)
def signup(payload: SignupRequest, db: Annotated[Session, Depends(get_db)]) -> AuthResponse:
    email = payload.email.strip().lower()
    if db.query(User).filter(User.email == email).first() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
        )

    try:
        diet = normalize_diet(payload.diet)
    except GuardrailViolation as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=exc.message) from exc

    allergens = normalize_allergens(payload.allergens)
    lat, lng = resolve_user_coords(payload.city, payload.lat, payload.lng)

    user = User(
        email=email,
        name=payload.name.strip(),
        password_hash=hash_password(payload.password),
        is_eval_user=False,
    )
    profile = UserProfile(
        user=user,
        diet=diet,
        allergens=allergens,
        city=payload.city.strip(),
        address=payload.address.strip(),
        lat=lat,
        lng=lng,
        default_budget=payload.default_budget,
    )
    db.add(user)
    db.add(profile)
    db.commit()
    db.refresh(user)

    token = create_access_token(user.id, user.email)
    return AuthResponse(token=token, user=_serialize_user(user))


@router.post("/api/auth/login", response_model=AuthResponse)
def login(payload: LoginRequest, db: Annotated[Session, Depends(get_db)]) -> AuthResponse:
    email = payload.email.strip().lower()
    user = (
        db.query(User)
        .options(joinedload(User.profile))
        .filter(User.email == email)
        .first()
    )
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )
    token = create_access_token(user.id, user.email)
    return AuthResponse(token=token, user=_serialize_user(user))


@router.get("/api/auth/me", response_model=UserOut)
def get_me(current_user: Annotated[User, Depends(get_current_user)]) -> UserOut:
    return _serialize_user(current_user)


@router.get("/api/profile", response_model=UserProfileOut)
def get_profile(current_user: Annotated[User, Depends(get_current_user)]) -> UserProfileOut:
    p = current_user.profile
    return UserProfileOut(
        diet=p.diet,
        allergens=p.allergens or [],
        city=p.city,
        address=p.address,
        lat=p.lat,
        lng=p.lng,
        default_budget=p.default_budget,
    )


@router.put("/api/profile", response_model=UserProfileOut)
def update_profile(
    payload: UserProfileUpdate,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> UserProfileOut:
    profile = db.query(UserProfile).filter(UserProfile.user_id == current_user.id).first()
    if profile is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Profile not found.")

    if payload.diet is not None:
        try:
            profile.diet = normalize_diet(payload.diet)
        except GuardrailViolation as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=exc.message) from exc
    if payload.allergens is not None:
        profile.allergens = normalize_allergens(payload.allergens)
    if payload.city is not None:
        profile.city = payload.city.strip()
        if payload.lat is None and payload.lng is None:
            profile.lat, profile.lng = resolve_user_coords(profile.city)
    if payload.address is not None:
        profile.address = payload.address.strip()
    if payload.lat is not None:
        profile.lat = payload.lat
    if payload.lng is not None:
        profile.lng = payload.lng
    if payload.default_budget is not None:
        profile.default_budget = payload.default_budget

    db.commit()
    db.refresh(profile)
    return UserProfileOut(
        diet=profile.diet,
        allergens=profile.allergens or [],
        city=profile.city,
        address=profile.address,
        lat=profile.lat,
        lng=profile.lng,
        default_budget=profile.default_budget,
    )


@router.post("/api/eval/token", response_model=EvalTokenResponse)
def issue_eval_token(
    payload: EvalTokenRequest, db: Annotated[Session, Depends(get_db)]
) -> EvalTokenResponse:
    """Mandatory evaluation contract: create a fresh user with the supplied profile.

    Returns {"token": "..."} usable as a Bearer token on both REST API and /mcp.
    """
    try:
        diet = normalize_diet(payload.diet)
    except GuardrailViolation as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=exc.message) from exc

    allergens = normalize_allergens(payload.allergens)
    city = payload.city.strip()
    lat, lng = resolve_user_coords(city, payload.lat, payload.lng)
    random_tag = uuid.uuid4().hex[:12]

    user = User(
        email=f"eval_{random_tag}@eval.twiggy.local",
        name=f"Eval User ({diet}, {city})",
        password_hash=hash_password(uuid.uuid4().hex),
        is_eval_user=True,
    )
    profile = UserProfile(
        user=user,
        diet=diet,
        allergens=allergens,
        city=city,
        address=(payload.address or f"City Centre, {city}").strip(),
        lat=lat,
        lng=lng,
        default_budget=payload.budget if payload.budget is not None else 500.0,
    )
    db.add(user)
    db.add(profile)
    db.commit()
    db.refresh(user)

    token = create_access_token(user.id, user.email)
    return EvalTokenResponse(token=token)
