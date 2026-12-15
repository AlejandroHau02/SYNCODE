"""Global harness without `project init` (audit HD-09): read-only inspection and
the opt-in SessionStart context. Synthetic projects and temporary homes only."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness_support import HarnessCase, config, python_command, write  # noqa: E402

import harness_adapters as adapters  # noqa: E402
import harness_registry as reg  # noqa: E402


class GlobalCase(HarnessCase):
    def snapshot(self):
        files = {p: p.read_bytes() for p in sorted(self.base.rglob("*")) if p.is_file()}
        return files, sorted(p for p in self.base.rglob("*"))


class InspectTests(GlobalCase):
    def test_inspect_finds_the_repository_from_a_subdirectory_and_writes_nothing(self):
        self.git_init()
        write(self.project, "pkg/app.py", "x = 1\n")
        write(self.project, "pkg/page.html", "<html><body></body></html>\n")
        before = self.snapshot()
        code, doc = self.cli("inspect", "--project", str(self.project / "pkg"),
                             "--home", str(self.home), "--format", "json")
        self.assertEqual(code, 0, doc)
        self.assertEqual(Path(doc["root"]), self.project)
        self.assertEqual(doc["foundBy"], "Git repository")
        checks = {c["id"]: c["status"] for c in doc["inspection"]["checks"]}
        self.assertEqual(checks["python.syntax"], "passed")
        self.assertEqual(checks["frontend.html-lang"], "failed")   # validated with no init
        self.assertEqual(doc["gate"]["verdict"], "no-evidence")
        self.assertEqual(doc["summary"]["acceptance"], "not-evaluated")
        self.assertFalse(doc["summary"]["testsRun"])
        self.assertIn("testing.declared", doc["summary"]["requiredFindings"])
        self.assertEqual(self.snapshot(), before)

    def test_inspect_never_runs_project_commands_even_when_approved(self):
        marker = self.base / "ran.txt"
        config(self.project, commands=[{
            "id": "unit", "kind": "test", "severity": "required", "timeout": 30,
            "run": python_command(f"open({str(marker)!r}, 'w').write('x')")}])
        self.approve()
        code, doc = self.cli("inspect", "--project", str(self.project), "--home", str(self.home),
                             "--format", "json")
        self.assertEqual(code, 0, doc)
        self.assertFalse(marker.exists())
        unit = [c for c in doc["inspection"]["checks"] if c["id"] == "project.unit"][0]
        self.assertEqual(unit["status"], "blocked")
        self.assertFalse((self.home / ".syncode" / "evidence").exists())
        self.assertFalse((self.project / ".syncode" / "evidence").exists())


class SessionHookTests(GlobalCase):
    def session(self, payload, *extra):
        return self.cli("hook", "session", "--home", str(self.home), *extra,
                        stdin=json.dumps(payload))

    def test_session_context_names_the_project_and_the_acceptance_command(self):
        self.git_init()
        write(self.project, "src/app.py", "x = 1\n")
        before = self.snapshot()
        code, text = self.session({"cwd": str(self.project / "src")})
        self.assertEqual(code, 0)
        self.assertIn(str(self.project), text)
        self.assertIn("python", text)
        self.assertIn("verify --project", text)
        self.assertIn("no-evidence", text)
        self.assertEqual(self.snapshot(), before)

    def test_session_hook_never_blocks(self):
        for payload in ({"cwd": str(self.base / "missing")}, {"cwd": 5}, {}):
            code, _ = self.session(payload)
            self.assertEqual(code, 0, payload)
        code, _ = self.cli("hook", "session", "--home", str(self.home), stdin="not json")
        self.assertEqual(code, 0)


class HookRenderingTests(unittest.TestCase):
    def test_installed_handlers_are_scoped_and_fail_closed_where_supported(self):
        claude = adapters.claude_hooks(["py", "s/syncode.py"], ["--project", "C:/p"])
        for event in ("Stop", "PreToolUse"):
            handler = claude[event][0]["hooks"][0]
            self.assertEqual(handler["onFailure"], "block")
            self.assertIn("--project C:/p", handler["command"])
        codex = adapters.codex_hooks(["py", "s/syncode.py"], ["--project", "C:/p"])
        self.assertIn("--project C:/p", json.dumps(codex))

    def test_global_instructions_load_the_registry_like_the_runtime(self):
        text = adapters.global_instructions("claude")
        registry = reg.load_registry(reg.HARNESS_DIR, adapters.BUILTIN_NAMES)
        heads = [h.instructions.strip().splitlines()[0] for h in adapters._global_order(registry)
                 if h.instructions.strip()]
        positions = [text.index(head) for head in heads]
        self.assertGreater(len(positions), 3)
        self.assertEqual(positions, sorted(positions))


if __name__ == "__main__":
    unittest.main()
