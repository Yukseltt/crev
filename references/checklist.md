# crev checklist

A checklist per category, in priority order. Not every item applies to every
repository. Each item is a place to look; it becomes a finding only after it is
verified with a concrete failure scenario.

## 1. Correctness bugs

**General**
- Inverted, incomplete or overlapping conditions; `and`/`or` mix-ups; a missing `else`
- Off-by-one in ranges, slices, pagination, retries ("at most N" loops that run N+1 times)
- Truthiness bugs: `0`, `""`, `[]` treated as missing (`x or default`, `if not limit`)
- Equality vs substring vs prefix: `"50" in "500"`, `"java" in "javascript"`, matching
  without word boundaries, case folding without locale care (Turkish `I/ı/İ/i`)
- Only the first element is used where many are possible (`matches[0]`, first citation,
  first header value)
- Sentinels that collide: `""` or `None` used as a dict key, cache key or dedup key
- Sorting with `NaN` keys or mixed types; unstable tie-breaking that the code relies on
- Time: naive vs aware datetimes, local vs UTC, DST, "today" computed once at import
- Units and scales: seconds vs milliseconds, bytes vs MB, 0-1 vs 0-100
- Mutating an argument or a shared default; mutating a list while iterating it
- Resource leaks: files, sockets, DB connections, temp dirs not closed on the error path
- Races, only when the concurrency model allows them: threads, multiple workers or
  processes, `await` between a read and the write that depends on it, check-then-act on
  files (TOCTOU)
- Idempotency: the same key or request replayed with a different payload

**Python**
- `except Exception` around too much code; `return` inside `finally`
- Mutable default arguments; late-binding closures in loops (`lambda: i`)
- `is` used for value comparison; `==` on floats
- `zip()` silently truncating when lengths can differ (check for an upstream length check
  before reporting)
- `dict.get(k)` result used without a `None` check; `next(...)` without a default
- `datetime.utcnow()` (naive), `datetime.now()` without a timezone, comparing naive and
  aware datetimes (raises `TypeError`)
- `asyncio`: blocking calls (`requests`, `sqlite3`, `time.sleep`) inside `async def`;
  tasks created and never awaited; `gather` without `return_exceptions` where one
  failure should not cancel the rest; `wait_for` cancelling work that left state half-done
- Generators consumed twice; `open()` without `encoding=` (platform default encoding)

**JavaScript / TypeScript**
- `==` vs `===`; `NaN` checks with `===`; `parseInt` without radix; `Number("")` is `0`
- `||` where `??` was meant (`0` and `""` replaced by the default)
- Missing `await`; `forEach` with an async callback (not awaited); unhandled promise
  rejections; `Promise.all` where one rejection should not fail all
- `Array.prototype.sort()` without a comparator sorts numbers as strings
- Optional chaining hiding a bug (`a?.b` where `a` must exist)
- React: stale closures in effects, missing effect dependencies, state set from a
  request that finished after the component moved on, UI that sets its own state instead
  of using the server response
- `any` and `as` casts hiding a type mismatch; `!` non-null assertions on data from the network

**Shell**
- Missing `set -euo pipefail` (or a deliberate reason); unquoted variables and `$@`
- `cd` without `|| exit`; `rm -rf "$DIR/"` with an empty `DIR`
- Parsing `ls` output; word splitting on file names with spaces
- `[ $x = y ]` with an empty `$x`; `==` inside `[ ]` in POSIX `sh`
- `#!/bin/sh` scripts that use bash features; GNU-only flags (`sed -i`, `date -d`,
  `readlink -f`) when macOS support is claimed
- Exit codes lost in a pipeline or after `local x=$(cmd)`

## 2. Error handling

- Exceptions swallowed with `pass`, a bare `return None`, or a log line, where the caller
  needs to know (data not saved, request not sent)
- Broad catches that also catch programming errors (`KeyError`, `TypeError`) and turn
  bugs into "no result"
- Narrow catches that miss the real failure (`except ValueError` around an HTTP call that
  raises a timeout)
- Error messages that mislead: wrong cause, wrong file, "not found" for "permission denied"
- State left inconsistent after an error: a record left "running", a half-written file,
  a lock not released, a transaction not rolled back
- Exit codes: documented codes vs actual. In Python, argparse usage errors exit `2` and an
  uncaught exception exits `1`; check these do not collide with documented meanings
- Retries without backoff or limit; retrying non-idempotent operations
- Errors that leak internals to the user (stack traces, SQL, file paths) in a public API
- Output encoding: a CLI that prints file names or user text can crash with
  `UnicodeEncodeError` on a non-UTF-8 console (Windows code pages, `PYTHONIOENCODING`)

## 3. Basic security in code (not secrets)

- SQL built with string formatting from input; check that placeholders are used for
  values and that only fixed strings are interpolated
- Shell: `subprocess` with `shell=True` and input, `os.system`, backticks, `child_process.exec`
  with input; argument injection (input starting with `-`)
- `eval`, `exec`, `new Function`, `pickle.load`, `yaml.load` without `SafeLoader`,
  `marshal`, `torch.load` on untrusted files
- Path traversal: joining user input to a base directory without resolving and checking
  containment (`Path.resolve()` + `is_relative_to`); zip/tar extraction without member checks
- SSRF: fetching user-provided URLs without restricting scheme and host (internal IPs,
  `file://`, metadata endpoints)
- TLS verification disabled (`verify=False`, `rejectUnauthorized: false`,
  `NODE_TLS_REJECT_UNAUTHORIZED=0`)
- HTML injection: `innerHTML`, `dangerouslySetInnerHTML`, templates with autoescape off
- Missing authorisation on state-changing endpoints; IDs that let one user read another's data
- CORS `*` with credentials; open redirects
- Regexes with catastrophic backtracking on user input
- Temporary files with predictable names; world-writable permissions

## 4. Contract consistency

- Every command, flag and example in the README, `--help` and docs: does it exist and
  behave as described? Run `--help` when it is cheap
- Documented exit codes, output formats and machine-readable lines vs actual output
- Documented defaults vs code defaults; environment variables documented vs read
- Features described in the docs (or a plan) whose module is never called from the app
- Client vs server: does the client use the server's response, or assume the outcome?
- API schema vs handler: status codes, required fields, error shapes
- Version claims (`requires-python`, "Python 3.8+") vs syntax and stdlib used
  (walrus, `match`, `X | Y` types at runtime, `str.removeprefix`, `tomllib`)

## 5. Dead code and duplication

- Modules, functions or settings referenced only by tests (`git grep` the name in the app)
- Unreachable branches, flags that are parsed but never read
- Two copies of the same logic that already differ (one fixed, one not)
- Commented-out code blocks and leftover debug output in a published repository

## 6. Needless complexity

Report only when it hides a bug or makes one likely: a wrapper that changes an
argument's meaning, three layers of fallbacks that make failures invisible, a
hand-written parser where a standard one exists and the hand-written one is wrong.

## 7. Test quality

- Critical paths with no test: the main entry point, error paths, the parts the README
  advertises
- Tests that assert nothing, assert only "no exception", or accept any outcome
  (`assert code in (0, 1)`)
- Tests that mock the behaviour under test; snapshot tests nobody reads
- Tests that depend on network, time, order or the developer's machine (absolute paths)
- A suite that is green locally but not run in CI, or CI that runs a different command

## 8. Dependency hygiene

- Imported but not declared in the manifest (works only because it is installed locally)
- Declared but never imported
- Unpinned or loosely pinned where the rest is pinned; no lock file for an application
- Dev or test tools in runtime dependencies
- Heavy dependencies for one small function
- **Python**: `requirements.txt` vs `pyproject.toml` drift; import name vs package name
  (`yaml` is `PyYAML`, `bs4` is `beautifulsoup4`)
- **JS/TS**: `dependencies` vs `devDependencies`; `package-lock.json` out of date with
  `package.json`; packages used only in tests listed as runtime

## 9. Packaging and entry points

- The documented install command works from a clean clone
- Console scripts and `bin` entries point at functions and files that exist
- Data files, templates and assets are included in the package
- `Dockerfile` `CMD` and `Procfile` match the app module and the port the app reads
- `.gitignore` excludes build output, caches and local data; the repository does not
  ship generated files that drift from source

## 10. Cross-platform (when another OS is claimed)

- Paths built with `/` or `+` instead of `os.path.join` / `pathlib` / `path.join`
- `python3` in docs or scripts (`py -3` on Windows); `.venv/bin/python` vs
  `.venv\Scripts\python.exe`
- Shell-only scripts (`.sh`, `make`) as the only documented way to run or test
- Console encoding: printing non-ASCII to a Windows code page; `open()` without
  `encoding="utf-8"`
- Line endings: `\r\n` in parsers, `.gitattributes` for scripts that must keep `\n`
- Case-insensitive file systems: two files that differ only in case
- Executable bits and shebangs that Windows ignores; signals (`SIGKILL`, `SIGALRM`) that
  do not exist on Windows
- Hard-coded `/tmp`, `~`, `/dev/null`; use `tempfile` and `os.devnull`
