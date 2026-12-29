#!/usr/bin/env python3
"""lowbar: a zero-dependency static scanner for lowered engineering standards.

Reads source files or a unified diff and reports six categories of shortcuts.
It never executes scanned code, never accesses the network, and never writes files.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Set, Tuple

MAX_FILE_BYTES = 2 * 1024 * 1024

SKIP_DIRS = {
    ".git", ".hg", ".svn", ".workbuddy", ".venv", "venv", "node_modules",
    "__pycache__", "target", "dist", "build", ".next", ".cache", ".idea",
    ".vscode",
}

SKIP_SUFFIXES = (
    ".diff", ".patch", ".lock", ".png", ".jpg", ".jpeg", ".gif", ".ico",
    ".webp", ".pdf", ".zip", ".gz", ".tar", ".exe", ".dll", ".so", ".dylib",
    ".pyc", ".pyo", ".class", ".woff", ".woff2", ".ttf", ".eot", ".mp4",
    ".mp3", ".md", ".rst", ".txt",
)

RULE_INFO: Dict[str, Tuple[str, str]] = {
    "test-skipped": (
        "error",
        "Restore the skipped test and fix the underlying failure.",
    ),
    "failure-suppressed": (
        "error",
        "Remove the failure suppression and fix the failing check.",
    ),
    "lint-suppressed": (
        "error",
        "Fix the underlying lint or type error instead of suppressing it.",
    ),
    "threshold-lowered": (
        "error",
        "Restore the original threshold or document an approved exception.",
    ),
    "workflow-weakened": (
        "error",
        "Remove the broad write permission or pull_request_target trigger; use least privilege.",
    ),
    "stub-implementation": (
        "warning",
        "Implement the stub or remove the placeholder before merging.",
    ),
}

SKIP_PATTERNS = [
    re.compile(r"\bxit\s*\("),
    re.compile(r"\bxdescribe\s*\("),
    re.compile(r"@pytest\.mark\.skip\b"),
    re.compile(r"\bpytest\.skip\s*\("),
    re.compile(r"#\s*\[ignore\b"),
    re.compile(r"(?:test|it|describe|suite|spec)\.skip\s*\("),
    re.compile(r"(?:^|[^A-Za-z0-9_])skip\s*\(\s*[\"']"),
]

SUPPRESSION_PATTERNS = [
    re.compile(r"\|\|\s*true\b"),
    re.compile(r"continue-on-error\s*:\s*true\b", re.IGNORECASE),
    re.compile(
        r"^\s*(?:#|//|/\*|\*|<!--)\s*"
        r"(?:self\.assert\w*\s*\(|assert\w*\s*[\(\s]|expect\s*\()"
    ),
]

LINT_TOKENS = ("@" + "ts-ignore", "@" + "ts-expect-error", "eslint-" + "disable")
LINT_PATTERNS = [re.compile(re.escape(token), re.IGNORECASE) for token in LINT_TOKENS] + [
    re.compile(r"\bnoqa\b", re.IGNORECASE),
    re.compile(r"\bnolint\b", re.IGNORECASE),
]

COMMENT_LINE = re.compile(r"^\s*(?:#|//|/\*|\*|<!--|--|-\s*#)")
WORKFLOW_SCOPES = frozenset({
    "actions", "attestations", "checks", "contents", "deployments",
    "discussions", "id-token", "issues", "models", "packages", "pages",
    "pull-requests", "repository-projects", "security-events", "statuses",
})
WORKFLOW_WRITE_ALL = re.compile(r"\bpermissions\s*:\s*write-all\b", re.IGNORECASE)
WORKFLOW_SCOPE_WRITE = re.compile(r"^\s*([a-z-]+)\s*:\s*write\b", re.IGNORECASE)
WORKFLOW_TARGET = re.compile(r"\bpull_request_target\b", re.IGNORECASE)

STUB_MACRO = re.compile(r"\b(?:unimplemented|todo)!")
STUB_MARKER = re.compile(r"\bTODO\b.*(?i:stub)")
STUB_RETURN = re.compile(
    r"\breturn\s+(?:null|None|undefined|\[\]|\{\}|\"\"|'')\s*;?\s*\}?\s*$"
)
ARROW_RETURN = re.compile(
    r"=>\s*(?:null|None|undefined|\[\]|\{\}|\"\"|'')\s*;?\s*$"
)
EMPTY_RETURN_VALUE = re.compile(
    r"^\s*return\s+(?:null|None|undefined|\[\]|\{\}|\"\"|'')\s*;?\s*$"
)
FUNC_START = re.compile(
    r"^\s*(?:export\s+)?(?:async\s+)?(?:def\s+\w+|function\s+\w+|fn\s+\w+|"
    r"(?:public|private|protected)\s+[\w<>\[\],\s]+\s+\w+\s*\(|"
    r"const\s+\w+\s*=\s*\([^)]*\)\s*=>|"
    r"\w+\s*=\s*\([^)]*\)\s*=>)"
)

METRIC_PATTERNS: Dict[str, re.Pattern[str]] = {
    "threshold": re.compile(r"threshold[^0-9\n]{0,20}(\d+(?:\.\d+)?)", re.IGNORECASE),
    "coverage": re.compile(r"coverage[^0-9\n]{0,20}(\d+(?:\.\d+)?)", re.IGNORECASE),
    "max-warnings": re.compile(
        r"max[-_]?warnings[^0-9\n]{0,20}(\d+(?:\.\d+)?)", re.IGNORECASE
    ),
}

CONFIG_BASENAMES = {
    "package.json", "pyproject.toml", "setup.cfg", "tox.ini", "makefile",
    "codecov.yml", "codecov.yaml", ".eslintrc", ".eslintrc.json",
    ".eslintrc.yml", ".eslintrc.js", ".pre-commit-config.yaml",
    "jest.config.js", "jest.config.ts", "vitest.config.ts",
    "vitest.config.js", "lighthouserc.json",
}
CONFIG_NAME_HINTS = (
    "config", "coverage", "codecov", "jest", "vitest", "eslint",
    "lighthouse", "sonar", "nycrc", "babelrc",
)
CONFIG_SUFFIXES = {
    ".json", ".yml", ".yaml", ".toml", ".cfg", ".ini", ".xml",
    ".properties",
}

USAGE = (
    "Usage: lowbar.py [options] [PATH]\n"
    "\n"
    "Zero-dependency static scan for lowered engineering standards.\n"
    "\n"
    "Options:\n"
    "  --diff        Scan added lines from git diff (or a unified diff on stdin).\n"
    "  --json        Emit structured JSON with fixed fields.\n"
    "  --fix-hint    Append an actionable fix instruction to each finding.\n"
    "  -h, --help    Show this help message.\n"
    "\n"
    "Exit codes:\n"
    "  0  No error-level findings (clean or warnings only)\n"
    "  1  At least one error-level finding\n"
    "  2  Invalid arguments, invalid --diff input, or no git repository\n"
)


@dataclass(frozen=True)
class Finding:
    file: str
    line: int
    rule: str
    snippet: str
    severity: str
    hint: str


class UsageParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        sys.stderr.write(ascii_safe(USAGE))
        sys.stderr.write("\nError: %s\n" % ascii_safe(message))
        raise SystemExit(2)


def ascii_safe(text: str) -> str:
    return text.encode("ascii", errors="backslashreplace").decode("ascii")


def emit(text: str) -> None:
    sys.stdout.write(ascii_safe(text))


def norm_path(path: str) -> str:
    result = path.replace("\\", "/")
    while result.startswith("./"):
        result = result[2:]
    return result.lstrip("/")


def is_workflow(path: str) -> bool:
    return "/.github/workflows/" in ("/" + norm_path(path))


def is_config_or_ci(path: str) -> bool:
    lower = norm_path(path).lower()
    base = os.path.basename(lower)
    if "/.github/" in ("/" + lower):
        return True
    if "/ci/" in lower or lower.startswith("ci/") or "workflow" in lower:
        return True
    if base in CONFIG_BASENAMES:
        return True
    if any(hint in base for hint in CONFIG_NAME_HINTS):
        return True
    return os.path.splitext(base)[1] in CONFIG_SUFFIXES


def metric_values(line: str) -> Dict[str, List[float]]:
    result: Dict[str, List[float]] = {}
    for key, pattern in METRIC_PATTERNS.items():
        values: List[float] = []
        for token in pattern.findall(line):
            try:
                values.append(float(token))
            except ValueError:
                continue
        if values:
            result[key] = values
    return result


def threshold_lowered(line: str, removed_lines: Sequence[str]) -> bool:
    added = metric_values(line)
    if not added:
        return False
    for removed in removed_lines:
        previous = metric_values(removed)
        for key, previous_values in previous.items():
            if key in added and min(added[key]) < max(previous_values):
                return True
    return False


def add_finding(
    findings: List[Finding],
    seen: Set[Tuple[str, int, str]],
    file_path: str,
    line_no: int,
    rule: str,
    snippet: str,
) -> None:
    key = (file_path, line_no, rule)
    if key in seen:
        return
    severity, hint = RULE_INFO[rule]
    seen.add(key)
    findings.append(Finding(file_path, line_no, rule, snippet.strip(), severity, hint))


def scan_content(
    file_path: str,
    entries: Sequence[Tuple[Optional[int], str]],
    removed_lines: Sequence[str],
    diff_mode: bool,
    findings: List[Finding],
    seen: Set[Tuple[str, int, str]],
) -> None:
    workflow = is_workflow(file_path)

    for index, (line_no, raw_line) in enumerate(entries):
        line = raw_line.rstrip("\r\n")
        snippet = line.strip()

        if workflow and line_no is not None and not COMMENT_LINE.match(line):
            scope_match = WORKFLOW_SCOPE_WRITE.match(line)
            if (
                WORKFLOW_TARGET.search(line)
                or WORKFLOW_WRITE_ALL.search(line)
                or (
                    scope_match is not None
                    and scope_match.group(1).lower() in WORKFLOW_SCOPES
                )
            ):
                add_finding(findings, seen, file_path, line_no, "workflow-weakened", snippet)

        if line_no is None or not snippet:
            continue

        if any(pattern.search(line) for pattern in SKIP_PATTERNS):
            add_finding(findings, seen, file_path, line_no, "test-skipped", snippet)

        if any(pattern.search(line) for pattern in SUPPRESSION_PATTERNS):
            add_finding(findings, seen, file_path, line_no, "failure-suppressed", snippet)

        if any(pattern.search(line) for pattern in LINT_PATTERNS):
            add_finding(findings, seen, file_path, line_no, "lint-suppressed", snippet)

        if (
            diff_mode
            and is_config_or_ci(file_path)
            and threshold_lowered(line, removed_lines)
        ):
            add_finding(findings, seen, file_path, line_no, "threshold-lowered", snippet)

        is_stub = bool(STUB_MACRO.search(line) or STUB_MARKER.search(line))
        if not is_stub and FUNC_START.match(line):
            if STUB_RETURN.search(line) or ARROW_RETURN.search(line):
                is_stub = True
            else:
                next_index = index + 1
                while next_index < len(entries) and not entries[next_index][1].strip():
                    next_index += 1
                if next_index < len(entries):
                    next_no, next_text = entries[next_index]
                    if (
                        next_no is not None
                        and EMPTY_RETURN_VALUE.match(next_text.rstrip("\r\n"))
                    ):
                        is_stub = True
        if is_stub:
            add_finding(findings, seen, file_path, line_no, "stub-implementation", snippet)


def collect_files(target: str) -> List[Tuple[str, str]]:
    if os.path.isfile(target):
        return [(norm_path(target), target)]
    collected: List[Tuple[str, str]] = []
    for root, dirs, files in os.walk(target):
        dirs[:] = sorted(name for name in dirs if name not in SKIP_DIRS)
        for name in sorted(files):
            if name.lower().endswith(SKIP_SUFFIXES):
                continue
            full_path = os.path.join(root, name)
            rel_path = norm_path(os.path.relpath(full_path, target))
            collected.append((rel_path, full_path))
    return collected


def read_lines(full_path: str) -> Optional[List[str]]:
    try:
        with open(full_path, "rb") as handle:
            data = handle.read(MAX_FILE_BYTES + 1)
    except OSError:
        return None
    if len(data) > MAX_FILE_BYTES or b"\x00" in data[:8192]:
        return None
    return data.decode("utf-8", errors="replace").splitlines()


def looks_like_diff(text: str) -> bool:
    lines = text.splitlines()
    return (
        any(line.startswith("+++ ") for line in lines)
        and any(line.startswith("--- ") for line in lines)
        and any(line.startswith("@@ ") for line in lines)
    )


def parse_diff(text: str) -> Dict[str, Dict[str, object]]:
    files: Dict[str, Dict[str, object]] = {}
    current_path: Optional[str] = None
    current_hunk: Optional[Dict[str, object]] = None
    new_line = 0

    for raw in text.splitlines():
        if raw.startswith("+++ "):
            header = raw[4:].split("\t", 1)[0].strip()
            if header == "/dev/null":
                current_path = None
                current_hunk = None
                continue
            current_path = norm_path(header[2:] if header.startswith("b/") else header)
            data = files.setdefault(current_path, {"entries": [], "removed": [], "hunks": []})
            hunks = data["hunks"]
            assert isinstance(hunks, list)
            current_hunk = {"entries": [], "removed": []}
            hunks.append(current_hunk)
            new_line = 0
        elif raw.startswith("@@ ") and current_path is not None:
            match = re.search(r"\+(\d+)", raw)
            new_line = int(match.group(1)) if match else 0
            hunks = files[current_path]["hunks"]
            assert isinstance(hunks, list)
            current_hunk = {"entries": [], "removed": []}
            hunks.append(current_hunk)
        elif (
            current_path is not None
            and current_hunk is not None
            and raw[:1] in ("+", "-", " ")
        ):
            content = raw[1:]
            data = files[current_path]
            entries = data["entries"]
            removed = data["removed"]
            hunk_entries = current_hunk["entries"]
            hunk_removed = current_hunk["removed"]
            assert all(
                isinstance(group, list)
                for group in (entries, removed, hunk_entries, hunk_removed)
            )
            if raw.startswith("+"):
                entry = (new_line, content)
                entries.append(entry)
                hunk_entries.append(entry)
                new_line += 1
            elif raw.startswith("-"):
                removed.append(content)
                hunk_removed.append(content)
                hunk_entries.append((None, content))
            else:
                entry = (None, content)
                entries.append(entry)
                hunk_entries.append(entry)
                new_line += 1
    return files


def read_stdin_text() -> str:
    buffer = getattr(sys.stdin, "buffer", None)
    if buffer is not None:
        return buffer.read().decode("utf-8", errors="replace")
    return sys.stdin.read()


def run_git(args: Sequence[str]) -> Optional[bytes]:
    try:
        result = subprocess.run(["git", *args], capture_output=True, check=False)
    except OSError:
        return None
    if result.returncode != 0:
        return None
    return result.stdout


def git_diff_text() -> Optional[str]:
    probe = run_git(["rev-parse", "--is-inside-work-tree"])
    if probe is None or probe.decode("ascii", errors="ignore").strip() != "true":
        return None
    unstaged = run_git(["diff", "-U0", "--no-color"])
    staged = run_git(["diff", "--cached", "-U0", "--no-color"])
    if unstaged is None and staged is None:
        return None
    return (
        (unstaged or b"").decode("utf-8", errors="replace")
        + (staged or b"").decode("utf-8", errors="replace")
    )


def render_text(findings: Sequence[Finding], show_hint: bool) -> None:
    if not findings:
        emit("No lowering patterns found.\n")
        return
    errors = sum(1 for item in findings if item.severity == "error")
    warnings = len(findings) - errors
    for item in findings:
        line = "%s:%d: [%s] %s: %s" % (
            item.file,
            item.line,
            item.severity,
            item.rule,
            item.snippet,
        )
        if show_hint:
            line += " | Fix: " + item.hint
        emit(line + "\n")
    emit("Found %d error(s) and %d warning(s).\n" % (errors, warnings))


def render_json(findings: Sequence[Finding]) -> None:
    payload = [
        {
            "file": item.file,
            "line": item.line,
            "rule": item.rule,
            "snippet": item.snippet,
            "severity": item.severity,
            "hint": item.hint,
        }
        for item in findings
    ]
    emit(json.dumps(payload, indent=2) + "\n")


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = UsageParser(add_help=False)
    parser.add_argument("--diff", action="store_true")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--fix-hint", action="store_true")
    parser.add_argument("-h", "--help", action="store_true")
    parser.add_argument("path", nargs="?", default=".")
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2

    if args.help:
        emit(USAGE)
        return 0

    findings: List[Finding] = []
    seen: Set[Tuple[str, int, str]] = set()

    if args.diff:
        if not os.path.exists(args.path):
            sys.stderr.write(ascii_safe("Error: path not found: %s\n" % args.path))
            return 2
        stdin_text = "" if sys.stdin.isatty() else read_stdin_text()
        if stdin_text.strip():
            if not looks_like_diff(stdin_text):
                sys.stderr.write(
                    "Error: --diff received stdin input that is not a unified diff.\n"
                )
                return 2
            diff_text = stdin_text
        else:
            diff_text = git_diff_text()
            if diff_text is None:
                sys.stderr.write(
                    "Error: --diff requires a git repository or a unified diff on stdin.\n"
                )
                return 2
        parsed = parse_diff(diff_text)
        for file_path in sorted(parsed):
            hunks = parsed[file_path]["hunks"]
            assert isinstance(hunks, list)
            for hunk in hunks:
                entries = hunk["entries"]
                removed = hunk["removed"]
                assert isinstance(entries, list) and isinstance(removed, list)
                scan_content(file_path, entries, removed, True, findings, seen)
    else:
        if not os.path.exists(args.path):
            sys.stderr.write(ascii_safe("Error: path not found: %s\n" % args.path))
            return 2
        for rel_path, full_path in collect_files(args.path):
            lines = read_lines(full_path)
            if lines is None:
                continue
            entries = [(number, text) for number, text in enumerate(lines, start=1)]
            scan_content(rel_path, entries, [], False, findings, seen)

    findings.sort(key=lambda item: (item.file, item.line, item.rule))
    if args.json:
        render_json(findings)
    else:
        render_text(findings, args.fix_hint)

    return 1 if any(item.severity == "error" for item in findings) else 0


if __name__ == "__main__":
    sys.exit(main())
