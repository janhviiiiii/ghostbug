# Research notes

A diary of what was read, decided and measured. It is the raw material for the report.

## Sources

Titles, authors and pages below were checked online. "Used for" says what GhostBug took from each one. They have **not** been read in full yet; that is part of
step 9, and the report must not claim more than this.

| Source | Used for |
|---|---|
| S. Burckhardt, P. Kothari, M. Musuvathi, S. Nagarakatte: *A Randomized Scheduler with Probabilistic Guarantees of Finding Bugs*. ASPLOS 2010, pp. 167–178. [PDF](https://people.cs.rutgers.edu/%7Esn349/papers/asplos2010.pdf) | "Bug depth": many concurrency bugs need only a few ordering conditions. Reason for combining few flips first, and for taking random search seriously |
| M. Musuvathi, S. Qadeer: *Iterative Context Bounding for Systematic Testing of Multithreaded Programs*. PLDI 2007, pp. 446–455. DOI 10.1145/1250734.1250785. [Page](https://www.microsoft.com/en-us/research/publication/iterative-context-bounding-for-systematic-testing-of-multithreaded-programs/) | Schedules with few deviations first, in the checkpoint experiment |

GhostBug works on whole HTTP requests, these papers on threads. Their guarantees do **not** carry over to GhostBug.

## Step 6: which order first?

**Question.** Does it help to try orders first that swap requests which touched the same data?

**Starting point.** In the library app the old search needed 518 tries.

**What happened, in order:**

1. The first scoring gave action words such as "renew" more weight than the member's name. It was corrected with two rules: words seen only in paths count little, and
   things connected with the crash count more.
2. A pilot run with seeds 0 and 1 showed that plain random search often beat `nearest` and `flips` when many orders crash. So `guided` got a
   random share. **This decision was made after seeing pilot results**, so those seeds are not used in the comparison, which starts at seed 1000.
3. The first full run stopped by itself before it printed a result. The cause was a real bug in GhostBug: on Windows every new event loop opens a connection to
   itself, and after many thousand replays one was never answered (probably because the computer had run out of free local ports). It is fixed in `replay.py`. The
   run was then repeated with the same seeds.
4. Nothing was changed in the search after the comparison was started.

**Result.** Guided finds every bug in the comparison, nearest-first only 67 to 73% of them. But **random search is as good as guided or slightly better** (5.9 to 6.2
tries on average against 7.7 to 9.6). Good clues improve the guided search only a little. So the hypothesis "evidence makes the search faster than random" is
**not supported** by these cases. The tables are in `ALGORITHM_EXPLANATION.md`.

**What we make of it.** Guided stays the default because it keeps a guarantee (nothing is left out, and nearest-first is at most three times faster), not because it
is the fastest. Cases that need a long exact order might separate the two; they were not tested.

## Step 8: benchmark with known answers

708 runs, 30 seeds (3 for the real bugs), seeds from 1000; seed 900 was used to try the benchmark out. Rows in `BENCHMARK_RESULTS.csv`.

| Kind | What was asked | Result |
|---|---|---|
| synthetic, 8 cases with a bug | exactly the needed requests | 360 of 360 runs |
| synthetic, 4 healthy or fixed apps | no false alarm | 240 of 240 runs |
| independent (library) | exactly the needed requests | guided 30 of 30 (try 2), random 30 of 30 (tries 2 to 15, median 3.5), **nearest 0 of 30** |
| historical, 2 cases within reach | exactly the needed requests | 6 of 6; the Datasette result fails in only 4 to 12 of 100 replays |
| historical, the same 2 in the fixed version | no false alarm | 6 of 6 |
| historical, 2 cases out of reach | nothing found | 6 of 6, as predicted |

**How to read this.** The synthetic cases are easy: the races have only two possible orders. They show that the pipeline and the judge work, not how it does on real bugs. The library runs share one
recording, so they say only how much luck the random part needs there. This is the one case where guided beats random, and the search was developed with it.

## Threats to validity

- **All cases are synthetic and were written by the author of the search.** The "good clues" cases contain exactly the kind of clue the search looks for.
- The bug rules are short (2 to 5 requests matter). Real bugs may need more.
- All requests in a group overlap completely. In real traffic many pairs are ordered, so there are fewer orders.
- One crashing order is enough in each case, and every replay gives the same result. Unstable bugs were not compared.
- The library app is a single case, with a bug placed on purpose. It was also used while the scoring was developed, so it is an example, not evidence.
- Times are from one laptop. The test app does almost nothing, so the share of time spent choosing orders looks larger than in a real app.
