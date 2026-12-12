from pathlib import Path

import pytest

from rtlens.trace import Stats, analyze_trace, parse_trace

SAMPLES = Path(__file__).resolve().parents[1] / "samples"


def healthy():
    return analyze_trace((SAMPLES / "rtprobe-healthy.log").read_text())


def bad():
    return analyze_trace((SAMPLES / "rtprobe-bad.log").read_text())


def test_healthy_trace_has_no_deadline_misses():
    report = healthy()
    assert set(report.tasks) == {"control", "telemetry"}
    assert len(report.tasks["control"].cycles) == 300
    assert report.deadline_misses == 0
    assert report.inversions == []


def test_bad_trace_finds_deadline_misses_and_inversions():
    report = bad()
    assert report.deadline_misses == 8
    assert len(report.inversions) == 2
    assert any(f.code == "QNX-RT101" for f in report.findings)
    assert any(f.code == "QNX-RT105" for f in report.findings)


def test_dispatch_latency_statistics_are_plausible():
    control = healthy().tasks["control"]
    assert control.dispatch.p50 < control.dispatch.p99 <= control.dispatch.maximum
    assert 0 < control.dispatch.stdev < control.dispatch.mean
    assert control.utilization < 0.5


def test_percentile_edges():
    assert Stats.of([5.0]).p99 == 5.0
    values = Stats.of([1, 2, 3, 4, 5])
    assert values.p50 == 3
    assert values.minimum == 1 and values.maximum == 5
    assert Stats.of([]).count == 0


def test_parser_accepts_slog2info_and_serial_prefixes():
    text = (
        "Dec 21 21:12:00.029   server.4104   events*  1  RTRACE v1 kind=task "
        "task=io seq=1 prio=20 period_us=1000 deadline_us=900 "
        "wake=1000 start=1100 end=1200\n"
        "RTRACE v1 kind=mark label=boot ts=900\n"
    )
    grouped = parse_trace(text)
    assert len(grouped["task"]) == 1
    assert grouped["mark"][0]["label"] == "boot"


def test_dropped_records_are_detected():
    text = "\n".join(
        f"RTRACE v1 kind=task task=t seq={s} prio=10 period_us=1000 deadline_us=900 "
        f"wake={s * 1000} start={s * 1000 + 100} end={s * 1000 + 200}"
        for s in (1, 2, 5, 6)
    )
    report = analyze_trace(text)
    assert report.tasks["t"].dropped == 2
    assert any(f.code == "QNX-RT104" for f in report.findings)


def test_ipc_rtt_and_queue_are_computed():
    text = "\n".join(
        f"RTRACE v1 kind=ipc ch=0x10 client=1:1 server=2:1 send={i * 1_000_000} "
        f"recv={i * 1_000_000 + 50_000} reply={i * 1_000_000 + 450_000} bytes=32"
        for i in range(10)
    )
    report = analyze_trace(text)
    channel = report.channels[0]
    assert channel.count == 10
    assert channel.rtt.p50 == pytest.approx(450_000, rel=0.01)
    assert channel.queue.p50 == pytest.approx(50_000, rel=0.01)


def test_inheritance_suppresses_inversion_finding():
    boosting = (
        "RTRACE v1 kind=mutex id=0x1 owner=low:10 waiter=high:40 "
        "wait_ns=9000000 held_ns=1000000 boost=1\n"
    )
    no_boost = boosting.replace("boost=1", "boost=0")
    assert analyze_trace(boosting).inversions == []
    assert len(analyze_trace(no_boost).inversions) == 1


def test_irq_statistics_and_finding():
    text = "\n".join(
        f"RTRACE v1 kind=irq irq=40 entry={i} handler_ns={v}"
        for i, v in enumerate([5_000, 60_000, 7_000])
    )
    report = analyze_trace(text)
    assert report.irq[40].maximum == 60_000
    assert any(f.code == "QNX-RT108" for f in report.findings)


def test_empty_trace_is_safe():
    report = analyze_trace("no probes here\n")
    assert report.records == 0
    assert report.to_dict()["window_s"] == 0.0


def test_deadline_miss_and_inversion_carry_a_three_stage_diagnosis():
    report = bad()
    miss = next(f for f in report.findings if f.code == "QNX-RT101")
    inversion = next(f for f in report.findings if f.code == "QNX-RT105")
    for finding in (miss, inversion):
        assert finding.detected
        assert finding.candidate_cause
        assert finding.investigate_first
        assert finding.diagnosis == {
            "detected": finding.detected,
            "candidate_cause": finding.candidate_cause,
            "investigate_first": finding.investigate_first,
        }
    assert "8/300" in miss.detected and "2,509" in miss.detected
    assert "0x4012ab00" in inversion.detected
    assert "logger (prio 10" in inversion.detected
    assert "telemetry (prio 12)" in inversion.detected
    assert "PTHREAD_PRIO_INHERIT" in inversion.candidate_cause
    assert "PTHREAD_PRIO_INHERIT" in inversion.investigate_first


def test_diagnosis_is_serialised_in_json_but_absent_when_clean():
    payload = bad().to_dict()
    codes = {f["code"]: f for f in payload["findings"]}
    assert codes["QNX-RT105"]["diagnosis"]["candidate_cause"]
    assert healthy().findings == []
    for finding in analyze_trace("RTRACE v1 kind=mark label=go ts=1\n").findings:
        assert "diagnosis" not in finding.to_dict()


def test_miss_without_mutex_records_still_gets_a_cause():
    text = "\n".join(
        f"RTRACE v1 kind=task task=t seq={s} prio=10 period_us=1000 deadline_us=500 "
        f"wake={s * 1000} start={s * 1000 + 100_000} end={s * 1000 + 900_000}"
        for s in range(1, 40)
    )
    miss = next(f for f in analyze_trace(text).findings if f.code == "QNX-RT101")
    assert miss.diagnosis
    assert "CPU overload" in miss.candidate_cause
    assert "mutex" not in miss.candidate_cause
