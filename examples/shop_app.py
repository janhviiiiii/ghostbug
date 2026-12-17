"""A small shop API with planted bugs, used to demo and test GhostBug.

Bug 1, "coupon" (AssertionError): a coupon's discount is fixed when it is
applied, from the cart total at that moment. If items are removed afterwards,
the discount can exceed the total, the total goes negative, and checkout
crashes with a 500.

Bug 2, "qty" (KeyError): changing the quantity of an item that was already
removed from the cart looks the item up without checking it is there.

Each bug can be switched off in ``BUGS`` (the Bug Lab page does this), which
turns on the fixed code instead, so a fix can be verified by replaying.

It only happens for one specific order of actions (add, coupon, remove,
checkout), which is exactly the kind of bug GhostBug should find and shrink.

Removing an item waits on a (simulated) inventory service before it changes
the cart. So if a remove and a coupon are sent at almost the same time, the
coupon can finish first even though the remove arrived first: the order the
server saw is not the order that mattered. Module 3 (ordering search) exists
for exactly this.

Run it:  uvicorn examples.shop_app:app
Race:    python -m examples.race_client   (while the server is running)
"""

from __future__ import annotations

import asyncio

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from ghostbug import Recorder, record_event
from ghostbug.integrations.fastapi import GhostBugMiddleware

PRICES = {"pen": 20, "notebook": 60, "bag": 500}
COUPONS = {"SAVE50": 0.5}
INVENTORY_LATENCY = 0.5  # seconds the simulated inventory service takes

# Planted bugs: True = the buggy code runs, False = the fixed code runs.
BUGS = {"coupon": True, "qty": True}

carts: dict[str, dict] = {}


def cart_for(user: str) -> dict:
    return carts.setdefault(user, {"items": {}, "discount": 0, "rate": 0.0})


def subtotal(cart: dict) -> int:
    return sum(PRICES[item] * qty for item, qty in cart["items"].items())


class Item(BaseModel):
    item: str
    qty: int = 1


class Coupon(BaseModel):
    code: str


def create_app(recorder: Recorder | None = None) -> FastAPI:
    app = FastAPI(title="GhostBug demo shop")
    app.add_middleware(GhostBugMiddleware, recorder=recorder or Recorder("recordings/shop.jsonl"))

    @app.post("/cart/{user}/add")
    def add(user: str, body: Item):
        if body.item not in PRICES:
            raise HTTPException(404, "no such item")
        cart = cart_for(user)
        cart["items"][body.item] = cart["items"].get(body.item, 0) + body.qty
        record_event("cart.add", user=user, item=body.item, qty=body.qty)
        return {"subtotal": subtotal(cart)}

    @app.post("/cart/{user}/remove")
    async def remove(user: str, body: Item):
        await asyncio.sleep(INVENTORY_LATENCY)  # release stock first
        cart = cart_for(user)
        left = cart["items"].get(body.item, 0) - body.qty
        if left > 0:
            cart["items"][body.item] = left
        else:
            cart["items"].pop(body.item, None)
        record_event("cart.remove", user=user, item=body.item, qty=body.qty)
        return {"subtotal": subtotal(cart)}

    @app.post("/cart/{user}/coupon")
    def apply_coupon(user: str, body: Coupon):
        if body.code not in COUPONS:
            raise HTTPException(404, "no such coupon")
        cart = cart_for(user)
        cart["rate"] = COUPONS[body.code]
        # BUG "coupon": the discount is frozen now, not recalculated when the cart changes.
        cart["discount"] = int(subtotal(cart) * cart["rate"])
        record_event("cart.coupon", user=user, code=body.code, discount=cart["discount"])
        return {"discount": cart["discount"]}

    @app.post("/cart/{user}/qty")
    def set_qty(user: str, body: Item):
        cart = cart_for(user)
        if BUGS["qty"]:
            old = cart["items"][body.item]  # BUG "qty": KeyError if the item was removed
        else:
            old = cart["items"].get(body.item)
            if old is None:
                raise HTTPException(404, "item is not in the cart")
        if body.qty < 1:
            raise HTTPException(422, "quantity must be at least 1")
        cart["items"][body.item] = body.qty
        record_event("cart.qty", user=user, item=body.item, old=old, new=body.qty)
        return {"subtotal": subtotal(cart)}

    @app.post("/cart/{user}/checkout")
    def checkout(user: str):
        cart = cart_for(user)
        if not BUGS["coupon"]:
            # The fix: work the discount out from the cart as it is now.
            cart["discount"] = int(subtotal(cart) * cart["rate"])
        total = subtotal(cart) - cart["discount"]
        assert total >= 0, f"negative total {total} for {user}"
        carts.pop(user, None)
        record_event("cart.checkout", user=user, total=total)
        return {"total": total}

    @app.post("/reset")
    def reset():
        carts.clear()
        return {"ok": True}

    return app


def replay_app(recorder: Recorder | None = None) -> FastAPI:
    """The app as GhostBug should replay it: the inventory service is stubbed out.

    Replays run requests one at a time, so the delay adds nothing but time.
    """
    global INVENTORY_LATENCY
    INVENTORY_LATENCY = 0.0
    return create_app(recorder or Recorder())


app = create_app()
