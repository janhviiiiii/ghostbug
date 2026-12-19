"""What a generated regression test runs.

A test that only asks "did the old crash come back?" also passes when the endpoint was
deleted, the login is broken, or an earlier request fails. Then it protects nothing. So
:func:`check_fixed` asks three things, in this order:

1. Did every set-up request give the answer it gave before? If not, the app never got
   into the state in which the bug shows.
2. Is the recorded failure gone?
3. Did the last request get a real answer: not another crash, and not a refusal that
   means the code in question was never reached?
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Sequence

from ghostbug.config import read_secret
from ghostbug.failure import Answer, Failure
from ghostbug.minimize import Reproduction
from ghostbug.replay import RecordedRequest, Replayer, StepResult

__all__ = ["Failure", "Replayer", "Step", "check_fixed", "credentials_from", "import_target", "regression_test_source"]

# The web framework answers these before any code of the endpoint runs.
_NOT_REACHED = {401: "the login was refused", 403: "access was refused", 405: "the endpoint does not take this method",
                422: "the request is no longer valid"}


@dataclass(frozen=True)
class Step:
    """One request of a regression test. ``ok`` lists the acceptable status codes."""

    method: str
    path: str
    query: str = ""
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes = b""
    ok: tuple[int, ...] | None = None
    ids: dict[str, Any] = field(default_factory=dict)  # ids in the recorded answer, see ghostbug.rewrite
    redacted: tuple[str, ...] = ()  # secrets to fill in

    def request(self, number: int) -> RecordedRequest:
        return RecordedRequest(seq=number, trace_id=f"step{number}", method=self.method, path=self.path, query=self.query,
                               headers=self.headers, body=self.body, recorded_ids=self.ids, redacted=self.redacted)


def credentials_from(names: dict[str, str]) -> dict[str, str]:
    """Replace ``env:NAME`` by the variable's value. A missing one is an error, so the test cannot pass without it."""
    return {k: read_secret(v, "this test") for k, v in names.items()}


def import_target(target: str) -> Any:
    from ghostbug.cli import import_target

    return import_target(target)


def _seen(step: StepResult) -> str:
    failure = step.failure()
    return failure.describe() if failure else f"HTTP {step.status}"


def check_fixed(replayer: Replayer, steps: Sequence[Step], expected: Failure) -> Answer:
    """Replay the steps; fail unless the bug is gone and everything else still works. Returns the last answer."""
    __tracebackhide__ = True
    result = replayer.replay([s.request(i) for i, s in enumerate(steps, 1)], expected)
    for number, (step, got) in enumerate(zip(steps, result.steps), 1):
        what = f"{step.method} {step.path}"
        if expected.matches(got.failure(), replayer.match):
            raise AssertionError(f"the recorded bug is back: {what} fails with {_seen(got)}")
        if number < len(steps) and step.ok and got.status not in step.ok:
            raise AssertionError(
                f"set-up step {number} of {len(steps)}, {what}, answered {_seen(got)} instead of HTTP "
                f"{' or '.join(map(str, step.ok))}, so this run says nothing about the bug. If that answer is right now "
                f"(it may even be the fix), add {got.status} to the step's ok."
            )
    if step.ok and got.status in step.ok and not got.failed:
        pass  # what the user said is right
    elif got.failed:
        raise AssertionError(f"the recorded bug is gone, but {what} now fails in another way: {_seen(got)}")
    elif step.ok:
        raise AssertionError(f"{what} answered HTTP {got.status} instead of {' or '.join(map(str, step.ok))}")
    else:
        reason = _NOT_REACHED.get(got.status)
        if got.status == 404 and _body(got) in ({"detail": "Not Found"}, None):
            reason = "the endpoint was not found"
        if reason:
            raise AssertionError(f"{what} answered HTTP {got.status}: {reason}, so the bug was not tested. If that answer is "
                                 f"right, set ok=({got.status},) in the last step.")
    if expected.check and expected.check not in got.checks:
        raise AssertionError(f"the check {expected.check} did not run, so the bug was not tested. Is it still given to "
                             "GhostBugMiddleware?")
    return Answer(step.method, step.path, got.status, got.body)


def _body(got: StepResult) -> Any:
    try:
        return json.loads(got.body)
    except ValueError:
        return None


# ---------------------------------------------------------------- writing the test

# Sent by every client and without effect on the app.
_NOISE = {"accept", "accept-encoding", "accept-language", "connection", "user-agent"}


def regression_test_source(
    repro: Reproduction,
    app_target: str,
    reset_target: str | None = None,
    source: str = "a recording",
    environment: dict[str, str] | None = None,
    credentials: dict[str, str] | None = None,
    test_environment: str = "",
) -> str:
    """Python source of a pytest test that replays the minimal sequence.

    The test fails while the bug is present and passes once it is fixed,
    so it can be committed with the fix to stop the bug coming back.
    ``credentials`` may hold ``env:NAME``, which is written as it is, never its value.
    """
    e = repro.expected
    used = {w for r in repro.minimal for w in r.redacted}
    steps = []
    for i, r in enumerate(repro.minimal):
        headers = {k: v for k, v in r.headers.items() if k not in _NOISE and not k.startswith("sec-")}
        status = repro.final.steps[i].status if repro.final and i < len(repro.final.steps) else r.recorded_status
        last = i == len(repro.minimal) - 1
        parts = [f"{r.method!r}, {r.path!r}"]
        parts += [f"{k}={v!r}" for k, v in (("query", r.query), ("headers", headers), ("body", r.body),
                                            ("ids", r.recorded_ids), ("redacted", r.redacted)) if v]
        if not last:
            parts.append(f"ok=({status},)")
        steps.append("    Step(" + ",\n         ".join(parts) + ")," + ("  # this one failed" if last else ""))
    known = ", ".join(f"{k}={v!r}" for k, v in (("check", e.check), ("message", e.message)) if v)
    reset = [f"RESET = {reset_target!r}"] if reset_target else []
    settings = "\n".join([
        f"APP = {app_target!r}",
        *reset,
        *([f"ENVIRONMENT = {environment!r}"] if environment else []),
        *([f"CREDENTIALS = {credentials!r}  # env:NAME reads a variable"] if credentials and used else []),
    ])
    make = ["import_target(APP)"]
    if reset_target:
        make.append("reset=import_target(RESET)")
    if credentials and used:
        make.append("credentials=credentials_from(CREDENTIALS)")
    if not e.message:
        make.append('match="legacy"')  # the recording has no message to compare
    where = f"\nReplays against: {test_environment}." if test_environment else ""
    set_env = ("    for name, value in credentials_from(ENVIRONMENT).items():\n        monkeypatch.setenv(name, value)\n"
               if environment else "")
    names = ["Failure", "Replayer", "Step", "check_fixed"]
    names += ["credentials_from"] if environment or (credentials and used) else []
    clean = "    import_target(RESET)()  # clean up; add your own lines here if needed\n" if reset_target else \
            "    # clean up here if needed\n"
    return f'''"""Regression test written by GhostBug from {source}.

Minimal reproduction: {len(repro.minimal)} of {len(repro.original)} recorded requests.
Fails while the bug is present and when the app is broken in another way; passes once the bug is fixed.{where}
"""

import pytest

from ghostbug.testing import {", ".join(names)}, import_target

{settings}

# ok: the status codes that count as "this step worked".
STEPS = [
{chr(10).join(steps)}
]

BUG = Failure({e.request_name!r}, {e.exception_type!r}, {e.status!r}{", " + known if known else ""})


@pytest.fixture
def replayer({"monkeypatch" if environment else ""}):
{set_env}    yield Replayer({", ".join(make)})
{clean}

def test_{_slug(e)}(replayer):
    answer = check_fixed(replayer, STEPS, BUG)
    # Better still: say here what the fixed app must answer, for example
    # assert answer.status == 200 and answer.json()["total"] == 350
    assert answer.status < 500
'''


def _slug(e: Failure) -> str:
    words = [w for w in e.request_name.lower().replace("/", " ").split() if w.isidentifier()]
    return "_".join(["no", re.sub(r"\W", "", e.exception_type or e.check or "server_error").lower(), "on", *words])[:80]
