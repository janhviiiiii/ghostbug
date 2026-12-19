"""The benchmark itself must judge correctly: a wrong expectation has to show up as one."""

import csv

import pytest

from benchmarks import cases
from ghostbug import bench
from ghostbug.bench import Case, Skip, interval, run_cases, summary
from ghostbug.cli import main
from ghostbug.replay import Replayer

WRONG = next(c for c in cases.CASES if c.name == "wrong answer")


def variant(**changes) -> Case:
    return Case(**{**WRONG.__dict__, **changes})


def test_right_and_wrong_expectations():
    rows = run_cases([WRONG, variant(name="too few", needed=("GET /stock",)), variant(name="claims no bug", expect="nothing", needed=())],
                     ["guided"], seeds=2, say=lambda _: None)
    judged = {(r["case"], r["as_expected"]) for r in rows}
    assert judged == {("wrong answer", 1), ("too few", 0), ("claims no bug", 0)}
    assert all(r["found"] and r["minimal"] == 2 and r["replays"] > 20 for r in rows)


def test_a_fixed_app_and_a_healthy_one_give_no_false_alarm():
    chosen = [c for c in cases.CASES if c.name in ("seat race, fixed app", "healthy shop")]
    rows = run_cases(chosen, ["guided"], seeds=1, say=lambda _: None)
    assert [(r["failure_recorded"], r["found"], r["as_expected"]) for r in rows] == [(0, 0, 1), (1, 0, 1)]


def test_kinds_are_reported_separately_and_missing_apps_are_skipped():
    def missing() -> Replayer:
        raise Skip("not installed")
    said = []
    rows = run_cases([WRONG, variant(name="other", kind="historical"), variant(name="gone", replayer=missing)], ["guided"], 1, say=said.append)
    text = summary(rows)
    assert text.index("**synthetic**") < text.index("| wrong answer") < text.index("**historical**") < text.index("| other")
    assert "independent" not in text and "skipped: gone: not installed" in said


def test_a_case_must_state_its_answer():
    with pytest.raises(ValueError, match="in advance"):
        variant(needed=())
    with pytest.raises(ValueError, match="kind"):
        variant(kind="real")


def test_interval():
    low, high = interval(10, 10)
    assert 0.7 < low < 0.75 and high == 1.0
    assert interval(0, 0) == (0.0, 1.0)


def test_command(tmp_path, capsys):
    out = tmp_path / "rows.csv"
    assert main(["bench", "benchmarks.cases", "--only", "wrong answer", "--seeds", "2", "--out", str(out)]) == 0
    rows = list(csv.DictReader(out.open(encoding="utf-8")))
    assert [r["seed"] for r in rows] == ["0", "1"] and rows[0]["ghostbug"] == bench.ghostbug.__version__
    assert "2 of 2" in capsys.readouterr().out
    assert main(["bench", "benchmarks.cases", "--only", "no such case"]) == 2
