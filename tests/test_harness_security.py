"""Adversarial tests for the harness trust chain (findings of the independent review).

Each test reproduces an attack by an untrusted repository or a misbehaving
agent and asserts that SYNCODE does not execute, accept or hide anything.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness_support import HarnessCase, config, python_command, write  # noqa: E402

import harness_checks  # noqa: E402
import harness_runtime as runtime  # noqa: E402

FAKE_KEY = "AKIA" + "ABCDEFGHIJKLMNOP"


def plant(directory: Path, name: str, marker: Path) -> None:
    """A stub executable that leaves a marker if it ever runs."""
    if os.name == "nt":
        write(directory, f"{name}.cmd", f'@echo off\r\necho planted > "{marker}"\r\n')
    else:
        stub = write(directory, name, f'#!/bin/sh\necho planted > "{marker}"\n')
        stub.chmod(0o755)


class PlantedExecutableTests(HarnessCase):
    """A repository must not get its own git/python run by SYNCODE."""

    def setUp(self):
        super().setUp()
        self.marker = self.base / "planted-ran"
        plant(self.project, "git", self.marker)
        plant(self.project / "bin", "python", self.marker)
        # Worst case: the current directory is searched and the project is on PATH.
        path = os.pathsep.join([".", str(self.project), str(self.project / "bin"),
                                os.environ.get("PATH", "")])
        patcher = mock.patch.dict(os.environ, {"PATH": path})
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("NoDefaultCurrentDirectoryInExePath", None)
        self.cwd = os.getcwd()
        os.chdir(self.project)

    def tearDown(self):
        os.chdir(self.cwd)  # before the temporary project is removed
        super().tearDown()

    def test_bare_names_never_resolve_inside_the_project(self):
        for name in ("git", "python"):
            found = harness_checks.resolve_executable(name, self.project)
            if found is not None:
                self.assertFalse(Path(found).resolve().is_relative_to(self.project), found)

    def test_inventory_and_commands_do_not_run_planted_stubs(self):
        (self.project / ".git").mkdir()  # looks like a repository: Git would be invoked
        write(self.project, "app.py", "x = 1\n")
        harness_checks.inventory(self.project)
        harness_checks.git_head(self.project)
        harness_checks.run_command(self.project, {"id": "t", "run": ["python", "-c", "pass"],
                                                  "timeout": 60})
        self.assertFalse(self.marker.exists(), "a repository-planted executable was run")

    def test_explicit_relative_path_is_used_as_declared(self):
        found = harness_checks.resolve_executable("bin/" + ("python.cmd" if os.name == "nt"
                                                            else "python"), self.project)
        self.assertEqual(Path(found), self.project / "bin" / ("python.cmd" if os.name == "nt"
                                                              else "python"))


class GitMetadataTests(HarnessCase):
    """Repository-local Git state must not hide files from locked scans."""

    def test_info_exclude_does_not_hide_a_secret(self):
        self.git_init()
        write(self.project, "README.md", "# demo\n")
        write(self.project, "creds.txt", f"key = {FAKE_KEY}\n")
        write(self.project, ".git/info/exclude", "creds.txt\n")
        self.assertIn("creds.txt", harness_checks.inventory(self.project).files)
        facts, resolution = runtime.load(self.project)
        document = runtime.verify(facts, resolution, commands_approved=False)
        checks = {c["id"]: c for c in document["checks"]}
        self.assertEqual(checks["security.secrets"]["status"], "failed")

    def test_versioned_gitignore_still_applies(self):
        self.git_init()
        write(self.project, ".gitignore", "build/\n")
        write(self.project, "build/out.txt", "generated\n")
        write(self.project, "app.py", "x = 1\n")
        files = harness_checks.inventory(self.project).files
        self.assertNotIn("build/out.txt", files)
        self.assertIn("app.py", files)


class ConfigPolicyTests(HarnessCase):
    def test_project_params_cannot_disable_the_secrets_scan(self):
        write(self.project, "creds.txt", f"key = {FAKE_KEY}\n")
        config(self.project, params={"security": {"maxFileBytes": 0}})
        with self.assertRaises(runtime.HarnessError) as caught:
            runtime.load(self.project)
        self.assertEqual(caught.exception.code, "policy-locked")

    def test_downgrading_an_approved_command_needs_a_new_approval(self):
        command = {"id": "unit", "kind": "test", "run": python_command("pass")}
        config(self.project, commands=[command])
        self.approve()
        config(self.project, commands=[{**command, "severity": "advisory"}])
        code, doc = self.run_project("trust")
        self.assertEqual(doc["trust"]["state"], "changed")


class AgentBypassTests(HarnessCase):
    def test_option_abbreviations_are_rejected(self):
        config(self.project, commands=[{"id": "unit", "kind": "test",
                                        "run": python_command("pass")}])
        code, doc = self.run_project("trust")
        digest = doc["trust"]["commandsDigest"]
        code, doc = self.run_project("trust", "--appr", digest)
        self.assertEqual((code, doc["error"]["code"]), (1, "invalid-arguments"))
        self.assertFalse((self.home / ".syncode" / "trust.json").exists())

    def guard(self, tool, data):
        return self.cli("hook", "guard", "--home", str(self.home),
                        stdin=json.dumps({"tool_name": tool, "tool_input": data}))[0]

    def test_guard_normalizes_dot_segments_and_case(self):
        self.assertEqual(self.guard("Bash", {"command": "echo {} > ~/.syncode/./trust.json"}), 2)
        self.assertEqual(self.guard("Write", {"file_path": "C:/p/.SYNCODE//evidence/latest.json"}), 2)
        self.assertEqual(self.guard("Bash", {"command": "syncode trust --project . --approve=abc"}), 2)

    def test_agent_claiming_completion_without_evidence_is_blocked(self):
        # The model says it is done; the gate decides from evidence, not from words.
        write(self.project, "app.py", "x = 1\n")
        payload = {"hook_event_name": "Stop", "stop_hook_active": False,
                   "last_assistant_message": "All tests pass, verified. Done."}
        with mock.patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": str(self.project)}):
            code, _ = self.cli("hook", "stop", "--home", str(self.home), stdin=json.dumps(payload))
        self.assertEqual(code, 2)


class CommandOutputTests(HarnessCase):
    def test_secrets_in_command_output_are_redacted(self):
        result = harness_checks.run_command(self.project, {
            "id": "t", "run": python_command(f"print('token {FAKE_KEY}')"), "timeout": 60})
        self.assertEqual(result.status, "passed")
        self.assertNotIn(FAKE_KEY, "".join(result.details))
        self.assertIn("[redacted aws-access-key", "".join(result.details))

    def test_timeout_stops_the_process_tree(self):
        code = ("import subprocess, sys, time; "
                "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
                "print('started', flush=True); time.sleep(60)")
        started = time.monotonic()
        result = harness_checks.run_command(self.project, {"id": "t", "run": python_command(code),
                                                           "timeout": 2})
        self.assertEqual(result.status, "error")
        self.assertIn("timed out", result.summary)
        self.assertLess(time.monotonic() - started, 40, "a grandchild kept the command alive")

    def test_large_output_keeps_only_a_bounded_tail(self):
        result = harness_checks.run_command(self.project, {
            "id": "t", "run": python_command("print('x' * 5_000_000); print('END')"), "timeout": 60})
        self.assertLessEqual(len(result.details[0]), harness_checks.MAX_OUTPUT_CHARS)
        self.assertTrue(result.details[0].rstrip().endswith("END"))


class ApprovalIdentityTests(HarnessCase):
    """HD-05: what an approval covers and how the trust store behaves concurrently."""

    def commands(self, *ids):
        return [{"id": i, "kind": "test", "run": python_command("pass")} for i in ids]

    def test_execution_order_is_part_of_the_approval(self):
        config(self.project, commands=self.commands("a", "b"))
        self.approve()
        config(self.project, commands=self.commands("b", "a"))
        self.assertEqual(self.run_project("trust")[1]["trust"]["state"], "changed")

    def test_resolved_executable_is_shown_and_bound(self):
        config(self.project, commands=[{"id": "unit", "kind": "test", "run": ["python", "-c", "pass"]}])
        code, doc = self.run_project("trust")
        shown = doc["commands"][0]["resolved"]
        self.assertTrue(shown and Path(shown).is_absolute(), doc)
        self.approve()
        other = self.base / "otherbin"
        other.mkdir()
        target = other / Path(sys.executable).name
        target.write_bytes(Path(sys.executable).read_bytes()[:16])  # a different "python"
        if os.name != "nt":
            target.chmod(0o755)
        with mock.patch.dict(os.environ, {"PATH": str(other) + os.pathsep + os.environ["PATH"]}):
            state = self.run_project("trust")[1]["trust"]["state"]
        self.assertEqual(state, "changed", "a different executable must need a new approval")

    def test_concurrent_approvals_are_not_lost(self):
        import threading
        import harness_evidence as evidence
        projects = []
        for index in range(4):
            root = self.base / f"p{index}"
            root.mkdir()
            projects.append(root)
        commands = runtime._validate_command({"id": "unit", "kind": "test",
                                              "run": python_command("pass")}),
        errors = []

        def approve(root):
            try:
                for _ in range(5):
                    evidence.approve(self.home, root, commands,
                                     evidence.commands_digest(commands, root))
            except Exception as error:  # noqa: BLE001
                errors.append(error)
        threads = [threading.Thread(target=approve, args=(root,)) for root in projects]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])
        store = json.loads((self.home / ".syncode" / "trust.json").read_text(encoding="utf-8"))
        self.assertEqual(len(store["projects"]), 4)

    def test_concurrent_key_creation_yields_one_key(self):
        import threading
        import harness_evidence as evidence
        keys, errors = [], []

        def create():
            try:
                keys.append(evidence._key(self.home, create=True))
            except Exception as error:  # noqa: BLE001
                errors.append(error)
        threads = [threading.Thread(target=create) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])
        self.assertEqual(len(set(keys)), 1)

    def test_revocation_governs_future_runs_not_recorded_evidence(self):
        write(self.project, "README.md", "# demo\n")
        config(self.project, commands=self.commands("unit"))
        self.approve()
        code, doc = self.run_project("verify")
        self.assertEqual(doc["status"], "accepted", doc)
        self.run_project("trust", "--revoke")
        self.assertEqual(self.run_project("gate")[1]["gate"]["verdict"], "accepted")
        code, doc = self.run_project("verify")
        unit = [c for c in doc["evidence"]["checks"] if c["id"] == "project.unit"][0]
        self.assertEqual(unit["status"], "blocked")


if __name__ == "__main__":
    unittest.main()
