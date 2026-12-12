from pathlib import Path

from rtlens.buildfile import parse_file
from rtlens.pidin import parse_pidin
from rtlens.policy import evaluate, load_policy
from rtlens.report import render_html
from rtlens.trace import analyze_trace

SAMPLES = Path(__file__).resolve().parents[1] / "samples"


def build_report(violations=True):
    trace = analyze_trace((SAMPLES / "rtprobe-bad.log").read_text())
    pidin = parse_pidin((SAMPLES / "pidin.txt").read_text())
    buildfile = parse_file(str(SAMPLES / "qemu-aarch64.build"))
    policy = load_policy(str(SAMPLES / "rtspec.yml"))
    return render_html(
        trace,
        pidin=pidin,
        buildfile=buildfile,
        violations=evaluate(trace, policy) if violations else None,
        sources=[("rtprobe-bad.log", "deadbeef")],
    )


def test_report_is_a_standalone_document():
    html = build_report()
    assert html.startswith("<!doctype html>")
    assert "<svg" in html
    assert "control" in html
    assert "Priority inversions" in html
    assert "deadbeef" in html


def test_report_has_no_network_dependencies():
    html = build_report()
    assert "http://" not in html
    assert "https://" not in html
    assert "<script" not in html


def test_report_shows_the_three_stage_diagnosis():
    html = build_report()
    assert "Diagnosis" in html
    assert "Detected" in html and "Candidate cause" in html
    assert "Investigate first" in html
    assert "PTHREAD_PRIO_INHERIT" in html
    assert html.count("<span class=\"step\">Detected</span>") == 2


def test_report_shows_pass_banner_with_an_empty_violation_list():
    assert "FAIL" in build_report(violations=True)
    trace = analyze_trace((SAMPLES / "rtprobe-healthy.log").read_text())
    assert "PASS" in render_html(trace, violations=[])


def test_report_escapes_untrusted_names():
    text = (
        "RTRACE v1 kind=task task=<script>alert(1)</script> seq=1 prio=1 "
        "period_us=1000 deadline_us=900 wake=1 start=2 end=3\n"
    )
    html = render_html(analyze_trace(text))
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;" in html
