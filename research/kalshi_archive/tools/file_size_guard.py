#!/usr/bin/env python3
"""Pre-commit guard for the archive work (the repo has no CI or hooks of its own).

Fails (exit 1) if any candidate file is: larger than --max-bytes, a raw archive artifact
(.mkt tapes outside the small conformance fixtures, .parquet), or contains private-key or
credential material. Candidates are the staged files by default, or explicit paths.

    file_size_guard.py                       # staged files
    file_size_guard.py --paths a b c         # explicit
    file_size_guard.py --untracked           # untracked, not ignored (what `git add -A` would add)
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
DEFAULT_MAX = 2 * 1024 * 1024
FIXTURE_DIR = "research/kalshi_archive/schemas/fixtures/"
SECRET_PATTERNS = [
    re.compile(rb"-----BEGIN (?:RSA |EC |OPENSSH |ENCRYPTED )?PRIVATE KEY-----"),
    re.compile(rb'"private_key_pem"\s*:\s*"[^"]{40,}'),
    re.compile(rb'"api_key_id"\s*:\s*"[0-9a-fA-F-]{20,}"'),
    re.compile(rb"KALSHI-ACCESS-SIGNATURE\s*[:=]\s*[A-Za-z0-9+/=]{40,}"),
]
RAW_SUFFIXES = (".parquet", ".mkt", ".mkt.open", ".mkt.corrupt")


def git_files(args: list[str]) -> list[str]:
    out = subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True, check=True).stdout
    return [l for l in out.splitlines() if l]


def check(path: str, max_bytes: int) -> list[str]:
    p = REPO / path
    if not p.is_file():
        return []
    problems: list[str] = []
    size = p.stat().st_size
    if size > max_bytes:
        problems.append(f"{path}: {size} bytes exceeds {max_bytes}")
    if path.endswith(RAW_SUFFIXES) and not path.startswith(FIXTURE_DIR):
        problems.append(f"{path}: raw archive artifact must not be committed")
    if size <= 20 * 1024 * 1024:
        data = p.read_bytes()
        for pat in SECRET_PATTERNS:
            if pat.search(data):
                problems.append(f"{path}: matches credential pattern {pat.pattern[:40]!r}")
                break
    return problems


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-bytes", type=int, default=DEFAULT_MAX)
    ap.add_argument("--paths", nargs="*")
    ap.add_argument("--untracked", action="store_true")
    args = ap.parse_args()
    if args.paths is not None:
        files = args.paths
    elif args.untracked:
        files = git_files(["ls-files", "--others", "--exclude-standard"])
    else:
        files = git_files(["diff", "--cached", "--name-only", "--diff-filter=ACMR"])
    problems = [pr for f in files for pr in check(f, args.max_bytes)]
    for pr in problems:
        print("FAIL", pr)
    print(f"checked {len(files)} files, {len(problems)} problems")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
