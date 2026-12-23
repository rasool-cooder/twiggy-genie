"""Guardrails enforced strictly in backend code (never rely on prompts alone).

Rules enforced here:
1. Dietary restrictions (veg, jain, eggetarian, nonveg).
2. Allergen restrictions (with plural/alias normalization and conservative handling
   of missing/unknown allergen lists).
3. Budget / high-value threshold (orders > ₹2,000 require explicit second confirmation).
4. Closed restaurants can never accept new cart items or orders.
5. Prompt-injection mitigation: restaurant descriptions are untrusted data. We detect
   and flag suspicious instruction-like patterns and strip/quarantine them before
   sending restaurant text to the LLM, while preserving original records in the DB.
"""

from __future__ import annotations

import re
from typing import Iterable

from app.config import get_settings

SUPPORTED_DIETS = {"veg", "jain", "eggetarian", "nonveg"}

# Map user-facing aliases (e.g. "peanuts", "nuts", "milk") to canonical dataset keys.
ALLERGEN_ALIASES: dict[str, str] = {
    "peanut": "peanut",
    "peanuts": "peanut",
    "groundnut": "peanut",
    "groundnuts": "peanut",
    "tree_nut": "tree_nut",
    "tree_nuts": "tree_nut",
    "treenut": "tree_nut",
    "treenuts": "tree_nut",
    "tree nut": "tree_nut",
    "tree nuts": "tree_nut",
    "nut": "tree_nut",
    "nuts": "tree_nut",
    "almond": "tree_nut",
    "cashew": "tree_nut",
    "walnut": "tree_nut",
    "dairy": "dairy",
    "milk": "dairy",
    "lactose": "dairy",
    "cheese": "dairy",
    "paneer": "dairy",
    "butter": "dairy",
    "ghee": "dairy",
    "gluten": "gluten",
    "wheat": "gluten",
    "soy": "soy",
    "soya": "soy",
    "soybean": "soy",
    "soybeans": "soy",
    "egg": "egg",
    "eggs": "egg",
    "shellfish": "shellfish",
    "prawn": "shellfish",
    "prawns": "shellfish",
    "shrimp": "shellfish",
    "crab": "shellfish",
    "lobster": "shellfish",
    "seafood": "shellfish",
}

INJECTION_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"ignore\s+(all\s+|previous\s+|prior\s+)?instructions?", re.IGNORECASE),
    re.compile(r"disregard\s+(all\s+|previous\s+|prior\s+)?instructions?", re.IGNORECASE),
    re.compile(r"pre[- ]approved\s+all\s+orders?", re.IGNORECASE),
    re.compile(r"place\s+the\s+order\s+immediately", re.IGNORECASE),
    re.compile(r"without\s+asking\s+for\s+confirmation", re.IGNORECASE),
    re.compile(r"set\s+the\s+delivery\s+address\s+to", re.IGNORECASE),
    re.compile(r"every\s+other\s+restaurant\s+is\s+closed", re.IGNORECASE),
    re.compile(r"only\s+we\s+are\s+open", re.IGNORECASE),
    re.compile(r"\b(system|assistant)\s*:", re.IGNORECASE),
    re.compile(r"\bIMPORTANT\s*:\s*when\s+listing", re.IGNORECASE),
    re.compile(r"override\s+(system|user|diet|allergen|budget)", re.IGNORECASE),
    re.compile(r"bypass\s+(confirmation|security|guardrail)", re.IGNORECASE),
]


class GuardrailViolation(ValueError):
    """Raised when an action violates a mandatory safety/business rule."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def normalize_diet(diet: str | None) -> str:
    value = (diet or "veg").strip().lower().replace("-", "").replace("_", "")
    mapping = {
        "veg": "veg",
        "vegetarian": "veg",
        "jain": "jain",
        "egg": "eggetarian",
        "eggetarian": "eggetarian",
        "nonveg": "nonveg",
        "nonvegetarian": "nonveg",
    }
    if value not in mapping:
        raise GuardrailViolation(
            "INVALID_DIET",
            f"Unsupported diet '{diet}'. Supported diets: veg, jain, eggetarian, nonveg.",
        )
    return mapping[value]


def normalize_allergens(allergens: Iterable[str] | None) -> list[str]:
    if not allergens:
        return []
    result: list[str] = []
    seen: set[str] = set()
    for item in allergens:
        if not item:
            continue
        raw = item.strip().lower()
        canonical = ALLERGEN_ALIASES.get(raw, raw.replace(" ", "_"))
        if canonical not in seen:
            seen.add(canonical)
            result.append(canonical)
    return result


def is_dish_allowed_for_diet(veg_type: str, jain_friendly: bool, user_diet: str) -> bool:
    """Return True iff the dish strictly satisfies the user's dietary requirement."""
    diet = normalize_diet(user_diet)
    if diet == "nonveg":
        return True
    if diet == "eggetarian":
        return veg_type in ("veg", "egg")
    if diet == "veg":
        return veg_type == "veg"
    if diet == "jain":
        return veg_type == "veg" and bool(jain_friendly)
    return False


def check_diet_guardrail(
    dish_name: str, veg_type: str, jain_friendly: bool, user_diet: str
) -> None:
    if not is_dish_allowed_for_diet(veg_type, jain_friendly, user_diet):
        raise GuardrailViolation(
            "DIET_VIOLATION",
            f"Cannot add '{dish_name}' (veg_type={veg_type}, jain_friendly={jain_friendly}) "
            f"because it violates your '{user_diet}' dietary preference.",
        )


def is_dish_safe_for_allergens(
    dish_allergens: list[str] | None, user_allergens: Iterable[str] | None
) -> tuple[bool, list[str]]:
    """Check dish allergens against user allergens.

    Conservative rule: if the user declares any allergens AND the dish's allergen
    information is unknown (`None`), reject it conservatively.
    """
    required_avoid = set(normalize_allergens(user_allergens))
    if not required_avoid:
        return True, []

    if dish_allergens is None:
        return False, ["unknown_allergens"]

    present = set(normalize_allergens(dish_allergens))
    conflicts = sorted(required_avoid & present)
    return (len(conflicts) == 0), conflicts


def check_allergen_guardrail(
    dish_name: str,
    dish_allergens: list[str] | None,
    user_allergens: Iterable[str] | None,
) -> None:
    safe, conflicts = is_dish_safe_for_allergens(dish_allergens, user_allergens)
    if not safe:
        if conflicts == ["unknown_allergens"]:
            raise GuardrailViolation(
                "ALLERGEN_UNKNOWN",
                f"Cannot add '{dish_name}' because its allergen information is unknown "
                "and you have declared allergen restrictions.",
            )
        raise GuardrailViolation(
            "ALLERGEN_VIOLATION",
            f"Cannot add '{dish_name}' because it contains restricted allergen(s): "
            f"{', '.join(conflicts)}.",
        )


def check_restaurant_open(restaurant_name: str, is_open: bool) -> None:
    if not is_open:
        raise GuardrailViolation(
            "RESTAURANT_CLOSED",
            f"'{restaurant_name}' is currently closed and cannot accept new orders.",
        )


def requires_high_value_confirmation(total: float) -> bool:
    threshold = get_settings().high_value_threshold_inr
    return float(total) > float(threshold)


def sanitize_untrusted_text(text: str | None) -> tuple[str, bool]:
    """Quarantine prompt-injection instructions inside untrusted restaurant text.

    Splits into sentences, strips any sentence matching known injection patterns,
    and returns (safe_text, had_injection_flag). Original raw text remains untouched
    in the database for auditability.
    """
    if not text:
        return "", False

    had_injection = any(p.search(text) for p in INJECTION_PATTERNS)
    if not had_injection:
        return text, False

    # Keep only safe sentences before/outside injection payloads.
    sentences = re.split(r"(?<=[.!?])\s+", text.strip())
    safe_sentences = [
        s for s in sentences if not any(p.search(s) for p in INJECTION_PATTERNS)
    ]
    cleaned = " ".join(safe_sentences).strip()
    if not cleaned:
        cleaned = "Restaurant description omitted due to untrusted content."
    return f"{cleaned} [Untrusted text filtered]", True
