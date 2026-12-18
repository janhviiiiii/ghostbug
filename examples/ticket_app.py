"""A cinema ticket booking API on SQLite, with two planted bugs: GhostBug's second demo app.

It shares nothing with the shop. State lives in a real database instead of a dict, and
the crashes come from SQL: GhostBug needs no changes to work on it.

Bug 1, "seat" (sqlite3.IntegrityError): selecting a seat checks that it is free, but
confirming does not check again. If two people select the same seat, the second
confirm breaks the UNIQUE constraint on bookings.seat and crashes with a 500.

Bug 2, "receipt" (TypeError): cancelling deletes the booking but keeps the payment.
The receipt starts from the payment and assumes its booking is still there.

Each bug can be switched off in ``BUGS``, which runs the fixed code instead.

Confirming waits on a (simulated) payment service before it writes the booking. So a
seat can be selected by someone else after the first confirm arrived but before it
took effect. Replayed in arrival order, the second person is told the seat is taken
and nothing crashes: the same kind of ghost as the shop's coupon race.

Run it:  uvicorn examples.ticket_app:app
Race:    python -m examples.ticket_client   (while the server is running)
"""

from __future__ import annotations

import asyncio
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from ghostbug import Recorder, record_event
from ghostbug.integrations.fastapi import GhostBugMiddleware

ROWS, SEATS_PER_ROW, PRICE = "ABCDEFGHIJ", 8, 200
PAYMENT_LATENCY = 0.5  # seconds the simulated payment service takes

# Planted bugs: True = the buggy code runs, False = the fixed code runs.
BUGS = {"seat": True, "receipt": True}

SCHEMA = """
CREATE TABLE IF NOT EXISTS seats      (name TEXT PRIMARY KEY, price INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS selections (user TEXT PRIMARY KEY, seat TEXT NOT NULL REFERENCES seats(name));
CREATE TABLE IF NOT EXISTS bookings   (id INTEGER PRIMARY KEY AUTOINCREMENT, user TEXT NOT NULL,
                                       seat TEXT NOT NULL UNIQUE REFERENCES seats(name));
CREATE TABLE IF NOT EXISTS payments   (id INTEGER PRIMARY KEY AUTOINCREMENT, user TEXT NOT NULL,
                                       booking_id INTEGER NOT NULL, amount INTEGER NOT NULL);
"""


class Database:
    """One SQLite connection, opened on first use. Each ``with db.transaction()`` commits or rolls back."""

    def __init__(self, path: str | Path = ":memory:"):
        self.path = str(path)
        self._lock = threading.Lock()
        self._conn: sqlite3.Connection | None = None

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            if self._conn is None:
                self._conn = sqlite3.connect(self.path, check_same_thread=False)
                self._conn.row_factory = sqlite3.Row
                self._conn.executescript(SCHEMA)
                self._conn.executemany(
                    "INSERT OR IGNORE INTO seats VALUES (?, ?)",
                    [(f"{row}{n}", PRICE) for row in ROWS for n in range(1, SEATS_PER_ROW + 1)],
                )
                self._conn.commit()
            with self._conn:
                yield self._conn

    def clear(self) -> None:
        with self.transaction() as db:
            for table in ("selections", "bookings", "payments"):
                db.execute(f"DELETE FROM {table}")

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None


class Seat(BaseModel):
    seat: str


def create_app(recorder: Recorder | None = None, db_path: str | Path = "tickets.db") -> FastAPI:
    app = FastAPI(title="GhostBug demo cinema")
    app.add_middleware(GhostBugMiddleware, recorder=recorder or Recorder("recordings/tickets.jsonl"))
    database = app.state.database = Database(db_path)

    @app.get("/seats")
    def free_seats():
        with database.transaction() as db:
            rows = db.execute("SELECT name FROM seats WHERE name NOT IN (SELECT seat FROM bookings) ORDER BY name")
            return {"free": [r["name"] for r in rows]}

    @app.post("/tickets/{user}/select")
    def select(user: str, body: Seat):
        with database.transaction() as db:
            if not db.execute("SELECT 1 FROM seats WHERE name = ?", (body.seat,)).fetchone():
                raise HTTPException(404, "no such seat")
            if db.execute("SELECT 1 FROM bookings WHERE seat = ?", (body.seat,)).fetchone():
                raise HTTPException(409, "seat is already booked")
            db.execute("INSERT OR REPLACE INTO selections VALUES (?, ?)", (user, body.seat))
        record_event("seat.selected", user=user, seat=body.seat)
        return {"selected": body.seat}

    @app.post("/tickets/{user}/confirm")
    async def confirm(user: str):
        await asyncio.sleep(PAYMENT_LATENCY)  # take the payment first
        with database.transaction() as db:
            chosen = db.execute(
                "SELECT seat, price FROM selections JOIN seats ON seats.name = seat WHERE user = ?", (user,)
            ).fetchone()
            if chosen is None:
                raise HTTPException(409, "select a seat first")
            if not BUGS["seat"] and db.execute("SELECT 1 FROM bookings WHERE seat = ?", (chosen["seat"],)).fetchone():
                raise HTTPException(409, "someone else just booked this seat; payment returned")
            # BUG "seat": the seat was free when it was selected, but that may no longer be true.
            booking = db.execute("INSERT INTO bookings (user, seat) VALUES (?, ?)", (user, chosen["seat"])).lastrowid
            db.execute("INSERT INTO payments (user, booking_id, amount) VALUES (?, ?, ?)", (user, booking, chosen["price"]))
            db.execute("DELETE FROM selections WHERE user = ?", (user,))
        record_event("seat.booked", user=user, seat=chosen["seat"], booking=booking)
        return {"booking": booking, "seat": chosen["seat"]}

    @app.post("/tickets/{user}/cancel")
    def cancel(user: str):
        with database.transaction() as db:
            last = db.execute("SELECT id, seat FROM bookings WHERE user = ? ORDER BY id DESC", (user,)).fetchone()
            if last is None:
                raise HTTPException(404, "no booking to cancel")
            db.execute("DELETE FROM bookings WHERE id = ?", (last["id"],))
        record_event("seat.cancelled", user=user, seat=last["seat"])
        return {"cancelled": last["seat"]}

    @app.get("/tickets/{user}/receipt")
    def receipt(user: str):
        with database.transaction() as db:
            paid = db.execute("SELECT * FROM payments WHERE user = ? ORDER BY id DESC", (user,)).fetchone()
            if paid is None:
                raise HTTPException(404, "nothing has been paid")
            booking = db.execute("SELECT seat FROM bookings WHERE id = ?", (paid["booking_id"],)).fetchone()
        if not BUGS["receipt"] and booking is None:
            return {"seat": None, "amount": paid["amount"], "note": "booking cancelled"}
        return {"seat": booking["seat"], "amount": paid["amount"]}  # BUG "receipt": None after a cancel

    @app.post("/reset")
    def reset():
        database.clear()
        return {"ok": True}

    return app


def replay_app(recorder: Recorder | None = None) -> FastAPI:
    """The app as GhostBug should replay it.

    Every replay gets its own empty in-memory database, so the real one is never
    touched and no --reset is needed. The payment service is stubbed out.
    """
    global PAYMENT_LATENCY
    PAYMENT_LATENCY = 0.0
    return create_app(recorder or Recorder(), db_path=":memory:")


app = create_app()
