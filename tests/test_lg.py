import contextlib, io
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

REPO = Path(__file__).resolve().parent.parent
LG_PATH = REPO / "tools" / "lg.py"

spec = importlib.util.spec_from_file_location("lg_cli", str(LG_PATH))
lg = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lg)

_orig_main = lg.main
def _quiet_main(argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = _orig_main(argv)
    return rc
lg.main = _quiet_main


def run_cli(args, cwd=None, env=None, timeout=20):
    return subprocess.run(
        [sys.executable, str(LG_PATH)] + list(args),
        cwd=str(cwd) if cwd else str(REPO),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=timeout,
    )


def git(project, *args):
    res = subprocess.run(
        ["git", "-c", "commit.gpgsign=false", "-c", "user.name=Test", "-c", "user.email=test@example.com", "-C", str(project)] + list(args),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=20,
    )
    if res.returncode != 0:
        raise AssertionError(f"git {args} failed: {res.stderr}")
    return res.stdout


def make_git_repo(path):
    git(path, "init", "-q")
    (Path(path) / "src" / "sub").mkdir(parents=True)
    (Path(path) / ".github" / "workflows").mkdir(parents=True)
    (Path(path) / "src" / "a.py").write_text("a = 1\n")
    (Path(path) / "src" / "sub" / "b.py").write_text("b = 2\n")
    (Path(path) / ".github" / "workflows" / "ci.yml").write_text("name: ci\n")
    git(path, "add", ".")
    git(path, "commit", "-qm", "init")


def write_checks(project, checks):
    d = Path(project) / ".loops-and-graphs"
    d.mkdir(parents=True, exist_ok=True)
    cfg = d / "checks.json"
    cfg.write_text(json.dumps({"version": 1, "checks": checks}))
    return cfg


class TestChecks(unittest.TestCase):
    def test_init_creates_guide_config_and_gitignore_safely(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc = lg.main(["init", "--project", tmp])
            self.assertEqual(rc, 0)
            guide = Path(tmp) / "LOOPS_AND_GRAPHS.md"
            self.assertEqual(guide.read_bytes(), (REPO / "LOOPS_AND_GRAPHS.md").read_bytes())
            cfg = json.loads((Path(tmp) / ".loops-and-graphs" / "checks.json").read_text())
            self.assertTrue(any(c["name"] == "diff-whitespace" for c in cfg["checks"]))

            gi = (Path(tmp) / ".gitignore").read_text()
            self.assertIn(".loops-and-graphs/evidence/", gi)

            lg.main(["init", "--project", tmp])
            self.assertEqual((Path(tmp) / ".gitignore").read_text(), gi)

            guide.write_text("user custom guide\n")
            self.assertEqual(lg.main(["init", "--project", tmp]), 0)
            self.assertEqual(guide.read_text(), "user custom guide\n")
            self.assertEqual(lg.main(["init", "--project", tmp, "--force"]), 0)
            self.assertEqual(guide.read_bytes(), (REPO / "LOOPS_AND_GRAPHS.md").read_bytes())

    def test_init_detects_stack_checks_and_skips_placeholder_npm_test(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            (p / "package.json").write_text(json.dumps({"scripts": {"test": 'echo "Error: no test specified" && exit 1'}}))
            (p / "Cargo.toml").write_text("[package]\nname='x'\n")
            (p / "go.mod").write_text("module x\n")
            names = [c["name"] for c in lg.detect_default_checks(p)]
            self.assertNotIn("npm-test", names)
            self.assertIn("cargo-test", names)
            self.assertIn("go-test", names)

            (p / "package.json").write_text(json.dumps({"scripts": {"test": "vitest run"}}))
            (p / "pytest.ini").write_text("[pytest]\n")
            names = [c["name"] for c in lg.detect_default_checks(p)]
            self.assertIn("npm-test", names)
            self.assertIn("pytest", names)

    def test_run_green_records_valid_evidence_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_checks(tmp, [{"name": "hello", "command": "python3 -c 'print(12345)'", "timeout_s": 10}])
            res = run_cli(["run", "--project", tmp])
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn("VERDICT green", res.stdout)
            ev_dir = Path(tmp) / ".loops-and-graphs" / "evidence"
            files = list(ev_dir.glob("run-*.json"))
            self.assertEqual(len(files), 1)
            data = json.loads(files[0].read_text())
            self.assertEqual(data["verdict"], "green")
            self.assertEqual(data["checks"][0]["exit_code"], 0)
            self.assertIn("12345", data["checks"][0]["stdout_tail"])
            self.assertFalse(data["checks"][0]["timed_out"])

    def test_run_failed_check_returns_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_checks(tmp, [
                {"name": "ok", "command": "true"},
                {"name": "bad", "command": "python3 -c 'import sys; sys.exit(3)'"},
            ])
            res = run_cli(["run", "--project", tmp])
            self.assertEqual(res.returncode, 1)
            self.assertIn("FAIL bad", res.stdout)
            ev = json.loads(next((Path(tmp) / ".loops-and-graphs" / "evidence").glob("run-*.json")).read_text())
            bad = [c for c in ev["checks"] if c["name"] == "bad"][0]
            self.assertEqual(bad["exit_code"], 3)
            self.assertEqual(bad["verdict"], "fail")

    def test_timeout_kills_process_group_promptly(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_checks(tmp, [{
                "name": "hang",
                "command": "python3 -c 'import time; time.sleep(30)' & sleep 30",
                "timeout_s": 0.5,
            }])
            t0 = time.monotonic()
            res = run_cli(["run", "--project", tmp], timeout=10)
            elapsed = time.monotonic() - t0
            self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
            self.assertLess(elapsed, 6.0, f"timeout cleanup took too long: {elapsed}s")
            self.assertIn("TIMEOUT hang", res.stdout)
            ev = json.loads(next((Path(tmp) / ".loops-and-graphs" / "evidence").glob("run-*.json")).read_text())
            self.assertTrue(ev["checks"][0]["timed_out"])
            self.assertEqual(ev["checks"][0]["exit_code"], 124)

    def test_invalid_or_empty_configs_exit_two_never_green(self):
        with tempfile.TemporaryDirectory() as tmp:
            for content in [
                '{"version": 1, "checks": []}',
                'not json',
                '{"checks": [{"name": "a", "command": "true"}, {"name": "a", "command": "true"}]}',
                '{"checks": [{"name": "a", "command": "true", "timeout_s": 0}]}',
                '{"checks": [{"name": "a", "command": "  "}]}',
            ]:
                p = Path(tmp) / ".loops-and-graphs"
                p.mkdir(parents=True, exist_ok=True)
                (p / "checks.json").write_text(content)
                self.assertEqual(run_cli(["run", "--project", tmp]).returncode, 2)

        with tempfile.TemporaryDirectory() as tmp2:
            self.assertEqual(run_cli(["run", "--project", tmp2]).returncode, 2)

    def test_only_filter_rejects_unknown_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_checks(tmp, [{"name": "a", "command": "true"}, {"name": "b", "command": "exit 1"}])
            ok = run_cli(["run", "--project", tmp, "--only", "a", "--no-record"])
            self.assertEqual(ok.returncode, 0)
            self.assertNotIn("b", ok.stdout)
            bad = run_cli(["run", "--project", tmp, "--only", "typo"], )
            self.assertEqual(bad.returncode, 2)

    def test_stdout_tail_truncates_large_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_checks(tmp, [{"name": "big", "command": "python3 -c 'print(\"x\"*20000)'"}])
            self.assertEqual(run_cli(["run", "--project", tmp]).returncode, 0)
            ev = json.loads(next((Path(tmp) / ".loops-and-graphs" / "evidence").glob("run-*.json")).read_text())
            tail = ev["checks"][0]["stdout_tail"]
            self.assertTrue(tail.startswith("[truncated]\n"))
            self.assertLess(len(tail), lg.MAX_CAPTURE_CHARS + 20)


class TestScope(unittest.TestCase):
    def test_clean_scope_tracked_and_untracked(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_git_repo(tmp)
            (Path(tmp) / "src" / "a.py").write_text("a = 99\n")
            (Path(tmp) / "src" / "new.py").write_text("n = 1\n")
            res = run_cli(["scope", "--project", tmp, "--allow", "src/"])
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertIn("VERDICT green", res.stdout)
            ev = json.loads(next((Path(tmp) / ".loops-and-graphs" / "evidence").glob("scope-*.json")).read_text())
            self.assertEqual(ev["changed_count"], 2)
            self.assertEqual(ev["verdict"], "green")

    def test_untracked_out_of_scope_is_caught_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_git_repo(tmp)
            (Path(tmp) / "rogue.txt").write_text("oops\n")
            blocked = run_cli(["scope", "--project", tmp, "--allow", "src/**"])
            self.assertEqual(blocked.returncode, 1)
            self.assertIn("OUT-OF-SCOPE rogue.txt", blocked.stdout)
            ignored = run_cli(["scope", "--project", tmp, "--allow", "src/**", "--no-untracked"])
            self.assertEqual(ignored.returncode, 0)

    def test_dot_directory_glob_and_max_files_budget(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_git_repo(tmp)
            (Path(tmp) / ".github" / "workflows" / "ci.yml").write_text("name: ci2\n")
            self.assertEqual(run_cli(["scope", "--project", tmp, "--allow", ".github/**"]).returncode, 0)
            (Path(tmp) / "src" / "extra.py").write_text("x = 1\n")
            over = run_cli(["scope", "--project", tmp, "--max-files", "1"])
            self.assertEqual(over.returncode, 1)
            self.assertIn("OVER-BUDGET", over.stdout)

    def test_deletions_forbidden_by_default_and_optional(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_git_repo(tmp)
            (Path(tmp) / "src" / "a.py").unlink()
            blocked = run_cli(["scope", "--project", tmp, "--allow", "src/"])
            self.assertEqual(blocked.returncode, 1)
            self.assertIn("DELETION src/a.py", blocked.stdout)
            allowed = run_cli(["scope", "--project", tmp, "--allow", "src/", "--allow-deletions"])
            self.assertEqual(allowed.returncode, 0, allowed.stdout + allowed.stderr)

    def test_rename_and_spaces_in_paths_parsed_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_git_repo(tmp)
            git(tmp, "mv", "src/a.py", "src/moved file.py")
            (Path(tmp) / "src" / "other name.py").write_text("y = 1\n")
            res = run_cli(["scope", "--project", tmp, "--allow", "src/"])
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            payload = run_cli(["scope", "--project", tmp, "--allow", "src/", "--json", "--no-record"])
            data = json.loads(payload.stdout)
            self.assertIn("src/moved file.py", data["changed_files"])
            self.assertIn("src/other name.py", data["changed_files"])
            self.assertNotIn("src/a.py", data["changed_files"])
            self.assertTrue(payload.returncode == 0 and data["verdict"] == "green")

    def test_scope_requires_parameters_and_valid_git_base(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_git_repo(tmp)
            self.assertEqual(run_cli(["scope", "--project", tmp]).returncode, 2)
            self.assertEqual(run_cli(["scope", "--project", tmp, "--allow", "src/", "--base", "nope-ref"]).returncode, 2)
            self.assertEqual(run_cli(["scope", "--project", tmp, "--allow", "src/", "--max-files", "0"]).returncode, 2)

        with tempfile.TemporaryDirectory() as non_git:
            self.assertEqual(run_cli(["scope", "--project", non_git, "--allow", "src/"]).returncode, 2)


class TestInstall(unittest.TestCase):
    def test_install_is_self_contained_with_references_and_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = str(Path(tmp) / "skills")
            r1 = run_cli(["install", "--skills-root", root])
            self.assertEqual(r1.returncode, 0, r1.stderr)
            dest = Path(root) / "loops-and-graphs"
            self.assertTrue((dest / "SKILL.md").is_file())
            self.assertTrue((dest / "references" / "proof-obligations.md").is_file())
            self.assertTrue((dest / "references" / "LOOPS_AND_GRAPHS.md").is_file())
            self.assertTrue((dest / "references" / "lean-scaffold.md").is_file())
            r2 = run_cli(["install", "--skills-root", root])
            self.assertEqual(r2.returncode, 0)
            self.assertIn("already up to date", r2.stdout)

    def test_conflict_refuses_without_force_and_force_replaces(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = str(Path(tmp) / "skills")
            self.assertEqual(run_cli(["install", "--skills-root", root]).returncode, 0)
            dest = Path(root) / "loops-and-graphs"
            (dest / "SKILL.md").write_text("custom user edit\n")
            r_conflict = run_cli(["install", "--skills-root", root])
            self.assertEqual(r_conflict.returncode, 1)
            self.assertEqual((dest / "SKILL.md").read_text(), "custom user edit\n")
            r_force = run_cli(["install", "--skills-root", root, "--force"])
            self.assertEqual(r_force.returncode, 0)
            self.assertIn("name: loops-and-graphs", (dest / "SKILL.md").read_text())

    def test_dry_run_and_uninstall_safety(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "skills"
            dry = run_cli(["install", "--skills-root", str(root), "--dry-run"])
            self.assertEqual(dry.returncode, 0)
            self.assertFalse(root.exists())

            run_cli(["install", "--skills-root", str(root)])
            u_dry = run_cli(["uninstall", "--skills-root", str(root), "--dry-run"])
            self.assertEqual(u_dry.returncode, 0)
            self.assertTrue((root / "loops-and-graphs").exists())

            u_real = run_cli(["uninstall", "--skills-root", str(root)])
            self.assertEqual(u_real.returncode, 0)
            self.assertFalse((root / "loops-and-graphs").exists())
            self.assertEqual(run_cli(["uninstall", "--skills-root", str(root)]).returncode, 0)

            foreign = root / "loops-and-graphs"
            foreign.mkdir(parents=True)
            (foreign / "SKILL.md").write_text("---\nname: something-else\n---\n")
            refused = run_cli(["uninstall", "--skills-root", str(root)])
            self.assertEqual(refused.returncode, 1)
            self.assertTrue(foreign.exists())

    def test_tool_paths_under_custom_home_and_invalid_flags(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ)
            env["HOME"] = tmp
            res = run_cli(["install", "--tool", "kimi,claude"], env=env)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertTrue((Path(tmp) / ".kimi-code" / "skills" / "loops-and-graphs" / "SKILL.md").is_file())
            self.assertTrue((Path(tmp) / ".claude" / "skills" / "loops-and-graphs" / "SKILL.md").is_file())
            self.assertFalse((Path(tmp) / ".agents" / "skills" / "loops-and-graphs").exists())

            self.assertEqual(run_cli(["install", "--tool", "bogus"], env=env).returncode, 2)
            self.assertEqual(run_cli(["install", "--tool", "kimi,claude", "--skills-root", tmp], env=env).returncode, 2)

    def test_install_sh_wrapper_works(self):
        with tempfile.TemporaryDirectory() as tmp:
            res = subprocess.run(
                ["bash", str(REPO / "install.sh"), "--skills-root", str(Path(tmp) / "sk")],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=20,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertTrue((Path(tmp) / "sk" / "loops-and-graphs" / "SKILL.md").is_file())


class TestPackaging(unittest.TestCase):
    def test_packaged_reference_guide_in_sync_with_root(self):
        root_guide = (REPO / "LOOPS_AND_GRAPHS.md").read_text()
        ref_guide = (REPO / "skills" / "loops-and-graphs" / "references" / "LOOPS_AND_GRAPHS.md").read_text()
        self.assertEqual(root_guide, ref_guide)

    def test_metadata_license_and_version_consistent(self):
        pkg = json.loads((REPO / "package.json").read_text())
        self.assertEqual(pkg["license"], "LicenseRef-MITNCOAI-1.0")
        self.assertIn("unittest", pkg["scripts"]["test"])
        sk = (REPO / "skills" / "loops-and-graphs" / "SKILL.md").read_text()
        self.assertIn('version: "0.2.0"', sk)


if __name__ == "__main__":
    unittest.main()
