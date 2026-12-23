# Parking Management System

A web app for running parking lots. Admins add lots and watch how full they are. Drivers sign up, book a space, and pay for the time they used.

Built with Flask, SQLite and Bootstrap.

## What it does

**Drivers**
- Sign up and sign in
- Pick a lot and get the first free space in it
- See the cost so far, end the session, and look back at past ones

**Admins**
- Add lots with a price per hour and a number of spaces
- See occupancy and the latest bookings
- Read the same numbers as JSON from `/api/v2/system-analytics`

A session costs the hourly price for the time parked, with a minimum of 15 minutes. Two people booking the last space at once can't both get it: the booking takes SQLite's write lock before it looks for a free space.

## Run it

You need Python 3.9 or newer.

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
ADMIN_PASSWORD=choose-one python app.py
```

Open http://127.0.0.1:5001. Sign in to the admin portal as `admin` with the password you chose, and add a lot first.

| Variable | What it does |
| --- | --- |
| `ADMIN_PASSWORD` | Turns on the admin portal |
| `ADMIN_USERNAME` | Admin name, `admin` if not set |
| `SECRET_KEY` | Keeps people signed in when the app restarts |
| `DATABASE` | Database file, `parking_app.db` if not set |

To put it online, serve `app:app` with a WSGI server such as Gunicorn, behind HTTPS. Sign-in cookies are only sent over HTTPS there.

## Tests

```bash
pip install pytest
python -m pytest
```

They cover signing up, booking, leaving, a full lot, and who can open the admin pages.
