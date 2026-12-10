from pathlib import Path

from rtlens.pidin import parse_pidin

SAMPLES = Path(__file__).resolve().parents[1] / "samples"


def snapshot():
    return parse_pidin((SAMPLES / "pidin.txt").read_text())


def test_counts_processes_and_threads():
    snap = snapshot()
    assert snap.processes == 12
    assert len(snap.threads) == 26


def test_priority_suffix_maps_to_scheduling_policy():
    snap = snapshot()
    by_key = {t.key: t for t in snap.threads}
    assert by_key["4121:2"].policy == "FIFO"
    assert by_key["4121:3"].policy == "RR"
    assert by_key["4121:1"].policy == "FIFO"
    assert by_key["4102:1"].state == "INTR"


def test_mutex_waiters_are_identified():
    snap = snapshot()
    waiters = snap.mutex_waiters()
    assert len(waiters) == 3
    assert {w.name for w in waiters} == {"/usr/bin/rtprobe", "/usr/bin/rtlogger", "/usr/bin/app_core"}


def test_kernel_idle_threads_are_not_flagged():
    snap = snapshot()
    flagged = [f for f in snap.findings if f.code == "QNX-PI101"]
    assert flagged == []


def test_shared_fifo_priority_is_reported():
    snap = parse_pidin(
        "pid tid name prio STATE Blocked\n"
        " 5000 1 /usr/bin/app 30f READY\n"
        " 5000 2 /usr/bin/app 30f RUNNING\n"
    )
    assert "QNX-PI103" in {f.code for f in snap.findings}


def test_empty_input_reports_a_clear_error():
    snap = parse_pidin("nothing here\n")
    assert snap.findings[0].code == "QNX-PI000"


def test_summary_by_state_and_policy():
    summary = snapshot().summary()
    assert summary["by_state"]["RECEIVING"] == 12
    assert summary["by_policy"]["FIFO"] >= 6
    assert summary["max_priority"] == 63
