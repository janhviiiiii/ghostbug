# Demo and viva guide

Read this before you present. Part 1 is the idea, part 2 the demo, part 3 likely questions with honest answers.

## 1. The idea in one minute

> A cart holds a bag and a pen, and the customer has a 50% coupon. If the bag is removed first and the coupon used after that, all is well. If the two
> requests arrive at the same moment and the coupon is faster, the discount still includes the bag, is larger than the new total, and the checkout crashes.
> The developer tries it and sees nothing wrong, because the order was different.

GhostBug is like a security camera for a web app:

| Step | In simple words | Word for the viva |
|---|---|---|
| 1. Record | the camera films every request | capture (ASGI middleware) |
| 2. Replay | act the scene again with a fresh copy of the app | replay |
| 3. Reorder | people who were there at the same time may swap places | happens-before, order search |
| 4. Shrink | send people away one group at a time; does it still go wrong? | delta debugging (ddmin) |
| 5. Verify | act the short scene 20 times | reproduction rate |
| 6. Test | write it down so that a computer can repeat it | generated pytest test |

## 2. The demo (about 8 minutes)

**Before:** double-click `run-demo.bat` once, so that everything is installed. Keep the black window open.

1. **Home** (1 min). Tell the coupon story above.
2. **Bug Lab** (2 min). Choose *The ghost: remove races a coupon*. Press **Run and record**. It crashes. Say: "40 other requests are mixed in, as in real traffic."
3. **Investigate this crash** (3 min). Press **Start the investigation** and read out the five stages: the crash hides, an order is found, about 40 requests become 4,
   20 of 20 replays crash.
4. **Switch the bug off** in the Bug Lab and run again: no crash.
5. **A real bug** (2 min), in a terminal. This needs `python setup.py strawberry_defaults` once, with internet, so do it at home:

   ```
   cd D:\MCA_PROJECTS\ghostbug\case_studies
   ..\.venv\Scripts\python run.py strawberry_defaults
   ```

   Say: "This bug was in a published library. It was fixed in version 0.330.1. GhostBug cuts 9 requests to 2, and with the fixed version nothing fails."

**If something goes wrong:** the Sessions page keeps earlier recordings, and a finished investigation is saved. Open one of those.

**Say openly** that the shop and the cinema have bugs you planted. The examiner will ask.

## 3. Questions and answers

**What is the main contribution?**
Known ideas (happens-before, schedule search, delta debugging) applied to whole HTTP requests of Python web apps, plus measurements of when that works.
It is not a new algorithm and not the first tool of its kind.

**What was your research question, and the answer?**
"Does knowing which requests touched the same data help to find the failing order faster?" Compared with the old nearest-first search: yes, clearly. It found 100%
of the bugs instead of 67 to 73%. Compared with **random** search: no. Random was equally good or slightly better on my cases.

**Then why not simply use random search?**
Random may miss an order and never knows whether it has tried all. Guided search takes turns between three searches, one of which is random, and leaves nothing
out. It is the safer choice, not the faster one.

**Did you test it on real bugs?**
Four, from Datasette and Strawberry GraphQL. Two were found and shortened, one only with the checkpoint experiment, one not at all. I knew these bugs beforehand; GhostBug
reproduced them, it did not discover them.

**Why did the fourth fail?**
Two requests interrupted each other *inside* the program. GhostBug replays whole requests one after another, so it cannot create that situation.

**What is happens-before?**
If request A was answered before B arrived, A happened before B, and their order is fixed. If they overlapped, either order was possible. Only those are swapped.

**How does ddmin work?**
Cut the list in half. Does one half still crash? Then keep that half. If not, cut into smaller pieces and leave one piece out at a time. Stop when no single
request can be left out. This is called *1-minimal*. A shorter sequence may still exist.

**How do you know that it is the same crash?**
The request, the type of the error, the message (without numbers and ids) and the place in the code must match. This can still be wrong in rare cases.

**How many orders are there?**
With *n* overlapping requests up to *n!*; for 10 that is 3,628,800. So the search has a limit, by default 100.

**What about passwords in recordings?**
Known secrets are removed before anything is written. A secret under an unusual name must be added to the settings.

**Is it dangerous to replay?**
Yes, if the app uses a real database: a replay really buys and deletes. So GhostBug refuses an outside app until `ghostbug.toml` names a test environment. It cannot check that this is true.

**Does it work with Django or Flask?**
Not now. It needs an ASGI app; the integration is written for FastAPI.

**What are the weakest points?**
Most cases are made up by me, everything was measured on one computer, and races inside a request need marks in the app.

**What would you do next?**
Choose more real bugs by a fixed rule, test bugs that need a long exact order, and generate tests for races inside handlers.

## 4. Where to look things up

| Topic | File |
|---|---|
| The search, with pseudocode and tables | [ALGORITHM_EXPLANATION.md](ALGORITHM_EXPLANATION.md) |
| The four real bugs | [REAL_WORLD_CASE_STUDIES.md](REAL_WORLD_CASE_STUDIES.md) |
| Benchmark rows | [BENCHMARK_RESULTS.csv](BENCHMARK_RESULTS.csv) |
| Using GhostBug with another app | [EXTERNAL_APP_INTEGRATION.md](EXTERNAL_APP_INTEGRATION.md) |
| Decisions and sources | [RESEARCH_NOTES.md](RESEARCH_NOTES.md) |
| What was wrong at first | [PROJECT_AUDIT.md](PROJECT_AUDIT.md) |

**Read before the viva:** the related papers listed in the report, at least Scott et al. (2016) and Zeller and Hildebrandt (2002). An examiner may ask how GhostBug differs from them.
