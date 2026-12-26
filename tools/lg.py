#!/usr/bin/env python3
"""Loops and Graphs helper CLI: deterministic checks, scope gates, skill install.

Runs with Python 3.9+ standard library only. This is a check runner and skill
installer, not an autonomous agent runtime.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

VERSION = "0.2.0"
REPO_ROOT = Path(__file__).resolve().parent.parent
GUIDE_SOURCE = REPO_ROOT / "LOOPS_AND_GRAPHS.md"
SKILL_SOURCE = REPO_ROOT / "skills" / "loops-and-graphs"
STATE_DIRNAME = ".loops-and-graphs"
EVIDENCE_SUBDIR = "evidence"
MAX_CAPTURE_CHARS = 8000

TOOL_SKILL_ROOTS: Dict[str, str] = {
    "kimi": ".kimi-code/skills",
    "claude": ".claude/skills",
    "codex": ".codex/skills",
    "opencode": ".config/opencode/skills",
    "agents": ".agents/skills",
}


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def make_run_id(prefix: str) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"{prefix}-{stamp}-{uuid.uuid4().hex[:8]}"


def write_json_atomic(path: Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-lg-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2, sort_keys=False)
            fh.write("\n")
        os.replace(tmp, str(path))
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def git_capture(project: Path, args: Sequence[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(project)] + list(args),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        errors="replace",
        timeout=30,
    )


def git_meta(project: Path) -> Dict[str, Any]:
    try:
        head = git_capture(project, ["rev-parse", "HEAD"])
        status = git_capture(project, ["status", "--porcelain"])
        return {
            "commit": head.stdout.strip() if head.returncode == 0 else None,
            "dirty": (status.stdout.strip() != "") if status.returncode == 0 else None,
        }
    except (OSError, subprocess.TimeoutExpired):
        return {"commit": None, "dirty": None}


def tail_text(text: str, limit: int = MAX_CAPTURE_CHARS) -> str:
    if len(text) <= limit:
        return text
    return "[truncated]\n" + text[-limit:]


def run_shell_check(name: str, command: str, timeout_s: float, cwd: Path) -> Dict[str, Any]:
    start = time.monotonic()
    timed_out = False
    exit_code: Optional[int] = None
    stdout = ""
    stderr = ""
    proc = subprocess.Popen(
        command,
        shell=True,
        cwd=str(cwd),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        errors="replace",
        start_new_session=True,
    )
    try:
        stdout, stderr = proc.communicate(timeout=timeout_s)
        exit_code = proc.returncode
    except subprocess.TimeoutExpired:
        timed_out = True
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            stdout, stderr = proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            stdout, stderr = proc.communicate()
        exit_code = 124

    duration = round(time.monotonic() - start, 3)
    passed = (not timed_out) and exit_code == 0
    return {
        "name": name,
        "command": command,
        "verdict": "pass" if passed else "fail",
        "exit_code": 124 if timed_out and exit_code is None else exit_code,
        "timed_out": timed_out,
        "duration_s": duration,
        "stdout_tail": tail_text(stdout),
        "stderr_tail": tail_text(stderr),
    }


def load_checks_config(path: Path, only: Optional[str]) -> List[Dict[str, Any]]:
    if not path.is_file():
        raise ValueError(f"checks config not found: {path} (run lg.py init first or pass --config)")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid JSON in {path}: {exc}") from exc

    if not isinstance(data, dict) or not isinstance(data.get("checks"), list) or not data["checks"]:
        raise ValueError(f"{path} must contain a non-empty 'checks' list (empty checks never count as green)")

    checks: List[Dict[str, Any]] = []
    seen = set()
    for i, item in enumerate(data["checks"]):
        if not isinstance(item, dict):
            raise ValueError(f"check #{i + 1} must be an object")
        name = item.get("name")
        command = item.get("command")
        timeout_s = item.get("timeout_s", 300)
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"check #{i + 1} needs a non-empty string 'name'")
        if name in seen:
            raise ValueError(f"duplicate check name: {name}")
        if not isinstance(command, str) or not command.strip():
            raise ValueError(f"check '{name}' needs a non-empty string 'command'")
        if isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)) or timeout_s <= 0:
            raise ValueError(f"check '{name}' timeout_s must be a positive number")
        seen.add(name)
        checks.append({"name": name, "command": command, "timeout_s": float(timeout_s)})

    if only:
        wanted = [w.strip() for w in only.split(",") if w.strip()]
        unknown = [w for w in wanted if w not in seen]
        if unknown:
            raise ValueError(f"--only names not found in config: {', '.join(unknown)} (available: {', '.join(sorted(seen))})")
        lookup = {c["name"]: c for c in checks}
        checks = [lookup[w] for w in wanted]
    return checks


def cmd_run(args: argparse.Namespace) -> int:
    project = Path(args.project).resolve()
    if not project.is_dir():
        print(f"error: project directory not found: {project}", file=sys.stderr)
        return 2
    cfg_path = Path(args.config).resolve() if args.config else project / STATE_DIRNAME / "checks.json"
    try:
        checks = load_checks_config(cfg_path, args.only)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    started_at = utc_now_iso()
    start = time.monotonic()
    results = []
    for check in checks:
        res = run_shell_check(check["name"], check["command"], check["timeout_s"], project)
        results.append(res)
        status_label = "TIMEOUT" if res["timed_out"] else ("PASS" if res["verdict"] == "pass" else "FAIL")
        extra = "" if res["verdict"] == "pass" or res["timed_out"] else f" (exit {res['exit_code']})"
        print(f"{status_label} {res['name']} ({res['duration_s']}s){extra}")

    verdict = "green" if all(r["verdict"] == "pass" for r in results) else "failed"
    payload: Dict[str, Any] = {
        "schema_version": 1,
        "tool": "loops-and-graphs-lg",
        "tool_version": VERSION,
        "kind": "checks",
        "run_id": make_run_id("run"),
        "started_at": started_at,
        "duration_s": round(time.monotonic() - start, 3),
        "project": str(project),
        "git": git_meta(project),
        "verdict": verdict,
        "config": str(cfg_path),
        "checks": results,
    }
    if not args.no_record:
        out = project / STATE_DIRNAME / EVIDENCE_SUBDIR / f"{payload['run_id']}.json"
        write_json_atomic(out, payload)
        print(f"EVIDENCE {out}")
    print(f"VERDICT {verdict} ({len(results)} checks)")
    return 0 if verdict == "green" else 1


def matches_glob(rel_path: str, pattern: str) -> bool:
    clean_path = rel_path[2:] if rel_path.startswith("./") else rel_path
    pat = pattern.strip()
    if pat.startswith("./"):
        pat = pat[2:]
    if pat.endswith("/"):
        pat = pat + "**"
    return fnmatch.fnmatchcase(clean_path, pat)


def collect_git_changes(project: Path, base: str, include_untracked: bool, exclude_evidence: bool = True) -> Tuple[List[Dict[str, str]], List[str]]:
    diff = git_capture(project, ["diff", "--name-status", "-z", base])
    if diff.returncode != 0:
        raise ValueError(f"git diff failed against base '{base}': {diff.stderr.strip()}")
    raw = diff.stdout.split("\0")
    evidence_prefix = STATE_DIRNAME + "/" + EVIDENCE_SUBDIR + "/"
    entries: List[Dict[str, str]] = []
    i = 0
    while i < len(raw):
        status = raw[i]
        if status == "":
            i += 1
            continue
        code = status[0]
        if code in ("R", "C"):
            if i + 2 >= len(raw):
                raise ValueError("unexpected git diff rename output")
            if not (exclude_evidence and raw[i + 2].startswith(evidence_prefix)):
                entries.append({"path": raw[i + 2], "status": code, "previous_path": raw[i + 1]})
            i += 3
        else:
            if i + 1 >= len(raw):
                break
            if not (exclude_evidence and raw[i + 1].startswith(evidence_prefix)):
                entries.append({"path": raw[i + 1], "status": code})
            i += 2

    if include_untracked:
        ls = git_capture(project, ["ls-files", "--others", "--exclude-standard", "-z"])
        if ls.returncode != 0:
            raise ValueError(f"git ls-files failed: {ls.stderr.strip()}")
        for rel in ls.stdout.split("\0"):
            if rel and not (exclude_evidence and rel.startswith(evidence_prefix)):
                entries.append({"path": rel, "status": "?"})
    return entries, []


def cmd_scope(args: argparse.Namespace) -> int:
    project = Path(args.project).resolve()
    allow: List[str] = []
    for chunk in args.allow or []:
        allow.extend(part.strip() for part in chunk.split(",") if part.strip())

    if not allow and args.max_files is None:
        print("error: scope needs at least one --allow pattern and/or --max-files so it can fail", file=sys.stderr)
        return 2
    if args.max_files is not None and args.max_files < 1:
        print("error: --max-files must be >= 1", file=sys.stderr)
        return 2

    try:
        entries, _ = collect_git_changes(project, args.base, not args.no_untracked, exclude_evidence=not args.include_evidence)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    unique_paths = sorted({e["path"] for e in entries})
    deleted = sorted({e["path"] for e in entries if e["status"] == "D"})
    out_of_scope = sorted(p for p in unique_paths if allow and not any(matches_glob(p, pat) for pat in allow))
    over_budget = args.max_files is not None and len(unique_paths) > args.max_files
    forbidden_deletions = [] if args.allow_deletions else deleted

    violations: List[str] = []
    if out_of_scope:
        violations.append(f"{len(out_of_scope)} file(s) outside allowed scope")
    if over_budget:
        violations.append(f"{len(unique_paths)} changed files exceeds max_files={args.max_files}")
    if forbidden_deletions:
        violations.append(f"{len(forbidden_deletions)} deletion(s) not allowed")

    verdict = "green" if not violations else "failed"
    payload: Dict[str, Any] = {
        "schema_version": 1,
        "tool": "loops-and-graphs-lg",
        "tool_version": VERSION,
        "kind": "scope",
        "run_id": make_run_id("scope"),
        "timestamp": utc_now_iso(),
        "project": str(project),
        "base": args.base,
        "git": git_meta(project),
        "verdict": verdict,
        "allow_patterns": allow,
        "max_files": args.max_files,
        "allow_deletions": args.allow_deletions,
        "include_untracked": not args.no_untracked,
        "changed_count": len(unique_paths),
        "changed_files": unique_paths,
        "out_of_scope_files": out_of_scope,
        "deleted_files": deleted,
        "violations": violations,
    }

    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(f"changed files: {len(unique_paths)} (base {args.base})")
        for path in out_of_scope:
            print(f"OUT-OF-SCOPE {path}")
        for path in forbidden_deletions:
            print(f"DELETION {path}")
        if over_budget:
            print(f"OVER-BUDGET {len(unique_paths)} > {args.max_files} files")
        for reason in violations:
            print(f"REASON {reason}")

    if not args.no_record:
        out = project / STATE_DIRNAME / EVIDENCE_SUBDIR / f"{payload['run_id']}.json"
        write_json_atomic(out, payload)
        if not args.json:
            print(f"EVIDENCE {out}")
    if not args.json:
        print(f"VERDICT {verdict}")
    return 0 if verdict == "green" else 1


def detect_default_checks(project: Path) -> List[Dict[str, Any]]:
    checks: List[Dict[str, Any]] = []
    pyproject = project / "pyproject.toml"
    is_pytest = (project / "pytest.ini").is_file() or (
        pyproject.is_file() and "[tool.pytest" in pyproject.read_text(encoding="utf-8", errors="replace")
    )
    if is_pytest:
        checks.append({"name": "pytest", "command": "python3 -m pytest -q", "timeout_s": 180})
    elif (project / "tests").is_dir() or (project / "test").is_dir():
        checks.append({"name": "unittest", "command": "python3 -m unittest discover -s tests", "timeout_s": 180})

    pkg = project / "package.json"
    if pkg.is_file():
        try:
            pdata = json.loads(pkg.read_text(encoding="utf-8"))
            script = (pdata.get("scripts") or {}).get("test", "")
            if script and "no test specified" not in script:
                checks.append({"name": "npm-test", "command": "npm test -- --runInBand" if "jest" in script else "npm test", "timeout_s": 240})
        except (json.JSONDecodeError, OSError):
            pass

    if (project / "Cargo.toml").is_file():
        checks.append({"name": "cargo-test", "command": "cargo test", "timeout_s": 300})
    if (project / "go.mod").is_file():
        checks.append({"name": "go-test", "command": "go test ./...", "timeout_s": 300})

    checks.append({"name": "diff-whitespace", "command": "git diff --check", "timeout_s": 30})
    dedup = {}
    for c in checks:
        dedup.setdefault(c["name"], c)
    return list(dedup.values())


def cmd_init(args: argparse.Namespace) -> int:
    project = Path(args.project).resolve()
    if not project.is_dir():
        print(f"error: project directory not found: {project}", file=sys.stderr)
        return 2
    state_dir = project / STATE_DIRNAME
    state_dir.mkdir(parents=True, exist_ok=True)

    cfg_path = state_dir / "checks.json"
    if cfg_path.exists() and not args.force:
        print(f"checks config: unchanged ({cfg_path} exists; use --force to regenerate)")
    else:
        write_json_atomic(cfg_path, {"version": 1, "checks": detect_default_checks(project)})
        print(f"checks config: wrote {cfg_path} (edit commands to match your repo)")

    if not GUIDE_SOURCE.is_file():
        print(f"error: bundled guide missing at {GUIDE_SOURCE}", file=sys.stderr)
        return 2
    dest_guide = project / "LOOPS_AND_GRAPHS.md"
    guide_bytes = GUIDE_SOURCE.read_bytes()
    if dest_guide.exists() and dest_guide.read_bytes() != guide_bytes and not args.force:
        print(f"guide: skipped {dest_guide} already exists and differs (use --force to replace)")
    else:
        dest_guide.write_bytes(guide_bytes)
        print(f"guide: wrote {dest_guide}")

    if not args.no_gitignore:
        gitignore = project / ".gitignore"
        existing = gitignore.read_text(encoding="utf-8") if gitignore.exists() else ""
        line = f"{STATE_DIRNAME}/evidence/"
        lines = [l.strip() for l in existing.splitlines()]
        if line not in lines:
            prefix = "" if (not existing or existing.endswith("\n")) else "\n"
            with gitignore.open("a", encoding="utf-8") as fh:
                fh.write(f"{prefix}\n# Loops and Graphs local check evidence\n{line}\n")
            print(f"gitignore: added {line}")

    print(f"init done. Run: python3 {Path(__file__).resolve()} run --project {project}")
    return 0


def is_our_skill_dir(dest: Path) -> bool:
    skill_md = dest / "SKILL.md"
    if not skill_md.is_file():
        return False
    text = skill_md.read_text(encoding="utf-8", errors="replace")
    return bool(re.search(r"(?m)^name:\s*[\"']?loops-and-graphs[\"']?\s*$", text))


def tree_digest(directory: Path) -> Dict[str, str]:
    import hashlib

    out: Dict[str, str] = {}
    for p in sorted(directory.rglob("*")):
        if p.is_file():
            out[str(p.relative_to(directory))] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def resolve_skill_roots(tool_arg: str, skills_root: Optional[str]) -> List[Tuple[str, Path]]:
    tools = [t.strip() for t in tool_arg.split(",") if t.strip()]
    if "all" in tools:
        tools = list(TOOL_SKILL_ROOTS.keys())
    unknown = [t for t in tools if t not in TOOL_SKILL_ROOTS]
    if unknown:
        raise ValueError(f"unknown --tool values: {', '.join(unknown)} (choose from {', '.join(TOOL_SKILL_ROOTS)}, all)")
    if not tools:
        tools = ["agents"]
    if skills_root:
        if len(set(tools)) != 1:
            raise ValueError("--skills-root can only be combined with one tool value")
        return [(tools[0], Path(skills_root).expanduser().resolve())]
    home = Path.home()
    result: List[Tuple[str, Path]] = []
    for t in tools:
        result.append((t, home / TOOL_SKILL_ROOTS[t]))
    return result


def remove_path(path: Path) -> None:
    if path.is_symlink():
        path.unlink()
    elif path.exists():
        shutil.rmtree(path)


def replace_directory_atomic(staged: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not dest.exists():
        os.replace(str(staged), str(dest))
        return
    backup = dest.parent / f".lg-backup-{uuid.uuid4().hex[:8]}"
    os.replace(str(dest), str(backup))
    try:
        os.replace(str(staged), str(dest))
    except BaseException:
        os.replace(str(backup), str(dest))
        raise
    else:
        remove_path(backup)


def cmd_install(args: argparse.Namespace) -> int:
    if not SKILL_SOURCE.is_dir() or not (SKILL_SOURCE / "SKILL.md").is_file():
        print(f"error: bundled skill directory missing at {SKILL_SOURCE}", file=sys.stderr)
        return 2
    try:
        roots = resolve_skill_roots(args.tool or "agents", args.skills_root)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    source_hash = tree_digest(SKILL_SOURCE)
    plans = []
    for tool, root in roots:
        dest = root / "loops-and-graphs"
        if dest.exists() and is_our_skill_dir(dest) and tree_digest(dest) == source_hash:
            print(f"{tool}: already up to date at {dest}")
            continue
        if dest.exists() and not args.force and not args.dry_run:
            print(f"error: {tool} target exists and differs at {dest}; pass --force to replace", file=sys.stderr)
            return 1
        plans.append((tool, dest))

    for tool, dest in plans:
        if args.dry_run:
            print(f"{tool}: dry-run would install skill to {dest}")
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        staged = Path(tempfile.mkdtemp(dir=str(dest.parent), prefix=".lg-stage-"))
        try:
            shutil.rmtree(staged)
            shutil.copytree(SKILL_SOURCE, staged)
            replace_directory_atomic(staged, dest)
        finally:
            if staged.exists() or staged.is_symlink():
                remove_path(staged)
        print(f"{tool}: installed skill to {dest}")

    if not plans and not args.dry_run:
        print("All requested skill installs are up to date.")
    print('Invoke in your agent: "use the loops-and-graphs skill to plan and check this task"')
    return 0


def cmd_uninstall(args: argparse.Namespace) -> int:
    try:
        roots = resolve_skill_roots(args.tool or "agents", args.skills_root)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    rc = 0
    for tool, root in roots:
        dest = root / "loops-and-graphs"
        if not dest.exists():
            print(f"{tool}: not installed at {dest}")
            continue
        if not is_our_skill_dir(dest):
            print(f"error: refusing to remove {dest}: not a loops-and-graphs skill directory", file=sys.stderr)
            rc = 1
            continue
        if args.dry_run:
            print(f"{tool}: dry-run would remove {dest}")
        else:
            remove_path(dest)
            print(f"{tool}: removed {dest}")
    return rc


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="lg.py",
        description="Loops and Graphs check runner, scope gate, and skill installer (not an agent runtime).",
    )
    sub = parser.add_subparsers(dest="command")

    p_run = sub.add_parser("run", help="Run deterministic checks from checks.json and record JSON evidence.")
    p_run.add_argument("--project", default=".", help="Project root to run checks in (default: current directory).")
    p_run.add_argument("--config", default=None, help="Path to checks.json (default: <project>/.loops-and-graphs/checks.json).")
    p_run.add_argument("--only", default=None, help="Comma-separated subset of check names to run.")
    p_run.add_argument("--no-record", action="store_true", help="Do not write an evidence JSON file.")
    p_run.set_defaults(func=cmd_run)

    p_scope = sub.add_parser("scope", help="Check changed git files against allowed globs and blast-radius budgets.")
    p_scope.add_argument("--project", default=".", help="Project root (default: current directory).")
    p_scope.add_argument("--base", default="HEAD", help="Git ref to diff against (default: HEAD).")
    p_scope.add_argument("--allow", action="append", help="Allowed path glob (repeatable or comma-separated). Directory prefix like src/ works.")
    p_scope.add_argument("--max-files", type=int, default=None, help="Maximum number of changed files allowed.")
    p_scope.add_argument("--allow-deletions", action="store_true", help="Allow file deletions (forbidden by default).")
    p_scope.add_argument("--no-untracked", action="store_true", help="Ignore untracked files (included by default).")
    p_scope.add_argument("--include-evidence", action="store_true", help="Also check files inside .loops-and-graphs/evidence/.")
    p_scope.add_argument("--no-record", action="store_true", help="Do not write an evidence JSON file.")
    p_scope.add_argument("--json", action="store_true", help="Print the full result payload as JSON.")
    p_scope.set_defaults(func=cmd_scope)

    p_init = sub.add_parser("init", help="Bootstrap LOOPS_AND_GRAPHS.md and starter checks.json in a project.")
    p_init.add_argument("--project", default=".", help="Project root to initialize (default: current directory).")
    p_init.add_argument("--force", action="store_true", help="Overwrite differing guide and existing checks.json.")
    p_init.add_argument("--no-gitignore", action="store_true", help="Do not add evidence directory to .gitignore.")
    p_init.set_defaults(func=cmd_init)

    p_install = sub.add_parser("install", help="Install the packaged loops-and-graphs skill for agent tools.")
    p_install.add_argument("--tool", default=None, help="Comma-separated tools: kimi, claude, codex, opencode, agents, or all (default: agents).")
    p_install.add_argument("--skills-root", default=None, help="Override parent skills directory (single tool only).")
    p_install.add_argument("--force", action="store_true", help="Replace an existing differing skill directory.")
    p_install.add_argument("--dry-run", action="store_true", help="Show what would be installed without writing.")
    p_install.set_defaults(func=cmd_install)

    p_uninstall = sub.add_parser("uninstall", help="Remove an installed loops-and-graphs skill (never touches unrelated skills).")
    p_uninstall.add_argument("--tool", default=None, help="Comma-separated tools (default: agents).")
    p_uninstall.add_argument("--skills-root", default=None, help="Override parent skills directory (single tool only).")
    p_uninstall.add_argument("--dry-run", action="store_true", help="Show what would be removed without deleting.")
    p_uninstall.set_defaults(func=cmd_uninstall)

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help(sys.stderr)
        return 2
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
