import json
from pathlib import Path

from rtlens.cli import main

SAMPLES = Path(__file__).resolve().parents[1] / "samples"


def test_doctor_exits_zero():
    assert main(["doctor"]) == 0


def test_doctor_json_lists_tools(capsys):
    assert main(["doctor", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    names = {item["name"] for item in data}
    assert "QNX SDP environment" in names
    assert "qcc" in names


def test_buildfile_exit_codes():
    assert main(["buildfile", str(SAMPLES / "qemu-aarch64.build")]) == 0
    assert main(["buildfile", str(SAMPLES / "broken.build")]) == 1


def test_buildfile_json(capsys):
    assert main(["buildfile", str(SAMPLES / "broken.build"), "--json"]) == 1
    data = json.loads(capsys.readouterr().out)
    assert data["errors"] >= 5
    assert data["entries"] == 5


def test_trace_json(capsys):
    assert main(["trace", str(SAMPLES / "rtprobe-bad.log"), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["deadline_misses"] == 8
    assert data["tasks"]["control"]["cycles"] == 300


def test_trace_text_prints_the_three_stage_diagnosis(capsys):
    assert main(["trace", str(SAMPLES / "rtprobe-bad.log")]) == 0
    out = capsys.readouterr().out
    assert "Detected:" in out
    assert "Candidate cause:" in out
    assert "Investigate first:" in out
    assert "PTHREAD_PRIO_INHERIT" in out


def test_gate_exit_codes():
    assert main(["gate", "--trace", str(SAMPLES / "rtprobe-healthy.log"), "--policy", str(SAMPLES / "rtspec.yml")]) == 0
    assert main(["gate", "--trace", str(SAMPLES / "rtprobe-bad.log"), "--policy", str(SAMPLES / "rtspec.yml")]) == 1


def test_report_writes_html_and_json(tmp_path):
    out = tmp_path / "report.html"
    js = tmp_path / "report.json"
    code = main(
        [
            "report",
            "--trace",
            str(SAMPLES / "rtprobe-bad.log"),
            "--pidin",
            str(SAMPLES / "pidin.txt"),
            "--buildfile",
            str(SAMPLES / "qemu-aarch64.build"),
            "--policy",
            str(SAMPLES / "rtspec.yml"),
            "--out",
            str(out),
            "--json-out",
            str(js),
        ]
    )
    assert code == 0
    assert out.exists() and out.stat().st_size > 20_000
    payload = json.loads(js.read_text())
    assert payload["deadline_misses"] == 8


def test_missing_file_returns_two(tmp_path, capsys):
    assert main(["buildfile", str(tmp_path / "nope.build")]) == 2


def test_run_dry_run_prints_qemu_command(capsys):
    assert main(["run", "--image", "ifs.bin", "--arch", "aarch64le", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "qemu-system-aarch64" in out
    assert "-M virt" in out
    assert "-kernel ifs.bin" in out
