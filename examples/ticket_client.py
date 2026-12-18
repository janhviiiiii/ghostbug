"""A busy cinema: two people racing for one seat, hidden among other customers.

    uvicorn examples.ticket_app:app          (terminal 1)
    python -m examples.ticket_client         (terminal 2, then stop the server)
    ghostbug minimize recordings/tickets.jsonl --app examples.ticket_app:replay_app

``drive()`` takes any httpx client, so tests run the same traffic in-process.
"""

from __future__ import annotations

import random
import sys
import threading
import time

import httpx

USERS = ["asha", "bilal", "chen", "divya", "eli", "farah"]
NOISE_ROWS = "CDEFGHIJ"  # rows A and B are left for the scenario


def noise(c: httpx.Client, rng: random.Random, count: int, users: list[str] = USERS) -> None:
    """Random bookings by other users. It never triggers a planted bug.

    Each user keeps to their own row (no seat is fought over), and a user either
    cancels or asks for receipts, never both.
    """
    for _ in range(count):
        k = rng.randrange(len(users))
        base = f"/tickets/{users[k]}"
        action = rng.choices(["select", "confirm", "extra", "browse"], weights=[4, 3, 2, 1])[0]
        if action == "select":
            c.post(f"{base}/select", json={"seat": f"{NOISE_ROWS[k % len(NOISE_ROWS)]}{rng.randint(1, 8)}"})
        elif action == "confirm":
            c.post(f"{base}/confirm")
        elif action == "browse":
            c.get("/seats")
        elif k % 2:
            c.get(f"{base}/receipt")
        else:
            c.post(f"{base}/cancel")


def drive(c: httpx.Client, seed: int = 4, before: int = 20, after: int = 12, pause: float = 0.1) -> int:
    """Send the traffic; return the status of karan's confirm.

    priya confirms seat A1 and waits on the payment. Meanwhile karan selects A1,
    which still looks free. priya's booking lands, then karan confirms.
    """
    rng = random.Random(seed)
    noise(c, rng, before)
    c.post("/tickets/priya/select", json={"seat": "A1"})
    noise(c, rng, 4)
    confirm = threading.Thread(target=lambda: c.post("/tickets/priya/confirm"))
    confirm.start()
    time.sleep(pause)  # priya's payment is now being taken
    c.post("/tickets/karan/select", json={"seat": "A1"})
    confirm.join()
    noise(c, rng, 4)
    status = c.post("/tickets/karan/confirm").status_code
    noise(c, rng, after)
    return status


if __name__ == "__main__":
    base = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
    # The server closes the connection after a crash, so do not reuse connections.
    limits = httpx.Limits(max_keepalive_connections=0)
    with httpx.Client(base_url=base, timeout=10, limits=limits) as client:
        client.post("/reset")
        print("karan's confirm:", drive(client))
