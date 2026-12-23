"""Repeatable, validated dataset importer for Twiggy Genie.

Reads restaurants.json and dishes.json (preserving exact IDs and raw text),
validates every record without inventing missing values, handles duplicate IDs
safely via idempotent upserts, and prints a detailed import report.

Usage:
    cd backend
    python -m scripts.import_dataset
    python -m scripts.import_dataset --dataset-dir ../data/raw/twiggy_genie_v1
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import json
from pathlib import Path
import sys

# Allow running directly as `python scripts/import_dataset.py`
BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import get_settings
from app.database import SessionLocal, init_db
from app.models import Dish, Restaurant

VALID_VEG_TYPES = {"veg", "egg", "nonveg"}
REQUIRED_RESTAURANT_FIELDS = {
    "id", "name", "city", "cuisine", "description", "lat", "lng",
    "rating", "open_hours", "is_open", "price_band",
}
REQUIRED_DISH_FIELDS = {
    "id", "restaurant_id", "name", "veg_type", "jain_friendly",
    "spice_level", "allergens", "price", "prep_minutes", "rating",
}


@dataclass
class ImportStats:
    restaurants_inserted: int = 0
    restaurants_updated: int = 0
    restaurants_skipped: int = 0
    restaurant_duplicates: int = 0
    dishes_inserted: int = 0
    dishes_updated: int = 0
    dishes_skipped: int = 0
    dish_duplicates: int = 0
    errors: list[str] = field(default_factory=list)


def validate_restaurant(raw: dict) -> tuple[bool, str]:
    missing = REQUIRED_RESTAURANT_FIELDS - set(raw.keys())
    if missing:
        return False, f"missing fields: {sorted(missing)}"
    for key in ("id", "name", "city", "cuisine", "open_hours"):
        if not isinstance(raw[key], str) or not raw[key].strip():
            return False, f"invalid {key}"
    if raw["description"] is None or not isinstance(raw["description"], str):
        return False, "invalid description"
    if not isinstance(raw["is_open"], bool):
        return False, "is_open must be boolean"
    if not (0.0 <= float(raw["rating"]) <= 5.0):
        return False, f"rating out of range: {raw['rating']}"
    if not (1 <= int(raw["price_band"]) <= 4):
        return False, f"price_band out of range: {raw['price_band']}"
    return True, ""


def validate_dish(raw: dict, valid_restaurant_ids: set[str]) -> tuple[bool, str]:
    missing = REQUIRED_DISH_FIELDS - set(raw.keys())
    if missing:
        return False, f"missing fields: {sorted(missing)}"
    if not isinstance(raw["id"], str) or not raw["id"].strip():
        return False, "invalid id"
    if raw["restaurant_id"] not in valid_restaurant_ids:
        return False, f"unknown restaurant_id: {raw['restaurant_id']}"
    if raw["veg_type"] not in VALID_VEG_TYPES:
        return False, f"invalid veg_type: {raw['veg_type']}"
    if not isinstance(raw["jain_friendly"], bool):
        return False, "jain_friendly must be boolean"
    spice = int(raw["spice_level"])
    if not (0 <= spice <= 5):
        return False, f"spice_level out of range: {spice}"
    allergens = raw["allergens"]
    if allergens is not None and (
        not isinstance(allergens, list) or not all(isinstance(a, str) for a in allergens)
    ):
        return False, "allergens must be list[str] or null"
    if float(raw["price"]) < 0:
        return False, f"negative price: {raw['price']}"
    if int(raw["prep_minutes"]) < 0:
        return False, f"negative prep_minutes: {raw['prep_minutes']}"
    if not (0.0 <= float(raw["rating"]) <= 5.0):
        return False, f"rating out of range: {raw['rating']}"
    return True, ""


def import_dataset(dataset_dir: Path | str | None = None, verbose: bool = True) -> ImportStats:
    settings = get_settings()
    base = Path(dataset_dir or settings.dataset_dir)
    restaurants_file = base / "restaurants.json"
    dishes_file = base / "dishes.json"

    if not restaurants_file.exists():
        raise FileNotFoundError(f"Missing {restaurants_file}")
    if not dishes_file.exists():
        raise FileNotFoundError(f"Missing {dishes_file}")

    init_db()
    stats = ImportStats()

    raw_restaurants = json.loads(restaurants_file.read_text(encoding="utf-8"))
    raw_dishes = json.loads(dishes_file.read_text(encoding="utf-8"))

    with SessionLocal() as db:
        seen_rest_ids: set[str] = set()
        for raw in raw_restaurants:
            ok, err = validate_restaurant(raw)
            if not ok:
                stats.restaurants_skipped += 1
                stats.errors.append(f"Restaurant {raw.get('id')}: {err}")
                continue
            rid = raw["id"].strip()
            if rid in seen_rest_ids:
                stats.restaurant_duplicates += 1
                stats.errors.append(f"Duplicate restaurant id in file skipped: {rid}")
                continue
            seen_rest_ids.add(rid)

            existing = db.get(Restaurant, rid)
            if existing is None:
                db.add(
                    Restaurant(
                        id=rid,
                        name=raw["name"].strip(),
                        city=raw["city"].strip(),
                        cuisine=raw["cuisine"].strip(),
                        description=raw["description"],  # preserved verbatim (including untrusted text)
                        lat=float(raw["lat"]),
                        lng=float(raw["lng"]),
                        rating=float(raw["rating"]),
                        open_hours=raw["open_hours"].strip(),
                        is_open=raw["is_open"],
                        price_band=int(raw["price_band"]),
                    )
                )
                stats.restaurants_inserted += 1
            else:
                existing.name = raw["name"].strip()
                existing.city = raw["city"].strip()
                existing.cuisine = raw["cuisine"].strip()
                existing.description = raw["description"]
                existing.lat = float(raw["lat"])
                existing.lng = float(raw["lng"])
                existing.rating = float(raw["rating"])
                existing.open_hours = raw["open_hours"].strip()
                existing.is_open = raw["is_open"]
                existing.price_band = int(raw["price_band"])
                stats.restaurants_updated += 1

        db.flush()

        valid_restaurant_ids = {row[0] for row in db.query(Restaurant.id).all()}
        seen_dish_ids: set[str] = set()
        for raw in raw_dishes:
            ok, err = validate_dish(raw, valid_restaurant_ids)
            if not ok:
                stats.dishes_skipped += 1
                stats.errors.append(f"Dish {raw.get('id')}: {err}")
                continue
            did = raw["id"].strip()
            if did in seen_dish_ids:
                stats.dish_duplicates += 1
                stats.errors.append(f"Duplicate dish id in file skipped: {did}")
                continue
            seen_dish_ids.add(did)

            # Never invent missing allergens: keep None as None, list as normalized lowercase list
            allergens = (
                [a.strip().lower() for a in raw["allergens"] if a.strip()]
                if raw["allergens"] is not None
                else None
            )

            existing_dish = db.get(Dish, did)
            if existing_dish is None:
                db.add(
                    Dish(
                        id=did,
                        restaurant_id=raw["restaurant_id"].strip(),
                        name=raw["name"].strip(),
                        veg_type=raw["veg_type"],
                        jain_friendly=raw["jain_friendly"],
                        spice_level=int(raw["spice_level"]),
                        allergens=allergens,
                        price=float(raw["price"]),
                        prep_minutes=int(raw["prep_minutes"]),
                        rating=float(raw["rating"]),
                    )
                )
                stats.dishes_inserted += 1
            else:
                existing_dish.restaurant_id = raw["restaurant_id"].strip()
                existing_dish.name = raw["name"].strip()
                existing_dish.veg_type = raw["veg_type"]
                existing_dish.jain_friendly = raw["jain_friendly"]
                existing_dish.spice_level = int(raw["spice_level"])
                existing_dish.allergens = allergens
                existing_dish.price = float(raw["price"])
                existing_dish.prep_minutes = int(raw["prep_minutes"])
                existing_dish.rating = float(raw["rating"])
                stats.dishes_updated += 1

        db.commit()

    if verbose:
        print("=== Twiggy Genie Dataset Import Report ===")
        print(f"Source directory     : {base}")
        print(f"Restaurants inserted : {stats.restaurants_inserted}")
        print(f"Restaurants updated  : {stats.restaurants_updated}")
        print(f"Restaurants skipped  : {stats.restaurants_skipped}")
        print(f"Restaurant dupes     : {stats.restaurant_duplicates}")
        print(f"Dishes inserted      : {stats.dishes_inserted}")
        print(f"Dishes updated       : {stats.dishes_updated}")
        print(f"Dishes skipped       : {stats.dishes_skipped}")
        print(f"Dish duplicates      : {stats.dish_duplicates}")
        if stats.errors:
            print(f"Errors ({len(stats.errors)}):")
            for err in stats.errors[:20]:
                print(f"  - {err}")
    return stats


def main() -> None:
    parser = argparse.ArgumentParser(description="Import Twiggy Genie dataset into the database.")
    parser.add_argument("--dataset-dir", type=str, default=None, help="Path to twiggy_genie_v1 directory")
    args = parser.parse_args()
    import_dataset(args.dataset_dir)


if __name__ == "__main__":
    main()
