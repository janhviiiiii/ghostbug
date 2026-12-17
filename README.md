# GhostBug

Capture, replay and minimize hard-to-reproduce bugs in Python web apps.

GhostBug records what happens inside a running FastAPI app. When the app fails, GhostBug replays the recording, searches for the order of events that causes the failure, and cuts it down to the smallest sequence that still fails.

## Status

| Module | State |
|---|---|
| 1. Event capture (recorder + FastAPI middleware) | done |
| 2. Replay (in-process ASGI replay + reproduction rate + CLI) | done |
| 3. Ordering search | next |
| 4. Minimization (delta debugging) | planned |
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
ghostbug replay recordings/shop.jsonl --app examples.shop_app:create_app --reset examples.shop_app:carts.clear --runs 100 -v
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
