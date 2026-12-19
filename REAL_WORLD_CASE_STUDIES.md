# Case studies: real bugs of published projects

Four bugs that were reported and fixed in two open-source projects. None was planted by us, and no line of the two projects was changed. Each
was run in the version that has the bug and in the version that fixes it.

| # | Project | Bug | Affected → fixed | Whole-request replay | Checkpoint experiment |
|---|---|---|---|---|---|
| 1 | Strawberry GraphQL | [PR 4660](https://github.com/strawberry-graphql/strawberry/pull/4660): a default list is shared between requests | 0.330.0 → 0.330.1 | **found**, 9 → 2 requests | not needed |
| 2 | Datasette | [issue 2356](https://github.com/simonw/datasette/issues/2356), [PR 3103](https://github.com/simonw/datasette/pull/3103): a new table's links are forgotten | `0c9c59f` → `7c26c6a` | **found**, 17 → 3 or 4 requests, unstable | not needed |
| 3 | Strawberry GraphQL | [PR 4256](https://github.com/strawberry-graphql/strawberry/pull/4256): one extension object serves two requests at once | 0.298.0 → 0.298.1 | **not found** | **found**, 4 → 2 requests |
| 4 | Datasette | [issue 1231](https://github.com/simonw/datasette/issues/1231), [PR 1397](https://github.com/simonw/datasette/pull/1397): internal tables are made twice | `dd5ee8e` → `c00f29a` | **not found** | not possible without changing Datasette |

**Two of four by GhostBug's normal method, one more by the experiment, one not at all.**

## What this shows, and what it does not

- The bugs were **known before**. The requests were chosen from the description of each bug so that it can happen. GhostBug did not discover them; it
  reproduced and shortened them.
- Four cases, chosen because they run on Python 3.12 with SQLite or in memory, are not a sample of real bugs. They give no success rate.
- For cases 1 and 3 we wrote a small app that *uses* the library, because Strawberry is a library. Case 2 and 4 are Datasette itself with a small database.

## How each case was run

1. A real server with the affected version gets real HTTP requests and is recorded.
2. The same requests go to the fixed version, up to 40 times, to see that the bug is really gone.
3. GhostBug searches and shrinks the recording with the affected version.
4. The recording is replayed with the fixed version, which must not fail.

```
cd case_studies
python setup.py                                       # 8 environments; needs the internet
..\.venv\Scripts\python run.py strawberry_defaults    # or another case
```

### Case 1: a default list that remembers other people

**In simple words:** a form has a list that starts as "public". The server should hand everyone a fresh copy. Instead all got the same sheet of paper, so
what one person wrote on it was seen by the next.

Nothing crashes; the answer is simply wrong. A check (`only_own_tags`) says what a right answer looks like. The recorded order already fails, so no order search was
needed. 9 requests become 2, and 20 of 20 replays fail. GhostBug's generated pytest test **fails on 0.330.0 and passes on 0.330.1**.

### Case 2: the table that sometimes loses its links

**In simple words:** Datasette has three readers who each remember the list of tables. If a new table is made and a reader with an old list is asked, it says the
new table has no links. Which reader is asked is a matter of luck.

The developers first saw this as a test that failed now and then, in 2022 and 2024, and found the cause in 2026. It is the hardest case here, because
the same requests in the same order fail only sometimes:

| | affected | fixed |
|---|---|---|
| real server, 17 requests | in attempt 12 | never in 20 attempts |
| replay of the recording | 19 of 200 | **0 of 200** |

With 20 replays per try, one run gave 4 requests (10 of 100 replays fail) and another gave 3: make the table, insert a row, read it (4 of 20). Both are real
reproductions. They differ because with a rare failure a needed request and a merely helpful one are hard to tell apart.

**Cost:** the first run took 12 minutes. When the recorded order does not fail at once, GhostBug goes through all 100 orders to look for a trigger, with 20
replays each. A smaller `--max-orders` avoids this.

### Case 3: two people, one notepad

**In simple words:** a helper writes the current customer's name on a notepad. Two customers are served at the same time, there is only one notepad, and the first
answer leaves with the second customer's name.

The requests must interrupt each other **inside** their handlers. Replaying whole requests one after another cannot do that, and GhostBug says "no order reproduced".
Our resolver marks the place where it waits with `await checkpoint(...)`. Then `ghostbug interleave` finds the bug on the third schedule: 2 of 4 requests, 10 of
10 runs. With the fixed version all 6 possible schedules pass.

### Case 4: the failure

The first requests after a start all fill the same internal tables and get in each other's way: `table databases already exists`. With a real server this happened
in the first attempt with the affected version and never in 20 attempts with the fixed one. GhostBug tried 100 orders and found nothing. The interruption happens inside Datasette's own code, which
has no checkpoint, and we do not change other people's projects. **This is a real limit of the method.**

Datasette 0.58 also asks for a PyYAML version that cannot be built for Python 3.12. It was installed with a newer one, so this environment is not exactly
the one of 2021.

## Candidates that were not used

| Candidate | Why not |
|---|---|
| Datasette [issue 2605](https://github.com/simonw/datasette/issues/2605): error 500 from old entries | Needs a restart with other database files. GhostBug does not replay restarts |
| Strawberry [issue 4369](https://github.com/strawberry-graphql/strawberry/issues/4369): extension objects shared | The same kind as case 3, and the app must be changed to get the fix |
| MCP Python SDK [PR 3059](https://github.com/modelcontextprotocol/python-sdk/pull/3059): sessions are never freed | Not merged, and it is a memory leak, not a wrong answer |
| A2A Python SDK [issue 1067](https://github.com/a2aproject/a2a-python/issues/1067): orphaned tasks | Happens in a background task, which GhostBug does not record |

Searches in the issues of Chroma, Open WebUI, MLflow, Gradio and Starlette showed more races. Judged by their titles, most were in browser code, start-up with several processes,
or databases that were not available here. They were not examined further.
