"""Exercise registration and login through the real browser and FastAPI server."""

import json
from uuid import uuid4

import pytest
from playwright.sync_api import expect
from sqlalchemy import delete

from app.models import User


pytestmark = [pytest.mark.e2e, pytest.mark.database]


@pytest.fixture
def account(postgres_engine):
    """Remove only the account this browser test created."""
    identity = "browser_" + uuid4().hex[:12]
    details = {
        "username": identity,
        "email": identity + "@example.com",
        "password": "A browser test password!",
    }
    yield details
    with postgres_engine.begin() as connection:
        connection.execute(delete(User).where(User.username == identity))


def register_directly(page, base_url, account):
    """Create an account for a test focused on the login form."""
    response = page.request.post(
        base_url + "/register",
        data=json.dumps(account),
        headers={"Content-Type": "application/json"},
    )
    assert response.status == 201


def fill_registration(page, account):
    page.get_by_label("Username").fill(account["username"])
    page.get_by_label("Email").fill(account["email"])
    page.get_by_label("Password", exact=True).fill(account["password"])
    page.get_by_label("Confirm password").fill(account["password"])


def test_register_page_creates_account_and_shows_success(page, fastapi_server, account):
    page.goto(fastapi_server + "/register")
    expect(page.get_by_role("heading", name="Create an account")).to_be_visible()
    fill_registration(page, account)

    with page.expect_response(
        lambda response: response.url == fastapi_server + "/register"
        and response.request.method == "POST"
    ) as pending:
        page.get_by_role("button", name="Create account").click()

    response = pending.value
    assert response.status == 201
    assert response.json()["email"] == account["email"]
    assert "password_hash" not in response.json()
    expect(page.get_by_role("status")).to_have_text("Account created. You can now log in.")
    expect(page.get_by_label("Password", exact=True)).to_be_empty()


def test_register_short_password_stays_on_page(page, fastapi_server, account):
    page.goto(fastapi_server + "/register")
    fill_registration(page, {**account, "password": "too short"})
    submitted = []
    page.on("request", lambda request: submitted.append(request) if request.url.endswith("/register") else None)

    page.get_by_role("button", name="Create account").click()

    expect(page.get_by_role("status")).to_have_text("Password must be 12-128 characters.")
    assert submitted == []


def test_register_rejects_invalid_email_and_mismatched_confirmation(page, fastapi_server, account):
    page.goto(fastapi_server + "/register")
    fill_registration(page, account)
    page.get_by_label("Email").fill("invalid-email")
    page.get_by_role("button", name="Create account").click()
    expect(page.get_by_role("status")).to_have_text("Enter a valid email address.")

    page.get_by_label("Email").fill(account["email"])
    page.get_by_label("Confirm password").fill("A different password!")
    page.get_by_role("button", name="Create account").click()
    expect(page.get_by_role("status")).to_have_text("Passwords do not match.")


def test_register_duplicate_identity_shows_error(page, fastapi_server, account):
    register_directly(page, fastapi_server, account)
    page.goto(fastapi_server + "/register")
    fill_registration(page, account)

    with page.expect_response(lambda response: response.url == fastapi_server + "/register") as pending:
        page.get_by_role("button", name="Create account").click()

    assert pending.value.status == 409
    expect(page.get_by_role("status")).to_have_text("That username or email is already registered.")


def test_login_stores_jwt_and_uses_it_for_profile(page, fastapi_server, account):
    register_directly(page, fastapi_server, account)
    page.goto(fastapi_server + "/login")
    expect(page.get_by_role("heading", name="Log in")).to_be_visible()
    page.get_by_label("Email").fill(account["email"])
    page.get_by_label("Password").fill(account["password"])

    with page.expect_response(lambda response: response.url == fastapi_server + "/login") as login_call, \
            page.expect_request(lambda request: request.url == fastapi_server + "/me") as profile_call, \
            page.expect_response(lambda response: response.url == fastapi_server + "/me") as profile_response:
        page.get_by_role("button", name="Log in", exact=True).click()

    assert login_call.value.status == 200
    assert profile_response.value.status == 200
    assert profile_response.value.json()["username"] == account["username"]
    token = page.evaluate("sessionStorage.getItem('calculator_access_token')")
    assert token and token.count(".") == 2
    assert profile_call.value.headers["authorization"] == "Bearer " + token
    expect(page.get_by_role("status")).to_have_text("Signed in as " + account["username"] + ".")
    expect(page.get_by_label("Password")).to_be_empty()


def test_login_wrong_password_shows_unauthorized(page, fastapi_server, account):
    register_directly(page, fastapi_server, account)
    page.goto(fastapi_server + "/login")
    page.get_by_label("Email").fill(account["email"])
    page.get_by_label("Password").fill("The wrong password!")

    with page.expect_response(lambda response: response.url == fastapi_server + "/login") as pending:
        page.get_by_role("button", name="Log in", exact=True).click()

    assert pending.value.status == 401
    expect(page.get_by_role("status")).to_have_text("Invalid email or password.")
    expect(page.get_by_label("Password")).to_be_empty()
    assert page.evaluate("sessionStorage.getItem('calculator_access_token')") is None


def test_failed_relogin_clears_previous_token(page, fastapi_server, account):
    register_directly(page, fastapi_server, account)
    page.goto(fastapi_server + "/login")
    page.get_by_label("Email").fill(account["email"])
    page.get_by_label("Password").fill(account["password"])
    page.get_by_role("button", name="Log in", exact=True).click()
    expect(page.get_by_role("status")).to_have_text("Signed in as " + account["username"] + ".")
    assert page.evaluate("sessionStorage.getItem('calculator_access_token')")

    page.get_by_label("Password").fill("The wrong password!")
    with page.expect_response(lambda response: response.url == fastapi_server + "/login") as pending:
        page.get_by_role("button", name="Log in", exact=True).click()

    assert pending.value.status == 401
    expect(page.get_by_role("status")).to_have_text("Invalid email or password.")
    expect(page.get_by_label("Password")).to_be_empty()
    assert page.evaluate("sessionStorage.getItem('calculator_access_token')") is None


def test_login_invalid_email_stays_on_page(page, fastapi_server):
    page.goto(fastapi_server + "/login")
    page.get_by_label("Email").fill("invalid-email")
    page.get_by_label("Password").fill("Any password")
    submitted = []
    page.on("request", lambda request: submitted.append(request) if request.url.endswith("/login") else None)

    page.get_by_role("button", name="Log in", exact=True).click()

    expect(page.get_by_role("status")).to_have_text("Enter a valid email address.")
    assert submitted == []
