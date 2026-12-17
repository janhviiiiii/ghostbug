import threading

from ghostbug import EventKind, Recorder, load_events


def test_sequence_numbers_are_ordered_and_gap_free():
    rec = Recorder()
    for i in range(5):
        rec.record(EventKind.CUSTOM, f"e{i}")
    assert [e.seq for e in rec.events()] == [1, 2, 3, 4, 5]


def test_sequence_is_unique_across_threads():
    rec = Recorder(max_events=10_000)

    def worker():
        for _ in range(500):
            rec.record(EventKind.CUSTOM, "tick")

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    seqs = sorted(e.seq for e in rec.events())
    assert seqs == list(range(1, 4001))


def test_jsonl_round_trip(tmp_path):
    path = tmp_path / "run.jsonl"
    with Recorder(path) as rec:
        with rec.trace("abc"):
            rec.record("custom", "cart.add", {"item": "pen", "qty": 2})
        rec.record("custom", "outside")
    events = load_events(path)
    assert [e.name for e in events] == ["cart.add", "outside"]
    assert events[0].trace_id == "abc"
    assert events[0].payload == {"item": "pen", "qty": 2}
    assert events[1].trace_id == "-"
    assert events[0].kind is EventKind.CUSTOM


def test_buffer_is_bounded():
    rec = Recorder(max_events=3)
    for i in range(10):
        rec.record("custom", str(i))
    assert [e.name for e in rec.events()] == ["7", "8", "9"]
