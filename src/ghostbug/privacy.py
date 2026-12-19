"""Privacy: take secrets out of a recording before anything is written.

A recording is made to be kept, shared and turned into tests, so a password that
gets into it travels far. Three things are done, in this order:

1. **By name.** Headers, query values, and JSON, form and multipart fields (at any
   depth) whose name looks secret are replaced with ``[redacted]``.
2. **By value.** A value removed in step 1 is also removed wherever the same request
   repeats it, such as ``ValueError: cannot log in with hunter2``.
3. **By shape.** In free text (error messages, custom events, unknown bodies):
   ``password=...``, ``Bearer ...``, JWTs, ``user:password@host`` and card numbers.

Every request lists *what* was removed (``body:user.password``), never the value.

This cannot find every secret. A password in a field called ``note``, a token that
is part of the URL path, or a secret written in the app's own source code stays.
Use ``redact_fields`` and ``ignore_paths`` of the middleware for those.
"""

from __future__ import annotations

import contextvars
import json
import re
from typing import Any, Iterable
from urllib.parse import unquote_plus

REDACTED = "[redacted]"

# Names are compared without case, "-", "_" and other signs; "*" stands for anything.
DEFAULT_FIELDS = (
    "*password*", "*passwd*", "*passphrase*", "*secret*", "*token*", "*apikey*", "*accesskey*", "*privatekey*",
    "*authorization*", "*cookie*", "*credential*", "*sessionid*", "*csrf*", "*cardnumber*",
    "pwd", "pin", "otp", "cvv", "cvc", "ssn", "sid", "jwt", "auth", "xauth",
)

_MIN_IN_TEXT = 4  # shorter values are left in messages: replacing every "12" would ruin them
_MIN_IN_DATA = 8  # in bodies and queries be stricter: replay needs the other fields intact

_SHAPES = [
    (re.compile(r"\beyJ[\w-]+\.[\w-]+(?:\.[\w-]*)?"), REDACTED),  # JSON Web Token
    (re.compile(r"\b(Bearer|Basic)\s+(?=[^\s\"',;]*[\d=])[\w.~+/=-]{8,}", re.I), rf"\1 {REDACTED}"),
    (re.compile(r"(://[^\s:/@]+:)(?!\[redacted\])[^\s/@]+(?=@)"), rf"\1{REDACTED}"),
]
_CARD = re.compile(r"(?<![\w.-])\d(?:[ -]?\d){12,18}(?![\w-])")
_NAME = re.compile(r"(?<![\w-])([\w-]{1,64})[\"']?\s*[=:]\s*")
_VALUE = re.compile(r"(?!\[redacted\])(?:(?:Bearer|Basic)\s+\S+|\"[^\"]*\"?|'[^']*'?|[^\s\"'&,;)}\]]+)", re.I)
_TRACE_FILE = re.compile(r'^[ |+]*File ".+?", line \d+')


def plain_name(name: str) -> str:
    """A name without case and signs: "X-Api_Key" and "xapikey" are the same."""
    return re.sub(r"[^a-z0-9*]", "", name.lower())


def _pattern(names: Iterable[str]) -> re.Pattern[str]:
    parts = [re.escape(plain_name(n)).replace(r"\*", ".*") for n in names]
    return re.compile("|".join(parts) if parts else r"(?!)")  # (?!) matches nothing


def _is_card(digits: str) -> bool:
    """The Luhn checksum that every payment card number satisfies."""
    total = 0
    for i, c in enumerate(reversed([c for c in digits if c.isdigit()])):
        n = int(c) * (1 + i % 2)
        total += n - 9 if n > 9 else n
    return total % 10 == 0


class Redactor:
    """Which names are secret. ``fields`` adds names; ``keep`` takes default names back out."""

    def __init__(self, fields: Iterable[str] = (), keep: Iterable[str] = ()):
        self._extra, self._default, self._keep = _pattern(fields), _pattern(DEFAULT_FIELDS), _pattern(keep)

    def is_secret(self, name: str) -> bool:
        name = plain_name(name).replace("*", "")
        if self._extra.fullmatch(name):
            return True
        return bool(self._default.fullmatch(name)) and not self._keep.fullmatch(name)

    def text(self, text: str) -> str:
        """Free text without the secrets that can be recognised by their shape. Doing it twice changes nothing."""
        for pattern, new in _SHAPES:
            text = pattern.sub(new, text)
        text = _CARD.sub(lambda m: REDACTED if _is_card(m[0]) else m[0], text)
        out, at = [], 0
        while m := _NAME.search(text, at):
            value = _VALUE.match(text, m.end()) if self.is_secret(m[1]) else None
            out.append(text[at:m.end()])
            at = m.end()
            if value:
                out.append(REDACTED)
                at = value.end()
        return "".join(out) + text[at:]


class RequestRedaction:
    """The redaction of one request. It remembers the values it removed, to find them again in messages."""

    def __init__(self, redactor: Redactor):
        self.redactor = redactor
        self.found: list[str] = []  # what was removed, for example "body:user.password"
        self._secrets: set[str] = set()

    # ---- by name

    def _remove(self, where: str, *values: str) -> str:
        if where not in self.found:
            self.found.append(where)
        self._secrets.update(v for v in values if len(v) >= _MIN_IN_TEXT and v != REDACTED)
        return REDACTED

    def header(self, name: str, value: str, secret: bool = False) -> str:
        if not (secret or self.redactor.is_secret(name)):
            return value
        values = [value, value.partition(" ")[2]]  # "Bearer abc": the app may repeat only "abc"
        if "cookie" in name.lower():
            values += [v for c in value.split(";") if len(v := c.partition("=")[2].strip()) >= _MIN_IN_DATA]
        return self._remove(f"header:{name}", *values)

    def query(self, query: str, where: str = "query") -> str:
        """A query string or form body. Everything that is not secret stays exactly as it was."""
        parts = []
        for part in query.split("&"):
            name, sign, value = part.partition("=")
            if value and self.redactor.is_secret(unquote_plus(name)):
                value = self._remove(f"{where}:{unquote_plus(name)}", value, unquote_plus(value))
            parts.append(name + sign + value)
        return self._known("&".join(parts), _MIN_IN_DATA)

    def value(self, data: Any, where: str = "") -> Any:
        """The same JSON-like data with secret fields replaced, at any depth."""
        if isinstance(data, dict):
            out = {}
            for k, v in data.items():
                path = f"{where}.{k}" if where and not where.endswith(":") else f"{where}{k}"
                secret = isinstance(k, str) and self.redactor.is_secret(k)
                # True, False, None and "" say nothing secret, and replay needs them.
                if secret and not (v is None or v == "" or isinstance(v, bool)):
                    out[k] = self._remove(path, *([str(v)] if isinstance(v, (str, int, float)) else _leaves(v)))
                else:
                    out[k] = self.value(v, path)
            return out
        if isinstance(data, (list, tuple)):
            return [self.value(v, f"{where}[]") for v in data]
        return data

    def body(self, body: bytes, content_type: str) -> bytes:
        kind = content_type.partition(";")[0].strip().lower()
        if kind == "multipart/form-data":
            return self._multipart(body, content_type)
        try:
            text = body.decode("utf-8")
        except UnicodeDecodeError:
            return body
        if kind == "application/x-www-form-urlencoded":
            return self.query(text, "body").encode()
        try:
            data = json.loads(text)
        except ValueError:
            cleaned = self.text(text)  # not JSON, or cut in the middle
            if cleaned != text:
                self._remove("body:(text)")
            return cleaned.encode()
        cleaned = _strings(self.value(data, "body:"), lambda s: self._known(s, _MIN_IN_DATA))
        # Written again only if needed, so that other bodies stay byte for byte the same.
        return body if cleaned == data else json.dumps(cleaned, ensure_ascii=False).encode()

    def _multipart(self, body: bytes, content_type: str) -> bytes:
        m = re.search(r'boundary="?([^";]+)', content_type)
        if not m:
            return body
        line = b"--" + m[1].strip().encode("latin-1")
        parts = body.split(line)
        for i, part in enumerate(parts):
            head, gap, content = part.partition(b"\r\n\r\n")
            name = re.search(rb'[; ]name="?([^";\r\n]+)', head)
            if gap and content and name and self.redactor.is_secret(field := name[1].decode("utf-8", "replace")):
                end = b"\r\n" if content.endswith(b"\r\n") else b""
                old = content[: len(content) - len(end)].decode("utf-8", "replace")
                parts[i] = head + gap + self._remove(f"body:{field}", old).encode() + end
        return line.join(parts)

    # ---- by value and by shape

    def _known(self, text: str, shortest: int) -> str:
        for secret in sorted(self._secrets, key=len, reverse=True):
            if len(secret) >= shortest and secret in text:
                text = re.sub(rf"(?<!\w){re.escape(secret)}(?!\w)", REDACTED, text)
        return text

    def text(self, text: str) -> str:
        return self.redactor.text(self._known(text, _MIN_IN_TEXT))

    def data(self, data: Any) -> Any:
        """The data of a custom event: secret names, then secrets inside the texts."""
        return _strings(self.value(data), self.text)

    def traceback(self, text: str) -> str:
        """Cleans the messages in a traceback, not its source code lines: they say where the crash is."""
        out, code_next = [], False
        for line in text.split("\n"):
            is_file = bool(_TRACE_FILE.match(line))
            out.append(line if is_file or (code_next and line.startswith("    ")) else self.text(line))
            code_next = is_file
        return "\n".join(out)


def _leaves(data: Any) -> list[str]:
    if isinstance(data, dict):
        data = list(data.values())
    if isinstance(data, (list, tuple)):
        return [x for v in data for x in _leaves(v)]
    return [] if data is None or isinstance(data, bool) else [str(data)]


def _strings(data: Any, change: Any) -> Any:
    if isinstance(data, str):
        return change(data)
    if isinstance(data, dict):
        return {k: _strings(v, change) for k, v in data.items()}
    if isinstance(data, list):
        return [_strings(v, change) for v in data]
    return data


DEFAULT = Redactor()

# The redaction of the request being handled, so that custom events use the same rules.
current: contextvars.ContextVar[RequestRedaction | None] = contextvars.ContextVar("ghostbug_redaction", default=None)
