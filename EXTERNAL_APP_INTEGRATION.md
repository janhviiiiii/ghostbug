# Using GhostBug with an app from another project

This guide shows how to connect an app that has its own folder, packages and database. The example is **library-app**, a small
lending API in a repository of its own. It does not import anything from GhostBug's `examples`.

## In four steps

**1. Install GhostBug in the app's Python environment.** The middleware runs inside the app.

```
.venv\Scripts\python -m pip install -e ..\ghostbug
```

**2. Add the middleware.** Give the app a name, so that the recording says who made it.

```python
def create_app(recorder=None):
    app = FastAPI(...)
    app.add_middleware(GhostBugMiddleware,
                       recorder=recorder or Recorder("recordings/library.jsonl", app="library", version="git"))
```

A function that *builds* the app is needed, because every replay starts with a new one. If it takes a `recorder`, GhostBug hands it one.

**3. Describe the app** in `ghostbug.toml`, next to it.

```toml
[app.library]
factory = "library.main:create_app"
version = "git"
python  = ".venv/Scripts/python.exe"

[app.library.replay]
test_environment = "a new SQLite database in memory for every replay"
environment      = { LIBRARY_DB = ":memory:", LIBRARY_API_KEY = "replay-key" }
credentials      = { X-Api-Key = "replay-key" }
timeout_seconds  = 10
```

**4. Check it, then use it.**

```
ghostbug check
ghostbug minimize recordings/library.jsonl
ghostbug dashboard
```

`check` tries everything a replay needs, one thing after the other:

```
library  (D:\MCA_PROJECTS\library-app)
  ok    test environment: a new SQLite database in memory for every replay
  ok    library.main:create_app found (Python 3.12.10)
  ok    the app was built, started and stopped
  ok    it can be repeated (12 ms each)
  ok    version: 96b88b0
```

## All settings

| Setting | Needed | Meaning |
|---|---|---|
| `factory` | yes | `package.module:function` that builds the app |
| `reset` | | function that runs before every replay, for state that the factory does not own |
| `version` | | `"git"` (commit, plus a mark of uncommitted changes) or any text. The dashboard then says when a saved result is out of date |
| `python` | | the app's Python. Default: the one GhostBug runs on |
| `path` | | the app's folder, seen from this file. Default: the folder of the file |
| `recordings` | | file name patterns, for recordings that do not name their app |
| `replay.test_environment` | **yes** | in words: what is used instead of real data |
| `replay.environment` | | variables for the replayed app. `"env:NAME"` copies one, so that no secret is written in the file |
| `replay.pass_environment` | | variables to hand over from your shell. Nothing else is handed over |
| `replay.credentials` | | test values for headers and fields that were removed as secret |
| `replay.timeout_seconds` | | longest time for one request |
| `replay.fresh_process` | | `true`: a new process for every replay. Slow (about half a second each), but it forgets everything, so no `reset` is needed |

## How it works

```
GhostBug                                         child process (the app's own Python)
--------                                         -----------------------------------
read the recording
search, shrink, verify   -- requests, order -->  build the app, run its startup code
                                                 send the requests one by one
                         <-- what happened ----  run its shutdown code
```

- **One child handles many replays**, because starting Python takes about half a second and a replay only milliseconds.
- **If a request hangs**, the child is ended and the investigation stops with a clear message. This also works when the app blocks completely.
- **Edited code is used at once**, because every investigation starts a new child.
- **Ids made by the server** are translated. The recording keeps the ids in each JSON answer (never the answer itself). If loan 5 becomes loan 1
  in a replay, `/loans/5/renew` is sent as `/loans/1/renew`.

## Safety

**A replay really runs the recorded requests again: it buys, deletes and pays.** Therefore:

- Nothing is replayed until `test_environment` is filled in. GhostBug cannot check that the text is true. That is your responsibility.
- The app does not see your shell's variables. A production `DATABASE_URL` that happens to be set cannot reach it.
- An app may still read a `.env` file or have an address written in its code. Set every address in `environment`; `python-dotenv` does not
  replace variables that are already set.
- The child process is **not a security sandbox**. It can open files and use the network. Only replay apps that you trust.
- Never point a replay at a real payment service.

## What does not work

| Situation | Why |
|---|---|
| A `.jsonl` file without its app | A recording holds requests, not the program. The app that made it is needed to replay it |
| Apps that are not ASGI (Flask, classic Django) | GhostBug talks ASGI |
| A login that answers with a new token or cookie | The token is secret, so it is not recorded and cannot be translated. Use a fixed test credential |
| Ids in headers, HTML or joined with text (`order-8`) | Only JSON fields called `id` or `..._id` are translated |
| A race *inside* two handlers | Requests are replayed one after another; see finding C1 in `PROJECT_AUDIT.md` |
| WebSockets and background jobs | Not recorded |

## The example: library-app

Four members use the library at the same time. Meera renews a loan. The renewal waits for a slow calendar service, and meanwhile she returns
the book. The renewal then gives the returned book a new due date, and her reminders page crashes with `KeyError`. The mistake was **put there on purpose**
for this demonstration; it is not a bug found in someone else's project.

Result on the developer's computer (23 requests, recorded with a real server):

| | |
|---|---|
| Crashes in the recorded order | no |
| Crashing order found | number 2 with the default search; number 518 with `--strategy nearest` |
| Minimal sequence | 4 requests: lend, return, renew, reminders |
| Reliability | 20 of 20 replays |

The default search swaps requests that touched the same data first (see `ALGORITHM_EXPLANATION.md`). With `--strategy nearest` and the default limit of
100 orders the crash is **not** found. This recording was used while the search was developed, so it is an example and not proof.
