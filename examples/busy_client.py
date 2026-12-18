"""A busy shop: the ordering bug hidden among many other shoppers.

Other users add, remove and check out at random while "ravi" hits the race
(a slow remove overtaken by a coupon). The recording ends up with a few
hundred events, of which four requests matter. Run against a live server:

    uvicorn examples.shop_app:app          (terminal 1)
    python -m examples.busy_client         (terminal 2)
    ghostbug minimize recordings/shop.jsonl --app examples.shop_app:replay_app --reset examples.shop_app:carts.clear

``drive()`` takes any httpx client, so tests run the same traffic in-process.
"""

from __future__ import annotations

import random
import sys
import threading
import time

import httpx

USERS = ["asha", "bilal", "chen", "divya", "eli", "farah"]
ITEMS = ["pen", "notebook", "bag"]


def noise(c: httpx.Client, rng: random.Random, count: int, users: list[str] = USERS) -> None:
    """Random shopping by other users. It never triggers a planted bug."""
    for _ in range(count):
        user, item = rng.choice(users), rng.choice(ITEMS)
        action = rng.choices(["add", "remove", "coupon", "checkout"], weights=[5, 2, 1, 1])[0]
        if action == "add":
            c.post(f"/cart/{user}/add", json={"item": item, "qty": rng.randint(1, 3)})
        elif action == "remove":
            # remove only part of what is there, so other users never hit the bug
            c.post(f"/cart/{user}/remove", json={"item": item, "qty": 0})
        elif action == "coupon":
            c.post(f"/cart/{user}/coupon", json={"code": rng.choice(["SAVE50", "BOGUS"])})
        else:
            c.post(f"/cart/{user}/checkout")


def drive(c: httpx.Client, seed: int = 7, before: int = 40, during: int = 3, after: int = 30,
          race: bool = True, pause: float = 0.1) -> int:
    """Send the traffic; return the status of ravi's checkout.

    With ``race`` (the default) the remove is sent first and overtaken by the
    coupon. Without it, ravi simply applies the coupon and then removes: the
    same bug, in plain sequential order.
    """
    rng = random.Random(seed)
    noise(c, rng, before)
    c.post("/cart/ravi/add", json={"item": "bag"})
    noise(c, rng, 5)
    c.post("/cart/ravi/add", json={"item": "pen"})
    noise(c, rng, 5)

    if race:
        remove = threading.Thread(target=lambda: c.post("/cart/ravi/remove", json={"item": "bag"}))
        remove.start()
        time.sleep(pause)  # remove is now waiting on inventory
        c.post("/cart/ravi/coupon", json={"code": "SAVE50"})
        noise(c, rng, during)
        remove.join()
    else:
        c.post("/cart/ravi/coupon", json={"code": "SAVE50"})
        noise(c, rng, during)
        c.post("/cart/ravi/remove", json={"item": "bag"})

    noise(c, rng, 5)
    status = c.post("/cart/ravi/checkout").status_code
    noise(c, rng, after)  # people keep shopping after the crash
    return status


if __name__ == "__main__":
    base = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
    # The server closes the connection after a crash, so do not reuse connections.
    limits = httpx.Limits(max_keepalive_connections=0)
    with httpx.Client(base_url=base, timeout=10, limits=limits) as client:
        client.post("/reset")
        print("ravi's checkout:", drive(client))
