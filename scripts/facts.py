#!/usr/bin/env python3
"""crev facts: collect the facts a code review needs before it starts.

Languages, manifests, test and lint commands that are already configured, entry
points, CI files, Windows support claims, unpinned dependencies and the largest
source files. It reads files only; it never runs the project or installs anything.

Standard library only, Python 3.8+, macOS / Linux / Windows.
Exit codes: 0 success, 3 usage or runtime error.
"""

import argparse
import fnmatch
import json
import os
import re
import shutil
import subprocess
import sys

SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "env", "__pycache__", ".mypy_cache",
             ".pytest_cache", ".ruff_cache", ".tox", "dist", "build", ".next", ".idea", "target",
             "vendor", "coverage", ".cache"}

LANGUAGES = {
    ".py": "Python", ".pyi": "Python", ".js": "JavaScript", ".mjs": "JavaScript",
    ".cjs": "JavaScript", ".jsx": "JavaScript", ".ts": "TypeScript", ".tsx": "TypeScript",
    ".sh": "Shell", ".bash": "Shell", ".zsh": "Shell", ".ps1": "PowerShell", ".bat": "Batch",
    ".cmd": "Batch", ".go": "Go", ".rs": "Rust", ".java": "Java", ".kt": "Kotlin",
    ".rb": "Ruby", ".php": "PHP", ".cs": "C#", ".c": "C", ".h": "C", ".cpp": "C++",
    ".hpp": "C++", ".cc": "C++", ".swift": "Swift", ".sql": "SQL", ".html": "HTML",
    ".css": "CSS", ".scss": "CSS", ".vue": "Vue", ".svelte": "Svelte", ".ipynb": "Notebook",
}
SOURCE_LANGS = {"Python", "JavaScript", "TypeScript", "Shell", "PowerShell", "Go", "Rust", "Java",
                "Kotlin", "Ruby", "PHP", "C#", "C", "C++", "Swift", "Vue", "Svelte"}

MANIFESTS = ["pyproject.toml", "setup.py", "setup.cfg", "requirements*.txt", "Pipfile",
             "poetry.lock", "uv.lock", "package.json", "package-lock.json", "pnpm-lock.yaml",
             "yarn.lock", "go.mod", "Cargo.toml", "Gemfile", "pom.xml", "build.gradle*",
             "composer.json", "Dockerfile", "docker-compose*.yml", "compose*.yml", "Makefile",
             "tox.ini", "noxfile.py", "Procfile", "render.yaml", "vercel.json", "netlify.toml"]

CI_GLOBS = [".github/workflows/*.yml", ".github/workflows/*.yaml", ".gitlab-ci.yml",
            ".circleci/config.yml", "azure-pipelines.yml", ".travis.yml", "Jenkinsfile"]

# (tool, file globs, section marker inside pyproject/setup.cfg/tox.ini, command)
LINTERS = [
    ("ruff", ["ruff.toml", ".ruff.toml"], r"^\[tool\.ruff", "ruff check ."),
    ("flake8", [".flake8"], r"^\[flake8\]", "flake8"),
    ("pylint", [".pylintrc", "pylintrc"], r"^\[tool\.pylint", "pylint <package>"),
    ("mypy", ["mypy.ini", ".mypy.ini"], r"^\[(tool\.)?mypy", "mypy ."),
    ("pyright", ["pyrightconfig.json"], r"^\[tool\.pyright", "pyright"),
    ("black", [], r"^\[tool\.black", "black --check ."),
    ("eslint", ["eslint.config.*", ".eslintrc", ".eslintrc.*"], None, "npx eslint ."),
    ("prettier", [".prettierrc", ".prettierrc.*", "prettier.config.*"], None, "npx prettier --check ."),
    ("tsc", ["tsconfig.json"], None, "npx tsc --noEmit"),
    ("shellcheck", [".shellcheckrc"], None, "shellcheck <files>"),
    ("pre-commit", [".pre-commit-config.yaml"], None, "pre-commit run --all-files"),
]

NPM_DEFAULT_TEST = "no test specified"
WINDOWS_CLAIM = re.compile(r"(?i)\bwindows\b|powershell|\bpy -3\b|\$env:")
MAIN_GUARD = re.compile(r"""^if\s+__name__\s*==\s*['"]__main__['"]\s*:""", re.M)
WEB_APP = re.compile(r"\b(FastAPI|Flask|Starlette|Django|express)\s*\(")
PINNED = re.compile(r"(==|===|~=|@\s*\S+|\.whl\b|\.tar\.gz\b)")


def git(root, *args):
    try:
        out = subprocess.run(["git", "-C", root] + list(args), capture_output=True, check=False)
    except OSError:
        return None
    if out.returncode != 0:
        return None
    return out.stdout.decode("utf-8", errors="replace")


def list_files(root):
    # Tracked plus untracked-but-not-ignored: what would be published.
    out = git(root, "ls-files", "-co", "--exclude-standard", "-z")
    if out is not None:
        files = {f for f in out.split("\0") if f}
        return sorted(f for f in files if os.path.isfile(os.path.join(root, f))), True
    files = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for name in filenames:
            files.append(os.path.relpath(os.path.join(dirpath, name), root).replace(os.sep, "/"))
    return sorted(files), False


def read(root, rel, limit=2 * 1024 * 1024):
    try:
        with open(os.path.join(root, rel), "rb") as fh:
            data = fh.read(limit)
    except OSError:
        return ""
    if b"\0" in data[:8192]:
        return ""
    return data.decode("utf-8", errors="replace")


def match_any(rel, globs):
    base = rel.rsplit("/", 1)[-1]
    return any(fnmatch.fnmatch(rel, g) or ("/" not in g and fnmatch.fnmatch(base, g)) for g in globs)


def toml_section(text, name):
    """Return the raw lines of one TOML/INI section, without a TOML parser (3.8 has none)."""
    lines, inside = [], False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            inside = stripped.strip("[]").strip() == name
            continue
        if inside:
            lines.append(line)
    return lines


def key_values(lines):
    out = {}
    for line in lines:
        m = re.match(r"""\s*["']?([A-Za-z0-9_.\-]+)["']?\s*=\s*["']([^"']+)["']""", line)
        if m:
            out[m.group(1)] = m.group(2)
    return out


VENV_TOOLS = ("pytest", "ruff", "flake8", "pylint", "mypy", "pyright", "black", "bandit")


def find_venv(root):
    for name in (".venv", "venv", "env"):
        for rel in (os.path.join(name, "bin", "python"), os.path.join(name, "Scripts", "python.exe")):
            if os.path.isfile(os.path.join(root, rel)):
                return rel.replace(os.sep, "/")
    return None


def tool_in(root, folder, tool):
    # A tool installed inside the project (virtualenv or node_modules/.bin) counts as available.
    for name in (tool, tool + ".exe", tool + ".cmd"):
        path = os.path.join(root, folder, name)
        if os.path.isfile(path):
            return os.path.relpath(path, root).replace(os.sep, "/")
    return None


def is_test_path(rel):
    return bool(re.search(r"(^|/)(tests?|__tests__|spec)/|(^|/)test_[^/]*\.py$|_test\.py$|\.(test|spec)\.", rel))


def collect(root):
    files, is_git = list_files(root)
    top = [f for f in files if "/" not in f]
    texts = {}

    def text(rel):
        if rel not in texts:
            texts[rel] = read(root, rel)
        return texts[rel]

    facts = {"root": os.path.basename(os.path.abspath(root)) or root, "git": is_git, "files": len(files)}

    # Languages and the largest source files (review priority).
    langs, sizes = {}, []
    for rel in files:
        ext = os.path.splitext(rel)[1].lower()
        lang = LANGUAGES.get(ext)
        if not lang:
            continue
        langs[lang] = langs.get(lang, 0) + 1
        if lang in SOURCE_LANGS:
            sizes.append((text(rel).count("\n"), rel))
    facts["languages"] = dict(sorted(langs.items(), key=lambda kv: (-kv[1], kv[0])))
    facts["largest_source_files"] = ["{} ({} lines)".format(r, n) for n, r in sorted(sizes, reverse=True)[:10]]

    facts["manifests"] = [f for f in files if match_any(f, MANIFESTS) and f.count("/") <= 2]
    facts["ci"] = [f for f in files if match_any(f, CI_GLOBS)]

    pyproject = text("pyproject.toml") if "pyproject.toml" in files else ""
    setup_cfg = text("setup.cfg") if "setup.cfg" in files else ""
    tox_ini = text("tox.ini") if "tox.ini" in files else ""
    config_text = "\n".join((pyproject, setup_cfg, tox_ini))

    # Test commands that the project already configures.
    tests = []
    py_tests = [f for f in files if f.endswith(".py") and re.search(r"(^|/)(test_[^/]*|[^/]*_test)\.py$", f)]
    js_tests = [f for f in files if re.search(r"\.(test|spec)\.[cm]?[jt]sx?$", f)]
    requirements = [f for f in files if fnmatch.fnmatch(f.rsplit("/", 1)[-1], "requirements*.txt")]
    req_text = "\n".join(text(r) for r in requirements)
    uses_pytest = ("pytest.ini" in files or "conftest.py" in files or any(f.endswith("/conftest.py") for f in files)
                   or re.search(r"^\[tool\.pytest|^\[tool:pytest\]|^\[pytest\]", config_text, re.M)
                   or re.search(r"(?im)^\s*pytest\b", req_text) or "pytest" in pyproject)
    if py_tests:
        if uses_pytest:
            tests.append("pytest -q -p no:cacheprovider")
        else:
            dirs = sorted({f.split("/", 1)[0] for f in py_tests if "/" in f})
            start = dirs[0] if len(dirs) == 1 else "."
            tests.append("python -m unittest discover -s {}".format(start))
    facts["test_files"] = {"python": len(py_tests), "js_ts": len(js_tests)}

    packages = {}
    for rel in files:
        if rel.rsplit("/", 1)[-1] != "package.json" or rel.count("/") > 2 or "node_modules/" in rel:
            continue
        try:
            data = json.loads(text(rel) or "{}")
        except ValueError:
            continue
        if not isinstance(data, dict):
            continue
        packages[rel] = data
        prefix = "" if rel == "package.json" else "(cd {} && ".format(rel.rsplit("/", 1)[0])
        suffix = "" if not prefix else ")"
        scripts = data.get("scripts") or {}
        for name in ("test", "lint", "typecheck", "check"):
            cmd = scripts.get(name)
            if cmd and NPM_DEFAULT_TEST not in cmd:
                tests.append("{}npm run {}{}".format(prefix, name, suffix))

    if "Makefile" in top:
        targets = re.findall(r"^([A-Za-z][\w\-]*)\s*:(?!=)", text("Makefile"), re.M)
        for name in ("test", "check", "lint"):
            if name in targets:
                tests.append("make " + name)
    if "go.mod" in top:
        tests.append("go test ./...")
    if "Cargo.toml" in top:
        tests.append("cargo test")
    facts["test_commands"] = tests

    linters = []
    for tool, globs, marker, cmd in LINTERS:
        found = any(match_any(f, globs) for f in top) if globs else False
        if not found and marker and re.search(marker, config_text, re.M):
            found = True
        if not found and tool in ("eslint", "prettier", "tsc"):
            for data in packages.values():
                deps = {}
                deps.update(data.get("dependencies") or {})
                deps.update(data.get("devDependencies") or {})
                if (tool == "tsc" and "typescript" in deps) or tool in deps:
                    found = True
        if found:
            local = None
            for pkg in [""] + sorted({r.rsplit("/", 1)[0] for r in packages if "/" in r}):
                local = local or tool_in(root, os.path.join(pkg, "node_modules", ".bin"), tool)
            linters.append({"tool": tool, "command": cmd, "on_path": shutil.which(tool) is not None,
                            "local": local})
    facts["linters"] = linters
    venv = find_venv(root)
    facts["venv"] = venv
    facts["venv_tools"] = []
    if venv:
        bindir = venv.rsplit("/", 1)[0]
        facts["venv_tools"] = [t for t in VENV_TOOLS if tool_in(root, bindir, t)]

    # Entry points: how the project is run.
    entry = []
    for name, value in key_values(toml_section(pyproject, "project.scripts")).items():
        entry.append("console script {} -> {}".format(name, value))
    for name, value in key_values(toml_section(pyproject, "tool.poetry.scripts")).items():
        entry.append("console script {} -> {}".format(name, value))
    if "setup.py" in files:
        for m in re.finditer(r"""["']([\w\-]+)\s*=\s*([\w.]+:[\w.]+)["']""", text("setup.py")):
            entry.append("console script {} -> {}".format(m.group(1), m.group(2)))
    for rel, data in packages.items():
        bins = data.get("bin")
        if isinstance(bins, str):
            entry.append("{} bin -> {}".format(rel, bins))
        elif isinstance(bins, dict):
            entry.extend("{} bin {} -> {}".format(rel, k, v) for k, v in bins.items())
        for key in ("main", "module"):
            if isinstance(data.get(key), str):
                entry.append("{} {} -> {}".format(rel, key, data[key]))
        for key in ("start", "dev", "serve"):
            cmd = (data.get("scripts") or {}).get(key)
            if cmd:
                entry.append("{} npm run {} -> {}".format(rel, key, cmd))
    for rel in files:
        if rel.endswith(".py"):
            body = text(rel)
            if is_test_path(rel):
                continue
            if rel.endswith("__main__.py") or MAIN_GUARD.search(body):
                entry.append("python main guard -> " + rel)
            m = WEB_APP.search(body)
            if m:
                entry.append("{} app -> {}".format(m.group(1), rel))
        elif rel.rsplit("/", 1)[-1] in ("Dockerfile", "Procfile"):
            for line in text(rel).splitlines():
                if re.match(r"\s*(CMD|ENTRYPOINT|web:|worker:)", line):
                    entry.append("{} -> {}".format(rel, line.strip()))
    facts["entry_points"] = entry[:40]

    # Python version claims and dependency pinning.
    claims = []
    m = re.search(r"""requires-python\s*=\s*["']([^"']+)""", pyproject)
    if m:
        claims.append("requires-python " + m.group(1))
    if "setup.py" in files:
        m = re.search(r"""python_requires\s*=\s*["']([^"']+)""", text("setup.py"))
        if m:
            claims.append("python_requires " + m.group(1))
    for rel in files:
        if rel.endswith(("README.md", "README.rst", "README")) and rel.count("/") == 0:
            m = re.search(r"(?i)python\s*(3\.\d+)\s*\+|python\s*>=\s*(3\.\d+)", text(rel))
            if m:
                claims.append("{} says Python {}+".format(rel, m.group(1) or m.group(2)))
    facts["python_version_claims"] = claims

    unpinned = []
    for rel in requirements:
        for line in text(rel).splitlines():
            line = line.split("#", 1)[0].strip()
            if not line or line.startswith(("-", "git+", "http://", "https://", "file:")):
                continue
            if not PINNED.search(line):
                unpinned.append("{}: {}".format(rel, line))
    facts["unpinned_requirements"] = unpinned[:40]

    # Windows claims: decides whether cross-platform findings matter.
    windows = []
    for rel in files:
        if rel.lower().endswith((".md", ".rst", ".txt")) and rel.count("/") <= 1:
            for number, line in enumerate(text(rel).splitlines(), start=1):
                if WINDOWS_CLAIM.search(line):
                    windows.append("{}:{}".format(rel, number))
                    break
    facts["windows_claimed_in"] = windows[:10]
    facts["readme"] = [f for f in top if f.lower().startswith("readme")]
    return facts


def render(facts):
    out = []

    def line(label, value):
        if isinstance(value, list):
            value = ", ".join(value) if value else "none"
        elif isinstance(value, dict):
            value = ", ".join("{} {}".format(k, v) for k, v in value.items()) or "none"
        elif value is None:
            value = "none"
        out.append("{:<24} {}".format(label + ":", value))

    line("repository", "{} ({} files, git: {})".format(facts["root"], facts["files"], "yes" if facts["git"] else "no"))
    line("languages", facts["languages"])
    line("manifests", facts["manifests"])
    line("ci", facts["ci"])
    line("test files", facts["test_files"])
    line("test commands", facts["test_commands"])
    line("linters", ["{} ({}{})".format(l["tool"], l["command"], ", local " + l["local"] if l["local"]
                                         else "" if l["on_path"] else ", not installed")
                     for l in facts["linters"]])
    line("virtualenv", facts["venv"])
    line("tools in virtualenv", facts["venv_tools"])
    line("python version claims", facts["python_version_claims"])
    line("windows claimed in", facts["windows_claimed_in"])
    line("readme", facts["readme"])
    out.append("entry points:")
    out.extend("  " + e for e in facts["entry_points"] or ["none found"])
    out.append("largest source files:")
    out.extend("  " + e for e in facts["largest_source_files"] or ["none"])
    out.append("unpinned requirements:")
    out.extend("  " + e for e in facts["unpinned_requirements"] or ["none"])
    return "\n".join(out)


class Parser(argparse.ArgumentParser):
    # argparse exits with 2 on a usage error; this script documents 3.
    def error(self, message):
        self.print_usage(sys.stderr)
        print("crev facts: " + message, file=sys.stderr)
        raise SystemExit(3)


def main(argv=None):
    # Paths may contain characters a Windows console code page cannot encode.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(errors="backslashreplace")
            except ValueError:
                pass
    parser = Parser(description="Collect repository facts for a code review.")
    parser.add_argument("path", nargs="?", default=".")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    root = os.path.abspath(args.path)
    if not os.path.isdir(root):
        print("crev facts: not a directory: {}".format(root), file=sys.stderr)
        return 3
    facts = collect(root)
    if args.json:
        print(json.dumps(facts, indent=2, ensure_ascii=False))
    else:
        print(render(facts))
    return 0


if __name__ == "__main__":
    sys.exit(main())
