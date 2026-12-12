"""Command line entry point: ``rtlens``."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import List, Optional, Sequence

from . import __version__
from .buildfile import Buildfile, parse_buildfile, parse_file
from .pidin import PidinSnapshot, parse_pidin
from .policy import evaluate, load_policy
from .qemu import build_plan, doctor, qemu_script_preview, write_script
from .report import render_html, write_report
from .trace import TraceReport, analyze_trace

SEVERITY_MARK = {"error": "ERR ", "warning": "WARN", "info": "INFO"}


def _read(path: str) -> str:
    return Path(path).read_text(encoding="utf-8", errors="replace")


def _digest(path: str) -> str:
    sha = hashlib.sha256()
    try:
        with open(path, "rb") as handle:
            for chunk in iter(lambda: handle.read(65536), b""):
                sha.update(chunk)
    except OSError:
        return "unreadable"
    return sha.hexdigest()[:16]


def _print_findings(findings: Sequence) -> None:
    for finding in sorted(
        findings, key=lambda f: ("error", "warning", "info").index(f.severity) if f.severity in ("error", "warning", "info") else 9
    ):
        where = f":{finding.line}" if finding.line else ""
        print(f"{SEVERITY_MARK.get(finding.severity, 'INFO')} {finding.code}{where}  {finding.message}")
        diagnosis = getattr(finding, "diagnosis", None)
        if diagnosis:
            print(f"      Detected:          {diagnosis['detected']}")
            print(f"      Candidate cause:   {diagnosis['candidate_cause']}")
            print(f"      Investigate first: {diagnosis['investigate_first']}")
        elif finding.hint:
            print(f"      → {finding.hint}")


def cmd_doctor(args: argparse.Namespace) -> int:
    items = doctor()
    if args.json:
        print(json.dumps([i.to_dict() for i in items], indent=2))
    else:
        print(f"rtlens {__version__} — host readiness")
        for item in items:
            mark = "OK  " if item.ok else "MISS"
            print(f"[{mark}] {item.name}: {item.detail}")
            if not item.ok and item.fix:
                print(f"       fix: {item.fix}")
        print(
            "\nThe analyser needs only Python. Cross-building needs an SDP; running an "
            "image needs QEMU."
        )
    return 0


def cmd_buildfile(args: argparse.Namespace) -> int:
    bf = parse_file(args.file, check_files=args.check_files, sdp_root=args.sdp)
    if args.json:
        print(
            json.dumps(
                {
                    "file": bf.path,
                    "entries": len(bf.entries),
                    "errors": len(bf.errors()),
                    "findings": [f.to_dict() for f in bf.sorted_findings()],
                },
                indent=2,
            )
        )
    else:
        print(f"{bf.path}: {len(bf.entries)} entries, {len(bf.errors())} error(s)")
        _print_findings(bf.sorted_findings())
    return 1 if bf.errors() else 0


def cmd_pidin(args: argparse.Namespace) -> int:
    snap = parse_pidin(_read(args.file))
    if args.json:
        print(json.dumps(snap.to_dict(), indent=2))
    else:
        summary = snap.summary()
        print(
            f"{summary['processes']} processes · {summary['threads']} threads · "
            f"{summary['realtime_threads']} real-time · max prio {summary['max_priority']}"
        )
        states = ", ".join(f"{k}={v}" for k, v in sorted(summary["by_state"].items()))
        print(f"states: {states}")
        _print_findings(snap.findings)
    return 1 if any(f.severity == "error" for f in snap.findings) else 0


def _load_trace(paths: Sequence[str]) -> TraceReport:
    text = "\n".join(_read(p) for p in paths)
    return analyze_trace(text)


def cmd_trace(args: argparse.Namespace) -> int:
    report = _load_trace(args.files)
    if args.json:
        print(json.dumps(report.to_dict(), indent=2))
        return 0
    print(
        f"{report.records} probe records · {report.window_ns / 1e9:.2f} s · "
        f"{len(report.tasks)} tasks · {report.deadline_misses} deadline misses · "
        f"{len(report.inversions)} inversions"
    )
    for task in report.tasks.values():
        print(
            f"  {task.name:<16} n={len(task.cycles):<4} dispatch p50/p99/max "
            f"{task.dispatch.p50/1000:6.0f}/{task.dispatch.p99/1000:6.0f}/"
            f"{task.dispatch.maximum/1000:6.0f} µs  σ={task.dispatch.stdev/1000:5.0f}  "
            f"miss={task.misses}  cpu={task.utilization*100:.0f}%"
        )
    _print_findings(report.findings)
    if args.html:
        write_report(args.html, render_html(report, sources=[(p, _digest(p)) for p in args.files]))
        print(f"report: {args.html}")
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    trace_text = _read(args.trace)
    report = analyze_trace(trace_text)
    pidin = parse_pidin(_read(args.pidin)) if args.pidin else None
    buildfile = (
        parse_file(args.buildfile, check_files=True, sdp_root=args.sdp)
        if args.buildfile
        else None
    )
    violations = None
    if args.policy or args.gate:
        policy = load_policy(args.policy)
        violations = evaluate(
            report,
            policy,
            buildfile_findings=buildfile.findings if buildfile else None,
            pidin=pidin,
        )
    sources = [(args.trace, _digest(args.trace))]
    if args.pidin:
        sources.append((args.pidin, _digest(args.pidin)))
    if args.buildfile:
        sources.append((args.buildfile, _digest(args.buildfile)))
    html = render_html(
        report, pidin=pidin, buildfile=buildfile, violations=violations, sources=sources
    )
    write_report(args.out, html)
    print(f"report: {args.out}")
    if args.json_out:
        payload = report.to_dict()
        if pidin:
            payload["pidin"] = pidin.summary()
        if violations is not None:
            payload["violations"] = [v.to_dict() for v in violations]
        Path(args.json_out).write_text(json.dumps(payload, indent=2), encoding="utf-8")
        print(f"json: {args.json_out}")
    if args.gate and violations:
        for violation in violations:
            print(f"FAIL {violation.rule}: {violation.message}", file=sys.stderr)
        return 1
    return 0


def cmd_gate(args: argparse.Namespace) -> int:
    report = _load_trace(args.trace)
    policy = load_policy(args.policy)
    buildfile: Optional[Buildfile] = (
        parse_file(args.buildfile, check_files=True, sdp_root=args.sdp)
        if args.buildfile
        else None
    )
    pidin: Optional[PidinSnapshot] = parse_pidin(_read(args.pidin)) if args.pidin else None
    violations = evaluate(
        report,
        policy,
        buildfile_findings=buildfile.findings if buildfile else None,
        pidin=pidin,
    )
    if args.json:
        print(json.dumps([v.to_dict() for v in violations], indent=2))
    elif not violations:
        print("PASS — all real-time budgets met")
    else:
        print(f"FAIL — {len(violations)} violation(s)")
        for violation in violations:
            print(f"  {violation.rule}: {violation.message}")
            if violation.hint:
                print(f"    → {violation.hint}")
    return 1 if violations else 0


def cmd_run(args: argparse.Namespace) -> int:
    plan = build_plan(
        image=args.image,
        arch=args.arch,
        serial_log=args.serial,
        memory_mb=args.memory,
        cpus=args.cpus,
        ssh_port=args.ssh_port,
    )
    if args.script:
        write_script(plan, args.script)
        print(f"script: {args.script}")
    if args.dry_run:
        print(qemu_script_preview(plan))
        for note in plan.notes:
            print(f"# {note}")
        return 0
    from .qemu import run as run_qemu

    print("booting:", qemu_script_preview(plan))
    code = run_qemu(plan, timeout_s=args.timeout)
    print(f"qemu exited with {code}; serial log: {plan.serial_log}")
    if args.trace_out:
        from .qemu import extract_trace, read_serial

        trace = extract_trace(read_serial(plan.serial_log))
        Path(args.trace_out).write_text(trace + "\n", encoding="utf-8")
        print(f"trace: {args.trace_out} ({len(trace.splitlines())} records)")
    return code


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="rtlens",
        description="Host-side real-time diagnostics for QNX 8.0: buildfile linting, "
        "pidin analysis, probe trace analysis, QEMU runs and CI gates.",
    )
    parser.add_argument("--version", action="version", version=f"rtlens {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    doctor_p = sub.add_parser("doctor", help="check host readiness for QNX 8.0 work")
    doctor_p.add_argument("--json", action="store_true")
    doctor_p.set_defaults(func=cmd_doctor)

    bf_p = sub.add_parser("buildfile", help="lint an mkifs buildfile")
    bf_p.add_argument("file")
    bf_p.add_argument("--json", action="store_true")
    bf_p.add_argument("--check-files", action="store_true")
    bf_p.add_argument("--sdp", help="SDP root used to resolve relative sources")
    bf_p.set_defaults(func=cmd_buildfile)

    pidin_p = sub.add_parser("pidin", help="analyse a pidin snapshot")
    pidin_p.add_argument("file")
    pidin_p.add_argument("--json", action="store_true")
    pidin_p.set_defaults(func=cmd_pidin)

    trace_p = sub.add_parser("trace", help="analyse RTRACE probe output")
    trace_p.add_argument("files", nargs="+")
    trace_p.add_argument("--json", action="store_true")
    trace_p.add_argument("--html", help="also write an HTML report")
    trace_p.set_defaults(func=cmd_trace)

    report_p = sub.add_parser("report", help="build an HTML report from a trace")
    report_p.add_argument("--trace", required=True)
    report_p.add_argument("--pidin")
    report_p.add_argument("--buildfile")
    report_p.add_argument("--policy")
    report_p.add_argument("--sdp", help="SDP root for buildfile file checks")
    report_p.add_argument("--out", default="rtlens-report.html")
    report_p.add_argument("--json-out")
    report_p.add_argument("--gate", action="store_true", help="exit 1 on budget violations")
    report_p.set_defaults(func=cmd_report)

    gate_p = sub.add_parser("gate", help="fail CI when real-time budgets are exceeded")
    gate_p.add_argument("--trace", required=True, nargs="+")
    gate_p.add_argument("--pidin")
    gate_p.add_argument("--buildfile")
    gate_p.add_argument("--policy")
    gate_p.add_argument("--sdp", help="SDP root for buildfile file checks")
    gate_p.add_argument("--json", action="store_true")
    gate_p.set_defaults(func=cmd_gate)

    run_p = sub.add_parser("run", help="boot a QNX image under QEMU")
    run_p.add_argument("--image", required=True)
    run_p.add_argument("--arch", default="aarch64le", choices=["aarch64le", "x86_64"])
    run_p.add_argument("--serial")
    run_p.add_argument("--memory", type=int, default=1024)
    run_p.add_argument("--cpus", type=int, default=4)
    run_p.add_argument("--ssh-port", type=int)
    run_p.add_argument("--timeout", type=int, default=120)
    run_p.add_argument("--dry-run", action="store_true")
    run_p.add_argument("--script")
    run_p.add_argument("--trace-out")
    run_p.set_defaults(func=cmd_run)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (FileNotFoundError, ValueError) as exc:
        print(f"rtlens: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
