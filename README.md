# GhostBug

Capture, replay and minimize hard-to-reproduce bugs in Python web apps.

Some bugs appear only when requests overlap, and vanish when you try again. GhostBug records the requests to a FastAPI app, brings the crash back, cuts it down to the few requests that cause it, and writes a pytest test.

**Record → Replay → Reorder → Shrink → Verify → Test**

![The answer GhostBug gives](report/media/screens/11-answer.png)

## Status

| Module | State |
|---|---|
| 1. Event capture (recorder + FastAPI middleware) | done |
| 2. Replay (in-process ASGI replay + reproduction rate + CLI) | done |
| 3. Ordering search (happens-before + guided search + trigger detection) | done |
| 4. Minimization (delta debugging + regression test output) | done |
| 5. Web dashboard (React + FastAPI) | done |
| 6. Bug Lab, benchmark, upload, multi-page UI | done |
| 7. Investigation settings, saved investigations, reports, live monitor | done |
| 8. Second demo app (cinema tickets on SQLite), several apps per dashboard | done |
| 9. Failure identity, privacy, apps in other projects, stricter generated tests | done |
| 10. Guided search, checkpoint experiment, real bugs, benchmark with known answers | done |

New here? Read the [demo and viva guide](DEMO_AND_VIVA_GUIDE.md) first. Others: [how the search works](ALGORITHM_EXPLANATION.md),
[real bugs](REAL_WORLD_CASE_STUDIES.md), [using GhostBug with your app](EXTERNAL_APP_INTEGRATION.md), [audit](PROJECT_AUDIT.md), [roadmap](IMPLEMENTATION_ROADMAP.md),
[research notes](RESEARCH_NOTES.md).

## Run the demo (one step)

**Double-click `run-demo.bat`** in the project folder.

It records a crash in each demo app (the shop and the cinema), starts the dashboard and opens http://127.0.0.1:8001 in your browser.
The home page explains the project; **Open the latest crash** and press **Start the investigation**,
or go to the **Bug Lab** to write your own scenario. Keep the black window open while you use the dashboard;
close it (or press Ctrl+C) to stop.

From a terminal instead: `.\.venv\Scripts\python -m examples.demo`. Run it again for a fresh
recording; it shows up as a new session on the Sessions page after **Refresh**.

## Setup (Windows, PowerShell)

```powershell
git clone <this repository's address> ghostbug
cd ghostbug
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
- The app's startup and shutdown code runs around every replay. Ids that the server made (`{"id": 8}`) are translated to the ids of the replay, in URLs, queries and bodies. `--credential Authorization=env:TEST_TOKEN` supplies a test value for something that was removed as secret.
- A replay *reproduces* the bug when it fails on the same request with the same exception type as the recording. Headers that were removed as secret (such as `Authorization`) are not re-sent; secret fields in a body are sent as `[redacted]`. 
- Requests are replayed one at a time, in arrival order. Trying other orders is Module 3.
- `examples.shop_app:replay_app` is the shop with its slow inventory service stubbed out, so replays run at full speed.

### What GhostBug promises

- **Recording does not break the app.** If an event cannot be stored (odd data, a full disk), it is counted in `recorder.lost`, logged once, and the request goes on.
- **Replaying does not change recordings.** During a replay no recording file is opened or written, even if your factory creates a file `Recorder`.
- **A damaged recording is still readable.** Half-written or invalid lines are skipped and reported; `read_events(path)` returns their line numbers.
- **Cancelled requests are not crashes.** They are recorded as `cancelled`.
- **The same bug, not just a similar one.** A replayed crash counts only if the exception, the message and the place in the app's code match the recording. Ids, dates and numbers in messages are ignored, because they change when requests are removed. `--match flexible` ignores the message, `--match legacy` compares only the endpoint and exception type.
- **Wrong answers count too.** A check is a small function that looks at each answer, so GhostBug can also shrink bugs that return 200. Only the check's name and message are recorded, not the answer. The app you replay against must use the same checks:

  ```python
  def total_is_not_negative(answer):
      if answer.path.endswith("/total") and answer.status == 200 and answer.json()["total"] < 0:
          return "negative total"

  app.add_middleware(GhostBugMiddleware, recorder=recorder, checks=[total_is_not_negative])
  ```
- **A replay that cannot work says why.** A request may take 30 seconds (`--timeout`, 0 for no limit). A request whose body was cut by `max_body_bytes` is refused instead of being sent incomplete.

A time limit cannot interrupt code that blocks the event loop itself, such as `time.sleep` in an `async def`.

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
first failing order: number 2
failing order (1 swap(s) from the recording):
  ...
trigger: #5 POST /cart/ravi/coupon runs before #4 POST /cart/ravi/remove
```

How it works:

1. **Happens-before.** Request A must come before B if A was answered before B arrived. Requests whose time spans overlap are concurrent, and either order is possible. Only orders that respect every happens-before pair are tried, so each order tried could really have happened.
2. **Search.** `--strategy guided` (default) first swaps requests that touched the same data as the crash. It takes turns with the two plain searches: `nearest` (closest to the recording first) and `random` (`--seed N`). Because every third try is a plain one, wrong clues can delay a crash but never hide it. An app can help with `touches("cart:ravi", write=True)`. How it works and how it compares: [ALGORITHM_EXPLANATION.md](ALGORITHM_EXPLANATION.md). `--max-orders` caps the number of replays, because possible orders grow factorially.
3. **Triggers.** A concurrent pair (A, B) is a trigger when A ran before B in every failing order and B before A in at least one passing order.

Requests that began after the failing request ended cannot have caused the failure, so they are left out. `--all-orders` ignores the recorded timing and treats every request as concurrent.

### Tried on real bugs

Four reported and fixed bugs of Datasette and Strawberry GraphQL were replayed in their affected and fixed versions. Two were reproduced and shortened with
`ghostbug minimize`, one only with the experiment below, one not at all. See [REAL_WORLD_CASE_STUDIES.md](REAL_WORLD_CASE_STUDIES.md).

### Benchmark with known answers

```
ghostbug bench benchmarks.cases --seeds 30 --out BENCHMARK_RESULTS.csv     # about 40 minutes with everything installed
ghostbug bench benchmarks.cases --seeds 2 --only synthetic                 # a quick look
```

Every case in [benchmarks/cases.py](benchmarks/cases.py) states in advance which requests are needed, so a wrong result counts as wrong. Cases whose app is not installed are skipped.
Results of made-up, independent and real bugs are shown in separate tables and are never averaged together.

### Experiment: races inside handlers

Whole requests are replayed one after another, so two handlers that interrupt each other cannot be reproduced that way. For `async` code there is an
experiment. Mark the places where a handler may be interrupted, record the bug, and search:

```python
from ghostbug import checkpoint

left = state["stock"]
await checkpoint("stock read")      # does nothing in normal operation
state["stock"] = left - 1
```

```
ghostbug interleave recordings/shop.jsonl --app shop:create_app
```

It works only for apps replayed in GhostBug's own process, and does not control threads or databases.

## A second app: cinema tickets on SQLite

`examples/ticket_app.py` shares nothing with the shop: it books cinema seats in an SQLite database. Two people want
the same seat. Priya confirms and waits on the payment; Karan selects the seat, which still looks free, then confirms
and the database refuses (`IntegrityError: UNIQUE constraint failed`). In arrival order the crash is hidden.

```powershell
uvicorn examples.ticket_app:app          # terminal 1
python -m examples.ticket_client         # terminal 2, then stop the server
ghostbug minimize recordings/tickets.jsonl --app examples.ticket_app:replay_app
```

There is no `--reset`: the factory gives each replay its own empty in-memory database, so `tickets.db` is never touched.

## An app in its own project: `ghostbug.toml`

An app with its own folder, packages and database is described once, in a file called `ghostbug.toml`:

```toml
[app.library]
factory = "library.main:create_app"
version = "git"
python  = ".venv/Scripts/python.exe"

[app.library.replay]
test_environment = "a new SQLite database in memory for every replay"
environment      = { LIBRARY_DB = ":memory:" }
credentials      = { X-Api-Key = "replay-key" }
```

```
ghostbug check                                  # tries everything a replay needs and explains the first problem
ghostbug minimize recordings/library.jsonl      # finds the app by the name written in the recording
ghostbug dashboard                              # shows and investigates it as well
```

GhostBug runs such an app in a **separate process** with the app's own Python, and refuses to start until `test_environment` says what is
used instead of real data. See [EXTERNAL_APP_INTEGRATION.md](EXTERNAL_APP_INTEGRATION.md) for every setting, the limits and a worked example.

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

## Privacy and security

A recording is made to be shared, so secrets are removed **before** anything is written:

| Step | What it removes | Example |
|---|---|---|
| By name | headers, query values, and JSON, form and multipart fields at any depth whose name looks secret | `password`, `X-Auth-Token`, `api_key`, `cvv` |
| By value | the same value repeated in an error message, traceback or custom event of that request | `cannot log in with [redacted]` |
| By shape | in free text: `password=…`, `Bearer …`, JWTs, `user:password@host`, card numbers | `Authorization: [redacted]` |

Each request lists what was removed (`"redacted": ["body:user.password"]`), never the value. The full list of names is `DEFAULT_FIELDS` in `src/ghostbug/privacy.py`. Change it like this:

```python
app.add_middleware(GhostBugMiddleware,
    recorder=Recorder("recordings/run.jsonl", max_bytes=50_000_000, keep_files=5, keep_days=30),
    redact_fields=["phone", "email*"],   # also remove these
    keep_fields=["max_tokens"],          # this one is not a secret
    ignore_paths=["/docs", "/reset"])    # never record these addresses
```

**What it cannot catch:** a password in a field with an innocent name, a secret inside the URL path, a secret written in your source code, and very short values (under 4 characters) repeated in messages. Look through a recording before you share it. Recordings made before this feature are not cleaned.

**File size.** At 100 MB (`max_bytes`) a recording is renamed to `<name>.old-<date>-<time>.jsonl` and a new one starts. A session that is running at that moment is split in two. Old files are deleted only if you set `keep_files` or `keep_days`.

**Dashboard.** It answers only to this computer and refuses requests that come from other web pages. To open it to other computers you need a token: `ghostbug dashboard --host 0.0.0.0 --token auto` prints a link that contains one. The connection is plain HTTP, so use that only on a network you trust.

## Minimization: the full pipeline

`ghostbug minimize` runs every step on one recording: replay in recorded order, ordering search if that does not fail, delta debugging, and a final reliability check. The busy-shop demo hides the race among six other shoppers:

```powershell
uvicorn examples.shop_app:app                          # terminal 1
python -m examples.busy_client                         # terminal 2, then stop the server
ghostbug minimize recordings/shop.jsonl --app examples.shop_app:replay_app --reset examples.shop_app:carts.clear --emit-test recordings/test_coupon_bug.py
```

```
session: 272 events, 94 requests
failure: AssertionError on POST /cart/ravi/checkout
step 1 replay in recorded order: does not reproduce
step 2 ordering search: failing order found at try 5 of 5 (1 swap(s) from the recording)
       trigger: #55 POST /cart/ravi/coupon runs before #54 POST /cart/ravi/remove
step 3 delta debugging: 64 -> 4 requests in 43 replays (0.65 s)
step 4 verify: reproduced in 20 of 20 runs (100%)
minimal reproduction:
  1. POST /cart/ravi/add  {"item":"bag"}
  2. POST /cart/ravi/coupon  {"code":"SAVE50"}
  3. POST /cart/ravi/remove  {"item":"bag"}
  4. POST /cart/ravi/checkout
cut 272 events (94 requests) to 4 requests (95.7% fewer requests)
```

How it works:

- **Delta debugging** (`ddmin`, Zeller and Hildebrandt, 2002) replays smaller and smaller subsets of the requests, keeping any that still fail. The result is *1-minimal*: removing any one request makes the failure go away.
- The failing request is pinned, so only the requests before it are searched, and every subset tried is cached.
- Requests after the failing one are dropped first, because replay stops at the failure.
- For flaky bugs, `--runs-per-test N --min-hits K` counts a subset as failing when K of N replays fail.
- `--emit-test PATH` writes a pytest test that replays the minimal sequence. It fails while the bug is present and passes once it is fixed.

### The regression test

`--emit-test PATH` writes a pytest file, and the dashboard shows the same one. It passes only if **all** of this is true:

1. Every set-up request gives the same status code as before. Otherwise the app never reached the state in which the bug shows.
2. The recorded failure is gone.
3. The last request gets a real answer: no other crash, no refused login, no missing endpoint.
4. If the bug was found by a check, that check still runs.

When it fails, it says which of these went wrong. Credentials are written as names of environment variables (`env:TEST_TOKEN`), and a missing variable makes
the test fail instead of passing. One thing only you know: what the fixed app should answer. There is a place for that line at the end of the test.

## Dashboard

`ghostbug dashboard` serves a web page over a folder of recordings (default `recordings/`, port 8001).
It has seven pages:

| Page | URL | What it does |
|---|---|---|
| Home | `/` | The problem, an interactive pipeline (click a stage: what it does, input, output, file), live totals, a guide to the pages. |
| Sessions | `/sessions` | Every recording and session; filter, search, sort; upload a `.jsonl` recording (checked line by line); delete one. |
| Investigate | `/sessions/<file>/<n>` | One session as a story: overview radar, the crash, the live investigation (replay → reorder → shrink → verify), the minimal steps with a pytest test, and a timeline of every request. `?analyze=1` starts it on open. **Settings** (verification replays, max orders, replays per candidate, crashes needed, same-bug rule, order search) change the run; results are saved and shown again on the next visit; the answer can be downloaded as a Markdown or HTML report. |
| Bug Lab | `/lab` | Dynamic input: build a scenario for the shop or the cinema step by step (app, user, action, item or seat, "same time as previous"), add background traffic, switch the app's two bugs on or off, run it, then investigate the recording. |
| Live | `/live` | Watches a recording grow over Server-Sent Events: feed of requests, requests-per-second chart, active users, and a crash alert that links to the investigation. *Live demo traffic* records a Bug Lab preset slowly into `live.jsonl` (shop) or `tickets-live.jsonl` (cinema). |
| Benchmark | `/benchmark` | Runs a suite of 12 scenarios from both apps end to end; live table, recorded-vs-minimal chart, pass rate, reduction, reliability; CSV export. `?run=1` starts it on open. |
| Docs | `/docs` | Architecture, data flow, the algorithm, code map, recording format, REST API, commands, glossary. |

The Bug Lab and Benchmark come from a plugin for the demo apps, `examples/lab.py`, added with `--lab examples.lab`
(the demo launcher does this). The shop has two planted bugs: a frozen coupon discount (`AssertionError`,
timing-dependent) and a quantity update on a missing item (`KeyError`). The cinema has two others: a seat booked
twice (`IntegrityError`, timing-dependent) and a receipt for a cancelled booking (`TypeError`).

One dashboard can serve several apps. `--app-for PATTERN APP [RESET]` replays recordings whose file name matches
against another app (`--app-for "tickets*.jsonl" examples.ticket_app:replay_app`); `--app` handles the rest. Keep the
name when you upload a recording, because the name picks the app.

Saved investigations live next to the recordings in `.ghostbug/<file>.<n>.json`. Each is tied to its session by a
fingerprint of everything in it, so a result is not shown once the session has been edited. It does not notice that the
*app* has changed, unless `ghostbug.toml` gives the app a `version`: press **Run again** after a fix. Deleting a recording deletes its investigations too.

Without `--app`, the dashboard only browses recordings; without `--lab` there is no Bug Lab or Benchmark. Python serves the JSON API under `/api` (documented at `/api/docs`) and the built page.

The page is React, built with Vite into `src/ghostbug/dashboard/static`, so installing the package needs no Node. To work on the page:

```powershell
cd dashboard
npm install
npm run dev      # http://localhost:5173, forwards /api to a running `ghostbug dashboard`
npm run build    # writes the page into the Python package
```

## Project report

`report/` builds the project report (`report/GhostBug_Report.docx`) with its screenshots, diagrams and screen recordings:

```powershell
pip install playwright python-docx
.\.venv\Scripts\python report\capture.py        # media/screens, media/diagrams, media/videos (uses Microsoft Edge)
.\.venv\Scripts\python report\build_report.py   # writes GhostBug_Report.docx
```

`capture.py --no-video` skips the recordings; `--diagrams` only redraws the diagrams from `report/diagrams.html`.
Open the document in Word and accept "update fields" to fill in the contents and the lists of figures and tables.
