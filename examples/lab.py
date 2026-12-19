"""The Bug Lab: run a scenario you design against a demo app, and record it.

This is a dashboard plugin for the two demo apps (the shop and the cinema), not part of GhostBug itself.
GhostBug only needs recordings; the Lab is a convenient way to make them.

    ghostbug dashboard --app examples.shop_app:replay_app --reset examples.shop_app:carts.clear \
        --app-for "tickets*.jsonl" examples.ticket_app:replay_app --lab examples.lab

Routes (all under /api/lab):

    GET  /scenarios   ready-made scenarios (used by the Lab and the Benchmark pages)
    GET  /bugs        which planted bugs are switched on
    PUT  /bugs        switch planted bugs on or off ("off" runs the fixed code)
    POST /run         run a scenario, record it, return where the recording went
    POST /live        run a scenario slowly in the background, into <app>'s live file (for the Live page)
    GET  /live        is a live run going on, and how did the last one end

A scenario is a list of steps (one user doing one action in one of the apps). Consecutive steps
marked ``together`` are sent at the same time, in order, a few milliseconds
apart, which is how races happen. ``noise`` adds random requests by other
users around the steps, so GhostBug has something to cut away.
"""

from __future__ import annotations

import random
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.testclient import TestClient
from pydantic import BaseModel, Field, model_validator

from examples import busy_client, shop_app, ticket_app, ticket_client
from ghostbug import Recorder, load_events, split_sessions
from ghostbug.dashboard.server import replay_lock

RECORDINGS = Path("recordings")
# Where each app's runs are recorded. The dashboard picks the app to replay by file name.
LAB_FILES = {"shop": "lab.jsonl", "tickets": "tickets-lab.jsonl"}
LIVE_FILES = {"shop": "live.jsonl", "tickets": "tickets-live.jsonl"}
NOISE_USERS = ["asha", "bilal", "chen", "divya", "eli", "farah", "gopal", "hina"]

AppName = Literal["shop", "tickets"]
Action = Literal["add", "remove", "coupon", "qty", "checkout", "select", "confirm", "cancel", "receipt"]
ACTIONS = {
    "shop": {"add", "remove", "coupon", "qty", "checkout"},
    "tickets": {"select", "confirm", "cancel", "receipt"},
}


class Step(BaseModel):
    user: str = Field("ravi", pattern=r"^[a-z][a-z0-9_-]{0,19}$")
    action: Action
    item: Literal["pen", "notebook", "bag"] = "bag"
    qty: int = Field(1, ge=1, le=20)
    code: Literal["SAVE50", "BOGUS"] = "SAVE50"
    seat: Literal["A1", "A2", "A3", "B1", "B2"] = "A1"
    together: bool = False  # sent at the same time as the step before


class Scenario(BaseModel):
    app: AppName = "shop"
    name: str = Field("Custom scenario", max_length=80)
    description: str = Field("", max_length=400)
    steps: list[Step] = Field(min_length=1, max_length=40)
    noise: int = Field(0, ge=0, le=400)
    seed: int = Field(0, ge=0, le=1_000_000)
    # The shop's "remove" waits on inventory, the cinema's "confirm" on the payment, so races can happen.
    slow_inventory: bool = True

    @model_validator(mode="after")
    def _actions_fit_the_app(self) -> "Scenario":
        for step in self.steps:
            if step.action not in ACTIONS[self.app]:
                raise ValueError(f"the {self.app} app has no action {step.action!r}")
        return self


class Bugs(BaseModel):
    """The bug switches of both apps. A PUT changes only the ones it names."""

    coupon: bool = True
    qty: bool = True
    seat: bool = True
    receipt: bool = True


def all_bugs() -> dict[str, bool]:
    return {**shop_app.BUGS, **ticket_app.BUGS}


def _send(client: TestClient, app: str, step: Step):
    if app == "tickets":
        base = f"/tickets/{step.user}/{step.action}"
        if step.action == "select":
            return client.post(base, json={"seat": step.seat})
        return client.get(base) if step.action == "receipt" else client.post(base)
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


class _Paced:
    """A client that waits before each request, so a run can be watched as it happens."""

    def __init__(self, client: TestClient, pace: float):
        self.client, self.pace = client, pace

    def post(self, *args, **kwargs):
        time.sleep(self.pace)
        return self.client.post(*args, **kwargs)

    def get(self, *args, **kwargs):
        time.sleep(self.pace)
        return self.client.get(*args, **kwargs)


@contextmanager
def _fresh_app(name: str, rec: Recorder, slow: bool) -> Iterator[TestClient]:
    """The app with no data in it, and its slow service switched on or off."""
    latency = 0.25 if slow else 0.0
    if name == "tickets":
        with tempfile.TemporaryDirectory(prefix="ghostbug-") as folder:
            app = ticket_app.create_app(rec, db_path=Path(folder) / "tickets.db")
            ticket_app.PAYMENT_LATENCY = latency
            try:
                with TestClient(app, raise_server_exceptions=False) as client:  # "with": one event loop for all requests
                    yield client
            finally:
                ticket_app.PAYMENT_LATENCY = 0.0
                app.state.database.close()  # Windows cannot delete an open file
        return
    shop_app.carts.clear()
    shop_app.INVENTORY_LATENCY = latency
    try:
        with TestClient(shop_app.create_app(rec), raise_server_exceptions=False) as client:
            yield client
    finally:
        shop_app.carts.clear()
        shop_app.INVENTORY_LATENCY = 0.0


def run_scenario(sc: Scenario, recordings: Path = RECORDINGS, file: str | None = None, pace: float = 0.0) -> dict:
    """Run the scenario against a fresh copy of its app, recording into recordings/<file>."""
    file = file or LAB_FILES[sc.app]
    path = recordings / file
    noise = ticket_client.noise if sc.app == "tickets" else busy_client.noise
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
        started = time.perf_counter()
        with Recorder(path) as rec, _fresh_app(sc.app, rec, sc.slow_inventory) as client:
            paced = _Paced(client, pace) if pace else client
            for g, group in enumerate(groups):
                noise(paced, rng, gaps[g], noise_users)
                if len(group) == 1:
                    statuses[group[0]] = _send(paced, sc.app, sc.steps[group[0]]).status_code
                    continue
                threads = []
                for k, i in enumerate(group):
                    def go(i=i):
                        statuses[i] = _send(client, sc.app, sc.steps[i]).status_code
                    t = threading.Thread(target=go)
                    t.start()
                    threads.append(t)
                    if k < len(group) - 1:
                        time.sleep(0.06)  # arrive in the listed order, a moment apart
                for t in threads:
                    t.join()
            noise(paced, rng, gaps[-1], noise_users)
        seconds = time.perf_counter() - started

    sessions = split_sessions(load_events(path))
    events = sessions[-1]
    return {
        "app": sc.app,
        "file": file,
        "session": len(sessions) - 1,
        "crashed": any(s is not None and s >= 500 for s in statuses),
        "statuses": statuses,
        "requests": sum(1 for e in events if e.kind.value == "request"),
        "events": len(events),
        "seconds": round(seconds, 3),
        "bugs": all_bugs(),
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
    {
        "id": "seat-race",
        "app": "tickets",
        "name": "The ghost: two people, one seat",
        "description": "Priya confirms seat A1 and waits on the payment. Karan selects A1, which still looks free, then confirms: the database refuses a second booking. Replayed in arrival order, Karan is simply told the seat is taken.",
        "bug": "seat",
        "steps": [_s("priya", "select", seat="A1"), _s("priya", "confirm"), _s("karan", "select", seat="A1", together=True),
                  _s("karan", "confirm")],
        "noise": 40, "seed": 4, "slow_inventory": True,
    },
    {
        "id": "seat-simple",
        "app": "tickets",
        "name": "Same seat, one after the other",
        "description": "Both select A1 before either confirms. No timing is needed: the second confirm always crashes on the UNIQUE constraint.",
        "bug": "seat",
        "steps": [_s("priya", "select", seat="A1"), _s("karan", "select", seat="A1"), _s("priya", "confirm"), _s("karan", "confirm")],
        "noise": 20, "seed": 2, "slow_inventory": False,
    },
    {
        "id": "receipt-cancelled",
        "app": "tickets",
        "name": "Receipt of a cancelled booking",
        "description": "Priya books, cancels, then opens the receipt. The payment is still there but the booking is gone: TypeError.",
        "bug": "receipt",
        "steps": [_s("priya", "select", seat="B1"), _s("priya", "confirm"), _s("priya", "receipt"), _s("priya", "cancel"),
                  _s("priya", "receipt")],
        "noise": 30, "seed": 6, "slow_inventory": False,
    },
    {
        "id": "healthy-tickets",
        "app": "tickets",
        "name": "Healthy booking (no bug)",
        "description": "Two people book different seats. Nothing should crash.",
        "bug": "none",
        "steps": [_s("priya", "select", seat="A1"), _s("karan", "select", seat="A2"), _s("priya", "confirm"), _s("karan", "confirm"),
                  _s("priya", "receipt")],
        "noise": 30, "seed": 8, "slow_inventory": False,
    },
]
for _preset in PRESETS:
    _preset.setdefault("app", "shop")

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
    {"preset": "seat-race", "noise": 40},
    {"preset": "seat-race", "noise": 100},
    {"preset": "receipt-cancelled", "noise": 150},
    {"preset": "healthy-tickets", "noise": 60},
]

router = APIRouter(prefix="/api/lab", tags=["lab"])


@router.get("/scenarios")
def scenarios() -> dict:
    return {"presets": PRESETS, "benchmark": BENCHMARK}


@router.get("/bugs")
def get_bugs() -> Bugs:
    return Bugs(**all_bugs())


@router.put("/bugs")
def set_bugs(bugs: Bugs) -> Bugs:
    with replay_lock:
        for name, on in bugs.model_dump(exclude_unset=True).items():
            (shop_app if name in shop_app.BUGS else ticket_app).BUGS[name] = on
    return Bugs(**all_bugs())


@router.post("/run")
def run(sc: Scenario, request: Request) -> dict:
    folder = getattr(request.app.state, "recordings_dir", RECORDINGS)
    try:
        return run_scenario(sc, Path(folder))
    except Exception as exc:  # pragma: no cover - reported to the page
        raise HTTPException(500, f"the scenario could not run: {exc}") from exc


live_state: dict = {"running": False, "file": LIVE_FILES["shop"], "started": None, "last": None, "error": None}
_live_guard = threading.Lock()


@router.post("/live")
def live_run(sc: Scenario, request: Request, pace: float = Query(0.12, ge=0.02, le=1.0)) -> dict:
    """Start a slow run in the background; the Live page watches the file while it records."""
    folder = Path(getattr(request.app.state, "recordings_dir", RECORDINGS))
    with _live_guard:
        if live_state["running"]:
            raise HTTPException(409, "a live run is already going on")
        live_state.update(running=True, file=LIVE_FILES[sc.app], started=time.time(), error=None)

    def work():
        try:
            live_state["last"] = run_scenario(sc, folder, LIVE_FILES[sc.app], pace)
        except Exception as exc:  # pragma: no cover - reported to the page
            live_state["error"] = str(exc)
        finally:
            live_state["running"] = False

    threading.Thread(target=work, daemon=True).start()
    expected = (len(sc.steps) + sc.noise) * pace
    return {"file": LIVE_FILES[sc.app], "started": live_state["started"], "expected_seconds": round(expected, 1)}


@router.get("/live")
def live_status() -> dict:
    return live_state


def cache_salt() -> str:
    """Investigations depend on which bugs are switched on, so results are cached per setting."""
    return ",".join(f"{k}={int(v)}" for k, v in sorted(all_bugs().items()))
