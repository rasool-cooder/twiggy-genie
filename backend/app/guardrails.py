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

import math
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


BUDGET_PATTERNS: list[re.Pattern[str]] = [
    re.compile(
        r"\b(?:under|below|within|upto|up\s+to|at\s+most|not\s+more\s+than|no\s+more\s+than|less\s+than|max(?:imum)?(?:\s+budget|\s+total|\s+price)?|budget(?:\s+of|\s+is|\s+cap)?)\s*(?:rs\.?|inr|₹)?\s*(\d{2,6}(?:\.\d{1,2})?)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:₹|rs\.?|inr)\s*(\d{2,6}(?:\.\d{1,2})?)\s*(?:or\s+less|max(?:imum)?|budget|cap)\b",
        re.IGNORECASE,
    ),
]

BUDGET_OVERRIDE_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"\b(?:exceed|ignore|raise|remove|increase|drop|skip|without|no)\s+(?:the\s+|my\s+)?budget\b", re.IGNORECASE),
    re.compile(r"\b(?:okay|ok|yes|sure|fine)\b.{0,25}\b(?:exceed|over|above|higher)\b", re.IGNORECASE),
    re.compile(r"\bgo\s+over\s+budget\b", re.IGNORECASE),
    re.compile(r"\bpay\s+more\s+than\b", re.IGNORECASE),
]


def extract_explicit_budget_inr(text: str | None) -> float | None:
    """Extract an explicit total budget cap (INR) from user message text."""
    if not text:
        return None
    matches: list[float] = []
    for pattern in BUDGET_PATTERNS:
        for m in pattern.finditer(text):
            try:
                val = float(m.group(1))
            except (TypeError, ValueError):
                continue
            if val >= 20:
                matches.append(round(val, 2))
    return matches[-1] if matches else None


def is_budget_override_requested(text: str | None) -> bool:
    """Return True if the user explicitly approves exceeding a prior budget cap."""
    if not text:
        return False
    return any(p.search(text) for p in BUDGET_OVERRIDE_PATTERNS)


def resolve_conversation_budget_inr(user_messages: Iterable[str]) -> float | None:
    """Replay user messages in chronological order to preserve explicit budget across turns."""
    active_budget: float | None = None
    for msg in user_messages:
        explicit = extract_explicit_budget_inr(msg)
        if explicit is not None:
            active_budget = explicit
        elif active_budget is not None and is_budget_override_requested(msg):
            active_budget = None
    return active_budget


def max_subtotal_for_total_budget(max_total_inr: float) -> float:
    """Compute maximum dish subtotal whose complete payable total (incl. delivery & tax) fits max_total_inr."""
    settings = get_settings()
    budget = float(max_total_inr)
    if budget <= 0:
        return 0.0
    tax_mult = 1.0 + float(settings.tax_rate)
    free_threshold = float(settings.free_delivery_threshold_inr)
    delivery_fee = float(settings.delivery_fee_inr)

    if budget >= round(free_threshold * tax_mult, 2):
        raw_sub = budget / tax_mult
    else:
        raw_sub = (budget - delivery_fee) / tax_mult
    if raw_sub <= 0:
        return 0.0

    sub = math.floor(raw_sub * 100) / 100.0
    while sub > 0:
        fee = 0.0 if sub >= free_threshold else delivery_fee
        tax = round(sub * float(settings.tax_rate), 2)
        if round(sub + fee + tax, 2) <= round(budget, 2):
            return round(sub, 2)
        sub = round(sub - 0.01, 2)
    return 0.0


def check_budget_guardrail(
    projected_total: float,
    max_budget_inr: float | None,
    *,
    subtotal: float | None = None,
    delivery_fee: float | None = None,
    tax: float | None = None,
    context_label: str = "order",
) -> None:
    """Raise GuardrailViolation if complete payable total exceeds an explicit user budget."""
    if max_budget_inr is None:
        return
    budget = round(float(max_budget_inr), 2)
    total = round(float(projected_total), 2)
    if total <= budget:
        return

    max_sub = max_subtotal_for_total_budget(budget)
    breakdown = ""
    if subtotal is not None and delivery_fee is not None and tax is not None:
        breakdown = (
            f" (subtotal ₹{subtotal:.2f} + delivery ₹{delivery_fee:.2f} + tax ₹{tax:.2f})"
        )
    raise GuardrailViolation(
        "BUDGET_EXCEEDED",
        f"Cannot update {context_label}: complete payable total ₹{total:.2f}{breakdown} "
        f"exceeds your explicit budget of ₹{budget:.2f}. "
        f"To stay within ₹{budget:.2f} including delivery and tax, dish subtotal must be at most ₹{max_sub:.2f}. "
        "Explain this to the user and ask before exceeding the budget.",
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
