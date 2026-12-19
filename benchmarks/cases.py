"""The cases of ``ghostbug bench benchmarks.cases``. ``needed`` was written down before the benchmark's
first run. The library and the real bugs had been investigated before, so their answers were not a surprise.

synthetic    the demo shop and cinema with planted bugs, plus a small stock app below. A seed decides the traffic around the bug.
independent  library-app, in the folder next to this project. Its bug was made on purpose too.
historical   real bugs of published projects, see REAL_WORLD_CASE_STUDIES.md. Record them first with case_studies/run.py.
"""

from __future__ import annotations

import random
import tempfile
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from examples import lab, shop_app, ticket_app
from ghostbug import Recorder, load_events, split_sessions
from ghostbug.bench import Case, Skip
from ghostbug.config import load_config
from ghostbug.integrations.fastapi import GhostBugMiddleware
from ghostbug.process import ProcessReplayer
from ghostbug.replay import Replayer

ROOT = Path(__file__).resolve().parents[1]
PRESETS = {p["id"]: p for p in lab.PRESETS}


# ---------------------------------------------------------------- the demo apps


def demo_traffic(preset: str, noise: tuple[int, int]):
    def events(seed: int):
        amount = random.Random(f"{preset}/{seed}").randint(*noise)
        scenario = lab.Scenario(**{**{k: v for k, v in PRESETS[preset].items() if k not in ("id", "bug")}, "noise": amount, "seed": seed})
        with tempfile.TemporaryDirectory(prefix="ghostbug-") as folder:
            run = lab.run_scenario(scenario, Path(folder))
            return split_sessions(load_events(Path(folder) / run["file"]))[-1]
    return events


class Switched(Replayer):
    """Replays the demo apps with one planted bug switched off, which is their fixed version."""

    def __init__(self, *args, fixed: str, **kwargs):
        super().__init__(*args, **kwargs)
        self.switches = next(app.BUGS for app in (shop_app, ticket_app) if fixed in app.BUGS)
        self.fixed = fixed

    def replay(self, *args, **kwargs):
        self.switches[self.fixed] = False
        try:
            return super().replay(*args, **kwargs)
        finally:
            self.switches[self.fixed] = True


def demo(name, preset, cause, needed=(), noise=(20, 150), fixed=None, **kwargs) -> Case:
    app, reset = (ticket_app.replay_app, None) if PRESETS[preset]["app"] == "tickets" else (shop_app.replay_app, shop_app.carts.clear)

    def replayer():
        return Switched(app, reset=reset, fixed=fixed) if fixed else Replayer(app, reset=reset)
    return Case(name, "synthetic", cause, demo_traffic(preset, noise), replayer, needed, **kwargs)


# ---------------------------------------------------------------- a stock app: wrong answers and unstable bugs


def never_negative(answer):
    if answer.path == "/stock" and answer.json()["left"] < 0:
        return "negative stock"


def stock_app(unstable: bool):
    """Two bugs: an undo can be repeated, and an import crashes after a cancelled one, if ``unstable`` only sometimes."""
    def create(recorder=None):
        app = FastAPI()
        app.add_middleware(GhostBugMiddleware, recorder=recorder or Recorder(), checks=[] if unstable else [never_negative])
        state = {"left": 3, "half_done": False}

        @app.post("/buy/{who}")
        def buy(who: str):
            if state["left"] < 1:
                return {"sold": False}
            state["left"] -= 1
            return {"sold": True}

        @app.post("/fix/{amount}")
        def fix(amount: int):
            state["left"] += amount
            return state

        @app.post("/import/cancel")
        def cancel():
            state["half_done"] = True
            return state

        @app.post("/import")
        def start():
            if unstable and state["half_done"] and random.random() < 0.5:
                raise RuntimeError("the last import was not cleaned up")
            return state

        @app.get("/stock")
        def stock():
            return {"left": state["left"]}
        return app
    return create


def stock_traffic(unstable: bool):
    def events(seed: int):
        rng = random.Random(seed)
        for attempt in range(40):  # an unstable bug does not show up in every recording
            recorder = Recorder()
            with TestClient(stock_app(unstable)(recorder), raise_server_exceptions=False) as client:
                def noise():
                    for _ in range(rng.randint(5, 30)):
                        client.get("/stock") if rng.random() < 0.5 else client.post("/buy/" + rng.choice(["asha", "ravi", "john"]))
                noise()
                client.post("/import/cancel" if unstable else "/fix/-5")
                noise()
                crashed = client.post("/import").status_code == 500 if unstable else True
                if not unstable:
                    client.get("/stock")
            if crashed:
                return recorder.events()
        raise RuntimeError("the unstable bug did not show up in 40 recordings")
    return events


SYNTHETIC = [
    demo("coupon", "coupon-simple", "a discount is fixed before an item is removed",
         ("POST /cart/ravi/add", "POST /cart/ravi/coupon", "POST /cart/ravi/remove", "POST /cart/ravi/checkout"), strategies=("guided",)),
    demo("quantity", "qty-removed", "the quantity of something that is not in the cart is changed",
         ("POST /cart/meera/qty",), strategies=("guided",)),
    demo("receipt", "receipt-cancelled", "the receipt of a cancelled booking is opened",
         ("POST /tickets/priya/select", "POST /tickets/priya/confirm", "POST /tickets/priya/cancel", "GET /tickets/priya/receipt"), strategies=("guided",)),
    demo("seat", "seat-simple", "two people select one seat, then both confirm",
         ("POST /tickets/priya/select", "POST /tickets/karan/select", "POST /tickets/priya/confirm", "POST /tickets/karan/confirm"), strategies=("guided",)),
    demo("coupon race", "coupon-race", "the coupon overtakes the removal, which was sent first",
         ("POST /cart/ravi/add", "POST /cart/ravi/coupon", "POST /cart/ravi/remove", "POST /cart/ravi/checkout")),
    demo("seat race", "seat-race", "the second selection overtakes the first confirmation",
         ("POST /tickets/priya/select", "POST /tickets/karan/select", "POST /tickets/priya/confirm", "POST /tickets/karan/confirm")),
    Case("wrong answer", "synthetic", "a correction makes the stock negative; nothing crashes", stock_traffic(False),
         lambda: Replayer(stock_app(False)), ("POST /fix/-5", "GET /stock"), strategies=("guided",)),
    Case("unstable", "synthetic", "an import after a cancelled one crashes in half of the runs", stock_traffic(True),
         lambda: Replayer(stock_app(True)), ("POST /import/cancel", "POST /import"), strategies=("guided",), options={"runs_per_test": 10}),
    demo("healthy shop", "healthy", "no bug", expect="nothing", strategies=("guided",)),
    demo("healthy cinema", "healthy-tickets", "no bug", expect="nothing", strategies=("guided",)),
    demo("coupon race, fixed app", "coupon-race", "recorded with the bug, replayed without it", fixed="coupon", expect="nothing"),
    demo("seat race, fixed app", "seat-race", "recorded with the bug, replayed without it", fixed="seat", expect="nothing"),
]


# ---------------------------------------------------------------- apps of their own


def external(name, kind, cause, folder: Path, app: str, recording: str, needed=(), **kwargs) -> Case:
    def events(seed: int):
        return split_sessions(load_events(folder / recording))[-1]

    def replayer():
        if not (folder / recording).exists():
            raise Skip(f"there is no recording {folder / recording}")
        config = load_config(folder / "ghostbug.toml")[app]
        if not config.python.exists():
            raise Skip(f"{app} has no Python environment at {config.python}")
        return ProcessReplayer(config)
    return Case(name, kind, cause, events, replayer, needed, **kwargs)


LIBRARY, STUDIES = ROOT.parent / "library-app", ROOT / "case_studies"
INDEPENDENT = [
    external("library", "independent", "a renewal takes effect after the return of the book", LIBRARY, "library", "recordings/library.jsonl",
             ("POST /loans", "POST /loans/5/return", "POST /loans/5/renew", "GET /members/meera/reminders")),
]


def study(name, cause, app=None, **kwargs) -> Case:
    title = name if app is None else f"{name}, fixed version"
    return external(title, "historical", cause, STUDIES, f"{name}-{app or 'affected'}", f"recordings/{name}-affected.jsonl", strategies=("guided",), **kwargs)


# The Datasette bug shows up in about one replay of ten, so every try needs many. Few orders, because each takes 7 seconds.
OFTEN = {"runs_per_test": 40, "max_orders": 2, "verify_runs": 100}
HISTORICAL = [
    study("strawberry_defaults", "two searches share one default list", needed=("POST /graphql", "POST /graphql"), seeds=3),
    study("strawberry_defaults", "recorded with the bug, replayed without it", "fixed", expect="nothing", seeds=3),
    study("datasette_schema", "a reading thread does not know a table that was just made", seeds=3, options=OFTEN,
          needed=("POST /data/-/create", "POST /data/notes/-/insert", "GET /data/notes.json")),
    study("datasette_schema", "recorded with the bug, replayed without it", "fixed", expect="nothing", seeds=3, options=OFTEN),
    study("strawberry_extensions", "two requests interrupt each other and share one object", expect="out of reach", seeds=3),
    study("datasette_refresh", "two requests interrupt each other and make the same table", expect="out of reach", seeds=3),
]

CASES = [*SYNTHETIC, *INDEPENDENT, *HISTORICAL]
assert len({c.name for c in CASES}) == len(CASES)
