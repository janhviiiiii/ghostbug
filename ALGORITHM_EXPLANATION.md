# How GhostBug searches for a failing order

This document explains the search in simple words, then exactly. Numbers come from
[benchmarks/compare_search.py](benchmarks/compare_search.py); the raw rows are in `benchmarks/search_comparison.csv`.

## The problem

Four people use a library at the same time. One of them crashes the server. The recording says when every request started and
ended, but not in which order the overlapping ones took effect. GhostBug has to find an order that crashes.

With *n* requests that all overlap there are *n!* orders: 24 for 4 requests, 3,628,800 for 10. Trying all of them is not possible, so the
question is **which ones to try first**.

## Step 1: which orders are possible?

Request A *happened before* B if A had answered before B arrived. Such a pair is never swapped, because B may depend on A. All other
pairs *overlap* and may be swapped. If a time is missing or equal, the pair counts as overlapping: that makes the search larger but never
hides an order.

## Step 2: which swaps are promising?

If two people are at different shelves, their order does not matter. If they are at the same shelf, it may. So GhostBug collects what each
request *touched*:

| Clue | Trust |
|---|---|
| `touches("cart:ravi", write=True)` written in the app | 1.0 |
| data of custom events | 0.7 |
| ids in JSON answers | 0.7 |
| values in the URL path | 0.5 |
| query and body values | 0.4 |
| other words in the URL path, probably page names | 0.25 |

For every overlapping pair and every thing that both touched:

```
score = trust × change × rarity × (0.1 + 0.9 × nearness)
```

- **change**: 1 if at least one of the two changed something, 0.2 if both only read.
- **rarity**: near 1 if few requests touched the thing, 0.2 if all of them did.
- **nearness**: how closely the thing is connected with the request that crashed. The crash is about Meera; Meera borrowed loan 5; so loan 5 is
  one step away. Every step costs 40%.

The pair gets its best score, but never less than 0.05. A pair without clues is unlikely, not impossible.

**The weights are judgement, not measurement.** They were chosen by hand while looking at the demonstration apps and were not tuned on the comparison below.

## Step 3: three searches take turns

```
guided(requests):
    nearest = orders by number of neighbour swaps, fewest first      # the plain search
    flips   = orders made by flipping promising pairs, best first
    random  = random possible orders
    repeat:
        take the next order not tried yet from nearest, then flips, then random
        replay it; stop if the same crash appears
```

- **nearest** is the old search. The real order was probably similar to the recorded one.
- **flips** moves one request behind another in *one* step, even if ten others lie between them. `nearest` needs one step for each of
  them. That is why it needed 518 tries in the library app. Flips are combined by the product of their scores.
- **random** does not depend on any assumption. It was added after a first trial showed that it beats both others when many different orders crash.

### The safety rule

> An order that `nearest` reaches as number *k* is tried by `guided` as number *3k* at the latest.

Clues can be missing or wrong. They change what is tried *first*; they never remove an order. If the search is allowed to run to its end, it tries
every possible order. `tests/test_guided.py` checks both statements.

## Step 4: shrink and verify

When an order crashes, `ddmin` (Zeller and Hildebrandt, 2002) removes requests as long as the same crash remains. The result is replayed 20
times. See `src/ghostbug/minimize.py`.

## Cost

*n* requests, *p* overlapping pairs (at most n²/2), *t* orders tried, *r* the time of one replay.

| Part | Time | Memory |
|---|---|---|
| Happens-before | n² | n² |
| Scores | about p × things per request | p |
| `nearest` | n² per order | n² per order tried, because all neighbours wait in a queue |
| `flips` | n² per order; contradicting flips cost time without giving an order | a waiting list that grows with the orders tried |
| `random` | n² per order | n per order |
| Replays | **t × n × r**: nearly all of the time | – |

**The worst case is still factorial.** No clue changes that. Only the typical number of tries can get smaller.

## Does it help? The comparison

7,200 searches: 2 to 10 overlapping requests, four kinds of bug, three qualities of clues, 30 seeds, at most 100 tries, every order really
replayed. The cases are synthetic. "Found" is the share of searches that found a crashing order; "tries" counts a failed search as 100.

| Search | Good clues: found, mean tries | No clues | Misleading clues |
|---|---|---|---|
| recorded order only | 0%, 100 | 0%, 100 | 0%, 100 |
| nearest (the old default) | 67%, 45.0 | 68%, 43.5 | 73%, 40.2 |
| flips alone | 91%, 23.9 | 91%, 23.6 | 91%, 23.0 |
| **guided** (the default) | 100%, 7.7 | 100%, 9.4 | 100%, 9.6 |
| **random** | 100%, 6.2 | 100%, 6.2 | 100%, 5.9 |

With 10 overlapping requests and good clues: nearest found 31%, guided and random 100%, in 6 and 4.5 tries (median).

**What this says, plainly:**

1. Guided search is much better than the old nearest-first search, also when the clues are missing or wrong.
2. **Plain random search is at least as good as guided search here, and usually a little better.** The clues help the guided search (7.7 tries instead of 9.4),
   but not enough to beat random. We expected the opposite.
3. The reason is in the cases: only 2 to 5 requests matter, so a random order is right quite often. Random search gets weaker when many things must come
   in one exact order, and these cases do not test that.

**Why guided is still the default.** Random gives no promise: it may miss an order and cannot say "every order was tried". Guided search contains
the random one as a third of its tries, so it needs at most about three times as many, and it keeps the safety rule. This is a choice for
predictability, **not** a claim of better speed. `--strategy random` is one option away.

Memory is no concern: below 80 KB for 100 orders of 11 requests. In every successful search the minimal sequence had exactly the expected length.

Repeat it with `.venv\Scripts\python benchmarks\compare_search.py` (about 20 minutes).

## Experiment: races inside handlers

Replaying whole requests one after another cannot show a bug in which two handlers interrupt each other: both read "1 left", both wait,
both sell. For `async` apps there is an experiment. The app marks such places with `await checkpoint("stock read")`, which does nothing in normal
operation. `ghostbug interleave` then lets one request run at a time and decides at every checkpoint who goes on. It starts with the plain
order and adds one deviation after another, because most such bugs need few (Musuvathi and Qadeer, 2007).

In audit probe P08 two buyers get the same item. Whole-request replay does not find it. With one checkpoint it is found on the third schedule
and crashes in 10 of 10 runs.

**Limits:** only `async` code on one event loop, only at marked places, only for apps replayed in GhostBug's own process, and no test is generated. It
does not control threads (ordinary `def` handlers), databases or several servers.

## Is this new?

No single part is claimed to be new. Using shared resources to find relevant orders, trying simple changes first, and random scheduling are all
known ideas from research on concurrent programs. See [RESEARCH_NOTES.md](RESEARCH_NOTES.md).
