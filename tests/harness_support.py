"""Shared helpers for harness tests: synthetic projects, temporary homes, registries."""
from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import harness_registry  # noqa: E402
import syncode  # noqa: E402


def symlinks_supported(base: Path) -> bool:
    try:
        (base / "probe-link").symlink_to(base)
        (base / "probe-link").unlink()
        return True
    except (OSError, NotImplementedError):
        return False


def git_available() -> bool:
    return shutil.which("git") is not None


GIT_IDENTITY = ("-c", "user.name=SYNCODE tests", "-c", "user.email=tests@syncode.invalid",
                "-c", "commit.gpgsign=false", "-c", "core.autocrlf=false")


def git(root: Path, *args: str) -> str:
    """Run Git in a synthetic repository with a fixed, isolated identity."""
    return subprocess.run(["git", *GIT_IDENTITY, *args], cwd=root, check=True,
                          capture_output=True, text=True).stdout


def commit_all(root: Path, message: str = "snapshot") -> None:
    git(root, "add", "-A")
    git(root, "commit", "-q", "--allow-empty", "--no-verify", "-m", message)


def write(root: Path, relative: str, text: str) -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def config(root: Path, **fields) -> Path:
    data = {"schemaVersion": 1, **fields}
    return write(root, ".syncode/harness.json", json.dumps(data, indent=2) + "\n")


def manifest(harness_id: str, **overrides) -> dict:
    data = {
        "schemaVersion": 1, "id": harness_id, "version": "1.0.0", "title": harness_id.title(),
        "description": f"{harness_id} test harness", "layer": "global", "appliesWhen": None,
        "requires": {}, "conflicts": [],
        "compatibility": {"syncode": ">=0.5.0 <1.0.0", "agents": ["claude", "codex"]},
        "instructions": ["instructions.md"], "agentInstructions": {}, "skills": [],
        "checks": [], "params": {}, "tools": [],
    }
    data.update(overrides)
    return data


def make_registry(root: Path, manifests: list[dict], lock: bool = True) -> Path:
    for data in manifests:
        directory = root / data["id"]
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "harness.json").write_text(json.dumps(data, indent=2), encoding="utf-8")
        (directory / "instructions.md").write_text(f"## {data['id']}\n", encoding="utf-8")
    if lock:
        (root / harness_registry.LOCK_NAME).write_text(
            harness_registry.lock_text(harness_registry.compute_lock(root)), encoding="utf-8")
    return root


class HarnessCase(unittest.TestCase):
    """A temporary workspace with an isolated home and a synthetic project."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name).resolve()
        self.home = self.base / "home"
        self.home.mkdir()
        self.project = self.base / "project"
        self.project.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def git_init(self, root: Path | None = None) -> None:
        if not git_available():
            self.skipTest("git unavailable")
        subprocess.run(["git", "init", "-q", str(root or self.project)], check=True,
                       capture_output=True)

    def cli(self, *args: str, stdin: str | None = None) -> tuple[int, dict | str]:
        """Run the syncode CLI in-process; JSON is parsed when requested."""
        out = io.StringIO()
        old_stdin = sys.stdin
        if stdin is not None:
            sys.stdin = io.TextIOWrapper(io.BytesIO(stdin.encode("utf-8")), encoding="utf-8")
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                code = syncode.main(list(args))
        finally:
            sys.stdin = old_stdin
        text = out.getvalue()
        if "--format" in args and "json" in args:
            return code, json.loads(text)
        return code, text

    def run_project(self, *args: str) -> tuple[int, dict]:
        return self.cli(*args, "--project", str(self.project), "--home", str(self.home),
                        "--format", "json")

    def approve(self) -> None:
        code, doc = self.run_project("trust")
        self.assertEqual(code, 0, doc)
        digest = doc["trust"]["commandsDigest"]
        code, doc = self.run_project("trust", "--approve", digest)
        self.assertEqual(code, 0, doc)


PY = os.path.basename(sys.executable)


def python_command(code: str) -> list[str]:
    """argv running Python code with the current interpreter (absolute path)."""
    return [sys.executable, "-c", code]
