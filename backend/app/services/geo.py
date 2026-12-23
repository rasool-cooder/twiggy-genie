"""Geographic distance and delivery ETA helpers."""

from __future__ import annotations

import math

# Approximate city centers for the 6 dataset cities (used when user has not set lat/lng)
CITY_CENTERS: dict[str, tuple[float, float]] = {
    "bengaluru": (12.9716, 77.5946),
    "mumbai": (19.0760, 72.8777),
    "delhi": (28.6139, 77.2090),
    "hyderabad": (17.3850, 78.4867),
    "chennai": (13.0827, 80.2707),
    "pune": (18.5204, 73.8567),
}


def resolve_user_coords(
    city: str | None, lat: float | None = None, lng: float | None = None
) -> tuple[float, float]:
    """Use user coordinates if provided; otherwise fall back to city center."""
    if lat is not None and lng is not None:
        return float(lat), float(lng)
    if city:
        coords = CITY_CENTERS.get(city.strip().lower())
        if coords is not None:
            return coords
    return CITY_CENTERS["bengaluru"]


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Great-circle distance between two lat/lng points in kilometres."""
    r = 6371.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lng2 - lng1)

    a = (
        math.sin(dphi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    )
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return round(r * c, 2)


def calculate_delivery_eta_minutes(
    prep_minutes: int, distance_km: float
) -> int:
    """Delivery ETA = preparation time + distance-based urban travel time.

    Uses ~17 km/h effective urban delivery speed (3.5 min/km) plus a 3 min
    rider pickup buffer, capped at a minimum 5 min travel leg.
    """
    travel_minutes = max(5, round(distance_km * 3.5 + 3))
    return int(prep_minutes) + int(travel_minutes)
