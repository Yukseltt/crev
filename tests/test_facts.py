"""Tests for scripts/facts.py. Every test builds a throwaway repository in a temp dir."""

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import facts  # noqa: E402


def run(root, *extra):
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = facts.main([root, "--json"] + list(extra))
    return code, json.loads(buf.getvalue())


class Repo:
    def __init__(self, git=True):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        if git:
            self.sh("init", "-q")

    def sh(self, *args):
        subprocess.run(["git", "-C", self.root] + list(args), check=True, capture_output=True)

    def write(self, rel, text=""):
        path = os.path.join(self.root, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)

    def close(self):
        self.tmp.cleanup()


class FactsTests(unittest.TestCase):
    def setUp(self):
        self.repo = Repo()

    def tearDown(self):
        self.repo.close()

    def test_empty_repository(self):
        code, f = run(self.repo.root)
        self.assertEqual(code, 0)
        self.assertEqual((f["files"], f["languages"], f["test_commands"], f["entry_points"]), (0, {}, [], []))

    def test_unittest_project_without_pytest(self):
        self.repo.write("scripts/tool.py", "import sys\n\nif __name__ == '__main__':\n    sys.exit(0)\n")
        self.repo.write("tests/test_tool.py", "import unittest\n\nif __name__ == '__main__':\n    unittest.main()\n")
        _, f = run(self.repo.root)
        self.assertEqual(f["test_commands"], ["python -m unittest discover -s tests"])
        # Test files are not entry points even with a main guard.
        self.assertEqual(f["entry_points"], ["python main guard -> scripts/tool.py"])
        self.assertEqual(f["languages"], {"Python": 2})

    def test_pytest_detected_from_config_and_requirements(self):
        for config in (("pytest.ini", "[pytest]\n"), ("requirements-dev.txt", "pytest==8.0\n"),
                       ("pyproject.toml", "[tool.pytest.ini_options]\naddopts = '-q'\n")):
            repo = Repo()
            try:
                repo.write(*config)
                repo.write("tests/test_a.py", "def test_a():\n    assert 1\n")
                _, f = run(repo.root)
                self.assertEqual(f["test_commands"], ["pytest -q -p no:cacheprovider"], config[0])
            finally:
                repo.close()

    def test_npm_default_test_script_is_ignored(self):
        self.repo.write("package.json", json.dumps({"scripts": {"test": "echo \"Error: no test specified\" && exit 1",
                                                                "lint": "eslint ."}}))
        _, f = run(self.repo.root)
        self.assertEqual(f["test_commands"], ["npm run lint"])

    def test_nested_frontend_package_and_local_tool(self):
        self.repo.write("frontend/package.json", json.dumps({
            "scripts": {"test": "vitest run", "dev": "vite"},
            "devDependencies": {"typescript": "5.0.0"},
            "bin": {"mycli": "bin/cli.js"},
        }))
        self.repo.write("frontend/node_modules/.bin/tsc", "")
        self.repo.write(".gitignore", "node_modules/\n")
        _, f = run(self.repo.root)
        self.assertIn("(cd frontend && npm run test)", f["test_commands"])
        tsc = [l for l in f["linters"] if l["tool"] == "tsc"]
        self.assertEqual(tsc[0]["local"], "frontend/node_modules/.bin/tsc")
        self.assertIn("frontend/package.json bin mycli -> bin/cli.js", f["entry_points"])
        self.assertIn("frontend/package.json npm run dev -> vite", f["entry_points"])

    def test_malformed_package_json_does_not_crash(self):
        self.repo.write("package.json", "{not json")
        self.repo.write("other/package.json", "[1, 2]")
        code, f = run(self.repo.root)
        self.assertEqual((code, f["test_commands"]), (0, []))

    def test_pyproject_scripts_linters_and_python_claim(self):
        self.repo.write("pyproject.toml", "\n".join([
            "[project]", 'name = "x"', 'requires-python = ">=3.8"', "",
            "[project.scripts]", 'xcli = "x.cli:main"', "",
            "[tool.ruff]", "line-length = 100", "",
            "[tool.mypy]", "strict = true", "",
        ]))
        _, f = run(self.repo.root)
        self.assertIn("console script xcli -> x.cli:main", f["entry_points"])
        self.assertEqual({l["tool"] for l in f["linters"]}, {"ruff", "mypy"})
        self.assertEqual(f["python_version_claims"], ["requires-python >=3.8"])

    def test_web_app_and_dockerfile_entry_points(self):
        self.repo.write("app/main.py", "from fastapi import FastAPI\napp = FastAPI()\n")
        self.repo.write("tests/conftest.py", "from fastapi import FastAPI\napp = FastAPI()\n")
        self.repo.write("Dockerfile", "FROM python:3.11\nCMD [\"uvicorn\", \"app.main:app\"]\n")
        _, f = run(self.repo.root)
        self.assertIn("FastAPI app -> app/main.py", f["entry_points"])
        self.assertIn('Dockerfile -> CMD ["uvicorn", "app.main:app"]', f["entry_points"])
        self.assertFalse(any("tests/" in e for e in f["entry_points"]))

    def test_unpinned_requirements(self):
        self.repo.write("requirements.txt", "\n".join([
            "fastapi==0.110.0", "httpx>=0.27", "requests", "# comment", "-r base.txt",
            "pydantic~=2.6  # pinned compatible", "git+https://example.com/x.git", "",
        ]))
        _, f = run(self.repo.root)
        self.assertEqual(f["unpinned_requirements"], ["requirements.txt: httpx>=0.27", "requirements.txt: requests"])

    def test_windows_claim_found_in_readme(self):
        self.repo.write("README.md", "# x\n\nInstall:\n\n```powershell\npy -3 x.py\n```\n")
        self.repo.write("docs/deep/nested/notes.md", "Windows\n")
        _, f = run(self.repo.root)
        self.assertEqual(f["windows_claimed_in"], ["README.md:5"])

    def test_gitignored_files_are_not_counted(self):
        self.repo.write(".gitignore", "build/\n")
        self.repo.write("build/gen.py", "x = 1\n")
        self.repo.write("src/a.py", "x = 1\n")
        _, f = run(self.repo.root)
        self.assertEqual(f["languages"], {"Python": 1})

    def test_non_git_directory_skips_vendor_dirs(self):
        repo = Repo(git=False)
        try:
            repo.write("a.js", "x\n")
            repo.write("node_modules/lib/b.js", "x\n")
            repo.write(".venv/lib/c.py", "x\n")
            _, f = run(repo.root)
            self.assertEqual((f["git"], f["languages"]), (False, {"JavaScript": 1}))
        finally:
            repo.close()

    def test_virtualenv_tools(self):
        bindir = "Scripts" if os.name == "nt" else "bin"
        exe = ".exe" if os.name == "nt" else ""
        self.repo.write(".gitignore", ".venv/\n")
        self.repo.write(".venv/{}/python{}".format(bindir, exe))
        self.repo.write(".venv/{}/ruff{}".format(bindir, exe))
        _, f = run(self.repo.root)
        self.assertEqual(f["venv_tools"], ["ruff"])
        self.assertTrue(f["venv"].startswith(".venv/"))

    def test_binary_and_unicode_files(self):
        path = os.path.join(self.repo.root, "blob.py")
        with open(path, "wb") as fh:
            fh.write(b"\x00\x01\xff" * 100)
        self.repo.write("şirket/ağ.py", "if __name__ == '__main__':\n    pass\n")
        code, f = run(self.repo.root)
        self.assertEqual(code, 0)
        self.assertIn("python main guard -> şirket/ağ.py", f["entry_points"])

    def test_text_output_ends_with_sections(self):
        self.repo.write("a.py", "x = 1\n")
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(facts.main([self.repo.root]), 0)
        out = buf.getvalue()
        self.assertTrue(out.startswith("repository:"))
        self.assertIn("unpinned requirements:\n  none", out)

    def test_missing_directory_and_bad_flag_return_3(self):
        err = io.StringIO()
        with redirect_stderr(err):
            self.assertEqual(facts.main([os.path.join(self.repo.root, "nope")]), 3)
            with self.assertRaises(SystemExit) as ctx:
                facts.main(["--no-such-flag"])
        self.assertEqual(ctx.exception.code, 3)


class SelfFacts(unittest.TestCase):
    def test_this_repository(self):
        root = os.path.join(os.path.dirname(__file__), "..")
        code, f = run(root)
        self.assertEqual(code, 0)
        self.assertIn("python -m unittest discover -s tests", f["test_commands"])


if __name__ == "__main__":
    unittest.main()
