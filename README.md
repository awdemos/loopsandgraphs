# Loops and Graphs

<!-- product-intro-video -->
<a href="https://github.com/awdemos/loopsandgraphs/releases/download/intro-video/awdemos-loopsandgraphs-intro.mp4?v=3"><img src="https://github.com/awdemos/loopsandgraphs/releases/download/intro-video/awdemos-loopsandgraphs-preview.gif?v=3" alt="Loops and Graphs intro video preview (click for full video with sound)" width="100%"></a>

<p align="center"><a href="https://github.com/awdemos/loopsandgraphs/releases/download/intro-video/awdemos-loopsandgraphs-intro.mp4?v=3">Watch or download the intro video with sound (MP4)</a> | <a href="https://github.com/awdemos/loopsandgraphs/releases/download/intro-video/awdemos-loopsandgraphs-poster.jpg?v=3">Poster image</a></p>
<!-- /product-intro-video -->


A control skill and deterministic check runner for AI coding agents.

Loops and Graphs gives your coding agent a written method for breaking non-trivial work into dependency-aware units, checking each unit with commands that can fail, and gating merges on evidence instead of model confidence. This repository also ships a small, dependency-free Python CLI (`tools/lg.py`) and an installer so that cloning the repository gives you something you can actually run and install.

**What this is:** an agent skill plus markdown playbook plus a check/scope/evidence helper.
**What this is not:** an autonomous agent runtime. Your coding agent (or harness) still runs the work. The skill instructs the agent; `lg.py` executes named shell checks and git diff scope checks when you or your agent invoke it.

## What you get when you clone this

- `skills/loops-and-graphs/`: the self-contained, installable skill directory (`SKILL.md` plus `references/`).
- `LOOPS_AND_GRAPHS.md`: the drop-in control guide you can place at the root of any repository.
- `tools/lg.py`: a Python 3.9+ standard-library CLI with four working subcommands: `run`, `scope`, `init`, and `install` (plus `uninstall`).
- `install.sh`: a thin wrapper around `lg.py install` for one-command skill installation from a checkout.
- `tests/test_lg.py`: unit and end-to-end tests for the CLI (`python3 -m unittest discover -s tests -v`, or `npm test`).

## Install as an agent skill

After cloning:

```sh
git clone https://github.com/awdemos/loopsandgraphs.git
cd loopsandgraphs
./install.sh --tool kimi
```

`--tool` accepts one or a comma-separated list of `kimi`, `claude`, `codex`, `opencode`, `agents`, or `all`:

| `--tool` | Destination directory |
|----------|-----------------------|
| `kimi` | `~/.kimi-code/skills/loops-and-graphs/` |
| `claude` | `~/.claude/skills/loops-and-graphs/` |
| `codex` | `~/.codex/skills/loops-and-graphs/` |
| `opencode` | `~/.config/opencode/skills/loops-and-graphs/` |
| `agents` (default) | `~/.agents/skills/loops-and-graphs/` |

The installer copies the complete `skills/loops-and-graphs/` directory, including `references/`, so links inside `SKILL.md` resolve after installation.

Installer safety rules:

- If the target already exists and matches the bundled skill byte for byte, it reports `already up to date` and changes nothing.
- If a target exists and differs, it refuses and exits with code 1 unless you pass `--force`. Preflight checks happen before any writes.
- Pass `--dry-run` to preview destinations without writing anything.
- Use `--skills-root /custom/skills/dir` (with a single `--tool` value) to install under a non-default skills root.

Uninstall removes only a `loops-and-graphs` directory whose `SKILL.md` frontmatter has `name: loops-and-graphs`; unrelated directories are left untouched:

```sh
python3 tools/lg.py uninstall --tool kimi --dry-run
python3 tools/lg.py uninstall --tool kimi
```

Hermes users can also install the packaged skill with the upstream Hermes tap path:

```sh
hermes skills install awdemos/loopsandgraphs/skills/loops-and-graphs
```

After installation, say to your agent: **"use the loops-and-graphs skill to plan and check this task"** (or **"plan this as a loops-and-graphs job"**).

## Drop into a project

To place `LOOPS_AND_GRAPHS.md` and a starter check configuration into an existing repository, run from your checkout:

```sh
python3 tools/lg.py init --project /path/to/your/repo
```

`init` does four things:

1. Copies `LOOPS_AND_GRAPHS.md` to the repository root. If a different guide already exists there, it leaves it alone and reports `skipped` unless you pass `--force`.
2. Writes `.loops-and-graphs/checks.json` with starter checks auto-detected from your stack (`pytest`, `unittest`, `npm test`, `cargo test`, `go test ./...`, plus `git diff --check`). Existing `checks.json` is left untouched unless you pass `--force`.
3. Appends `.loops-and-graphs/evidence/` to `.gitignore` idempotently (skip with `--no-gitignore`).
4. Prints the exact `lg.py run` command to use next.

Prefer only the guide with no checkout at all? Download it directly at the release tag (also printed on https://loopsandgraphs.dev):

```sh
curl -fsSL -O https://raw.githubusercontent.com/awdemos/loopsandgraphs/v0.2.0/LOOPS_AND_GRAPHS.md
```

Place `LOOPS_AND_GRAPHS.md` next to your `README.md`. Agents that look for repo-level instruction files will read it.

## Run checks and scope gates

All commands below run locally with Python 3.9+ standard library only. No pip install, API key, or network access is needed.

### Run named checks: `run`

Edit `.loops-and-graphs/checks.json` to match your repository:

```json
{
  "version": 1,
  "checks": [
    { "name": "unit-tests", "command": "python3 -m unittest discover -s tests", "timeout_s": 120 },
    { "name": "typecheck", "command": "npx tsc --noEmit", "timeout_s": 120 },
    { "name": "diff-whitespace", "command": "git diff --check", "timeout_s": 30 }
  ]
}
```

Then run:

```sh
python3 tools/lg.py run
# Or from a project where the repo lives elsewhere:
python3 /path/to/loopsandgraphs/tools/lg.py run --project .
```

What `run` guarantees:

- Each command runs in a child process group. If `timeout_s` elapses, the process group is killed and the check is recorded as `timed_out: true` with exit code `124` (never reported as a pass).
- An empty or missing `checks.json`, duplicate check names, non-positive timeouts, or unknown `--only` names exit with code **2**, never green. There is no "zero checks passed" outcome.
- A JSON evidence file is written to `.loops-and-graphs/evidence/run-<id>.json` (skip with `--no-record`) containing the git commit SHA, dirty flag, per-check exit code, duration, timeout flag, and truncated `stdout`/`stderr` tails (last 8,000 characters each, marked `[truncated]`).

### Gate changed files: `scope`

`scope` checks the current git working tree and index against a base ref (default `HEAD`). By default it includes untracked, non-gitignored files so a newly created file cannot bypass a scope gate.

```sh
# Only allow changes under src/ and tests/, at most 15 files changed:
python3 tools/lg.py scope --allow "src/**,tests/**" --max-files 15

# Diff against main before a merge, emitting JSON to stdout as well:
python3 tools/lg.py scope --base origin/main --allow "src/**" --max-files 10 --json
```

Scope rules:

- `--allow` is repeatable or comma-separated. Patterns use `fnmatch` wildcards where `*` matches across `/` (so `src/*` and `src/**` both match everything under `src/`), and a trailing slash like `src/` is a directory prefix. Omitting `--allow` disables the pattern rule; omitting `--max-files` disables the file-count rule.
- You must pass at least one of `--allow` or `--max-files`. Calling `scope` with neither exits with code 2.
- File deletions fail by default; pass `--allow-deletions` to permit them.
- Pass `--no-untracked` to ignore untracked files, or `--include-evidence` to include `.loops-and-graphs/evidence/` files (excluded by default so prior evidence files never trip the next gate).
- Results are recorded to `.loops-and-graphs/evidence/scope-<id>.json` (skip with `--no-record`).

### Exit codes for CI and git hooks

| Exit code | Meaning |
|-----------|---------|
| `0` | Gate green: all selected checks passed, or scope rules satisfied |
| `1` | Gate failed: a check failed or timed out, or scope/budget/deletion rules were violated |
| `2` | Configuration, usage, or git error (missing config, invalid JSON, bad git ref, non-git directory) |

For CI or pre-merge hooks, run both steps under `set -e` so exit codes 1 and 2 both block the merge:

```sh
python3 tools/lg.py scope --allow "src/**,tests/**" --max-files 20 && python3 tools/lg.py run
```

## Boundaries: what the CLI enforces and what it does not

The CLI enforces per-command wall-clock timeouts on child processes it spawns, and file-scope, file-count, and deletion rules on a git diff. It does **not** enforce token or dollar budgets, isolate parallel workers or worktrees for you, schedule runs on a timer, or stop your agent harness itself. Those capabilities belong to your agent harness or runtime, not to this repository. An advisory budget in a prompt is not an enforced budget.

## How the framework works

A loop makes one unit correct, and a graph decides which units exist and how they connect.

A loop is four steps repeated until a deterministic exit:

1. Produce the output.
2. Check it against a failing condition (tests, type checks, diff scope).
3. Correct it if the check failed.
4. Repeat until green, out of budget, or the same failure repeats. A repeated failure is a stall: escalate to the human, never retry blindly on a fixed count.

A graph is drawn before the agent starts:

- **Node:** one bounded unit with one input and one output, one of four types: Splitter, Worker, Code node (one correct transformation), or Gate.
- **Edge:** a real data dependency. If node B does not consume node A's output, there is no edge and the units are independent. Parallel writes require isolated contexts or git worktrees; without isolation, run serially and disclose it.
- **Correction edge (short):** a failed unit returns to its own worker with `UNIT`, `VERDICT`, `REASON`, `EVIDENCE`, and `SCOPE`, without growing its scope.
- **Learning edge (long):** an accepted result adds a durable constraint to `.loops-and-graphs/constraints.md` for future splitters (`ACCEPTED`, `DERIVED`, `EVIDENCE`, `SCOPE`). Never overwrite prior entries.

Gates open on blast radius, not model confidence, and read evidence in this order: deterministic results, current trajectory, historical rollback rate, then model assessment. Missing history is `unknown`, not zero. Hard-to-reverse actions always stay human-gated.

## Design goals (unmeasured)

These are intended effects, not measured results:

- Fewer human interruptions (review the final merge rather than every step).
- Less waiting from parallel independent units.
- Earlier error detection through executable pass/fail checks.
- Less rework because failures route to the failing unit instead of restarting everything.
- Reusable constraints stored from accepted runs.

Published research on loop engineering for coding agents still notes a lack of systematic evidence for its claimed benefits. Evaluate task success, code quality, resource use, and review effort against your own baseline before trusting autonomy on valuable work.

## Repository files

- `LOOPS_AND_GRAPHS.md`: drop-in repo control guide.
- `skills/loops-and-graphs/SKILL.md` + `references/`: canonical installable skill (`name: loops-and-graphs`), with `proof-obligations.md` and optional `lean-scaffold.md` references. The `references/LOOPS_AND_GRAPHS.md` copy is kept identical to root `LOOPS_AND_GRAPHS.md` (checked by tests).
- `SKILL.md`: the root `agent-control-guide` artifact (alternative entry artifact kept for compatibility; the installer and Hermes path install `skills/loops-and-graphs/`).
- `tools/lg.py` and `install.sh`: the check/scope/evidence CLI and installer wrapper.
- `tests/test_lg.py`: test suite (`python3 -m unittest discover -s tests -v` or `npm test`).
- `docs/DESIGN-v0.1.md`: human-readable design spec.
- `docs/TRACEABILITY.md`: traceability matrix separating research observations, project rules, and runtime dependencies.
- `ADVERSARIAL_REVIEW.md`: recorded review findings against the framework.
- `CHANGELOG.md`: version history and release file checksums.
- `index.html`, `public/`, `wrangler.toml`, `deploy.sh`, `package.json`: landing page source and Cloudflare Workers Assets deployment config for `loopsandgraphs.dev`.

## Tests

```sh
python3 -m unittest discover -s tests -v
# or
npm test
```

## License

`MITNCOAI-1.0` (`SPDX-License-Identifier: LicenseRef-MITNCOAI-1.0`), see `LICENSE`.

This is an MIT-style permission grant for individuals and organizations other than the Excluded Parties defined in Section 2 (principally Anthropic and OpenAI entities, personnel acting for them, and their systems acting for their own benefit, plus associated model-training, crawling, and evaluation uses). Section 2(c) states that independent third-party licensees remain free to use the Work with their own chosen tools or services for their own non-Excluded-Party purposes. If you redistribute or share this Work with others, read `LICENSE` Section 2 including its no-pass-through clause before sharing it with an Excluded Party. The license is not plain MIT.
