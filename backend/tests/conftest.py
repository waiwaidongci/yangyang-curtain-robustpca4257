import os

os.environ.setdefault("DATABASE_URL", "postgresql://lab@127.0.0.1:17788/labtest")
os.environ.setdefault("REDIS_URL", "redis://127.0.0.1:6379/0")
os.environ.setdefault("JWT_SECRET", "test-secret-test-secret-test-secret-0123456789")
os.environ.setdefault("SEED_DEMO", "false")
os.environ.setdefault("DEMO_PASSWORD", "Local-curtain-2026!")

import pytest
from fastapi.testclient import TestClient

from src.app import app
from src.cache import client as redis_client
from src.database import migrate, pool
from src.domain.fixture import sample_rows
from src.enums import Role
from src.models import users
from src.security import password_digest
from src.services.compute import process_one


PASSWORD = "Local-curtain-2026!"


@pytest.fixture(scope="session", autouse=True)
def schema():
    pool.open(wait=True)
    with pool.connection():
        migrate()
    yield
    pool.close()


@pytest.fixture(autouse=True)
def reset_pool():
    # A failure inside one request must not poison the shared pool for later tests.
    pool.check()
    # Clear fixed-window rate-limit buckets so login and write quotas stay fresh.
    for key in redis_client.scan_iter("quota:*"):
        redis_client.delete(key)
    yield
    pool.check()


@pytest.fixture(autouse=True)
def clean_tables():
    with pool.connection() as conn:
        # Truncate keeps the schema in place so idle pool connections never hold
        # a conflicting schema lock against the next test's reset.
        conn.execute(
            "TRUNCATE TABLE audit_events, signoffs, run_lineage, reviews, runs, "
            "loan_swatches, datasets, users RESTART IDENTITY CASCADE"
        )
        for role in Role:
            users.insert(conn, role.value, role.value, password_digest(PASSWORD))
    yield


@pytest.fixture
def client():
    # No context manager: entering it would run lifespan shutdown and close the
    # shared connection pool between tests. Migration and pool setup live above.
    yield TestClient(app)


def login(client, role):
    response = client.post("/api/auth/login", json={"username": role, "password": PASSWORD})
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


def auth_headers(client, role):
    return {"Authorization": f"Bearer {login(client, role)}"}


def make_dataset(client, role, name, rows):
    response = client.post(
        "/api/curtain-inspection-segments",
        headers=auth_headers(client, role),
        json={"name": name, "rows": rows},
    )
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture
def rows():
    return sample_rows()


def run_to_completion(client, headers, dataset_id, parameters=None):
    payload = {"dataset_id": dataset_id}
    if parameters is not None:
        payload["parameters"] = parameters
    response = client.post("/api/runs", headers=headers, json=payload)
    assert response.status_code == 202, response.text
    run_id = response.json()["id"]
    assert process_one() is True
    detail = client.get(f"/api/runs/{run_id}", headers=headers).json()
    assert detail["state"] == "succeeded", detail
    return detail


def approve(client, reviewer_headers, run_id):
    response = client.put(
        f"/api/runs/{run_id}/review",
        headers=reviewer_headers,
        json={"verdict": "approve", "note": "Baseline share clears the handoff threshold."},
    )
    assert response.status_code == 200, response.text
    return response
