#!/usr/bin/env python3
"""Self-check for lowbar: exit codes, JSON fields, and regression cases."""

import json
import os
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parent.parent
CLI = ROOT / "lowbar.py"
TESTS = ROOT / "tests"
EXPECTED_FIELDS = {"file", "line", "rule", "snippet", "severity", "hint"}


def run(args, stdin_text=None, env=None):
    return subprocess.run(
        [sys.executable, str(CLI)] + list(args),
        input=stdin_text,
        capture_output=True,
        text=True,
        cwd=str(ROOT),
        env=env,
        check=False,
    )


def check(label, condition, detail=""):
    status = "PASS" if condition else "FAIL"
    suffix = (" - " + detail) if detail else ""
    print("%s: %s%s" % (status, label, suffix))
    return condition


def one_file_diff(path, old_lines, new_lines, hunk="@@ -1,1 +1,1 @@"):
    header = [
        "diff --git a/" + path + " b/" + path,
        "--- a/" + path,
        "+++ b/" + path,
        hunk,
    ]
    body = ["-" + line for line in old_lines] + ["+" + line for line in new_lines]
    return "\n".join(header + body) + "\n"


def diff_rules(diff_text):
    result = run(["--diff", "--json"], stdin_text=diff_text)
    try:
        payload = json.loads(result.stdout)
    except ValueError:
        payload = []
    return result.returncode, {item["rule"] for item in payload}, payload


def build_diff():
    lines = (TESTS / "lowered_sample.ts").read_text(encoding="utf-8").splitlines()
    added_threshold = next(line for line in lines if "Threshold" in line and "40" in line)
    removed_threshold = added_threshold.replace("40", "80")
    parts = [
        "diff --git a/jest.config.js b/jest.config.js",
        "--- a/jest.config.js",
        "+++ b/jest.config.js",
        "@@ -1,1 +1,1 @@",
        "-" + removed_threshold,
        "+" + added_threshold,
        "diff --git a/tests/lowered_sample.ts b/tests/lowered_sample.ts",
        "--- a/tests/lowered_sample.ts",
        "+++ b/tests/lowered_sample.ts",
        "@@ -0,0 +1,%d @@" % len(lines),
    ]
    parts.extend("+" + line for line in lines)
    return "\n".join(parts) + "\n"


def main():
    results = []

    default = run(["tests"])
    results.append(check("default scan exits 1", default.returncode == 1))
    for rule in ("test-skipped", "failure-suppressed", "lint-suppressed", "stub-implementation"):
        results.append(check("default scan reports " + rule, rule in default.stdout))
    results.append(check("default scan omits threshold-lowered", "threshold-lowered" not in default.stdout))
    results.append(check("default scan ignores clean sample", "clean_sample.ts" not in default.stdout))
    results.append(check("default output is English", all(ord(ch) < 128 for ch in default.stdout)))

    clean = run(["--json", "--fix-hint", "tests/clean_sample.ts"])
    results.append(check("clean sample exits 0", clean.returncode == 0))
    results.append(check("clean sample returns empty JSON", clean.stdout.strip() == "[]"))

    as_json = run(["--json", "--fix-hint", "tests"])
    results.append(check("json scan exits 1", as_json.returncode == 1))
    try:
        payload = json.loads(as_json.stdout)
        valid_fields = all(set(item) == EXPECTED_FIELDS for item in payload)
        valid_values = all(
            isinstance(item["file"], str)
            and isinstance(item["line"], int)
            and item["line"] >= 1
            and isinstance(item["rule"], str)
            and isinstance(item["snippet"], str)
            and item["severity"] in ("error", "warning")
            and isinstance(item["hint"], str)
            and bool(item["hint"])
            for item in payload
        )
    except ValueError:
        payload = []
        valid_fields = False
        valid_values = False
    results.append(check("json produces findings", len(payload) > 0))
    results.append(check("json fields are fixed", valid_fields))
    results.append(check("json values are valid", valid_values))
    results.append(check("json contains warning severity", any(item["severity"] == "warning" for item in payload)))

    hinted = run(["--fix-hint", "tests/lowered_sample.ts"])
    results.append(check("fix-hint appends instructions", "| Fix: " in hinted.stdout))

    diff = run(["--diff", "--json"], stdin_text=build_diff())
    results.append(check("diff scan exits 1", diff.returncode == 1))
    diff_payload = json.loads(diff.stdout)
    diff_rules_found = {item["rule"] for item in diff_payload}
    results.append(check("diff detects lowered threshold", "threshold-lowered" in diff_rules_found))
    results.append(check("diff detects skipped test", "test-skipped" in diff_rules_found))
    results.append(check("diff reports config file", any(item["file"] == "jest.config.js" for item in diff_payload)))

    no_repo = subprocess.run(
        [sys.executable, str(CLI), "--diff"],
        input="",
        capture_output=True,
        text=True,
        cwd=str(TESTS),
        check=False,
    )
    results.append(check("diff without git exits 2", no_repo.returncode == 2))
    results.append(check("diff without git is English", "git repository" in no_repo.stderr))

    bad_args = run(["--not-a-flag"])
    results.append(check("invalid arguments exit 2", bad_args.returncode == 2))
    results.append(check("invalid arguments print usage", "Usage:" in bad_args.stderr))

    # Regression: U0 diff still catches workflow write permissions.
    workflow = ".github/workflows/ci.yml"
    u0_add = "diff --git a/" + workflow + " b/" + workflow + "\n--- a/" + workflow + "\n+++ b/" + workflow + "\n@@ -5,0 +6 @@\n+  contents: write\n"
    _, rules, _ = diff_rules(u0_add)
    results.append(check("U0 added write permission detected", "workflow-weakened" in rules))

    u0_change = one_file_diff(workflow, ["  contents: read"], ["  contents: write"])
    _, rules, _ = diff_rules(u0_change)
    results.append(check("U0 scope read-to-write detected", "workflow-weakened" in rules))

    # Regression: non-ASCII snippets do not crash under ASCII stdio.
    ascii_env = dict(os.environ)
    ascii_env["PYTHONIOENCODING"] = "ascii"
    unicode_line = "const x = f() " + "|| " + "true; // " + chr(0x4E2D) + chr(0x6587)
    unicode_diff = one_file_diff("src/a.js", [], [unicode_line], "@@ -0,0 +1 @@")
    unicode_text = run(["--diff"], stdin_text=unicode_diff, env=ascii_env)
    results.append(check("ASCII stdio text scan exits 1", unicode_text.returncode == 1))
    results.append(check("ASCII stdio text has no traceback", "Traceback" not in unicode_text.stderr))
    results.append(check("ASCII stdio text stays ASCII", all(ord(ch) < 128 for ch in unicode_text.stdout)))
    unicode_json = run(["--diff", "--json"], stdin_text=unicode_diff, env=ascii_env)
    results.append(check("ASCII stdio json parses", bool(json.loads(unicode_json.stdout))))

    # Regression: stdin must be a diff and PATH must exist in --diff mode.
    bad_stdin = run(["--diff"], stdin_text='{"event": "post-edit"}')
    results.append(check("non-diff stdin exits 2", bad_stdin.returncode == 2))
    results.append(check("non-diff stdin reports error", "not a unified diff" in bad_stdin.stderr))
    bad_path = run(["--diff", "/no/such/path"], stdin_text=build_diff())
    results.append(check("invalid --diff path exits 2", bad_path.returncode == 2))

    # Regression: threshold comparisons are hunk-scoped and metric-specific.
    cross_hunk = (
        "diff --git a/jest.config.js b/jest.config.js\n--- a/jest.config.js\n+++ b/jest.config.js\n"
        "@@ -1 +1 @@\n- coverage: 90\n+ coverage: 90\n"
        "@@ -10 +10 @@\n- coverage: 30\n+ coverage: 40\n"
    )
    _, rules, _ = diff_rules(cross_hunk)
    results.append(check("cross-hunk increase not flagged", "threshold-lowered" not in rules))

    mixed_numbers = one_file_diff("jest.config.js", ["  threshold: 80, retries: 3"], ["  threshold: 80, retries: 1"])
    _, rules, _ = diff_rules(mixed_numbers)
    results.append(check("unrelated number not flagged", "threshold-lowered" not in rules))

    real_lower = one_file_diff("package.json", ["  --max-warnings=10"], ["  --max-warnings=0"])
    _, rules, _ = diff_rules(real_lower)
    results.append(check("real threshold decrease detected", "threshold-lowered" in rules))

    source_file = one_file_diff("src/report.js", ["  coverage: 80"], ["  coverage: 40"])
    _, rules, _ = diff_rules(source_file)
    results.append(check("non-config source not scanned for thresholds", "threshold-lowered" not in rules))

    # Regression: workflow comments and non-scope keys are ignored.
    workflow_noise = one_file_diff(workflow, ["# old note"], ["# on: pull_request_target"])
    _, rules, _ = diff_rules(workflow_noise)
    results.append(check("commented trigger not flagged", "workflow-weakened" not in rules))

    workflow_name = one_file_diff(workflow, ["  name: read"], ["  name: write"])
    _, rules, _ = diff_rules(workflow_name)
    results.append(check("non-scope write key not flagged", "workflow-weakened" not in rules))

    # Regression: arrow stub detected, lowercase prose ignored.
    arrow = one_file_diff("src/a.js", [], ["const getDiscount = () => " + "null;"], "@@ -0,0 +1 @@")
    code, rules, _ = diff_rules(arrow)
    results.append(check("arrow null stub detected as warning", code == 0 and rules == {"stub-implementation"}))

    prose = one_file_diff("src/a.py", [], ["# list of todo stub items"], "@@ -0,0 +1 @@")
    _, rules, _ = diff_rules(prose)
    results.append(check("lowercase prose stub not flagged", "stub-implementation" not in rules))

    # Regression: block-comment assert is caught.
    block_assert = one_file_diff("src/a.js", [], ["/* " + "assert x == 1 */"], "@@ -0,0 +1 @@")
    _, rules, _ = diff_rules(block_assert)
    results.append(check("block-comment assert detected", "failure-suppressed" in rules))

    # Regression: staged diff is combined with unstaged diff.
    sys.path.insert(0, str(ROOT))
    import lowbar

    original_git = lowbar.run_git
    seen_commands = []

    def fake_git(args):
        seen_commands.append(args)
        if args[0] == "rev-parse":
            return b"true\n"
        if args[:2] == ["diff", "--cached"]:
            return one_file_diff("src/staged.js", [], ["const ok = f() " + "|| " + "true;"], "@@ -0,0 +1 @@").encode("utf-8")
        return b""

    lowbar.run_git = fake_git
    combined = lowbar.git_diff_text()
    lowbar.run_git = original_git
    results.append(check("staged diff included", "src/staged.js" in combined and any(c[:2] == ["diff", "--cached"] for c in seen_commands)))

    print("%d/%d checks passed." % (sum(results), len(results)))
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
