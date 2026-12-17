# GhostBug

Capture, replay and minimize hard-to-reproduce bugs in Python web apps.

GhostBug records what happens inside a running FastAPI app. When the app fails, GhostBug replays the recording, searches for the order of events that causes the failure, and cuts it down to the smallest sequence that still fails.

## Status

| Module | State |
|---|---|
| 1. Event capture (recorder + FastAPI middleware) | done |
| 2. Replay (in-process ASGI replay + reproduction rate + CLI) | done |
| 3. Ordering search (happens-before + nearest-first search + trigger detection) | done |
| 4. Minimization (delta debugging) | next |
| 5. Web dashboard (React) | planned |

## Setup (Windows, PowerShell)

```powershell
cd D:\MCA_PROJECTS\ghostbug
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
pytest
```

## Try the demo shop

```powershell
uvicorn examples.shop_app:app --reload
```

Open http://127.0.0.1:8000/docs and call these in order: add `bag`, apply coupon `SAVE50`, remove `bag`, checkout. Checkout fails with a 500, and every step is recorded in `recordings/shop.jsonl`.

Stop the server (Ctrl+C), then replay the recording against a fresh copy of the app:

```powershell
ghostbug replay recordings/shop.jsonl --app examples.shop_app:replay_app --reset examples.shop_app:carts.clear --runs 100 -v
```

```
session 1 of 1: 4 requests
looking for: AssertionError on POST /cart/ravi/checkout
  ok   200 POST /cart/ravi/add
  ok   200 POST /cart/ravi/coupon
  ok   200 POST /cart/ravi/remove
  FAIL 500 POST /cart/ravi/checkout
reproduced in 100 of 100 runs (100%)
```

The recording file keeps every session the app was started for; `--session` picks one (default: the latest).

### How replay works

- Requests are rebuilt from the recorded REQUEST events (method, path, query, headers, body) and sent straight into the ASGI app, with no server or network. One replay of the demo takes a few milliseconds.
- `--app` is a factory, so every run gets a brand-new app. If the factory takes a `recorder` argument, GhostBug passes an in-memory one and collects the replay's own events. `--reset` clears state the factory does not own, such as module-level dicts or a test database.
- A replay *reproduces* the bug when it fails on the same request with the same exception type as the recording. Redacted headers (such as `Authorization`) are not re-sent. Pass `header_overrides` to `Replayer` to supply test credentials.
- Requests are replayed one at a time, in arrival order. Trying other orders is Module 3.
- `examples.shop_app:replay_app` is the shop with its slow inventory service stubbed out, so replays run at full speed.

## Ordering search: when arrival order hides the bug

The shop's `remove` waits 0.5 s on a simulated inventory service before it changes the cart. If a coupon is applied during that wait, the coupon is computed on the full cart and the remove lands afterwards. The remove *arrived* first, but the coupon *took effect* first.

```powershell
uvicorn examples.shop_app:app          # terminal 1
python -m examples.race_client         # terminal 2: checkout returns 500
```

Stop the server. Replaying in arrival order does not reproduce the crash:

```
ghostbug replay recordings/shop.jsonl --app examples.shop_app:replay_app --reset examples.shop_app:carts.clear --runs 20
reproduced in 0 of 20 runs (0%)
```

Ordering search does:

```
ghostbug orders recordings/shop.jsonl --app examples.shop_app:replay_app --reset examples.shop_app:carts.clear

6 requests, 1 concurrent pair(s)
  #4 POST /cart/ravi/remove  ||  #5 POST /cart/ravi/coupon
recorded order: passes
tried 2 order(s) (all possible orders): 1 fail, 1 pass
failing order (1 swap(s) from the recording):
  ...
trigger: #5 POST /cart/ravi/coupon runs before #4 POST /cart/ravi/remove
```

How it works:

1. **Happens-before.** Request A must come before B if A was answered before B arrived. Requests whose time spans overlap are concurrent, and either order is possible. Only orders that respect every happens-before pair are tried, so each order tried could really have happened.
2. **Search.** `--strategy nearest` (default) starts from the recorded order and explores one swap of adjacent concurrent requests at a time, breadth-first, so the orders closest to what was observed come first. `--strategy random --seed N` samples orders instead. `--max-orders` caps the number of replays, because possible orders grow factorially.
3. **Triggers.** A concurrent pair (A, B) is a trigger when A ran before B in every failing order and B before A in at least one passing order.

Requests that began after the failing request ended cannot have caused the failure, so they are left out. `--all-orders` ignores the recorded timing and treats every request as concurrent.

## Using it in your own app

```python
from ghostbug import Recorder, record_event
from ghostbug.integrations.fastapi import GhostBugMiddleware

app.add_middleware(GhostBugMiddleware, recorder=Recorder("recordings/run.jsonl"))

# anywhere in your code, to record a state change:
record_event("order.paid", order_id=42)
```

And to replay from Python:

```python
from ghostbug import load_events
from ghostbug.replay import Replayer, expected_failure, requests_from_events

requests = requests_from_events(load_events("recordings/run.jsonl"))
replayer = Replayer(create_app, reset=reset_db)
print(replayer.reproduce(requests, expected_failure(requests), runs=100))
```
