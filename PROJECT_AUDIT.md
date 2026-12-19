# GhostBug project audit (Phase 1)

**Date:** 19 December 2026. **Version audited:** commit `44d23bb`. No source code was changed.

**How to check this audit.** Each finding marked P01 to P24 comes from a small experiment in `audit/probes.py`. Run one with
`.\.venv\Scripts\python audit\probes.py P01`, or leave the number out to run all. Findings without a P number come from
reading the code and say so.

## 1. Summary

GhostBug's core idea works. It records requests, finds a hidden request order, shrinks the recording and repeats the crash.
All 97 tests pass and cover 89% of the library code (line and branch coverage combined).

It is not yet a practical tool, and the evaluation does not yet support a research claim. Four problems matter most:

1. **It can report the wrong bug.** A crash counts as "the same" if the endpoint and exception type match. In P01, GhostBug
   shrank a currency bug down to an unrelated card-number bug and reported 5 of 5 verification runs.
2. **The generated test can pass while the app is broken.** In P02 the test passed when an earlier request crashed, when the
   endpoint crashed differently, and when the endpoint was deleted.
3. **Most real apps cannot be replayed yet.** Apps fail if they need a login (P03), start their database at startup (P04) or
   create random ids (P05). The set-up shown in the README also writes every replay into the recording being studied (P11).
4. **The benchmark hardly tests the ordering search.** Every "ghost" case has exactly one overlapping pair (P23), so only two
   orders exist. Finding the bug "after 2 orders" means trying everything.

## 2. What currently works

| Part | Evidence |
|---|---|
| Recording requests, responses, crashes and custom events | 5 capture tests and 4 recorder tests; event numbers stay unique across 8 threads |
| Replay in memory against a fresh app | 11 tests; repeated runs on the demo apps give the same result |
| Happens-before rule (a request answered before another arrived stays first) | 13 ordering tests, including equal timestamps |
| Nearest-first search visits every valid order | Checked against all permutations of 3 requests |
| Delta debugging gives a 1-minimal result | Tested by removing each remaining request in turn |
| Full pipeline on two unrelated apps | Both hidden races are found and cut to 4 requests |
| Dashboard file names and HTML reports | Path tricks are refused; hostile text in a report is escaped (P21) |

These parts should be kept. The rest of this audit is about what surrounds them.

## 3. Findings

**Critical** means GhostBug can give a wrong answer or damage data. **High** blocks use on real apps or weakens the research.
**Medium** should be fixed along the way.

### 3.1 Wrong or misleading results

| # | Severity | Finding | Evidence |
|---|---|---|---|
| A1 | Critical | Failure matching uses only method, path and exception type. The message and stack are ignored, so shrinking can drift to another bug. With no recorded exception, any 5xx on that path matches. | P01; `Failure.matches` in `replay.py` |
| A2 | Critical | The generated test only checks that the original crash is absent. It never checks that earlier steps worked or that the last step gave a good answer. | P02; `regression_test_source` in `minimize.py` |
| A3 | Critical | The generated test keeps only the `content-type` header. If the bug needs another header, the test passes although the bug is still there. | P03 |
| A4 | High | Saved answers go stale. After the bug is fixed, the page still shows the old result. Editing the middle of a recording is not noticed either, because the fingerprint uses only the event count and the first and last events. | P18 |
| A5 | High | A cancelled request is recorded as a server failure (500 with no exception). It can then become the "bug" that is investigated. | P15 |
| A6 | Medium | "Orders tried" counts the whole search, not the step at which the crash was found. In P10 the second order crashed but 100 were tried and reported. | P10 |
| A7 | Medium | The flaky-bug settings disagree. The search accepts an order after 1 crash while shrinking needs `min_hits`, so the run ends in a confusing `ValueError`. | P20 |
| A8 | Medium | Only the first failure in a session can be investigated. | Reading: `expected_failure` |

### 3.2 Why real applications cannot be used yet

| # | Severity | Finding | Evidence |
|---|---|---|---|
| B1 | Critical | With the README set-up, each replay appends to the recording under investigation. One investigation turned 1 session into 23. The demo apps avoid this because their factories accept a `recorder`. | P11 |
| B2 | High | Startup and shutdown (lifespan) code never runs during replay, so `app.state.db` and similar do not exist. | P04 |
| B3 | High | Redacted logins cannot be replayed. `Replayer` accepts replacement headers, but neither the command line nor the dashboard offers them. | P03 |
| B4 | High | Ids created by the server are not mapped. With random ids, replay gets 404. With counting ids, shrinking kept 9 requests where 2 were enough. | P05 |
| B5 | High | Several server processes writing to one file break session splitting: two recorders were read back as 6 sessions. | P12 |
| B6 | High | A half-written last line makes the whole file unreadable, and one bad file breaks the whole Sessions page. | P13 |
| B7 | High | A recording failure breaks the user's app. A healthy endpoint returned 500 because `record_event` could not turn its data into JSON. | P14 |
| B8 | Medium | Bodies over 64 KB are cut. The recording notes this, but replay sends the cut body without a warning. | P06 |
| B9 | Medium | Repeated headers are reduced to the last one. | P07 |
| B10 | Medium | The app is chosen by the recording's file name. The recording does not say which app or version made it. | Reading: `target_for` in `server.py` |
| B11 | Medium | Replay has no time limit and cannot be cancelled. An app that hangs also holds the lock that all investigations share. | Reading: `Replayer.replay`, `replay_lock` |
| B12 | Medium | The target app runs inside the dashboard process, so it must share its Python environment. Module-level state, and code edited after start-up, stay in memory. | Reading: `import_target` |

### 3.3 Concurrency and scale

| # | Severity | Finding | Evidence |
|---|---|---|---|
| C1 | High | Whole requests are replayed one after another. A race inside handlers (both read, both wait, both write) cannot happen in any such order, so it is reported as not reproducible. | P08 |
| C2 | High | The search grows very fast. If the last of n overlapping requests must run first, 5 requests need 33 orders, 6 need 109 (over the default limit of 100) and 9 need 4,888. | P09 |
| C3 | High | The search ignores which data each request touches. With 100 independent overlapping pairs, the needed swap is number 101, just past the limit. | P09 |
| C4 | Medium | Happens-before compares every request with every other. 4,000 requests took 3.3 s and 592 MB, and this is repeated each time a session page is opened. | P19 |
| C5 | Medium | Custom events such as `cart.remove` already show what changed, but the search does not use them. | Reading: `ordering.py` |

### 3.4 Security and privacy

| # | Severity | Finding | Evidence |
|---|---|---|---|
| D1 | Critical | Only five header names are redacted. Passwords in bodies, keys in query strings, other token headers and secrets inside error messages are stored in plain text. They can also reach reports and generated tests. | P17 |
| D2 | High | The dashboard has no login and does not check who is asking. Requests with a foreign `Host` could read and delete recordings, and one with a foreign `Origin` could start an analysis. This risks DNS-rebinding attacks even on localhost, and `--host 0.0.0.0` gives no warning. | P24 |
| D3 | Medium | Recordings grow without limit. There is no rotation or retention. Each small request costs about 600 bytes. | P16 |
| D4 | Medium | The 20 MB upload limit is checked only after the whole upload is in memory. The middleware also holds whole request bodies in memory. | Reading: `upload`, `GhostBugMiddleware` |
| D5 | Medium | Nothing stops a replay from running against a real database or payment service. Safety depends entirely on the user's factory. | Reading: `Replayer` |

### 3.5 Technical debt

- `server.py` keeps all its routes, caches and saving logic inside one 250-line function.
- "Is this the failing request?" is written in four places (`expected_failure`, `_relevant`, `_is_failing_request`, `session_detail`). Changing failure identity means changing all four.
- The demo apps depend on module-level switches (`BUGS`, `INVENTORY_LATENCY`), which a replay changes for the whole process.
- The benchmark runs only in the browser. It has no command-line version and saves no record of versions or environment.
- `cli.py` is the least tested file (59%); its `dashboard` command is not tested. The React code has no automated tests.
- The test suite takes over a minute, mostly in recorded traffic with real waits.
- There is no continuous integration, linter, type checker or licence file.

## 4. File by file

| File | Keep | Change |
|---|---|---|
| `recorder.py` | Locked numbering, plain JSON Lines, one write per event | Never raise into the app (B7), tolerate a broken last line (B6), session id and metadata in the file (B5, B10), limits (D3) |
| `replay.py` | In-process ASGI replay, fresh app per run | Richer failure identity (A1), lifespan (B2), credentials (B3), id mapping (B4), time limit (B11), refuse cut bodies (B8) |
| `ordering.py` | Happens-before, breadth-first search as the baseline | Report when the crash was found (A6), evidence-guided search (C2, C3), cheaper happens-before (C4) |
| `minimize.py` | `ddmin`, pinning, cache | Use the stronger failure identity (A1), consistent flaky rule (A7), rebuild the test generator (A2, A3) |
| `integrations/fastapi.py` | Plain ASGI design, trace ids | Redaction rules (D1), cancelled requests (A5), repeated headers (B9), no file writes during replay (B1) |
| `dashboard/server.py` | File-name checks, replay lock, settings checks | Full-content fingerprint plus app version (A4), survive bad files (B6), Host and Origin checks (D2), split into modules |
| `examples/lab.py` | Scenario format, presets, seeds | Keep as a synthetic demo; move benchmark logic to a command-line runner; add cases with more overlap |
| Tests | Algorithm and pipeline tests | Turn the probes into tests as each finding is fixed |

## 5. Limits that will remain

Some limits should be documented rather than hidden:

- GhostBug reproduces failures that some order of whole requests can cause. Finer races need cooperation from the app (Phase 4).
- An order allowed by happens-before is *possible given the timing*. That does not prove that the server produced it.
- 1-minimal means that no single request can be removed. A smaller set may still exist.
- A recording is useless without a compatible app that can be started and reset.
- GhostBug only sees 5xx answers and exceptions. A wrong answer with status 200 goes unnoticed (P22). Phase 6 adds custom checks.

## 6. What an MCA-level research contribution needs

1. **A trustworthy oracle**, meaning the rule that decides "same bug". Without it no success rate means anything (A1, A2).
2. **A real question.** For example: *does using evidence about shared data reduce the number of replays needed to find a failing
   request order, compared with arrival order, random and nearest-first search?*
3. **Baselines and hard cases.** All four strategies on the same recordings, with 2 to 10 or more overlapping requests, many seeds
   and equal limits. Cases where the evidence is missing or misleading must be included.
4. **Ground truth.** Each case states the expected cause beforehand, and the benchmark checks it. Today a case passes if *some*
   sequence crashes every time.
5. **Outside evidence.** At least one independent app, plus historical bugs with a real issue link and fixed version.
6. **Honest related work.** See below.

### Related work that the report does not mention

A short search found closely related work. These papers must be read in full before any novelty claim. So far only their existence and
their abstracts or search summaries have been checked.

| Work | Why it matters |
|---|---|
| Choi and Zeller, [Isolating Failure-Inducing Thread Schedules](https://www.st.cs.uni-saarland.de/publications/details/choi-issta-2002), ISSTA 2002 | Combines record/replay with delta debugging on thread schedules |
| Scott et al., [Minimizing Faulty Executions of Distributed Systems](https://www.usenix.org/conference/nsdi16/technical-sessions/presentation/scott) (DEMi), NSDI 2016 | Shrinks failing event sequences in distributed systems. **Closest in idea; read first** |
| Flanagan and Godefroid, [Dynamic Partial-Order Reduction](https://www.nokia.com/bell-labs/publications-and-media/publications/dynamic-partial-order-reduction-for-model-checking-software), POPL 2005 | Uses observed interactions to decide which orders to explore, as Phase 5 plans to do |
| Li et al., [Transactions Make Debugging Easy](https://www.vldb.org/cidrdb/2023/transactions-make-debugging-easy.html) (TROD), CIDR 2023 | Records and replays requests of database-backed web apps to debug concurrency bugs |
| Endo and Møller, [NodeRacer](https://cs.au.dk/~amoeller/papers/noderacer) | Finds event races in Node.js, guided by happens-before |

A defensible position is therefore: *GhostBug applies known ideas (happens-before, schedule search, delta debugging) to whole HTTP
requests in Python ASGI apps, and measures whether resource evidence makes the order search cheaper.* This is an applied and empirical
contribution. It is not a new algorithm family and not a first of its kind.

## 7. Report claims that need correction

| Where | Current claim | Problem | Suggested wording |
|---|---|---|---|
| 5.3 | Matching "prevents a different crash from being mistaken for the original one" | False (P01) | "reduces, but does not remove, the risk of…" until Phase 6 |
| 5.5, 8.1, 9.1, Appendix D | The test "passes once it is fixed"; it "keeps the bug from returning" | It also passes when the app breaks in other ways (P02, P03) | State this limit until Phase 8 |
| 5.5 | "a self-contained pytest file" | It imports GhostBug and the app | "a pytest file that uses GhostBug to replay…" |
| 7.4 | ddmin "finds the true minimum" | ddmin guarantees only 1-minimality | "finds a 1-minimal sequence" |
| 3.6.1 | Breadth-first search and ddmin "run in polynomial time for the sizes involved" | The number of orders can grow factorially (P09) | "the order search is exponential or worse, so it is limited by a budget" |
| Abstract, 7.4, 8.1, 9.1 | Found "after trying 2 orders"; nearest-first finds typical races "after very few replays" | Only 2 orders existed in every ghost case (P23) | Say so, and do not generalise |
| Abstract, 7.4 | "twelve known cases" | These are 8 scenarios, 4 of them repeated with a different amount of noise; the 4 ghost cases are 2 scenarios | "8 synthetic scenarios in 12 configurations" |
| Abstract, 7.4, Table 8.2 | 95% mean reduction | The figure depends on how much unrelated traffic was added, and includes requests after the crash that are dropped for free | Also report minimal length and reduction of the requests before the crash |
| 6.6 | The benchmark "evaluates GhostBug objectively" | The author wrote the apps, bugs and traffic, and the pass rule does not check the cause | "a controlled synthetic benchmark" |
| Table 3.3 (Reliability) | A saved result is reused only if fingerprint and bug switches match | The saved result is shown whatever the switches are (P18) | Correct after A4 is fixed |
| 5.6 | Appending "never shows a stale answer" | True for appending, but not for edits or a changed app (P18) | Limit the claim to appended sessions |
| Table 3.3 (Performance) | Recording "adds only a JSON write per event" | Measured cost here is about 0.18 ms per tiny request (P16), plus holding the body in memory | Give the measurement and its set-up |
| FR1, Table 3.3 (Security), Table 8.2 | "secrets redacted" | Only five headers are covered (P17) | List exactly what is covered |
| FR2, objective 1 | A crash does not lose earlier events | The events are in the file, but a half-written last line makes the file unreadable (P13) | Correct after B6 is fixed |
| Table 3.3 (Portability) | Runs on Windows, Linux and macOS, Python 3.10+ | Tested only on Windows with Python 3.12 | "tested on Windows 11, Python 3.12" |
| 1.4 | "the replay engine works with any ASGI application" | Not with startup code, logins or random ids (P03 to P05) | List the requirements |
| Table 4.2 | `/api/info` returns the version | It does not | Remove the word, or add the field |
| 2.8 | "No single, lightweight tool… GhostBug fills this gap" | No search supports this, and close work is missing (section 6) | Rewrite after the literature review |

**The same problems appear elsewhere.** `README.md` says a saved result is never shown for a changed session. `Answer.jsx` says the bug "can
never come back unnoticed". The comment on `record_event` says it is safe to leave in production code (P14 shows otherwise).

**Not a mistake:** the report already admits that the bugs are planted, that races inside a request are not covered and that real bugs have not
been tried (sections 1.4 and 8.4). Keep that honesty.

## 8. Limits of this audit

- Timings come from one Windows laptop and are indications only.
- P09 counts orders without running an app. P16 is in-process, so it does not show the effect on a real server.
- P15 cancels the request directly. How often this happens on a real server was not measured.
- The front end was checked for its claims and its benchmark rule, not reviewed line by line.
- The literature search was short. It shows that close work exists, not that the list is complete.
