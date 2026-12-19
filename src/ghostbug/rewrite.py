"""What has to change in a recorded request before it can be sent again.

**Ids made by the server.** The recording says ``POST /orders`` answered ``{"id": 8}`` and
the next request was ``GET /orders/8``. In a replay the same order may get number 1, so
the request must become ``GET /orders/1``. The middleware records the ids in each JSON
answer; during a replay :class:`IdMap` compares them with the new answer and rewrites
later requests.

An id belongs to a *kind*: ``order_id``, ``{"order": {"id": ...}}``, ``/orders/8`` and the
answer of ``POST /orders`` all speak of an order. Small numbers are only replaced within
their kind, because user 1 and order 1 have nothing to do with each other. Long random
ids are unmistakable and are replaced wherever they appear.

Found: ids in JSON answers, in fields called ``id`` or ``..._id``. Replaced: in URL paths,
query values, form fields and JSON bodies. Not supported: ids in headers, in HTML or in
other fields, and ids joined with other text (``order-8``).

**Secrets.** They were removed when recording; :func:`fill_secrets` puts test credentials
in their place.
"""

from __future__ import annotations

import json
import re
from dataclasses import replace
from typing import TYPE_CHECKING, Any, Callable, Iterator
from urllib.parse import quote, quote_plus, unquote, unquote_plus

from ghostbug.privacy import REDACTED, plain_name

if TYPE_CHECKING:
    from ghostbug.replay import RecordedRequest

MAX_IDS = 50  # per answer


def stem(word: str) -> str:
    """A crude singular, so that "orders", "order", "boxes" and "box" compare equal."""
    word = re.sub(r"ies$", "y", word.lower())
    return re.sub(r"e$", "", re.sub(r"s$", "", word))


def id_kind(name: str) -> str | None:
    """"order_id" -> "order"; "id" -> ""; None when the name is not an id."""
    words = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name).replace("-", "_").lower().split("_")
    return stem("_".join(words[:-1])) if words[-1] in ("id", "ids", "uuid", "guid") else None


def _unique(value: Any) -> bool:
    return isinstance(value, str) and len(value) >= 8 and not value.isdigit()


def _is_value(value: Any) -> bool:
    return isinstance(value, (str, int)) and not isinstance(value, bool) and value not in ("", REDACTED)


# ---------------------------------------------------------------- ids in answers


def ids_in(body: bytes) -> dict[str, Any]:
    """The ids in a JSON answer by their place, for example ``{"loan.id": 3, "items[0].book_id": 7}``."""
    try:
        data = json.loads(body)
    except ValueError:
        return {}
    found: dict[str, Any] = {}

    def walk(data: Any, where: str) -> None:
        if len(found) >= MAX_IDS:
            return
        if isinstance(data, dict):
            for k, v in data.items():
                path = f"{where}.{k}" if where else k
                if id_kind(k) is not None and _is_value(v):
                    found[path] = v
                elif isinstance(v, (dict, list)):
                    walk(v, path)
        elif isinstance(data, list):
            for i, v in enumerate(data):
                walk(v, f"{where}[{i}]")

    walk(data, "")
    return found


def _url_kind(path: str, value: Any = None) -> str:
    """What a URL is about: the word before ``value`` in it, or else its last word."""
    parts = [unquote(p) for p in path.strip("/").split("/")]
    if value is not None and str(value) in parts[1:]:
        return stem(parts[parts.index(str(value), 1) - 1])
    return stem(parts[-1])


def kind_at(where: str, value: Any, url: str) -> str:
    """What kind of thing an id in an answer belongs to; ``where`` is its place in the answer."""
    *parents, name = re.sub(r"\[\d+\]", "", where).split(".")
    return id_kind(name) or (stem(parents[-1]) if parents and parents[-1] else _url_kind(url, value))


class IdMap:
    """Recorded id -> id in this replay."""

    def __init__(self) -> None:
        self._by_kind: dict[tuple[str, str], Any] = {}
        self._anywhere: dict[str, Any] = {}

    def learn(self, request: "RecordedRequest", answer: bytes) -> None:
        if not request.recorded_ids:
            return
        now = ids_in(answer)
        for where, old in request.recorded_ids.items():
            new = now.get(where)
            if new is None or new == old:
                continue
            self._by_kind[kind_at(where, old, request.path), str(old)] = new
            if _unique(old):
                self._anywhere[old] = new

    def _new(self, kind: str | None, value: Any) -> Any:
        """The id to send in place of ``value``; ``value`` itself when nothing is known about it."""
        if not _is_value(value):
            return value
        if str(value) in self._anywhere:
            return self._anywhere[str(value)]
        return value if kind is None else self._by_kind.get((kind, str(value)), value)

    def apply(self, r: "RecordedRequest") -> "RecordedRequest":
        if not self._by_kind:
            return r
        parts = r.path.split("/")
        path = "/".join([parts[0]] + [
            _quoted(p, self._new(stem(unquote(before)), unquote(p))) for before, p in zip(parts, parts[1:])
        ])
        about = _url_kind(r.path)

        def pair(name: str, value: str) -> str:
            kind = id_kind(name)
            return str(self._new(about if kind == "" else kind, value))

        def field(data: Any, kind: str | None, parent: str) -> Any:
            if isinstance(data, dict):
                return {k: field(v, (parent or about) if id_kind(k) == "" else id_kind(k), stem(k))
                        for k, v in data.items()}
            if isinstance(data, list):
                return [field(v, kind, parent) for v in data]
            return self._new(kind, data)

        return replace(r, path=path, query=_form(r.query, pair), body=_body(r, pair, lambda d: field(d, None, "")))


def _quoted(old: str, new: Any) -> str:
    return old if str(new) == unquote(old) else quote(str(new), safe="")


def _form(text: str, change: Callable[[str, str], str]) -> str:
    """Change values of a query string or form; the rest stays exactly as it is."""
    out = []
    for part in text.split("&"):
        name, sign, value = part.partition("=")
        if sign and (new := change(unquote_plus(name), unquote_plus(value))) != unquote_plus(value):
            value = quote_plus(new)
        out.append(name + sign + value)
    return "&".join(out)


def _body(r: "RecordedRequest", pair: Callable[[str, str], str], change: Callable[[Any], Any]) -> bytes:
    if not r.body:
        return r.body
    try:
        text = r.body.decode("utf-8")
        if "x-www-form-urlencoded" in r.headers.get("content-type", ""):
            return _form(text, pair).encode()
        data = json.loads(text)
    except ValueError:
        return r.body
    new = change(data)
    return r.body if new == data else json.dumps(new, ensure_ascii=False).encode()


# ---------------------------------------------------------------- secrets


def _leaf(where: str) -> str:
    """"body:user.password" -> "password"."""
    return plain_name(re.split(r"[:.]", where.replace("[]", ""))[-1])


def secrets_without_value(r: "RecordedRequest", credentials: dict[str, str]) -> Iterator[str]:
    return (w for w in r.redacted if _leaf(w) not in credentials)


def fill_secrets(r: "RecordedRequest", credentials: dict[str, str]) -> "RecordedRequest":
    """Put test credentials where secrets were removed. ``credentials`` has names from :func:`plain_name`.

    Only there: a request that was sent without a login is also replayed without one.
    """
    if not credentials or not r.redacted:
        return r
    headers = {w.partition(":")[2]: credentials[_leaf(w)]
               for w in r.redacted if w.startswith("header:") and _leaf(w) in credentials}

    def pair(name: str, value: str) -> str:
        return credentials.get(plain_name(name), value) if value == REDACTED else value

    def field(data: Any, name: str) -> Any:
        if isinstance(data, dict):
            return {k: field(v, k) for k, v in data.items()}
        if isinstance(data, list):
            return [field(v, name) for v in data]
        return pair(name, data) if data == REDACTED else data

    return replace(r, headers={**r.headers, **headers}, query=_form(r.query, pair),
                   body=_body(r, pair, lambda d: field(d, "")))
