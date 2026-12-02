"""Exercise JWT registration, login, and protected identity with PostgreSQL."""

from datetime import datetime, timedelta, timezone
import logging

import jwt
import pytest

from app.auth import TOKEN_AUDIENCE, TOKEN_ISSUER
from app.models import User
from app.security import verify_password


pytestmark = [pytest.mark.integration, pytest.mark.database]
TEST_SECRET = "integration-test-jwt-secret-with-at-least-thirty-two-bytes"


@pytest.fixture(autouse=True)
def jwt_secret(monkeypatch):
    monkeypatch.setenv("JWT_SECRET_KEY", TEST_SECRET)


def test_register_login_and_authorized_request(
    user_client, user_payload, db_session, caplog,
):
    with caplog.at_level(logging.INFO):
        registered = user_client.post("/register", json=user_payload)

    assert registered.status_code == 201
    public = registered.json()
    assert set(public) == {"id", "username", "email", "created_at"}
    stored = db_session.get(User, public["id"])
    assert verify_password(user_payload["password"], stored.password_hash)
    assert stored.password_hash.startswith("$argon2id$")

    response = user_client.post("/login", json={
        "email": user_payload["email"], "password": user_payload["password"],
    })
    assert response.status_code == 200
    assert set(response.json()) == {"access_token", "token_type"}
    assert response.json()["token_type"] == "bearer"
    token = response.json()["access_token"]
    assert token.count(".") == 2

    identity = user_client.get("/me", headers={"Authorization": f"Bearer {token}"})
    assert identity.status_code == 200
    assert identity.json() == public
    for secret in (user_payload["password"], stored.password_hash, token):
        assert secret not in registered.text
        assert secret not in identity.text
        assert secret not in caplog.text


def test_duplicate_registration_and_invalid_registration_are_rejected(
    user_client, user_payload, db_session,
):
    first = user_client.post("/register", json=user_payload)
    assert first.status_code == 201
    assert user_client.post("/register", json=user_payload).status_code == 409

    short = user_client.post("/register", json={
        **user_payload, "username": user_payload["username"] + "_new",
        "email": "new_" + user_payload["email"], "password": "short",
    })
    assert short.status_code == 422
    assert short.json() == {"error": "Invalid user data."}
    assert "short" not in short.text
    assert db_session.query(User).filter(User.email == "new_" + user_payload["email"]).first() is None

    bad_email = user_client.post("/register", json={
        **user_payload, "username": user_payload["username"] + "_another",
        "email": "not-an-email",
    })
    assert bad_email.status_code == 422
    assert bad_email.json() == {"error": "Invalid user data."}


@pytest.mark.parametrize("identity", ["email", "username"])
def test_login_rejects_wrong_password_and_unknown_account(
    user_client, user_payload, identity,
):
    assert user_client.post("/register", json=user_payload).status_code == 201
    wrong = user_client.post("/login", json={
        identity: user_payload[identity], "password": "wrong password",
    })
    unknown = user_client.post("/login", json={
        identity: "unknown_" + user_payload[identity],
        "password": "wrong password",
    })
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json() == {"error": "Invalid credentials."}


@pytest.mark.parametrize("header", [None, "Basic abc", "Bearer nonsense"])
def test_me_requires_valid_bearer_token(user_client, header):
    headers = {} if header is None else {"Authorization": header}
    response = user_client.get("/me", headers=headers)
    assert response.status_code == 401
    assert response.json() == {"error": "Invalid authentication credentials."}
    assert response.headers["www-authenticate"] == "Bearer"


def test_me_rejects_tampered_expired_and_nonexistent_subject_tokens(
    user_client, user_payload,
):
    public = user_client.post("/register", json=user_payload).json()
    token = user_client.post("/login", json={
        "email": user_payload["email"], "password": user_payload["password"],
    }).json()["access_token"]
    now = datetime.now(timezone.utc)
    claims = {
        "sub": str(public["id"]), "iat": now, "exp": now + timedelta(minutes=5),
        "iss": TOKEN_ISSUER, "aud": TOKEN_AUDIENCE,
    }
    expired = jwt.encode({
        **claims, "iat": now - timedelta(hours=2), "exp": now - timedelta(hours=1),
    }, TEST_SECRET, algorithm="HS256")
    nonexistent = jwt.encode(
        {**claims, "sub": "2147483647"}, TEST_SECRET, algorithm="HS256",
    )
    for invalid in (token + "x", expired, nonexistent):
        response = user_client.get(
            "/me", headers={"Authorization": f"Bearer {invalid}"},
        )
        assert response.status_code == 401
        assert response.json() == {"error": "Invalid authentication credentials."}


def test_missing_jwt_secret_rejects_login_without_issuing_token(
    user_client, user_payload, monkeypatch,
):
    assert user_client.post("/register", json=user_payload).status_code == 201
    monkeypatch.delenv("JWT_SECRET_KEY")

    response = user_client.post("/login", json={
        "email": user_payload["email"], "password": user_payload["password"],
    })
    assert response.status_code == 503
    assert response.json() == {"error": "Authentication unavailable."}
    assert "access_token" not in response.text


def test_login_validation_omits_submitted_password(user_client, user_payload):
    secret = "password-from-malformed-body"
    response = user_client.post(
        "/login", content='{"password":"' + secret + '",',
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 422
    assert response.json() == {"error": "Invalid user data."}
    assert secret not in response.text

    both = user_client.post("/login", json={
        "email": user_payload["email"], "username": user_payload["username"],
        "password": user_payload["password"],
    })
    assert both.status_code == 422
    assert both.json() == {"error": "Invalid user data."}
