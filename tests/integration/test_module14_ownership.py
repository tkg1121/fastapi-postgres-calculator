"""Verify JWT protection and user ownership for calculation BREAD routes."""

from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.calculations import CalculationFactory
from app.models import Calculation


pytestmark = [pytest.mark.integration, pytest.mark.database]
JWT_TEST_SECRET = "module14-ownership-tests-secret-with-at-least-thirty-two-bytes"


@pytest.fixture(autouse=True)
def jwt_secret(monkeypatch):
    monkeypatch.setenv("JWT_SECRET_KEY", JWT_TEST_SECRET)


def _account(client, payload):
    registered = client.post("/register", json=payload)
    assert registered.status_code == 201
    token = client.post("/login", json={
        "email": payload["email"], "password": payload["password"],
    })
    assert token.status_code == 200
    return registered.json()["id"], {"Authorization": "Bearer " + token.json()["access_token"]}


@pytest.fixture
def two_accounts(user_client, user_payload):
    first = _account(user_client, user_payload)
    second_payload = {
        "username": "other_" + uuid4().hex[:12],
        "email": "other_" + uuid4().hex[:12] + "@example.com",
        "password": "Another long test password!",
    }
    second = _account(user_client, second_payload)
    return first, second


@pytest.mark.parametrize("method,path,body", [
    ("get", "/calculations", None),
    ("post", "/calculations", {"type": "add", "a": 2, "b": 3}),
    ("get", "/calculations/1", None),
    ("put", "/calculations/1", {"type": "add", "a": 2, "b": 3}),
    ("delete", "/calculations/1", None),
])
def test_all_calculation_routes_require_bearer(user_client, method, path, body):
    options = {} if body is None else {"json": body}
    response = getattr(user_client, method)(path, **options)
    assert response.status_code == 401
    assert response.json() == {"error": "Invalid authentication credentials."}
    assert response.headers["www-authenticate"] == "Bearer"

    forged = getattr(user_client, method)(
        path, headers={"Authorization": "Bearer invalid-token"}, **options,
    )
    assert forged.status_code == 401


def test_bread_is_scoped_to_token_owner(user_client, db_session, two_accounts):
    (first_id, first_headers), (second_id, second_headers) = two_accounts
    created = user_client.post(
        "/calculations", headers=first_headers,
        json={"type": "add", "a": 12, "b": 8},
    )
    assert created.status_code == 201
    first_record = created.json()
    record_id = first_record["id"]
    assert first_record["result"] == 20
    assert "user_id" not in first_record
    assert db_session.get(Calculation, record_id).user_id == first_id

    second_record = user_client.post(
        "/calculations", headers=second_headers,
        json={"type": "multiply", "a": 2, "b": 3},
    )
    assert second_record.status_code == 201
    assert db_session.get(Calculation, second_record.json()["id"]).user_id == second_id
    assert user_client.get("/calculations", headers=first_headers).json() == [first_record]
    assert user_client.get("/calculations", headers=second_headers).json() == [second_record.json()]
    assert user_client.get(f"/calculations/{record_id}", headers=first_headers).json() == first_record

    path = f"/calculations/{record_id}"
    for method, options in [
        ("get", {}),
        ("put", {"json": {"type": "subtract", "a": 9, "b": 4}}),
        ("delete", {}),
    ]:
        forbidden = getattr(user_client, method)(path, headers=second_headers, **options)
        assert forbidden.status_code == 404
        assert forbidden.json() == {"error": "Calculation not found."}
    assert user_client.get(path, headers=first_headers).json() == first_record

    edited = user_client.put(
        path, headers=first_headers,
        json={"type": "multiply", "a": 7, "b": 8},
    )
    assert edited.status_code == 200
    assert edited.json() == {
        **first_record, "type": "multiply", "a": 7.0, "b": 8.0, "result": 56.0,
    }
    assert db_session.get(Calculation, record_id).user_id == first_id
    assert user_client.delete(path, headers=first_headers).status_code == 204
    assert user_client.get(path, headers=first_headers).status_code == 404


def test_unowned_legacy_record_is_preserved_but_invisible(user_client, db_session, two_accounts):
    (_, first_headers), (_, second_headers) = two_accounts
    legacy = CalculationFactory.create("add", 2, 3)
    db_session.add(legacy)
    db_session.flush()
    assert legacy.user_id is None
    path = f"/calculations/{legacy.id}"

    for headers in (first_headers, second_headers):
        assert user_client.get("/calculations", headers=headers).json() == []
        assert user_client.get(path, headers=headers).status_code == 404
        assert user_client.put(
            path, headers=headers, json={"type": "add", "a": 9, "b": 8},
        ).status_code == 404
        assert user_client.delete(path, headers=headers).status_code == 404
    assert db_session.get(Calculation, legacy.id).result == 5


def test_owner_is_taken_from_token_not_request_body(user_client, db_session, two_accounts):
    (_, first_headers), (second_id, _) = two_accounts
    injected = user_client.post(
        "/calculations", headers=first_headers,
        json={"type": "add", "a": 1, "b": 2, "user_id": second_id},
    )
    assert injected.status_code == 422
    assert injected.json() == {"error": "Invalid calculation data."}
    assert db_session.scalars(select(Calculation).where(Calculation.user_id == second_id)).all() == []


def test_database_foreign_key_rejects_unknown_owner(db_session):
    record = CalculationFactory.create("add", 2, 3)
    record.user_id = 2147483647
    db_session.add(record)
    with pytest.raises(IntegrityError) as failure:
        db_session.flush()
    assert failure.value.orig.sqlstate == "23503"
    db_session.rollback()
