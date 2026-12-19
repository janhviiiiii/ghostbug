# GhostBug implementation roadmap

This is a proposal, not a decision. Finding codes such as A1 refer to `PROJECT_AUDIT.md`. Phase numbers are the ones from the original
plan; only the **order** changes.

## Proposed order

| Step | Phase | Why here | Size |
|---|---|---|---|
| 1 | **1B Repairs** (new, small) | GhostBug must not damage recordings or break the app it watches | Small |
| 2 | **6 Failure identity** | Every later result depends on "is this the same bug?" | Medium |
| 3 | **7 Privacy and security** | Must exist before recording apps we did not write | Medium |
| 4 | **2 External apps** | Needs steps 1 to 3; everything after it needs this | Large |
| 5 | **8 Regression tests** | Needs failure identity and the new app configuration | Medium |
| 6 | **4 and 5 Concurrency and search** | The research contribution; needs a reliable oracle | Large |
| 7 | **3 Historical bugs** | Needs external apps; search for candidates can start earlier | Large, uncertain |
| 8 | **9 Benchmarking** | Measures everything above; its runner is started in step 6 | Medium |
| 9 | **10 Report** | Written from final results | Medium |

**The main change from the original plan** is moving Phase 6 forward. If GhostBug can mistake one bug for another, success rates from Phases
3, 5 and 9 would have to be measured again.

If time runs short, steps 1 to 6 plus a smaller step 8 still make a complete project. Step 7 carries the most risk.

## Rules for every step

1. You see the plan for the step and approve it before code is written.
2. The existing 97 tests keep passing. If a test must change because it checked a fault, that is explained.
3. The matching probe from `audit/probes.py` becomes an automated test.
4. Old recordings must still open.
5. One commit per step. Failures and unsuccessful attempts are written down.

---

## Step 1: Repairs (Phase 1B) — done

**Result:** A5, A6, A7, B1, B6, B7, B8 and B11 are fixed, and A4 in part. `tests/test_repairs.py` has 30 tests for them; the original 97 tests
pass unchanged.

**What is still open:**

- A saved answer still does not notice that the *app* changed (second half of A4; step 4 stores the app version).
- The time limit cannot interrupt code that blocks the event loop, and a stuck thread runs on in the background. Step 4's child process solves both.
- Cancelled requests in recordings made before this step still look like crashes, because the old format did not mark them.
- Investigations saved before this step must be run once more, because the fingerprint changed.

The original plan for this step was:

**In simple words:** a CCTV camera must not break the shop or scribble over its own tape.

- `record_event` and the middleware never raise into the app. They count lost events and warn once (B7).
- During replay, recorders made by the app write to memory, never to the file (B1).
- A broken line is skipped and reported, and one bad file no longer breaks the Sessions page (B6).
- A cancelled request gets its own status and is not treated as a crash (A5).
- The fingerprint covers the whole session (A4, first half).
- `min_hits` is used the same way in search and shrinking (A7), and the order number at which the crash was found is reported (A6).
- Replay gets a time limit (B11). A cut body stops the replay with a clear message (B8).

**Done when:** probes P06, P10, P11, P13, P14, P15 and P20 show the corrected behaviour as tests.

## Step 2: Failure identity (Phase 6) — done

**Result:** A1 (a different bug accepted as the recorded one) and the "only crashes" limit are fixed by `src/ghostbug/failure.py`.
P01 now shrinks to the recorded bug. `tests/test_failure.py` holds the tests. Two older tests changed: one lists the new `match` setting, and
one replays an app whose crash is on another line than the recorded one, so it now asks for legacy matching.

**What is still open:**

- Two bugs on the same line with the same message, ids and numbers aside, still count as one.
- A message that prints part of the app's state (for example a list of items) changes while shrinking. Strict matching then keeps more
  requests than needed. Flexible matching is the answer, and GhostBug suggests it when nothing matched.
- Generated regression tests still use the old rule on purpose: until step 5, the broader rule is safer there (P02 is unchanged).
- Investigations saved before this step used the old rule. The page says so; run them again.

The original plan for this step was:

**In simple words:** today GhostBug recognises a bug by its street. It should check the face too.

A new `failure.py` becomes the only place that answers "is this the same failure?". It can compare the endpoint, exception class, cleaned
message, the app's own stack frames, the status and custom checks.

- **Strict:** endpoint, exception, cleaned message and the app's stack location must match.
- **Flexible:** the message may differ, but the location must match.
- **Legacy:** today's rule, kept for comparison.

Cleaning replaces values such as ids, dates and memory addresses with markers. If cleaning makes two messages equal, GhostBug still
compares stack frames so that unrelated bugs are not merged. Custom checks also allow wrong answers with status 200 to be investigated.

**Done when:** P01 shrinks to the recorded bug, and tests show that two errors of the same type on one endpoint are told apart.

## Step 3: Privacy and security (Phase 7) — done

**Result:** D1 to D4 are fixed by `src/ghostbug/privacy.py`, `src/ghostbug/dashboard/guard.py` and rotation in `recorder.py`. P17 finds none of
its secrets and P24 is refused. The tests are in `tests/test_privacy.py`.

**What is still open:**

- A replay sends `[redacted]` where a secret was, so logins need step 4's test credentials. GhostBug says which fields were removed.
- Secrets in the URL path, in fields with innocent names and in source code are not found.
- D5 (nothing stops a replay against a real database) belongs to step 4.

The original plan for this step was:

- Redaction happens **before** writing, for headers, query values and JSON fields at any depth, with extra names in the settings.
- Error messages are cleaned too. This cannot catch every secret, and the documentation will say so.
- Each recording lists which fields were redacted, never their values.
- Size limits, rotation and a retention period. Uploads are limited while they arrive.
- The dashboard checks `Host` and `Origin`, and refuses a public address unless a token is set.

**Trade-off:** a redacted password cannot be replayed. Step 4 supplies test credentials instead.

**Done when:** P17 finds none of its synthetic secrets and P24 is refused.

## Step 4: External applications (Phase 2) — done

**Result:** B2, B3, B4, B5, B10 and B12 are fixed, the second half of A4 as well (with a `version` in `ghostbug.toml`), and D5 for apps in `ghostbug.toml`.
Details are in `EXTERNAL_APP_INTEGRATION.md`, the tests in `tests/test_external.py`. The demonstration app is a separate repository,
`library-app`, with its own Python environment. P03 (login) now has an answer: test credentials. P04, P05 and P12 show the corrected behaviour.

**What we learned:** the library recording has 23 requests of 4 members. Its crash needs 4 swaps, and nearest-first search found it only as
order number 518, over the default limit of 100. This is finding C2 in practice and the first case for step 6.

**What is still open:**

- With `--app module:factory` the app still runs inside GhostBug's process, and its safety depends on the factory (D5).
- Login sessions made by the server (a token in an answer, a cookie) are not carried over. Only fixed test credentials work.
- If the request that created an id is cut away, later requests keep the recorded id, which may by chance belong to something else.
- Repeated headers are still reduced to the last one (B9).

The original plan for this step was:

Each app describes itself in a file. Draft:

```toml
[app.library]
factory  = "library.main:create_app"
reset    = "library.testing:reset_db"
version  = "git"                       # stored in every recording
python   = ".venv/Scripts/python.exe"  # the app's own environment

[app.library.replay]
environment     = { DATABASE_URL = "sqlite:///:memory:" }
headers         = { Authorization = "env:LIBRARY_TEST_TOKEN" }
timeout_seconds = 10
```

**Main design choice: replay in a child process.** The app runs in its own Python environment, GhostBug can stop it if it hangs, and edited code
is loaded fresh. It is slower to start, so one worker handles many replays. In-process replay stays for simple apps and as the baseline.
A child process is isolation, **not a security sandbox**: only run apps you trust.

Also included: startup and shutdown code (B2), test credentials (B3), app name and version in recordings (B10), one session id per process
(B5), and a `ghostbug check` command that explains why an app cannot be replayed. Replay refuses to start unless the settings name a
test environment (D5).

**Server-made ids (B4):** record the ids in responses and replace them in later requests. The first version covers JSON fields used in
paths and bodies; anything else is documented as unsupported.

**Demonstration:** a small app in its own repository, without any import of `examples`.

## Step 5: Regression tests (Phase 8) — done

**Result:** A2 and A3 are fixed by `src/ghostbug/testing.py`. In P02 the generated test passes only for `fixed`, and the custom-header test in P03
fails while the bug is present. The tests are in `tests/test_generated.py`. In the separate library app a generated test failed with the bug and
passed after a one-line fix.

**Decision:** a set-up request must give the same status code as before. Sometimes the fix itself changes that code (a forbidden action now answers
409). The test then fails and says which line to edit. A false alarm that explains itself is better than a test that passes silently.

**What is still open:**

- GhostBug cannot know the right answer of the fixed app. The test leaves a place for one line about it.
- Tests written before this step keep working, with their old weakness. Generate them again.

The original plan for this step was:

The generated test will check three things in order: the set-up requests gave acceptable answers, the original failure did not happen, and
the last request gave an expected answer (set by the user, or "not a 5xx"). Headers are kept, credentials become environment variables, and
set-up and clean-up become pytest fixtures.

**Done when:** in P02 the test passes only for `fixed`, and the custom-header test in P03 fails while the bug is present.

## Step 6: Concurrency and guided search (Phases 4 and 5) — done

**Result:** C2 is improved and C1 has an experiment. The explanation, pseudocode, cost and comparison are in `ALGORITHM_EXPLANATION.md`, the decisions in
`RESEARCH_NOTES.md`, the tests in `tests/test_guided.py`. The library recording now crashes at order 2 instead of 518.

**What changed from the plan:** a random share was added to the guided search, after a pilot showed that random search is better when many orders crash.

**What is still open:**

- The worst case is still factorial, and all comparison cases are synthetic (steps 7 and 8).
- The happens-before step still compares every pair of requests (C4). This matters only for very long recordings.
- The checkpoint experiment works only for `async` code in GhostBug's own process, and writes no test.

The original plan for this step was:

**In simple words:** if two people are at different shelves, their order does not matter. Try swapping people at the *same* shelf first.

1. **Evidence.** For each request, collect what it touched: custom events, an optional `touches("cart:ravi", write=True)`, and ids in the
   path or body. Each has a confidence level.
2. **Scores.** A pair of overlapping requests scores higher if both touched the same thing, one of them wrote, and they are close to
   the failing request.
3. **Search.** Try the highest-scoring orders first.
4. **Safety rule.** Every few tries, take one from plain nearest-first search. Evidence can be wrong, so it changes the *order* of work and never
   removes an option. With a fixed share of tries, the cost is at most a constant factor over the baseline when the evidence is useless.

Pseudocode, complexity and comparisons go into `ALGORITHM_EXPLANATION.md`. The worst case remains factorial; only the typical case can improve.

**Inside requests (C1):** a separate, optional experiment in which the app marks points with `await checkpoint("after-read")` and GhostBug chooses
who continues. This works for `async` code on one event loop. Thread-pool handlers and database-internal scheduling stay unsupported.

**Comparison:** arrival order, random, nearest-first and guided, with equal budgets, at least 30 seeds, 2 to 10 overlapping requests, and
cases with missing or misleading evidence. **The guided search may turn out no better.** That is still a valid result and will be reported.

## Step 7: Historical bugs (Phase 3) — done

**Result:** four real bugs of two projects, in `REAL_WORLD_CASE_STUDIES.md`; the code is in `case_studies/`. Two were found and shortened by whole-request
replay, one only by the checkpoint experiment, one not at all.

**What changed from the plan:** the cases were chosen without a separate review step, because the request was to do the remaining steps. The candidates that were
left out are listed with the reasons.

The original plan for this step was:

First comes a candidate table with a real issue link, affected and fixed revisions, and a yes or no on whether whole-request ordering can
cause the bug. You choose from it before any reproduction work starts.

**Risks, stated early:** many published races happen inside handlers (C1); old revisions may need old package versions; some need PostgreSQL or Redis;
suitable FastAPI cases may be rare. The target is 2 or 3 complete cases. Failed attempts are listed. No bug is planted in someone else's project.

## Step 8: Benchmark (Phase 9) — done

**Result:** `ghostbug bench benchmarks.cases` with 19 cases: planted bugs, wrong answers, an unstable bug, healthy apps, fixed apps, the library app and the four real bugs.
Each states the needed requests in advance. Rows are in `BENCHMARK_RESULTS.csv`, the judge itself is tested in `tests/test_bench.py`.

**Found on the way:** many thousand replays could hang forever on Windows (fixed in step 6's commit), and the Bug Lab opened a new event loop for every request
(it now shares one).

**What is still open:** the dashboard's Benchmark page still shows only the small synthetic benchmark, and it passes a case without checking the cause.

The original plan for this step was:

A command, `ghostbug bench`, runs a list of cases that state the expected cause in advance. It saves raw rows to `BENCHMARK_RESULTS.csv` with seed,
budget, versions and machine. Synthetic, independent and historical cases are reported separately and never averaged together.

## Step 9: Documentation and report (Phase 10) — done, except for reading the papers

**Result:** the report's wrong claims (section 7 of the audit) are corrected, and it has the research question, the comparison, the benchmark, the real bugs and the limits. The demo
and viva guide is `DEMO_AND_VIVA_GUIDE.md`.

**What is still open:** the related papers were checked only by title, abstract or summary. **You have to read them yourself** before you defend the comparison with them.
Names, guide, college and dates in the report are still placeholders in square brackets.

The original plan for this step was:

Correct the claims in section 7 of the audit, read the related work in full, then write the research question, method, results and threats to
validity. `RESEARCH_NOTES.md` starts in step 6 so that decisions are written down when they are made.

---

## Decisions needed from you

| # | Question | Suggestion |
|---|---|---|
| 1 | Use the order above? | Yes; mainly because Phase 6 supports everything else |
| 2 | `ghostbug.toml` or `ghostbug.yaml`? | TOML. Python reads it without extra packages from version 3.11, so the minimum would rise from 3.10 to 3.11 |
| 3 | Replay external apps in a child process? | Yes, and keep in-process replay as the baseline |
| 4 | What should the separate demonstration app be? | A small library-lending API with SQLite and a login. It would exercise logins, startup code and ids |

Only question 1 affects the next step. The others can wait until step 4.
