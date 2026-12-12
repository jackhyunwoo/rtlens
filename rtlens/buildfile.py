"""Parser and static validator for ``mkifs`` buildfiles (QNX 8.0).

A buildfile is the recipe ``mkifs`` uses to assemble an OS image (IFS).  Mistakes
that a compiler would catch in C are silent here: a missing ``.bootstrap`` line,
a link without a target, or a duplicate virtual path only shows up as a board
that does not boot.  ``rtlens`` catches them on the host in milliseconds.

Grammar implemented (documented subset of mkifs):
  * ``#`` starts a comment
  * ``[attr=value ...]`` sets attributes for the following entries (sticky)
  * ``dest=src`` adds a file, ``dest`` alone adds a file from the search path
  * ``[type=link] link=target`` creates a symbolic link
  * ``[+script] .script = { ... }`` embeds a boot script
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional

# Attributes documented for mkifs 8.0 (plus the boolean '+' forms).
KNOWN_ATTRIBUTES = {
    "abort",
    "align",
    "compress",
    "data",
    "ditto",
    "gid",
    "image",
    "inode",
    "maxsize",
    "perms",
    "raw",
    "search",
    "sort",
    "type",
    "uid",
    "virtual",
    "+script",
    "+raw",
    "+compress",
    "+offset",
    "fstype",
    "mount",
    "noexec",
}

SEVERITY_ORDER = {"error": 0, "warning": 1, "info": 2}


@dataclass
class Finding:
    """One lint result tied to a line in the buildfile.

    Findings that carry enough evidence to name a cause also fill in the three
    diagnostic stages, so the text output and the HTML report can show
    ``Detected -> Candidate Cause -> Investigate First`` instead of a bare error.
    """

    code: str
    severity: str
    line: int
    message: str
    hint: str = ""
    detected: str = ""
    candidate_cause: str = ""
    investigate_first: str = ""

    @property
    def diagnosis(self) -> Optional[Dict[str, str]]:
        if not (self.detected or self.candidate_cause or self.investigate_first):
            return None
        return {
            "detected": self.detected,
            "candidate_cause": self.candidate_cause,
            "investigate_first": self.investigate_first,
        }

    def to_dict(self) -> Dict[str, object]:
        data: Dict[str, object] = {
            "code": self.code,
            "severity": self.severity,
            "line": self.line,
            "message": self.message,
            "hint": self.hint,
        }
        diagnosis = self.diagnosis
        if diagnosis:
            data["diagnosis"] = diagnosis
        return data


@dataclass
class Entry:
    dest: str
    src: Optional[str]
    attrs: Dict[str, str]
    line: int
    script: Optional[str] = None

    @property
    def kind(self) -> str:
        if self.dest == ".bootstrap":
            return "bootstrap"
        if self.dest == ".script":
            return "script"
        if self.attrs.get("type") == "link":
            return "link"
        return "file"

    @property
    def virtual(self) -> str:
        return self.attrs.get("virtual", self.dest)


@dataclass
class Buildfile:
    path: str
    entries: List[Entry] = field(default_factory=list)
    findings: List[Finding] = field(default_factory=list)
    search: List[str] = field(default_factory=list)

    def errors(self) -> List[Finding]:
        return [f for f in self.findings if f.severity == "error"]

    def sorted_findings(self) -> List[Finding]:
        return sorted(
            self.findings, key=lambda f: (SEVERITY_ORDER.get(f.severity, 9), f.line)
        )


def _split_attributes(body: str) -> List[str]:
    """Split ``[a=1 b="two words"]`` on whitespace outside quotes."""
    tokens: List[str] = []
    buf: List[str] = []
    quote: Optional[str] = None
    for ch in body:
        if quote:
            buf.append(ch)
            if ch == quote:
                quote = None
            continue
        if ch in "\"'":
            quote = ch
            buf.append(ch)
        elif ch.isspace():
            if buf:
                tokens.append("".join(buf))
                buf = []
        else:
            buf.append(ch)
    if buf:
        tokens.append("".join(buf))
    return tokens


def _unquote(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def _parse_attrs(body: str, line_no: int, findings: List[Finding]) -> Dict[str, str]:
    attrs: Dict[str, str] = {}
    for token in _split_attributes(body):
        if "=" in token:
            key, _, value = token.partition("=")
            key = key.strip()
            value = _unquote(value.strip())
        else:
            key, value = token.strip(), ""
        if not key:
            findings.append(
                Finding(
                    "QNX-BF010",
                    "error",
                    line_no,
                    "empty attribute name in attribute block",
                    "Remove the stray token or add a name, e.g. [perms=0755].",
                )
            )
            continue
        if key in attrs:
            findings.append(
                Finding(
                    "QNX-BF011",
                    "warning",
                    line_no,
                    f"attribute '{key}' is set twice; the last value wins",
                    "Keep one value per attribute so mkifs behaviour is obvious.",
                )
            )
        attrs[key] = value
    return attrs


def parse_buildfile(text: str, path: str = "<memory>") -> Buildfile:
    """Parse buildfile ``text`` into entries, collecting syntax findings."""
    bf = Buildfile(path=path)
    current_attrs: Dict[str, str] = {}
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        raw = lines[i]
        line_no = i + 1
        stripped = raw.strip()
        i += 1
        if not stripped or stripped.startswith("#"):
            continue

        if stripped.startswith("[") and "]" not in stripped:
            # Attribute blocks may wrap, but an unterminated one is a real error.
            bf.findings.append(
                Finding(
                    "QNX-BF001",
                    "error",
                    line_no,
                    "unterminated attribute block (missing ']')",
                    "Close the block on the same line, e.g. [perms=0755].",
                )
            )
            continue

        if stripped.startswith("["):
            end = stripped.index("]")
            body = stripped[1:end]
            parsed = _parse_attrs(body, line_no, bf.findings)
            # mkifs semantics: a new attribute list replaces the previous one for
            # subsequent entries.  'search' is the documented exception (it
            # accumulates), and '[]' resets the set.
            previous_search = current_attrs.get("search")
            current_attrs = dict(parsed)
            if "search" in parsed and previous_search:
                current_attrs["search"] = previous_search + ":" + parsed["search"]
                bf.search.append(parsed["search"])
            elif "search" in parsed:
                bf.search.append(parsed["search"])
            for key in parsed:
                if key not in KNOWN_ATTRIBUTES:
                    bf.findings.append(
                        Finding(
                            "QNX-BF020",
                            "warning",
                            line_no,
                            f"unknown mkifs attribute '{key}'",
                            "Check the mkifs attribute list for QNX 8.0; mkifs may "
                            "ignore misspelled attributes without failing.",
                        )
                    )
            remainder = stripped[end + 1 :].strip()
            if not remainder:
                continue
            stripped = remainder

        # Entry: dest[=src]
        dest, src = stripped, None
        if "=" in stripped:
            dest_part, _, src_part = stripped.partition("=")
            dest, src = dest_part.strip(), src_part.strip()

        script: Optional[str] = None
        if src in ("{", None) and stripped.rstrip().endswith("{"):
            body_lines: List[str] = []
            depth = 1
            while i < len(lines) and depth > 0:
                nxt = lines[i]
                i += 1
                depth += nxt.count("{") - nxt.count("}")
                if depth <= 0:
                    break
                body_lines.append(nxt)
            script = "\n".join(body_lines)
            src = None

        if not dest:
            bf.findings.append(
                Finding(
                    "QNX-BF012",
                    "error",
                    line_no,
                    "entry has no destination path",
                    "Use dest=src, e.g. /bin/app=$(QNX_TARGET)/aarch64le/bin/app.",
                )
            )
            continue

        bf.entries.append(
            Entry(dest=dest, src=src, attrs=dict(current_attrs), line=line_no, script=script)
        )

    bf.findings.extend(lint_buildfile(bf, check_files=False))
    return bf


def _looks_like_binary(token: str) -> bool:
    return not token.startswith("-") and "=" not in token and not token.startswith("$")


def lint_buildfile(bf: Buildfile, check_files: bool = False, sdp_root: Optional[str] = None) -> List[Finding]:
    """Structural rules that mkifs does not check before boot fails."""
    findings: List[Finding] = []

    bootstraps = [e for e in bf.entries if e.kind == "bootstrap"]
    scripts = [e for e in bf.entries if e.kind == "script"]

    if not bootstraps:
        findings.append(
            Finding(
                "QNX-BF100",
                "error",
                0,
                "no .bootstrap entry: the image cannot boot",
                "Add a .bootstrap entry listing startup-* followed by procnto.",
            )
        )
    for boot in bootstraps:
        body = boot.src if boot.src and boot.src != "{" else (boot.script or "")
        tokens = body.split()
        if not tokens:
            findings.append(
                Finding(
                    "QNX-BF101",
                    "error",
                    boot.line,
                    ".bootstrap entry is empty",
                    "The bootstrap needs a startup program and the kernel (procnto).",
                )
            )
            continue
        if "procnto" not in tokens and not any(t.startswith("procnto") for t in tokens):
            findings.append(
                Finding(
                    "QNX-BF102",
                    "error",
                    boot.line,
                    ".bootstrap does not name the procnto kernel",
                    "Append procnto-smp-instr (QNX 8.0 aarch64le) to the bootstrap line.",
                )
            )
        if not tokens[0].startswith("startup-"):
            findings.append(
                Finding(
                    "QNX-BF103",
                    "error",
                    boot.line,
                    "first bootstrap program is not a startup-* binary",
                    "startup-* must run first; it sets up the syspage for procnto.",
                )
            )
        if tokens[0].startswith("startup-") and "procnto" in tokens and tokens.index("procnto") < tokens.index(tokens[0]):
            findings.append(
                Finding(
                    "QNX-BF104",
                    "error",
                    boot.line,
                    "procnto appears before startup-*",
                    "Order must be: startup-<board> ... procnto-<variant>.",
                )
            )

    seen_virtual: Dict[str, Entry] = {}
    for entry in bf.entries:
        if entry.kind in ("bootstrap", "script"):
            continue
        vpath = entry.virtual
        if vpath in seen_virtual:
            findings.append(
                Finding(
                    "QNX-BF110",
                    "error",
                    entry.line,
                    f"duplicate virtual path '{vpath}' (first defined on line "
                    f"{seen_virtual[vpath].line})",
                    "Two entries cannot own the same path in the image; merge or rename.",
                )
            )
        else:
            seen_virtual[vpath] = entry

        if entry.kind == "link":
            if not entry.src:
                findings.append(
                    Finding(
                        "QNX-BF112",
                        "error",
                        entry.line,
                        "symbolic link has no target",
                        "Write link=/path/to/target, e.g. libc.so=libc.so.6.",
                    )
                )

        perms = entry.attrs.get("perms")
        if perms is not None and not re.fullmatch(r"0?[0-7]{1,4}", perms, re.IGNORECASE) and not re.fullmatch(r"0x[0-9a-f]{1,4}", perms, re.IGNORECASE):
            findings.append(
                Finding(
                    "QNX-BF113",
                    "error",
                    entry.line,
                    f"perms='{perms}' is not an octal mode",
                    "Use an octal mode such as perms=0755.",
                )
            )

        for key in ("uid", "gid"):
            value = entry.attrs.get(key)
            if value is None:
                continue
            if not value.isdigit():
                findings.append(
                    Finding(
                        "QNX-BF114",
                        "warning",
                        entry.line,
                        f"{key}='{value}' is not numeric",
                        "Numeric ids avoid host passwd lookups during the build.",
                    )
                )
            elif int(value) > 65535:
                findings.append(
                    Finding(
                        "QNX-BF115",
                        "warning",
                        entry.line,
                        f"{key}={value} is outside the 16-bit id range",
                        "QNX stores uid/gid as 16-bit values in the image.",
                    )
                )

        if entry.attrs.get("data") and entry.attrs.get("type") == "link":
            findings.append(
                Finding(
                    "QNX-BF116",
                    "warning",
                    entry.line,
                    "both data= and type=link are set",
                    "A link has no contents to copy or inflate; drop data=.",
                )
            )

    for script in scripts:
        if "+script" not in script.attrs:
            findings.append(
                Finding(
                    "QNX-BF120",
                    "warning",
                    script.line,
                    ".script entry is not marked [+script]",
                    "mkifs only treats the block as a boot script with [+script].",
                )
            )
        if script.script is None:
            findings.append(
                Finding(
                    "QNX-BF121",
                    "error",
                    script.line,
                    "script entry has no { ... } body",
                    "Wrap script commands in braces: .script = { ... }.",
                )
            )

    if check_files:
        findings.extend(_check_files(bf, sdp_root))

    return findings


def _check_files(bf: Buildfile, sdp_root: Optional[str]) -> List[Finding]:
    findings: List[Finding] = []
    root = Path(sdp_root).expanduser() if sdp_root else None
    for entry in bf.entries:
        if entry.kind == "link" or not entry.src:
            continue
        src = entry.src.split()[0]
        if src.startswith("$") or src.startswith("/"):
            candidate = Path(src)
            if not candidate.exists():
                findings.append(
                    Finding(
                        "QNX-BF130",
                        "warning",
                        entry.line,
                        f"source '{src}' does not exist on this host",
                        "Check the absolute path or pass --sdp so $(QNX_TARGET) can be resolved.",
                    )
                )
            continue
        if root and not (root / src).exists():
            findings.append(
                Finding(
                    "QNX-BF131",
                    "info",
                    entry.line,
                    f"source '{src}' not found under the SDP root",
                    "It may be resolved from [search=] directories; verify with mkifs -v.",
                )
            )
    return findings


def check_file_references(bf: Buildfile, sdp_root: Optional[str] = None) -> List[Finding]:
    """Public wrapper so the CLI can add file checks without re-linting."""
    return _check_files(bf, sdp_root)


def parse_file(
    path: str, check_files: bool = False, sdp_root: Optional[str] = None
) -> Buildfile:
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    bf = parse_buildfile(text, path)
    if check_files:
        bf.findings.extend(_check_files(bf, sdp_root))
    return bf
