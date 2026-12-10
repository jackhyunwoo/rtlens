from pathlib import Path

from rtlens.buildfile import parse_file
from rtlens.policy import DEFAULT_POLICY, evaluate, load_policy
from rtlens.trace import analyze_trace

SAMPLES = Path(__file__).resolve().parents[1] / "samples"


def report(name):
    return analyze_trace((SAMPLES / name).read_text())


def test_healthy_trace_passes_the_shipped_policy():
    policy = load_policy(str(SAMPLES / "rtspec.yml"))
    assert evaluate(report("rtprobe-healthy.log"), policy) == []


def test_bad_trace_breaks_several_rules():
    policy = load_policy(str(SAMPLES / "rtspec.yml"))
    rules = {v.rule for v in evaluate(report("rtprobe-bad.log"), policy)}
    assert {"max_dispatch_p99_us", "max_deadline_miss_rate", "forbid_priority_inversion"} <= rules


def test_task_override_beats_default():
    control_only = {
        "max_dispatch_p99_us": 10,
        "tasks": {"control": {"max_dispatch_p99_us": 10_000}},
        "max_dispatch_us": 0,
        "max_jitter_us": 0,
        "max_deadline_miss_rate": 0,
        "max_task_utilization": 1.0,
        "max_ipc_p99_us": 0,
        "max_irq_us": 0,
        "forbid_priority_inversion": False,
    }
    violations = evaluate(report("rtprobe-healthy.log"), control_only)
    assert [v for v in violations if v.message.startswith("control")] == []
    # telemetry still uses the 10 us default and must fail
    assert any(v.message.startswith("telemetry") for v in violations)


def test_buildfile_errors_fail_the_gate():
    bf = parse_file(str(SAMPLES / "broken.build"))
    violations = evaluate(None, dict(DEFAULT_POLICY), buildfile_findings=bf.findings)
    assert any(v.rule == "forbid_buildfile_errors" for v in violations)


def test_policy_file_overrides_defaults(tmp_path):
    path = tmp_path / "spec.yml"
    path.write_text("version: 1\nmax_dispatch_p99_us: 42\n")
    policy = load_policy(str(path))
    assert policy["max_dispatch_p99_us"] == 42
    assert policy["max_jitter_us"] == DEFAULT_POLICY["max_jitter_us"]


def test_violation_carries_actual_and_limit():
    policy = {"max_dispatch_p99_us": 1, "tasks": {}}
    violations = evaluate(report("rtprobe-bad.log"), policy)
    control = next(v for v in violations if v.message.startswith("control"))
    assert control.limit == 1
    assert control.actual > 1000
    assert control.to_dict()["actual"] > control.to_dict()["limit"]
