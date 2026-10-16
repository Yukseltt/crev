# crev

**Pre-publish repository review for Claude Code and other agents that read `SKILL.md`.**

A diff review asks "is this change safe?". `crev` asks "is this repository ready to be
published or shown publicly?". It reviews the code the way a stranger who clones it
will meet it: does the README match what the code does, do the entry points work, do
the tests cover what matters, and does the code hold up on realistic inputs.

Every finding comes with a concrete failure scenario, and most are reproduced with a
small script before they are reported. No style nitpicks. It never changes your code
unless you ask.

## What it does

1. Sets the scope: the whole repository by default, or a path, or the working-tree diff.
2. Collects the facts with a small helper script: languages, entry points, configured
   test and lint commands, tools installed in the project, Windows support claims,
   unpinned dependencies.
3. Runs the project's own checks (test suite, configured linters and type checkers)
   without installing anything and without leaving cache files behind.
4. Reviews ten categories, most important first: correctness bugs, error handling,
   basic code security, docs-vs-behaviour consistency, dead code, needless complexity,
   test quality, dependency hygiene, packaging, and cross-platform issues.
5. Verifies every finding: reads the callers, checks for upstream guards and whether
   the code is reachable, and reproduces it in a scratch directory where cheap.
   Anything without a concrete failure scenario is dropped.
6. Reports a table (severity, file:line, finding, failure scenario, fix, evidence),
   the checks it ran, and a final verdict line.

Secrets and personal data are out of scope; use
[leakscan](https://github.com/Yukseltt/leakscan) for those.

## Install

The repository root is the skill folder. Clone it into your user skills directory so
it works in every project.

macOS / Linux:

```bash
git clone https://github.com/Yukseltt/crev.git ~/.claude/skills/crev
```

Windows (PowerShell):

```powershell
git clone https://github.com/Yukseltt/crev.git "$env:USERPROFILE\.claude\skills\crev"
```

To install it for a single project only, clone it into `<project>/.claude/skills/crev`
instead. The helper script needs Python 3.8+ and nothing else.

Update:

```bash
git -C ~/.claude/skills/crev pull
```

## Usage

In Claude Code:

```
/crev                    # the whole repository
/crev src/billing        # one path, plus its callers
/crev the diff           # the working-tree changes
```

It also triggers when you ask whether a repository is ready to publish, or ask for a
review of a whole project.

The facts script also works on its own:

```bash
python3 ~/.claude/skills/crev/scripts/facts.py .
python3 ~/.claude/skills/crev/scripts/facts.py . --json
```

On Windows use `py -3` instead of `python3`.

## Example

```
| # | Severity | Where        | Finding                                   | Failure scenario                                        | Evidence   |
|---|----------|--------------|-------------------------------------------|---------------------------------------------------------|------------|
| 1 | medium   | scan.py:166  | Lines over 20 000 chars are skipped       | A token in an untracked minified bundle scans CLEAN     | reproduced |
| 2 | medium   | scan.py:339  | Usage error exits 2, a crash exits 1      | Callers read BLOCK for a typo and WARN for a crash      | reproduced |

Checks run:
- python -m unittest discover -s tests: 27 passed

CREV: WARN critical=0 high=0 medium=2 low=0
```

The last line is a stable contract for other tools, such as a pre-publish
orchestrator:

| Verdict | Meaning |
|---|---|
| `BLOCK` | At least one confirmed critical or high finding |
| `WARN` | Medium findings only |
| `CLEAN` | Low findings or nothing |

## Field results

Two trial runs, read-only, on repositories whose test suites were green:

| Target | Checks run | Findings | Typical findings |
|---|---|---|---|
| A small secret-scanner CLI (Python, 27 tests) | unit tests | 4 medium, 1 low | Lines over 20 000 chars silently skipped; argparse and crash exit codes collide with the documented BLOCK/WARN codes; crash on a non-UTF-8 console; `.env` committed under a non-ASCII folder missed in history because git quotes the path |
| A job search backend (FastAPI + React, 1 664 tests) | pytest, ruff (bug rules), tsc | 1 medium, 4 low | Approving and then rejecting with the same idempotency key returns "approved" while the UI shows "rejected"; a citation checker that accepts "50 employees" because "500" contains "50" and checks a two-source sentence against the first source only, but is never called by the app (so low, not medium); Windows setup steps followed by a `.venv/bin/python` command |

In the second run, 15 bug-class lint hits were all verified and dropped: duplicate dict
keys with identical values, and `zip()` calls whose lengths were already checked upstream.
A suspected race in the approval endpoint was dropped too: the handler is `async def`
with no `await` between read and write, so requests do not interleave on one worker.

## Files

- `SKILL.md`: the workflow the agent follows, and the verdict line contract
- `references/checklist.md`: the review checklist per category, with Python, JS/TS and
  shell notes
- `scripts/facts.py`: collects repository facts (standard library only)
- `tests/`: unit tests for the script

## Tests

```bash
python3 -m unittest discover -s tests
```

## License

MIT
