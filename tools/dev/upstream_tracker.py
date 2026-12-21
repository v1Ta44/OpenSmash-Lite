#!/usr/bin/env python3
"""Track OpenSmash-Lite's coverage of upstream OpenSmash-Ultimate commits.

Reads docs/upstream-baseline.json and compares it against the local git history
(typically after `git fetch upstream --tags`). Read-only: never modifies refs,
remotes, or working tree files.

Usage:
    python -B tools/dev/upstream_tracker.py status
    python -B tools/dev/upstream_tracker.py pending
    python -B tools/dev/upstream_tracker.py list --status deferred
    python -B tools/dev/upstream_tracker.py list --status partial --category mod-pipeline
    python -B tools/dev/upstream_tracker.py verify
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_BASELINE = REPO_ROOT / "docs" / "upstream-baseline.json"
VALID_STATUSES = {"backported", "partial", "deferred", "skipped"}


def git(*args: str, check: bool = True) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if check and proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        raise RuntimeError(f"git {' '.join(args)} failed: {detail}")
    return proc.stdout


def ref_exists(ref: str) -> bool:
    proc = subprocess.run(
        ["git", "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return proc.returncode == 0


def load_baseline(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    if data.get("schema") != 1:
        raise ValueError(f"Unsupported baseline schema: {data.get('schema')!r}")
    return data


def list_non_merge_commits(rev_range: str) -> list[dict[str, Any]]:
    fmt = "%H%x1f%ad%x1f%s%x1e"
    out = git("log", "--no-merges", "--date=short", f"--format={fmt}", "--name-only", rev_range)
    commits: list[dict[str, Any]] = []
    # Each record starts with "<sha>\x1f<date>\x1f<subject>\x1e", followed by optional blank lines and file paths.
    chunks = out.split("\x1e")
    header_part = chunks[0]
    for i in range(1, len(chunks)):
        body_and_next = chunks[i]
        fields = header_part.strip().split("\x1f")
        if len(fields) == 3:
            sha, date, subject = fields
            if i < len(chunks) - 1:
                lines = body_and_next.splitlines()
                # Last line is the header of the next commit; strip leading blank lines around file list.
                files = [ln.strip() for ln in lines[:-1] if ln.strip()]
                header_part = lines[-1]
            else:
                files = [ln.strip() for ln in body_and_next.splitlines() if ln.strip()]
                header_part = ""
            commits.append(
                {
                    "sha": sha.strip(),
                    "short": sha.strip()[:8],
                    "date": date.strip(),
                    "subject": subject.strip(),
                    "files": files,
                }
            )
        else:
            break
    return commits


def matches_any(path: str, patterns: list[str]) -> bool:
    norm = path.replace("\\", "/")
    for pat in patterns:
        pat_norm = pat.replace("\\", "/")
        if pat_norm.endswith("/"):
            if norm.startswith(pat_norm):
                return True
        elif any(ch in pat_norm for ch in "*?["):
            if fnmatch.fnmatch(norm, pat_norm):
                return True
        elif norm == pat_norm:
            return True
    return False


def classify_new_commit(files: list[str], baseline: dict[str, Any]) -> tuple[list[str], bool]:
    protected = baseline.get("protected_paths", [])
    stripped = baseline.get("stripped_paths", [])
    hits_protected = sorted({f for f in files if matches_any(f, protected)})
    only_stripped = bool(files) and all(matches_any(f, stripped) for f in files)
    return hits_protected, only_stripped


def resolve_upstream_ref(baseline: dict[str, Any], override: str | None) -> str:
    if override:
        return override
    remote = baseline.get("upstream_remote", "upstream")
    branch = baseline.get("upstream_branch", "main")
    return f"{remote}/{branch}"


def cmd_status(args: argparse.Namespace) -> int:
    data = load_baseline(args.baseline)
    base = data["base_commit"]
    audited = data["audited_commit"]
    upstream_ref = resolve_upstream_ref(data, args.upstream)
    commits: dict[str, Any] = data["commits"]
    counts = Counter(entry["status"] for entry in commits.values())

    print("OpenSmash-Lite upstream baseline")
    print(f"  Base:       {base[:8]} ({data.get('base_tag', '?')}, {data.get('base_date', '?')})")
    print(f"  Audited to: {audited[:8]} ({data.get('audited_tag', '?')}, {data.get('audited_date', '?')})")
    print(f"  Lite HEAD:  {data.get('lite_head_at_baseline', '?')[:8]} (recorded {data.get('recorded_at', '?')})")
    if data.get("git_tag"):
        tag_state = "present" if ref_exists(data["git_tag"]) else "missing"
        print(f"  Git tag:    {data['git_tag']} ({tag_state})")

    print("\nAudited non-merge commits:", len(commits))
    for key in ("backported", "partial", "deferred", "skipped"):
        print(f"  {key:<11} {counts.get(key, 0)}")

    if ref_exists(upstream_ref):
        tip = git("rev-parse", upstream_ref).strip()
        new_non_merge = int(git("rev-list", "--no-merges", "--count", f"{audited}..{upstream_ref}").strip())
        new_all = int(git("rev-list", "--count", f"{audited}..{upstream_ref}").strip())
        print(f"\nUpstream ref: {upstream_ref} -> {tip[:8]}")
        print(f"  New commits since audited baseline: {new_non_merge} non-merge ({new_all} total)")
        if new_non_merge > 0:
            print("  Run `python -B tools/dev/upstream_tracker.py pending` to triage them.")
    else:
        print(f"\nUpstream ref: {upstream_ref} (not found locally)")

    return 0


def cmd_pending(args: argparse.Namespace) -> int:
    data = load_baseline(args.baseline)
    audited = data["audited_commit"]
    upstream_ref = resolve_upstream_ref(data, args.upstream)
    commits: dict[str, Any] = data["commits"]

    new_commits: list[dict[str, Any]] = []
    if ref_exists(upstream_ref):
        new_commits = list_non_merge_commits(f"{audited}..{upstream_ref}")

    print(f"=== New upstream commits since {data.get('audited_tag', audited[:8])} ({audited[:8]}) ===")
    if not ref_exists(upstream_ref):
        print(f"(ref '{upstream_ref}' not found locally; run `git fetch {data.get('upstream_remote', 'upstream')} --tags`)")
    elif not new_commits:
        print("None. Local upstream ref matches the audited baseline.")
    else:
        for c in new_commits:
            if c["sha"] in commits:
                continue
            hits_protected, only_stripped = classify_new_commit(c["files"], data)
            flags: list[str] = []
            if only_stripped:
                flags.append("likely-skip:stripped")
            if hits_protected:
                flags.append(f"conflict-risk:{','.join(hits_protected[:3])}")
            flag_str = f"  [{' | '.join(flags)}]" if flags else ""
            print(f"- {c['short']} {c['date']} {c['subject']}{flag_str}")

    if not args.new_only:
        deferred = [
            (sha, entry)
            for sha, entry in commits.items()
            if entry["status"] == "deferred"
        ]
        deferred.sort(key=lambda item: (item[1].get("category", ""), item[1].get("date", ""), item[1]["short"]))
        print(f"\n=== Deferred candidates from audited baseline ({len(deferred)}) ===")
        for _, entry in deferred:
            note = f" — {entry['note']}" if entry.get("note") else ""
            print(f"- {entry['short']} [{entry.get('release', '?')}/{entry.get('category', '?')}] {entry['subject']}{note}")

        partial = [
            (sha, entry)
            for sha, entry in commits.items()
            if entry["status"] == "partial"
        ]
        partial.sort(key=lambda item: (item[1].get("category", ""), item[1].get("date", ""), item[1]["short"]))
        print(f"\n=== Partially backported commits ({len(partial)}) ===")
        for _, entry in partial:
            locals_str = f" (local: {', '.join(entry.get('local_commits', []))})" if entry.get("local_commits") else ""
            note = f" — {entry['note']}" if entry.get("note") else ""
            print(f"- {entry['short']} [{entry.get('release', '?')}/{entry.get('category', '?')}]{locals_str} {entry['subject']}{note}")

    return 0


def cmd_list(args: argparse.Namespace) -> int:
    data = load_baseline(args.baseline)
    rows = []
    for sha, entry in data["commits"].items():
        if args.status and entry["status"] not in args.status:
            continue
        if args.category and entry.get("category") not in args.category:
            continue
        if args.release and entry.get("release") not in args.release:
            continue
        rows.append(entry)
    rows.sort(key=lambda e: (e.get("release", ""), e.get("date", ""), e["short"]))
    print(f"Matches: {len(rows)}")
    for e in rows:
        locals_str = f" -> {','.join(e.get('local_commits', []))}" if e.get("local_commits") else ""
        note = f" | {e['note']}" if e.get("note") else ""
        print(f"{e['short']} | {e['status']:<10} | {e.get('release','?'):<6} | {e.get('category','?'):<14} | {e['subject']}{locals_str}{note}")
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    data = load_baseline(args.baseline)
    base = data["base_commit"]
    audited = data["audited_commit"]
    commits: dict[str, Any] = data["commits"]
    errors: list[str] = []

    if not ref_exists(base):
        errors.append(f"base_commit not found: {base}")
    if not ref_exists(audited):
        errors.append(f"audited_commit not found: {audited}")
    if errors:
        for err in errors:
            print(f"ERROR: {err}")
        return 1

    expected = {
        line.strip()
        for line in git("rev-list", "--no-merges", f"{base}..{audited}").splitlines()
        if line.strip()
    }
    recorded = set(commits.keys())

    missing = sorted(expected - recorded)
    extra = sorted(recorded - expected)
    if missing:
        errors.append(f"{len(missing)} commit(s) missing from manifest: {', '.join(s[:8] for s in missing[:10])}")
    if extra:
        errors.append(f"{len(extra)} unknown commit(s) not in {base[:8]}..{audited[:8]}: {', '.join(s[:8] for s in extra[:10])}")

    for sha, entry in commits.items():
        status = entry.get("status")
        if status not in VALID_STATUSES:
            errors.append(f"{sha[:8]} has invalid status: {status!r}")
        if status in ("backported", "partial") and not entry.get("local_commits"):
            errors.append(f"{sha[:8]} is {status} but has no local_commits")
        for local_sha in entry.get("local_commits", []):
            if not ref_exists(local_sha):
                errors.append(f"{sha[:8]} references missing local commit: {local_sha}")

    if errors:
        print("VERIFY FAILED:")
        for err in errors:
            print(f"  - {err}")
        return 1

    counts = Counter(entry["status"] for entry in commits.values())
    print(f"VERIFY OK: {len(commits)}/{len(expected)} non-merge commits covered ({base[:8]}..{audited[:8]})")
    for key in ("backported", "partial", "deferred", "skipped"):
        print(f"  {key:<11} {counts.get(key, 0)}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Track OpenSmash-Lite upstream sync baseline.")
    parser.add_argument("--baseline", type=Path, default=DEFAULT_BASELINE, help="Path to upstream-baseline.json")
    parser.add_argument("--upstream", default=None, help="Override upstream git ref (default: <remote>/<branch>)")
    sub = parser.add_subparsers(dest="command")

    sub.add_parser("status", help="Show baseline summary and upstream drift")
    p_pending = sub.add_parser("pending", help="Show new, deferred, and partial upstream commits")
    p_pending.add_argument("--new-only", action="store_true", help="Only show commits after audited_commit")

    p_list = sub.add_parser("list", help="Filter audited commits in the baseline manifest")
    p_list.add_argument("--status", action="append", choices=sorted(VALID_STATUSES))
    p_list.add_argument("--category", action="append")
    p_list.add_argument("--release", action="append")

    sub.add_parser("verify", help="Validate manifest completeness and commit references")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command in (None, "status"):
        return cmd_status(args)
    if args.command == "pending":
        return cmd_pending(args)
    if args.command == "list":
        return cmd_list(args)
    if args.command == "verify":
        return cmd_verify(args)
    parser.error(f"Unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
