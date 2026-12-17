"""The Bug Lab: run a scenario you design against the demo shop, and record it.

This is a dashboard plugin for the demo shop, not part of GhostBug itself.
GhostBug only needs recordings; the Lab is a convenient way to make them.

    ghostbug dashboard --app examples.shop_app:replay_app --reset examples.shop_app:carts.clear --lab examples.lab

Routes (all under /api/lab):

    GET  /scenarios   ready-made scenarios (used by the Lab and the Benchmark pages)
    GET  /bugs        which planted bugs are switched on
    PUT  /bugs        switch planted bugs on or off ("off" runs the fixed code)
    POST /run         run a scenario, record it, return where the recording went

A scenario is a list of steps (one shopper doing one action). Consecutive steps
marked ``together`` are sent at the same time, in order, a few milliseconds
apart, which is how races happen. ``noise`` adds random shopping by other
users around the steps, so GhostBug has something to cut away.
"""

from __future__ import annotations

import random
import threading
import time
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.testclient import TestClient
from pydantic import BaseModel, Field

from examples import busy_client, shop_app
from ghostbug import Recorder, load_events, split_sessions
from ghostbug.dashboard.server import replay_lock

RECORDINGS = Path("recordings")
LAB_FILE = "lab.jsonl"
NOISE_USERS = ["asha", "bilal", "chen", "divya", "eli", "farah", "gopal", "hina"]

Action = Literal["add", "remove", "coupon", "qty", "checkout"]


class Step(BaseModel):
    user: str = Field("ravi", pattern=r"^[a-z][a-z0-9_-]{0,19}$")
    action: Action
    item: Literal["pen", "notebook", "bag"] = "bag"
    qty: int = Field(1, ge=1, le=20)
    code: Literal["SAVE50", "BOGUS"] = "SAVE50"
    together: bool = False  # sent at the same time as the step before


class Scenario(BaseModel):
    name: str = Field("Custom scenario", max_length=80)
    description: str = Field("", max_length=400)
    steps: list[Step] = Field(min_length=1, max_length=40)
    noise: int = Field(0, ge=0, le=400)
    seed: int = Field(0, ge=0, le=1_000_000)
    slow_inventory: bool = True  # "remove" waits on inventory, so races can happen


class Bugs(BaseModel):
    coupon: bool = True
    qty: bool = True


def _send(client: TestClient, step: Step):
    base = f"/cart/{step.user}/{step.action}"
    if step.action in ("add", "remove", "qty"):
        return client.post(base, json={"item": step.item, "qty": step.qty})
    if step.action == "coupon":
        return client.post(base, json={"code": step.code})
    return client.post(base)


def _groups(steps: list[Step]) -> list[list[int]]:
    groups: list[list[int]] = []
    for i, step in enumerate(steps):
        if step.together and groups:
            groups[-1].append(i)
        else:
            groups.append([i])
    return groups


def run_scenario(sc: Scenario, recordings: Path = RECORDINGS) -> dict:
    """Run the scenario against a fresh shop, recording into recordings/lab.jsonl."""
    path = recordings / LAB_FILE
    rng = random.Random(sc.seed)
    users = sorted({s.user for s in sc.steps})
    noise_users = [u for u in NOISE_USERS if u not in users] or ["zed"]
    groups = _groups(sc.steps)
    # Spread the noise over the gaps before, between and after the groups.
    gaps = [0] * (len(groups) + 1)
    for _ in range(sc.noise):
        gaps[rng.randrange(len(gaps))] += 1

    statuses: list[int | None] = [None] * len(sc.steps)
    with replay_lock:
        shop_app.carts.clear()
        shop_app.INVENTORY_LATENCY = 0.25 if sc.slow_inventory else 0.0
        started = time.perf_counter()
        with Recorder(path) as rec:
            client = TestClient(shop_app.create_app(rec), raise_server_exceptions=False)
            for g, group in enumerate(groups):
                busy_client.noise(client, rng, gaps[g], noise_users)
                if len(group) == 1:
                    statuses[group[0]] = _send(client, sc.steps[group[0]]).status_code
                    continue
                threads = []
                for k, i in enumerate(group):
                    def go(i=i):
                        statuses[i] = _send(client, sc.steps[i]).status_code
                    t = threading.Thread(target=go)
                    t.start()
                    threads.append(t)
                    if k < len(group) - 1:
                        time.sleep(0.06)  # arrive in the listed order, a moment apart
                for t in threads:
                    t.join()
            busy_client.noise(client, rng, gaps[-1], noise_users)
        seconds = time.perf_counter() - started
        shop_app.carts.clear()
        shop_app.INVENTORY_LATENCY = 0.0

    sessions = split_sessions(load_events(path))
    events = sessions[-1]
    return {
        "file": LAB_FILE,
        "session": len(sessions) - 1,
        "crashed": any(s is not None and s >= 500 for s in statuses),
        "statuses": statuses,
        "requests": sum(1 for e in events if e.kind.value == "request"),
        "events": len(events),
        "seconds": round(seconds, 3),
        "bugs": dict(shop_app.BUGS),
    }


def _s(user, action, **kw) -> dict:
    return {"user": user, "action": action, **kw}


PRESETS: list[dict] = [
    {
        "id": "coupon-simple",
        "name": "Coupon, then remove",
        "description": "Ravi adds a bag, applies a 50% coupon, removes the bag and checks out. The discount was frozen at 250, so the total goes negative.",
        "bug": "coupon",
        "steps": [_s("ravi", "add", item="bag"), _s("ravi", "coupon"), _s("ravi", "remove", item="bag"), _s("ravi", "checkout")],
        "noise": 20, "seed": 1, "slow_inventory": False,
    },
    {
        "id": "coupon-race",
        "name": "The ghost: remove races a coupon",
        "description": "The remove is sent first but waits on inventory; the coupon, sent a moment later, overtakes it. Replaying in arrival order hides the bug; ordering search finds it.",
        "bug": "coupon",
        "steps": [_s("ravi", "add", item="bag"), _s("ravi", "add", item="pen"), _s("ravi", "remove", item="bag"),
                  _s("ravi", "coupon", together=True), _s("ravi", "checkout")],
        "noise": 40, "seed": 7, "slow_inventory": True,
    },
    {
        "id": "qty-removed",
        "name": "Change quantity of a removed item",
        "description": "Meera removes a notebook, then sets its quantity to 3. The quantity update assumes the item is still in the cart: KeyError. GhostBug shows the add and remove are not even needed.",
        "bug": "qty",
        "steps": [_s("meera", "add", item="notebook"), _s("meera", "add", item="pen"), _s("meera", "remove", item="notebook"),
                  _s("meera", "qty", item="notebook", qty=3)],
        "noise": 30, "seed": 3, "slow_inventory": False,
    },
    {
        "id": "two-bugs",
        "name": "Two shoppers, two bugs",
        "description": "Ravi hits the coupon bug while Meera hits the quantity bug. GhostBug investigates the first crash in the session.",
        "bug": "both",
        "steps": [_s("ravi", "add", item="bag"), _s("meera", "add", item="pen"), _s("ravi", "coupon"),
                  _s("meera", "remove", item="pen"), _s("ravi", "remove", item="bag"), _s("ravi", "checkout"),
                  _s("meera", "qty", item="pen", qty=2)],
        "noise": 60, "seed": 11, "slow_inventory": False,
    },
    {
        "id": "healthy",
        "name": "Healthy shopping (no bug)",
        "description": "Normal shopping: the coupon is applied after the cart is final. Nothing should crash.",
        "bug": "none",
        "steps": [_s("ravi", "add", item="bag"), _s("ravi", "add", item="pen", qty=2), _s("ravi", "coupon"), _s("ravi", "checkout")],
        "noise": 30, "seed": 5, "slow_inventory": False,
    },
]

# The Benchmark page runs these: the presets above at several traffic levels.
BENCHMARK = [
    {"preset": "coupon-simple", "noise": 20},
    {"preset": "coupon-simple", "noise": 150},
    {"preset": "coupon-race", "noise": 40},
    {"preset": "coupon-race", "noise": 100},
    {"preset": "qty-removed", "noise": 50},
    {"preset": "qty-removed", "noise": 250},
    {"preset": "two-bugs", "noise": 100},
    {"preset": "healthy", "noise": 60},
]

router = APIRouter(prefix="/api/lab", tags=["lab"])


@router.get("/scenarios")
def scenarios() -> dict:
    return {"presets": PRESETS, "benchmark": BENCHMARK}


@router.get("/bugs")
def get_bugs() -> Bugs:
    return Bugs(**shop_app.BUGS)


@router.put("/bugs")
def set_bugs(bugs: Bugs) -> Bugs:
    with replay_lock:
        shop_app.BUGS.update(bugs.model_dump())
    return Bugs(**shop_app.BUGS)


@router.post("/run")
def run(sc: Scenario, request: Request) -> dict:
    folder = getattr(request.app.state, "recordings_dir", RECORDINGS)
    try:
        return run_scenario(sc, Path(folder))
    except Exception as exc:  # pragma: no cover - reported to the page
        raise HTTPException(500, f"the scenario could not run: {exc}") from exc


def cache_salt() -> str:
    """Investigations depend on which bugs are switched on, so results are cached per setting."""
    return ",".join(f"{k}={int(v)}" for k, v in sorted(shop_app.BUGS.items()))
