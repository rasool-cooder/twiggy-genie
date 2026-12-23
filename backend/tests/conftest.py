"""Shared pytest fixtures for Twiggy Genie backend tests.

Creates an isolated temporary SQLite database and seeds it with the real
120 restaurants and 3,000 dishes dataset so every test verifies real queries
and real guardrails without touching dev data.
"""

from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile

# Configure isolated test DB BEFORE importing app modules.
_TMP_DIR = tempfile.TemporaryDirectory()
_TEST_DB_PATH = Path(_TMP_DIR.name) / "test_twiggy.db"
os.environ["DATABASE_URL"] = f"sqlite:///{_TEST_DB_PATH.as_posix()}"
os.environ["JWT_SECRET_KEY"] = "test-secret-key-for-pytest-only-32bytes"
os.environ["ORDER_SIM_INTERVAL_SECONDS"] = "0"  # deterministic status in unit tests

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi.testclient import TestClient
import pytest

from app.database import SessionLocal, engine, init_db
from app.main import create_app
from scripts.import_dataset import import_dataset


@pytest.fixture(scope="session", autouse=True)
def seed_test_db():
    init_db()
    dataset_dir = BACKEND_DIR.parent / "data" / "raw" / "twiggy_genie_v1"
    stats = import_dataset(dataset_dir=dataset_dir, verbose=False)
    assert stats.restaurants_inserted == 120
    assert stats.dishes_inserted == 3000
    yield
    engine.dispose()


@pytest.fixture(scope="session")
def client():
    with TestClient(create_app()) as tc:
        yield tc


@pytest.fixture()
def db_session():
    with SessionLocal() as db:
        yield db


def make_eval_token(
    client: TestClient,
    *,
    diet: str = "veg",
    allergens: list[str] | None = None,
    city: str = "Bengaluru",
    budget: float = 500,
) -> str:
    resp = client.post(
        "/api/eval/token",
        json={
            "diet": diet,
            "allergens": allergens or [],
            "city": city,
            "budget": budget,
        },
    )
    assert resp.status_code == 200, resp.text
    token = resp.json()["token"]
    assert token
    return token


def auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}
