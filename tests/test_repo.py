"""Repo-wide limits that CI enforces."""

import subprocess

from harness.core import REPO_ROOT

MAX_LINES = 500  # split a code file before it grows past this


def test_code_files_stay_under_max_lines():
    files = subprocess.run(
        ["git", "ls-files", "*.py", "*.go", "*.sh"], cwd=REPO_ROOT, capture_output=True, text=True, check=True
    ).stdout.split()
    too_long = {f: n for f in files if (n := len((REPO_ROOT / f).read_text().splitlines())) > MAX_LINES}
    assert too_long == {}, f"split these files (limit {MAX_LINES} lines): {too_long}"
