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

from dataclasses import dataclass, field
from datetime import datetime
import math
import re
from typing import Iterable

from app.config import get_settings

SUPPORTED_DIETS = {"veg", "jain", "eggetarian", "nonveg"}
DIET_STRICTNESS: dict[str, int] = {
    "nonveg": 0,
    "eggetarian": 1,
    "veg": 2,
    "jain": 3,
}

_NUMBER_WORDS: dict[str, int] = {
    "one": 1, "a": 1, "an": 1,
    "two": 2, "couple": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
}

_DIET_EXPLICIT_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("jain", re.compile(r"\b(?:i\s+am|i'm|im|only|strictly|keep\s+it|make\s+it|prefer|switched?\s+to|eat|eating)\s+(?:a\s+)?jain\b|\bjain\s+(?:diet|food|only|lunch|dinner|meal|preference)\b", re.IGNORECASE)),
    ("veg", re.compile(r"\b(?:i\s+am|i'm|im|only|strictly|keep\s+it|make\s+it|prefer|switched?\s+to|now|went)\s+(?:a\s+)?(?:pure\s+)?(?:veg|vegetarian|vegan)\b|\b(?:veg|vegetarian|vegan)\s+(?:diet|only|preference)\b|\bno\s+(?:meat|chicken|mutton|fish|non[- ]?veg)\b", re.IGNORECASE)),
    ("eggetarian", re.compile(r"\b(?:i\s+am|i'm|im|only|strictly|prefer)\s+(?:an?\s+)?eggetarian\b", re.IGNORECASE)),
]

_ALLERGEN_EXPLICIT_PATTERN = re.compile(
    r"\b(?:allergic\s+to|allergy\s+to|intolerant\s+to|cannot\s+eat|can't\s+eat|cant\s+eat|avoid|no|without|free\s+of)\s+(?:any\s+)?([a-z][a-z_ ]{2,25}?)(?=[,.;!?\n]|\s+(?:and|or|under|below|in|from|for|please|only)\b|$)",
    re.IGNORECASE,
)

_BUDGET_QUESTION_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"(?:increase|raise|exceed|adjust|update|bump|lift).{0,40}budget", re.IGNORECASE),
    re.compile(r"budget.{0,30}(?:increase|raise|exceed|to\s*(?:₹|rs\.?|inr)\s*\d)", re.IGNORECASE),
    re.compile(r"exceeds\s+your\s+(?:active\s+|explicit\s+|current\s+)?(?:₹|rs\.?|inr)?\s*\d", re.IGNORECASE),
    re.compile(r"approve\s+(?:a\s+|the\s+)?(?:higher\s+)?budget", re.IGNORECASE),
]

_PROPOSED_BUDGET_AMOUNT = re.compile(
    r"(?:increase|raise|update|bump|set|approve).{0,35}budget.{0,25}(?:to|up\s+to|of)\s*(?:₹|rs\.?|inr)\s*([\d,]+(?:\.\d{1,2})?)",
    re.IGNORECASE,
)

_SWAP_DISH_PATTERN = re.compile(
    r"\b(?:swap|replace|change|switch)\s+(?:the\s+|my\s+)?[a-z\s]{2,40}?\s+(?:for|with|to)\s+(?:a\s+|an\s+|the\s+)?([a-z][a-z\s]{2,40}?)(?=[,.;!?\n]|\s+(?:instead|please|under|below|within|without|no)\b|$)",
    re.IGNORECASE,
)

_INSTEAD_DISH_PATTERN = re.compile(
    r"\b(?:get|order|add|give\s+me|want|use|switch\s+to|try)\s+(?:a\s+|an\s+|the\s+)?([a-z][a-z\s]{2,40}?)\s+instead\b",
    re.IGNORECASE,
)

_REDUCE_QTY_PATTERN = re.compile(
    r"\b(?:reduce|change|lower|update|set|adjust|drop|ok(?:ay)?(?:\s*,)?\s+(?:make\s+it|do|just|only)|just|only|add|order)\s+(?:the\s+|my\s+)?(?:quantity|qty|it|to|for)?\s*(?:to\s+)?(\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\b(?:\s+(?:instead|is\s+fine|portions?|plates?))?",
    re.IGNORECASE,
)

_GENERIC_DISH_WORDS = {
    "something", "anything", "food", "meal", "lunch", "dinner", "breakfast",
    "snack", "snacks", "dessert", "spicy", "mild", "light", "nice", "good",
    "dish", "dishes", "item", "items", "portion", "portions", "plate", "plates",
    "order", "it", "them", "that", "this", "more", "extra", "some", "please",
    "vegetarian", "veg", "jain", "nonveg", "chinese", "indian", "whatever",
}

_QTY_DISH_PATTERN = re.compile(
    r"\b(?:order|add|get|give\s+me|want|bring|make\s+it|send|buy|need|have)\s+(?:me\s+)?(\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\s+(?:portions?\s+of\s+|plates?\s+of\s+|bowls?\s+of\s+|orders?\s+of\s+|x\s+)?([a-z][a-z\s]{2,40}?)(?=[,.;!?\n]|\s+(?:for|from|under|below|within|with|without|no|in|please|to|and)\b|$)",
    re.IGNORECASE,
)

_FOR_QTY_PATTERN = re.compile(
    r"\b([a-z][a-z\s]{2,35}?)\s+for\s+(two|three|four|five|six|\d{1,2})\b",
    re.IGNORECASE,
)

_MAKE_IT_QTY_PATTERN = re.compile(
    r"\b(?:make\s+it|set\s+(?:quantity|qty)\s+to|change\s+(?:it|quantity|qty)\s+to|bump\s+(?:it\s+)?to|update\s+(?:it\s+)?to)\s+(\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\b",
    re.IGNORECASE,
)

_CONFIRM_WORDS_PATTERN = re.compile(
    r"\b(?:yes|yep|yeah|confirm|confirmed|place\s+(?:my\s+|the\s+)?order|place\s+it|go\s+ahead|proceed|order\s+it|do\s+it|looks\s+good|haan)\b",
    re.IGNORECASE,
)
_NEGATIVE_WORDS_PATTERN = re.compile(
    r"\b(?:no|nope|don't|dont|cancel|wait|stop|change|swap|instead|not\s+yet)\b",
    re.IGNORECASE,
)

_STALE_WORDS_TO_STRIP = {
    "the", "my", "some", "a", "an", "for", "me", "of", "portion", "portions",
    "plate", "plates", "bowl", "bowls", "please", "office", "home", "lunch",
    "dinner", "breakfast", "extra", "more", "fresh", "hot", "spicy", "mild",
    "light", "nice", "good", "veg", "vegetarian", "nonveg", "jain", "egg",
}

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
        r"\b(?:under|below|within|upto|up\s+to|at\s+most|not\s+more\s+than|no\s+more\s+than|less\s+than|max(?:imum)?(?:\s+budget|\s+total|\s+price)?|budget(?:\s+of|\s+is|\s+cap|\s+to)?)\s*(?:rs\.?|inr|₹)?\s*([\d,]{2,8}(?:\.\d{1,2})?)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:₹|rs\.?|inr)\s*([\d,]{2,8}(?:\.\d{1,2})?)\s*(?:or\s+less|max(?:imum)?|budget|cap)\b",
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
                val = float(m.group(1).replace(",", ""))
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


def stricter_diet(diet_a: str | None, diet_b: str | None) -> str:
    """Return the stricter of two dietary preferences (never weaken a restriction)."""
    a = normalize_diet(diet_a) if diet_a else "nonveg"
    b = normalize_diet(diet_b) if diet_b else "nonveg"
    return a if DIET_STRICTNESS.get(a, 0) >= DIET_STRICTNESS.get(b, 0) else b


def extract_explicit_diet(text: str | None) -> str | None:
    """Extract the strictest explicit dietary preference stated in user text."""
    if not text:
        return None
    found: list[str] = []
    for diet_name, pattern in _DIET_EXPLICIT_PATTERNS:
        if pattern.search(text):
            found.append(diet_name)
    if not found:
        return None
    best = found[0]
    for d in found[1:]:
        best = stricter_diet(best, d)
    return best


def extract_explicit_allergens(text: str | None) -> list[str]:
    """Extract explicitly declared allergens from user message text (canonicalized)."""
    if not text:
        return []
    found: list[str] = []
    for match in _ALLERGEN_EXPLICIT_PATTERN.finditer(text):
        raw = match.group(1).strip().lower()
        for token in re.split(r"\s+", raw):
            if token in ALLERGEN_ALIASES:
                canonical = ALLERGEN_ALIASES[token]
                if canonical not in found:
                    found.append(canonical)
        if raw in ALLERGEN_ALIASES:
            canonical = ALLERGEN_ALIASES[raw]
            if canonical not in found:
                found.append(canonical)
    return found


def _parse_quantity_token(token: str) -> int | None:
    t = token.strip().lower()
    if t.isdigit():
        val = int(t)
        return val if 1 <= val <= 50 else None
    return _NUMBER_WORDS.get(t)


def _clean_dish_phrase(raw_phrase: str | None) -> str | None:
    if not raw_phrase:
        return None
    cleaned = re.sub(r"[^a-z\s]", " ", raw_phrase.lower())
    tokens = [t for t in cleaned.split() if t and t not in _STALE_WORDS_TO_STRIP]
    if not tokens:
        return None
    # Reject generic requests like "something spicy" or "portions"
    if all(t in _GENERIC_DISH_WORDS for t in tokens):
        return None
    # Singularize common trailing plural (e.g. "biryanis" -> "biryani")
    norm_tokens = [
        t[:-1] if len(t) > 4 and t.endswith("s") and not t.endswith("ss") else t
        for t in tokens
    ]
    return " ".join(norm_tokens[:4])


def extract_explicit_order_intent(text: str | None) -> tuple[int | None, str | None]:
    """Extract (requested_quantity, requested_dish_phrase) from a user message."""
    if not text:
        return None, None

    # Explicit swaps/replacements (e.g. "swap Paneer Biryani for Veg Dum Biryani")
    m_swap = _SWAP_DISH_PATTERN.search(text)
    if m_swap:
        dish = _clean_dish_phrase(m_swap.group(1))
        if dish is not None:
            return None, dish

    m_instead = _INSTEAD_DISH_PATTERN.search(text)
    if m_instead:
        dish = _clean_dish_phrase(m_instead.group(1))
        if dish is not None:
            return None, dish

    m = _QTY_DISH_PATTERN.search(text)
    if m:
        qty = _parse_quantity_token(m.group(1))
        dish = _clean_dish_phrase(m.group(2))
        if qty is not None and dish is not None:
            return qty, dish
        if qty is not None and "portion" in m.group(0).lower():
            return qty, None

    m_for = _FOR_QTY_PATTERN.search(text)
    if m_for:
        dish = _clean_dish_phrase(m_for.group(1))
        qty = _parse_quantity_token(m_for.group(2))
        if qty is not None and dish is not None:
            return qty, dish

    m_make = _MAKE_IT_QTY_PATTERN.search(text)
    if m_make:
        qty = _parse_quantity_token(m_make.group(1))
        if qty is not None:
            return qty, None

    m_red = _REDUCE_QTY_PATTERN.search(text)
    if m_red and any(w in text.lower() for w in ("reduce", "lower", "instead", "is fine", "only ", "just ", "portions", "plates", "change", "update", "adjust")):
        qty = _parse_quantity_token(m_red.group(1))
        if qty is not None:
            return qty, None

    return None, None


def assistant_asked_budget_approval(text: str | None) -> tuple[bool, float | None]:
    """Detect whether an assistant message asked to approve a budget increase.

    Only returns a proposed budget when a single unambiguous numeric amount is proposed.
    """
    if not text:
        return False, None
    asked = any(p.search(text) for p in _BUDGET_QUESTION_PATTERNS) and "?" in text
    if not asked:
        return False, None
    amounts: list[float] = []
    for m in _PROPOSED_BUDGET_AMOUNT.finditer(text):
        try:
            val = round(float(m.group(1).replace(",", "")), 2)
        except ValueError:
            continue
        if val not in amounts:
            amounts.append(val)
    if len(amounts) == 1:
        return True, amounts[0]
    return True, None


def is_affirmative_message(text: str | None) -> bool:
    if not text:
        return False
    return bool(_CONFIRM_WORDS_PATTERN.search(text)) and not bool(_NEGATIVE_WORDS_PATTERN.search(text))


def dish_matches_intent(dish_name: str, intent_phrase: str | None) -> bool:
    """Return True if a cart dish name matches the user's explicit requested dish phrase."""
    if not intent_phrase:
        return True
    dish_low = re.sub(r"[^a-z\s]", " ", dish_name.lower())
    dish_tokens = {
        t[:-1] if len(t) > 4 and t.endswith("s") and not t.endswith("ss") else t
        for t in dish_low.split()
        if t
    }
    intent_tokens = [t for t in intent_phrase.lower().split() if t]
    if not intent_tokens:
        return True
    return all(tok in dish_tokens for tok in intent_tokens)


@dataclass
class ConversationConstraintState:
    """Deterministic multi-turn constraints & pending order intent derived from chat history."""

    effective_diet: str
    effective_allergens: list[str]
    explicit_diet: str | None = None
    explicit_allergens: list[str] = field(default_factory=list)
    active_budget_inr: float | None = None
    budget_conflict_pending: bool = False
    proposed_budget_inr: float | None = None
    budget_approved_only: bool = False
    budget_approval_needs_amount: bool = False
    pending_quantity: int | None = None
    pending_dish_phrase: str | None = None
    latest_intent_at: datetime | None = None
    latest_restriction_at: datetime | None = None
    latest_budget_change_at: datetime | None = None
    awaiting_fresh_preview: bool = False
    ambiguous_conversation: bool = False


def resolve_conversation_state(
    messages: Iterable[tuple[str, str, datetime | None]],
    *,
    profile_diet: str | None = "veg",
    profile_allergens: Iterable[str] | None = None,
) -> ConversationConstraintState:
    """Replay chronological (role, content, created_at) messages into strict backend constraints."""
    base_diet = normalize_diet(profile_diet)
    explicit_diet: str | None = None
    explicit_allergens: list[str] = []
    active_budget: float | None = None
    budget_conflict_pending = False
    proposed_budget: float | None = None
    budget_approved_only = False
    budget_approval_needs_amount = False
    pending_qty: int | None = None
    pending_dish: str | None = None
    latest_intent_at: datetime | None = None
    latest_restriction_at: datetime | None = None
    latest_budget_change_at: datetime | None = None
    awaiting_fresh_preview = False

    prev_assistant_budget_asked = False
    prev_assistant_proposed_budget: float | None = None
    prev_assistant_has_preview = False

    for role, content, created_at in messages:
        if not content:
            continue
        if role == "assistant":
            asked, prop = assistant_asked_budget_approval(content)
            prev_assistant_budget_asked = asked
            prev_assistant_proposed_budget = prop
            if asked:
                budget_conflict_pending = True
                proposed_budget = prop
            has_preview_summary = (
                "confirmation" in content.lower()
                and ("total" in content.lower() or "₹" in content)
                and not asked
            )
            if has_preview_summary:
                prev_assistant_has_preview = True
                awaiting_fresh_preview = False
                budget_conflict_pending = False
            continue

        if role != "user":
            continue

        # 1. Accumulate stricter diet & allergen restrictions (never weaken across turns)
        d = extract_explicit_diet(content)
        if d is not None:
            explicit_diet = stricter_diet(explicit_diet, d) if explicit_diet else d
            latest_restriction_at = created_at

        algs = extract_explicit_allergens(content)
        if algs:
            for a in algs:
                if a not in explicit_allergens:
                    explicit_allergens.append(a)
            latest_restriction_at = created_at

        # 2. Check if user is answering a budget-approval question (distinct from order confirmation!)
        if prev_assistant_budget_asked and is_affirmative_message(content):
            explicit_budget = extract_explicit_budget_inr(content)
            if explicit_budget is not None:
                active_budget = explicit_budget
                budget_approval_needs_amount = False
            elif prev_assistant_proposed_budget is not None:
                active_budget = prev_assistant_proposed_budget
                budget_approval_needs_amount = False
            else:
                # Never silently remove the budget limit when no unambiguous amount was proposed!
                budget_approval_needs_amount = True
            budget_approved_only = True
            budget_conflict_pending = False
            awaiting_fresh_preview = True
            latest_budget_change_at = created_at
            prev_assistant_budget_asked = False
            prev_assistant_proposed_budget = None
            prev_assistant_has_preview = False
            continue

        # 3. Track explicit budget updates or overrides
        explicit_budget = extract_explicit_budget_inr(content)
        if explicit_budget is not None:
            if active_budget != explicit_budget:
                latest_budget_change_at = created_at
                awaiting_fresh_preview = True
            active_budget = explicit_budget
            budget_conflict_pending = False
            budget_approved_only = False
            budget_approval_needs_amount = False
        elif active_budget is not None and is_budget_override_requested(content):
            # Only clear an existing budget when the user explicitly requests removing/ignoring it.
            active_budget = None
            latest_budget_change_at = created_at
            budget_conflict_pending = False
            budget_approved_only = True
            budget_approval_needs_amount = False
            awaiting_fresh_preview = True

        # 4. Track explicit dish/quantity order intent
        qty, dish_phrase = extract_explicit_order_intent(content)
        if qty is not None or dish_phrase is not None:
            if qty is not None:
                pending_qty = qty
            if dish_phrase is not None:
                pending_dish = dish_phrase
            latest_intent_at = created_at
            budget_approved_only = False
            awaiting_fresh_preview = True
            prev_assistant_has_preview = False
        elif prev_assistant_has_preview and is_affirmative_message(content):
            # User explicitly confirmed a previewed order (not a budget question!)
            budget_approved_only = False
            budget_approval_needs_amount = False

        prev_assistant_budget_asked = False
        prev_assistant_proposed_budget = None

    effective_diet = stricter_diet(base_diet, explicit_diet) if explicit_diet else base_diet
    effective_allergens = normalize_allergens(list(profile_allergens or []) + explicit_allergens)
    return ConversationConstraintState(
        effective_diet=effective_diet,
        effective_allergens=effective_allergens,
        explicit_diet=explicit_diet,
        explicit_allergens=explicit_allergens,
        active_budget_inr=active_budget,
        budget_conflict_pending=budget_conflict_pending,
        proposed_budget_inr=proposed_budget,
        budget_approved_only=budget_approved_only,
        budget_approval_needs_amount=budget_approval_needs_amount,
        pending_quantity=pending_qty,
        pending_dish_phrase=pending_dish,
        latest_intent_at=latest_intent_at,
        latest_restriction_at=latest_restriction_at,
        latest_budget_change_at=latest_budget_change_at,
        awaiting_fresh_preview=awaiting_fresh_preview,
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
