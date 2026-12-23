import importlib
import re
import sys

import pytest

PASSWORD = "Parking-test-1"


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE", str(tmp_path / "test.db"))
    monkeypatch.setenv("ADMIN_PASSWORD", PASSWORD)
    monkeypatch.delenv("ADMIN_USERNAME", raising=False)
    for name in ("app", "models.database"):
        sys.modules.pop(name, None)
    app = importlib.import_module("app").app
    app.config["SESSION_COOKIE_SECURE"] = False  # the test client uses plain http
    return app


def submit(client, path, **fields):
    """Fills in the form on a page. Fails if the page has no such field."""
    page = client.get(path).text
    for name in fields:
        assert f'name="{name}"' in page, f"{path} has no field called {name}"
    return client.post(path, data=fields, follow_redirects=True)


def sign_up(app, name):
    client = app.test_client()
    submit(client, "/registration/new-user-account", username=name, password=PASSWORD, password_confirm=PASSWORD, email=f"{name}@example.com")
    page = submit(client, "/auth/user-portal", username=name, password=PASSWORD)
    assert f"Welcome, {name}!" in page.text
    return client


def admin(app, name="admin"):
    client = app.test_client()
    page = submit(client, "/auth/administrative-portal", username=name, password=PASSWORD)
    assert "Admin Dashboard" in page.text
    return client


def add_lot(client, spaces):
    page = submit(client, "/management/create-parking-facility", prime_location_name="Park Street", price="40",
                  address="1 Park Street", pin_code="700016", maximum_number_of_spots=spaces)
    assert "Park Street" in page.text and "₹40.0" in page.text


def book(client, lot="1"):
    return client.post("/booking/reserve-parking-space", data={"facility_selection": lot, "vehicle_details": "WB 01 1234"}, follow_redirects=True)


def parked(client):
    """The parking session that the release button on the dashboard ends"""
    found = re.search(r'name="reservation" value="(\d+)"', client.get("/dashboard/user-control-panel").text)
    return found and found[1]


def leave(client, reservation=None):
    return client.post("/session/end-parking-session", data={"reservation": reservation or parked(client)}, follow_redirects=True)


@pytest.mark.parametrize("path", ["/", "/auth/user-portal", "/registration/new-user-account", "/auth/administrative-portal"])
def test_public_pages_open(app, path):
    assert app.test_client().get(path).status_code == 200


def test_park_and_leave(app):
    add_lot(admin(app), 1)
    user = sign_up(app, "asha")
    assert "Park Street" in user.get("/booking/reserve-parking-space").text
    assert "PS-001-001" in book(user).text
    page = user.get("/dashboard/user-control-panel").text
    assert "Release Parking" in page and "₹10.0" in page  # a quarter of an hour is the least you pay

    assert user.get("/session/end-parking-session").status_code == 405  # a link can't end it
    page = leave(user).text
    assert "Completed" in page and "₹10.0" in page


def test_a_space_goes_to_one_person(app):
    add_lot(admin(app), 1)
    first, second = sign_up(app, "asha"), sign_up(app, "ravi")
    assert "PS-001-001" in book(first).text
    assert "No available spaces" in book(second).text
    assert "already have an active parking session" in book(first).text


def test_leaving_twice_frees_one_space(app):
    add_lot(admin(app), 1)
    first, second = sign_up(app, "asha"), sign_up(app, "ravi")
    book(first)
    old = parked(first)
    leave(first)
    assert "PS-001-001" in book(second).text
    assert "No active parking session" in leave(first, old).text
    assert "No available spaces" in book(first).text


def test_an_old_tab_does_not_end_a_newer_session(app):
    add_lot(admin(app), 1)
    user = sign_up(app, "asha")
    book(user)
    old = parked(user)
    leave(user)
    book(user)
    assert "No active parking session" in leave(user, old).text
    assert parked(user) not in (None, old)


@pytest.mark.parametrize("lot", ["", "abc", "99"])
def test_a_bad_booking_does_not_block_the_next(app, lot):
    add_lot(admin(app), 1)
    user = sign_up(app, "asha")
    assert "No available spaces" in book(user, lot).text
    assert "PS-001-001" in book(user).text


def test_admin_sees_bookings(app):
    boss = admin(app)
    add_lot(boss, 3)
    book(sign_up(app, "asha"))
    page = boss.get("/dashboard/administrative-control-center").text
    assert "asha" in page and "PS-001-001" in page
    assert re.search(r"data: \[1, 2\]", page)
    assert boss.get("/api/v2/system-analytics").json["system_overview"]["available_spaces"] == 2


def test_spaces_under_maintenance_are_not_available(app):
    boss = admin(app)
    add_lot(boss, 3)
    connection = sys.modules["models.database"].get_db_connection()
    connection.execute("UPDATE parking_spots SET status = 'M' WHERE id = 1")
    connection.commit()
    connection.close()
    assert re.search(r"data: \[0, 2\]", boss.get("/dashboard/administrative-control-center").text)


def test_users_cannot_open_admin_pages(app):
    user = sign_up(app, "asha")
    page = user.get("/management/create-parking-facility", follow_redirects=True)
    assert "Access denied" in page.text
    assert user.get("/api/v2/system-analytics").status_code == 302


def test_admin_name_may_have_punctuation(app, monkeypatch):
    monkeypatch.setenv("ADMIN_USERNAME", "o'brien")
    admin(app, "o'brien")


def test_admin_portal_is_off_without_a_password(app, monkeypatch):
    monkeypatch.delenv("ADMIN_PASSWORD")
    page = app.test_client().post("/auth/administrative-portal", data={"username": "admin", "password": "x"})
    assert "admin portal is off" in page.text


def test_changing_the_admin_password_ends_admin_sessions(app, monkeypatch):
    for change in (lambda: monkeypatch.setenv("ADMIN_PASSWORD", "Another-1"), lambda: monkeypatch.delenv("ADMIN_PASSWORD")):
        monkeypatch.setenv("ADMIN_PASSWORD", PASSWORD)
        boss = admin(app)
        change()
        page = boss.get("/management/create-parking-facility", follow_redirects=True)
        assert "sign in to the admin portal again" in page.text
