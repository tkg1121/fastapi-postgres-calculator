"""Exercise authenticated calculation history through the real browser."""

import json
from uuid import uuid4

import pytest
from playwright.sync_api import expect
from sqlalchemy import delete

from app.models import User


pytestmark = [pytest.mark.e2e, pytest.mark.database]


@pytest.fixture
def account_factory(postgres_engine):
    """Create distinct test identities and remove their owned records afterward."""
    identities = []

    def make_account():
        identity = "history_" + uuid4().hex[:12]
        identities.append(identity)
        return {
            "username": identity,
            "email": identity + "@example.com",
            "password": "A browser test password!",
        }

    yield make_account
    with postgres_engine.begin() as connection:
        connection.execute(delete(User).where(User.username.in_(identities)))


def create_account(page, base_url, account):
    response = page.request.post(
        base_url + "/register",
        data=json.dumps(account),
        headers={"Content-Type": "application/json"},
    )
    assert response.status == 201


def log_in(page, base_url, account):
    page.goto(base_url + "/login")
    page.get_by_label("Email").fill(account["email"])
    page.get_by_label("Password").fill(account["password"])
    page.get_by_role("button", name="Log in", exact=True).click()
    expect(page.get_by_role("status")).to_have_text("Signed in as " + account["username"] + ".")
    page.get_by_role("link", name="Open my calculations").click()
    expect(page.get_by_role("heading", name="My calculations")).to_be_visible()
    expect(page.get_by_text("Signed in as " + account["username"] + ". Save your work and return to it later.")).to_be_visible()


def enter_calculation(page, a, operation, b):
    page.get_by_label("First number").fill(a)
    page.get_by_label("Operation").select_option(operation)
    page.get_by_label("Second number").fill(b)


def test_anonymous_page_requires_login_without_fetching_history(page, fastapi_server):
    requests = []
    page.on("request", lambda request: requests.append(request) if "/calculations" in request.url else None)
    page.goto(fastapi_server + "/calculator")

    expect(page.get_by_role("heading", name="Sign in to continue")).to_be_visible()
    expect(page.get_by_role("status")).to_have_text("Please log in to view your calculations.")
    expect(page.get_by_role("link", name="Go to login")).to_be_visible()
    expect(page.locator("#workspace")).to_be_hidden()
    assert requests == []


def test_authenticated_bread_flow_uses_bearer_token(page, fastapi_server, account_factory):
    account = account_factory()
    create_account(page, fastapi_server, account)
    log_in(page, fastapi_server, account)
    token = page.evaluate("sessionStorage.getItem('calculator_access_token')")
    assert token and token.count(".") == 2
    expect(page.get_by_text("No saved calculations yet.")).to_be_visible()

    requests = []
    page.on("request", lambda request: requests.append(request) if "/calculations" in request.url else None)
    enter_calculation(page, "7", "multiply", "8")
    with page.expect_response(lambda response: response.url == fastapi_server + "/calculations" and response.request.method == "POST") as created:
        page.get_by_role("button", name="Save calculation").click()
    assert created.value.status == 201
    record_id = created.value.json()["id"]
    expect(page.get_by_role("status")).to_have_text("Calculation saved.")
    row = page.locator(f'tr[data-calculation-id="{record_id}"]')
    expect(row).to_contain_text("Multiply")
    expect(row).to_contain_text("56")

    with page.expect_response(lambda response: response.url == fastapi_server + f"/calculations/{record_id}" and response.request.method == "GET") as read:
        page.get_by_role("button", name=f"Read calculation {record_id}").click()
    assert read.value.status == 200
    expect(page.locator("#details-text")).to_have_text(f"Calculation #{record_id}: 7 Multiply 8 = 56.")

    page.get_by_role("button", name=f"Edit calculation {record_id}").click()
    expect(page.get_by_role("heading", name=f"Edit calculation #{record_id}")).to_be_visible()
    enter_calculation(page, "9", "divide", "3")
    with page.expect_response(lambda response: response.url == fastapi_server + f"/calculations/{record_id}" and response.request.method == "PUT") as edited:
        page.get_by_role("button", name="Save changes").click()
    assert edited.value.status == 200
    assert edited.value.json()["result"] == 3
    expect(page.get_by_role("status")).to_have_text("Calculation updated.")
    expect(row).to_contain_text("Divide")
    expect(row).to_contain_text("3")

    page.get_by_role("button", name=f"Delete calculation {record_id}").click()
    expect(page.get_by_role("button", name=f"Confirm delete calculation {record_id}")).to_be_visible()
    with page.expect_response(lambda response: response.url == fastapi_server + f"/calculations/{record_id}" and response.request.method == "DELETE") as deleted:
        page.get_by_role("button", name=f"Confirm delete calculation {record_id}").click()
    assert deleted.value.status == 204
    expect(page.get_by_role("status")).to_have_text("Calculation deleted.")
    expect(page.get_by_text("No saved calculations yet.")).to_be_visible()
    assert page.locator(f'tr[data-calculation-id="{record_id}"]').count() == 0

    methods = {request.method for request in requests}
    assert {"GET", "POST", "PUT", "DELETE"}.issubset(methods)
    assert all(request.headers["authorization"] == "Bearer " + token for request in requests)


def test_invalid_inputs_are_rejected_before_post(page, fastapi_server, account_factory):
    account = account_factory()
    create_account(page, fastapi_server, account)
    log_in(page, fastapi_server, account)
    posts = []
    page.on("request", lambda request: posts.append(request) if request.url.endswith("/calculations") and request.method == "POST" else None)

    page.get_by_role("button", name="Save calculation").click()
    expect(page.get_by_role("status")).to_have_text("Enter a valid number in both fields.")

    page.get_by_label("First number").fill("7")
    page.get_by_label("Second number").fill("2")
    page.get_by_role("button", name="Save calculation").click()
    expect(page.get_by_role("status")).to_have_text("Choose a valid operation.")

    enter_calculation(page, "7", "divide", "0")
    page.get_by_role("button", name="Save calculation").click()
    expect(page.get_by_role("status")).to_have_text("Cannot divide by zero.")
    assert posts == []


def test_history_is_isolated_between_accounts(page, fastapi_server, account_factory):
    first = account_factory()
    second = account_factory()
    create_account(page, fastapi_server, first)
    create_account(page, fastapi_server, second)
    log_in(page, fastapi_server, first)
    enter_calculation(page, "12", "add", "5")
    with page.expect_response(lambda response: response.url == fastapi_server + "/calculations" and response.request.method == "POST") as created:
        page.get_by_role("button", name="Save calculation").click()
    record_id = created.value.json()["id"]
    expect(page.locator(f'tr[data-calculation-id="{record_id}"]')).to_be_visible()

    log_in(page, fastapi_server, second)
    expect(page.get_by_text("No saved calculations yet.")).to_be_visible()
    assert page.locator(f'tr[data-calculation-id="{record_id}"]').count() == 0
    status = page.evaluate(
        """async (id) => {
            const token = sessionStorage.getItem('calculator_access_token');
            const response = await fetch('/calculations/' + id, {
                headers: { Authorization: 'Bearer ' + token }
            });
            return response.status;
        }""",
        record_id,
    )
    assert status == 404


def test_expired_token_is_cleared_and_prompts_for_login(page, fastapi_server):
    page.goto(fastapi_server + "/login")
    page.evaluate("sessionStorage.setItem('calculator_access_token', 'expired.invalid.token')")
    with page.expect_response(lambda response: response.url == fastapi_server + "/me") as profile:
        page.goto(fastapi_server + "/calculator")
    assert profile.value.status == 401
    expect(page.get_by_role("status")).to_have_text("Session expired. Please log in again.")
    expect(page.get_by_role("heading", name="Sign in to continue")).to_be_visible()
    assert page.evaluate("sessionStorage.getItem('calculator_access_token')") is None


def test_expiry_after_loading_history_removes_previous_data(page, fastapi_server, account_factory):
    account = account_factory()
    create_account(page, fastapi_server, account)
    log_in(page, fastapi_server, account)
    enter_calculation(page, "4", "add", "6")
    with page.expect_response(lambda response: response.url == fastapi_server + "/calculations" and response.request.method == "POST") as created:
        page.get_by_role("button", name="Save calculation").click()
    record_id = created.value.json()["id"]
    page.get_by_role("button", name=f"Read calculation {record_id}").click()
    expect(page.locator("#details-text")).to_contain_text(f"Calculation #{record_id}")

    page.evaluate("sessionStorage.setItem('calculator_access_token', 'expired.invalid.token')")
    with page.expect_response(lambda response: response.url == fastapi_server + "/calculations" and response.status == 401):
        page.get_by_role("button", name="Refresh").click()

    expect(page.get_by_role("heading", name="Sign in to continue")).to_be_visible()
    expect(page.locator(f'tr[data-calculation-id="{record_id}"]')).to_have_count(0)
    expect(page.locator("#details-text")).to_be_empty()
    expect(page.locator("#workspace")).to_be_hidden()
    assert page.evaluate("sessionStorage.getItem('calculator_access_token')") is None
    assert page.evaluate("records.length") == 0


def test_server_400_and_stale_record_404_show_feedback(page, fastapi_server, account_factory):
    account = account_factory()
    create_account(page, fastapi_server, account)
    log_in(page, fastapi_server, account)

    enter_calculation(page, "1e308", "multiply", "1e308")
    with page.expect_response(lambda response: response.url == fastapi_server + "/calculations" and response.request.method == "POST") as overflow:
        page.get_by_role("button", name="Save calculation").click()
    assert overflow.value.status == 400
    expect(page.get_by_role("status")).to_have_text("Result is too large for a finite number.")

    enter_calculation(page, "4", "add", "6")
    with page.expect_response(lambda response: response.url == fastapi_server + "/calculations" and response.request.method == "POST") as created:
        page.get_by_role("button", name="Save calculation").click()
    record_id = created.value.json()["id"]
    expect(page.locator(f'tr[data-calculation-id="{record_id}"]')).to_be_visible()
    token = page.evaluate("sessionStorage.getItem('calculator_access_token')")
    removed = page.request.delete(
        fastapi_server + f"/calculations/{record_id}",
        headers={"Authorization": "Bearer " + token},
    )
    assert removed.status == 204
    with page.expect_response(lambda response: response.url == fastapi_server + f"/calculations/{record_id}" and response.request.method == "GET") as missing:
        page.get_by_role("button", name=f"Read calculation {record_id}").click()
    assert missing.value.status == 404
    expect(page.get_by_role("status")).to_have_text("Calculation not found.")


def test_browse_network_failure_shows_retry_message(page, fastapi_server, account_factory):
    account = account_factory()
    create_account(page, fastapi_server, account)
    page.route("**/calculations", lambda route: route.abort())
    log_in(page, fastapi_server, account)
    expect(page.get_by_role("status")).to_have_text("Could not reach the server. Please try again.")
    page.unroute("**/calculations")
    page.get_by_role("button", name="Refresh").click()
    expect(page.get_by_text("No saved calculations yet.")).to_be_visible()


def test_save_does_not_mask_failed_history_refresh(page, fastapi_server, account_factory):
    account = account_factory()
    create_account(page, fastapi_server, account)
    log_in(page, fastapi_server, account)
    page.route(
        "**/calculations",
        lambda route: route.abort() if route.request.method == "GET" else route.continue_(),
    )
    enter_calculation(page, "2", "add", "3")
    with page.expect_response(lambda response: response.url == fastapi_server + "/calculations" and response.request.method == "POST") as created:
        page.get_by_role("button", name="Save calculation").click()
    assert created.value.status == 201
    expect(page.get_by_role("status")).to_have_text("Could not reach the server. Please try again.")

    page.unroute("**/calculations")
    page.get_by_role("button", name="Refresh").click()
    expect(page.locator(f'tr[data-calculation-id="{created.value.json()["id"]}"]')).to_contain_text("5")
