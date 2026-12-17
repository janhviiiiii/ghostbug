"""Trigger the shop's ordering bug against a running server.

Sends "remove bag" and, while the slow remove is still waiting on inventory,
"apply coupon". The coupon is computed on the full cart, the remove lands
afterwards, and checkout fails with a 500.

    uvicorn examples.shop_app:app          (terminal 1)
    python -m examples.race_client         (terminal 2)
"""

from __future__ import annotations

import sys
import threading
import time

import httpx

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"


def main() -> None:
    with httpx.Client(base_url=BASE) as c:
        c.post("/reset")
        print("add bag     ", c.post("/cart/ravi/add", json={"item": "bag"}).status_code)
        print("add pen     ", c.post("/cart/ravi/add", json={"item": "pen"}).status_code)

        def slow_remove() -> None:
            print("remove bag  ", c.post("/cart/ravi/remove", json={"item": "bag"}).status_code)

        t = threading.Thread(target=slow_remove)
        t.start()
        time.sleep(0.1)  # the remove has arrived and is waiting on inventory
        print("coupon      ", c.post("/cart/ravi/coupon", json={"code": "SAVE50"}).status_code)
        t.join()
        print("checkout    ", c.post("/cart/ravi/checkout").status_code)


if __name__ == "__main__":
    main()
