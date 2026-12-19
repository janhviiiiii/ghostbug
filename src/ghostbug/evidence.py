"""Which overlapping requests are worth swapping? Clues from the recording.

If two people are at different shelves, their order does not matter; if they are at the
same shelf, it may. This module collects what each request *touched* and scores every
overlapping pair. The score only decides which orders are tried **first**. It never removes
an order, because clues can be missing or wrong (see ``guided_orders`` in ordering.py).

Clues, with how much they are trusted:

=====================================  =====
``touches("cart:ravi", write=True)``    1.0   the app says so itself
data of custom events                   0.7
ids in JSON answers                     0.7
values in the URL path                  0.5
query and body values                   0.4
other words in the URL path             0.25  probably names of pages or actions
=====================================  =====

A path word counts as a value when it is a number, or is also seen outside of paths: "meera" in
``/members/meera`` is the member of some request body, "members" is not.

A thing is named by its value (``ravi``), or by kind and number (``loan 5``) because a bare
5 could be anything. A request that only reads is told from one that writes by its method.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Iterator, Sequence
from urllib.parse import parse_qsl, unquote

from ghostbug.failure import Failure, failing_index
from ghostbug.privacy import REDACTED
from ghostbug.recorder import record_event
from ghostbug.replay import RecordedRequest
from ghostbug.rewrite import id_kind, kind_at, stem

TOUCHES = "touches"
_READS = {"GET", "HEAD", "OPTIONS"}
LOWEST = 0.05  # the score of a pair without any clue: low, but never zero
_PATH, _WORD = 0.5, 0.25
_HOP = 0.6     # trust lost with every step between a thing and the crash


def touches(resource: str, write: bool = True) -> None:
    """Tell GhostBug what the current request uses: ``touches("cart:ravi", write=True)``."""
    record_event(TOUCHES, resource=resource, write=write)


@dataclass(frozen=True)
class Touch:
    trust: float
    write: bool


def _scalars(data: Any, name: str = "") -> Iterator[tuple[str, Any]]:
    if isinstance(data, dict):
        for k, v in data.items():
            yield from _scalars(v, str(k))
    elif isinstance(data, list):
        for v in data:
            yield from _scalars(v, name)
    else:
        yield name, data


def _thing(name: str, value: Any, about: str) -> str | None:
    """A name for what a field refers to; None for amounts, flags, long texts and the like."""
    if isinstance(value, bool) or value in (None, "", REDACTED) or isinstance(value, float) or len(str(value)) > 64:
        return None
    kind = id_kind(name)
    if isinstance(value, int) or str(value).isdigit():
        return None if kind is None else f"{kind or about} {value}"
    return str(value).lower()


def touched(r: RecordedRequest) -> dict[str, Touch]:
    """Everything a request seems to use, with the strongest clue for each thing."""
    found: dict[str, Touch] = {}
    write = r.method.upper() not in _READS

    def add(thing: str | None, trust: float, write: bool = write) -> None:
        if thing and (thing not in found or found[thing].trust < trust):
            found[thing] = Touch(trust, write)

    parts = [unquote(p) for p in r.path.split("/") if p]
    about = stem(parts[-1]) if parts else ""
    for before, part in zip([""] + parts, parts):
        add(f"{stem(before)} {part}" if part.isdigit() else part.lower(), _PATH)
    for name, value in parse_qsl(r.query):
        add(_thing(name, value, about), 0.4)
    try:
        for name, value in _scalars(json.loads(r.body)):
            add(_thing(name, value, about), 0.4)
    except ValueError:
        pass  # not JSON
    for where, value in r.recorded_ids.items():
        kind = kind_at(where, value, r.path)
        add(f"{kind} {value}" if str(value).isdigit() else str(value).lower(), 0.7)
    for event, data in r.notes:
        if event == TOUCHES and "resource" in data:
            add(str(data["resource"]).lower(), 1.0, bool(data.get("write", True)))
        else:
            for name, value in _scalars(data):
                add(_thing(name, value, about), 0.7)
    return found


def _without_page_names(things: list[dict[str, Touch]]) -> list[dict[str, Touch]]:
    """Trust path words less when nothing else shows that they are values."""
    values = {thing for t in things for thing, touch in t.items() if touch.trust != _PATH or thing[-1:].isdigit()}
    return [{thing: touch if thing in values else Touch(_WORD, touch.write) for thing, touch in t.items()} for t in things]


def pair_scores(
    requests: Sequence[RecordedRequest], pairs: Sequence[tuple[int, int]], expected: Failure
) -> dict[tuple[int, int], float]:
    """How promising it is to swap each pair, from ``LOWEST`` to 1.

    A pair scores high when both touched the same thing, one of them changed it, few other
    requests touched it, and it is connected with the request that crashed. "Connected" may
    take a few steps: the crash is about Meera, Meera borrowed loan 5, two requests used loan 5.
    """
    things = _without_page_names([touched(r) for r in requests])
    users: dict[str, set[int]] = {}
    for i, t in enumerate(things):
        for thing in t:
            users.setdefault(thing, set()).add(i)
    # A word in every request ("cart") says little; one in two requests says a lot.
    rare = {thing: 1 - 0.8 * (len(who) - 1) / max(len(requests) - 1, 1) for thing, who in users.items()}

    crashed = failing_index(requests, expected)
    near: dict[str, float] = {}  # how strongly each thing is connected with the crash
    if crashed is not None:
        todo = [(thing, 1.0) for thing in things[crashed]]
        while todo:
            thing, strength = max(todo, key=lambda x: x[1])
            todo.remove((thing, strength))
            if near.get(thing, 0) >= strength or strength < 0.1:
                continue
            near[thing] = strength
            passed_on = strength * _HOP * rare[thing]
            todo += [(other, passed_on) for i in users[thing] for other in things[i] if near.get(other, 0) < passed_on]

    scores = {}
    for i, j in pairs:
        best = 0.0
        for thing in things[i].keys() & things[j].keys():
            a, b = things[i][thing], things[j][thing]
            change = 1.0 if a.write or b.write else 0.2  # two reads can be swapped without effect
            best = max(best, (a.trust * b.trust) ** 0.5 * change * rare[thing] * (0.1 + 0.9 * near.get(thing, 0)))
        scores[i, j] = max(best, LOWEST)
    return scores


def explain(requests: Sequence[RecordedRequest], i: int, j: int) -> list[str]:
    """The things that two requests share, strongest clue first."""
    things = _without_page_names([touched(r) for r in requests])
    a, b = things[i], things[j]
    return sorted(a.keys() & b.keys(), key=lambda t: -(a[t].trust * b[t].trust))
