"""JWT signing, required claims, expiry, and configuration checks."""

from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
import jwt
from jwt.exceptions import InvalidTokenError
import pytest

from app.auth import (
    TOKEN_AUDIENCE, TOKEN_ISSUER, create_access_token, decode_access_token,
)


TEST_SECRET = "unit-test-jwt-secret-with-more-than-sixty-four-random-looking-test-bytes"


@pytest.fixture(autouse=True)
def jwt_secret(monkeypatch):
    monkeypatch.setenv("JWT_SECRET_KEY", TEST_SECRET)


def test_access_token_has_signed_identity_and_short_expiry():
    issued_at = datetime.now(timezone.utc)
    token = create_access_token(42, now=issued_at)

    claims = jwt.decode(
        token, TEST_SECRET, algorithms=["HS256"],
        audience=TOKEN_AUDIENCE, issuer=TOKEN_ISSUER,
    )
    assert claims["sub"] == "42"
    assert claims["exp"] - claims["iat"] == 30 * 60
    assert decode_access_token(token) == 42


@pytest.mark.parametrize("secret", ["", "too-short"])
def test_missing_or_short_secret_rejects_token_creation(monkeypatch, secret):
    monkeypatch.setenv("JWT_SECRET_KEY", secret)

    with pytest.raises(HTTPException) as error:
        create_access_token(1)

    assert error.value.status_code == 503
    assert error.value.detail == "Authentication unavailable."


def test_expired_access_token_is_rejected():
    token = create_access_token(
        1, now=datetime.now(timezone.utc) - timedelta(minutes=31),
    )

    with pytest.raises(jwt.ExpiredSignatureError):
        decode_access_token(token)


def test_token_signed_with_another_secret_is_rejected(monkeypatch):
    token = create_access_token(1)
    monkeypatch.setenv("JWT_SECRET_KEY", "another-secret-longer-than-thirty-two-bytes")

    with pytest.raises(jwt.InvalidSignatureError):
        decode_access_token(token)


@pytest.mark.parametrize("claims", [
    {"sub": "1", "iat": 1, "iss": TOKEN_ISSUER, "aud": TOKEN_AUDIENCE},
    {"sub": "1", "exp": 9999999999, "iss": TOKEN_ISSUER, "aud": TOKEN_AUDIENCE},
    {"sub": "1", "iat": 1, "exp": 9999999999, "aud": TOKEN_AUDIENCE},
    {"sub": "1", "iat": 1, "exp": 9999999999, "iss": TOKEN_ISSUER},
    {"iat": 1, "exp": 9999999999, "iss": TOKEN_ISSUER, "aud": TOKEN_AUDIENCE},
])
def test_missing_required_claim_is_rejected(claims):
    token = jwt.encode(claims, TEST_SECRET, algorithm="HS256")

    with pytest.raises(InvalidTokenError):
        decode_access_token(token)


@pytest.mark.parametrize("subject", ["abc", "0", "-1", "1.5", ""])
def test_nonpositive_or_nonnumeric_subject_is_rejected(subject):
    now = datetime.now(timezone.utc)
    token = jwt.encode({
        "sub": subject, "iat": now, "exp": now + timedelta(minutes=5),
        "iss": TOKEN_ISSUER, "aud": TOKEN_AUDIENCE,
    }, TEST_SECRET, algorithm="HS256")

    with pytest.raises(InvalidTokenError):
        decode_access_token(token)


@pytest.mark.parametrize("claim,wrong_value", [
    ("iss", "another-issuer"), ("aud", "another-audience"),
])
def test_wrong_issuer_or_audience_is_rejected(claim, wrong_value):
    now = datetime.now(timezone.utc)
    payload = {
        "sub": "1", "iat": now, "exp": now + timedelta(minutes=5),
        "iss": TOKEN_ISSUER, "aud": TOKEN_AUDIENCE,
    }
    payload[claim] = wrong_value
    token = jwt.encode(payload, TEST_SECRET, algorithm="HS256")

    with pytest.raises(InvalidTokenError):
        decode_access_token(token)


def test_unapproved_signing_algorithm_is_rejected():
    now = datetime.now(timezone.utc)
    token = jwt.encode({
        "sub": "1", "iat": now, "exp": now + timedelta(minutes=5),
        "iss": TOKEN_ISSUER, "aud": TOKEN_AUDIENCE,
    }, TEST_SECRET, algorithm="HS512")

    with pytest.raises(jwt.InvalidAlgorithmError):
        decode_access_token(token)
