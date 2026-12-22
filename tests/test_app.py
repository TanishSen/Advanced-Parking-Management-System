import importlib
import re
import sys

import pytest

PASSWORD = "Parking-test-1"


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE", str(tmp_path / "test.db"))
    monkeypatch.setenv("ADMIN_PASSWORD", PASSWORD)
    for name in ("app", "models.database"):
        sys.modules.pop(name, None)
    return importlib.import_module("app").app


def sign_up(app, name):
    client = app.test_client()
    client.post("/registration/new-user-account", data={
        "username": name, "password": PASSWORD, "password_confirm": PASSWORD, "email": f"{name}@example.com"})
    page = client.post("/auth/user-portal", data={"username": name, "password": PASSWORD}, follow_redirects=True)
    assert f"Welcome, {name}!" in page.text
    return client


def admin(app):
    client = app.test_client()
    page = client.post("/auth/administrative-portal", data={"username": "admin", "password": PASSWORD}, follow_redirects=True)
    assert "Admin Dashboard" in page.text
    return client


def add_lot(client, spaces):
    page = client.post("/management/create-parking-facility", follow_redirects=True, data={
        "prime_location_name": "Park Street", "price": "40", "address": "1 Park Street",
        "pin_code": "700016", "maximum_number_of_spots": spaces})
    assert "Park Street" in page.text and "₹40.0" in page.text


def book(client, lot="1"):
    return client.post("/booking/reserve-parking-space", data={"facility_selection": lot, "vehicle_details": "WB 01 1234"}, follow_redirects=True)


@pytest.mark.parametrize("path", ["/", "/auth/user-portal", "/registration/new-user-account", "/auth/administrative-portal"])
def test_public_pages_open(app, path):
    assert app.test_client().get(path).status_code == 200


def test_park_and_leave(app):
    add_lot(admin(app), 1)
    user = sign_up(app, "asha")
    assert "Park Street" in user.get("/booking/reserve-parking-space").text
    assert "PS-001-001" in book(user).text
    assert "Release Parking" in user.get("/dashboard/user-control-panel").text

    page = user.get("/session/end-parking-session", follow_redirects=True).text
    assert "Completed" in page and "₹10.0" in page  # a quarter of an hour is the least you pay


def test_a_space_goes_to_one_person(app):
    add_lot(admin(app), 1)
    first, second = sign_up(app, "asha"), sign_up(app, "ravi")
    assert "PS-001-001" in book(first).text
    assert "No available spaces" in book(second).text
    assert "already have an active parking session" in book(first).text


def test_admin_sees_bookings(app):
    boss = admin(app)
    add_lot(boss, 3)
    book(sign_up(app, "asha"))
    page = boss.get("/dashboard/administrative-control-center").text
    assert "asha" in page and "PS-001-001" in page
    assert re.search(r"data: \[1, 2\]", page)
    assert boss.get("/api/v2/system-analytics").json["system_overview"]["available_spaces"] == 2


def test_users_cannot_open_admin_pages(app):
    user = sign_up(app, "asha")
    page = user.get("/management/create-parking-facility", follow_redirects=True)
    assert "Access denied" in page.text


def test_admin_portal_is_off_without_a_password(app, monkeypatch):
    monkeypatch.delenv("ADMIN_PASSWORD")
    page = app.test_client().post("/auth/administrative-portal", data={"username": "admin", "password": "x"})
    assert "admin portal is off" in page.text
