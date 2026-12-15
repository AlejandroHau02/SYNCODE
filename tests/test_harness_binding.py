"""Evidence identity (revalidation RV-01, RV-04, RV-05): every input of the
results is bound, compared by the gate and stable during a run.

Synthetic Git repositories and temporary homes only.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness_support import (  # noqa: E402
    HarnessCase, commit_all, config, git, git_available, python_command, write,
)

import harness_checks  # noqa: E402
import harness_evidence as evidence  # noqa: E402
import harness_runtime as runtime  # noqa: E402

FAKE_KEY = "AKIA" + "ABCDEFGHIJKLMNOP"
SUPPRESSED = f"example = {FAKE_KEY}  # syncode: allow-secret\n"
OK_COMMAND = [{"id": "unit", "kind": "test", "run": python_command("print('ok')")}]


@unittest.skipUnless(git_available(), "git unavailable")
class BindingCase(HarnessCase):
    def setUp(self):
        super().setUp()
        self.git_init()
        write(self.project, "README.md", "# demo\n")
        write(self.project, "AGENTS.md", "# agents\n")
        config(self.project, commands=OK_COMMAND)
        commit_all(self.project, "base")
        self.base_commit = git(self.project, "rev-parse", "HEAD").strip()

    def verify(self, **kwargs):
        facts, resolution = runtime.load(self.project)
        return runtime.verify(facts, resolution, commands_approved=True, **kwargs)

    def record(self, document):
        evidence.write_evidence(self.home, self.project, document)

    def gate(self):
        current, _, _ = runtime.current_binding(self.project)
        return evidence.gate(self.home, current)

    def secrets(self, document):
        return [c for c in document["checks"] if c["id"] == "security.secrets"][0]["status"]


class SuppressionProvenanceTests(BindingCase):
    """RV-01: the commit that authorizes a suppression is part of the evidence."""

    def setUp(self):
        super().setUp()
        write(self.project, "fixture.txt", SUPPRESSED)
        commit_all(self.project, "reviewed fixture")

    def test_head_change_that_revokes_a_suppression_makes_evidence_stale(self):
        # Reproduction on 2e707b1: the gate stayed `accepted` while a fresh
        # verify of the very same working tree was `rejected`.
        document = self.verify()
        self.assertEqual((document["acceptance"]["state"], self.secrets(document)),
                         ("accepted", "passed"))
        self.record(document)
        before = (self.project / "fixture.txt").read_bytes()
        git(self.project, "reset", "--soft", self.base_commit)  # tree untouched
        self.assertEqual((self.project / "fixture.txt").read_bytes(), before)
        verdict = self.gate()
        self.assertEqual(verdict["verdict"], "stale", verdict)
        self.assertTrue(any("HEAD" in r for r in verdict["reasons"]), verdict)
        self.assertEqual(self.verify()["acceptance"]["state"], "rejected")

    def test_legitimate_revalidation_after_a_new_commit_is_accepted(self):
        self.record(self.verify())
        write(self.project, "notes.md", "unrelated\n")
        commit_all(self.project, "unrelated change")
        self.assertEqual(self.gate()["verdict"], "stale")
        document = self.verify()
        self.assertEqual(document["acceptance"]["state"], "accepted", document["acceptance"])
        self.record(document)
        self.assertEqual(self.gate()["verdict"], "accepted")

    def test_head_change_during_validation_is_never_accepted(self):
        moved = []
        real = harness_checks.check_secrets

        def secrets_then_move_head(ctx):
            result = real(ctx)
            git(self.project, "reset", "--soft", self.base_commit)  # HEAD moves mid-run
            moved.append(True)
            return result
        with mock.patch.dict(harness_checks.BUILTINS, {"secrets-scan": secrets_then_move_head}):
            document = self.verify()
        self.assertTrue(moved)
        self.assertEqual(document["acceptance"]["state"], "incomplete")
        self.assertEqual(document["acceptance"]["view"], "inconsistent")
        self.assertIn("HEAD", document["acceptance"]["reason"])
        self.record(document)
        self.assertEqual(self.gate()["verdict"], "stale")

    def test_lookups_use_the_pinned_commit_not_the_moving_head(self):
        facts, _ = runtime.load(self.project)
        pinned = facts.inventory.head
        git(self.project, "reset", "--soft", self.base_commit)
        ctx = harness_checks.Context(self.project, facts.inventory,
                                     snapshot=harness_checks.snapshot(facts.inventory),
                                     observations=[])
        self.assertEqual(pinned, git(self.project, "log", "-1", "--format=%H", "HEAD@{1}").strip())
        self.assertTrue(ctx.committed("fixture.txt"))  # decided against the pinned commit

    def test_replace_refs_cannot_redefine_committed_content(self):
        # A local replace ref can make HEAD look like a commit whose tree holds
        # uncommitted bytes; SYNCODE reads objects as stored.
        smuggled = f"other = {FAKE_KEY}  # syncode: allow-secret\n"
        head = git(self.project, "rev-parse", "HEAD").strip()
        write(self.project, "fixture.txt", smuggled)
        git(self.project, "add", "fixture.txt")
        tree = git(self.project, "write-tree").strip()
        fake = git(self.project, "commit-tree", tree, "-p", head, "-m", "never committed").strip()
        git(self.project, "reset", "-q", "HEAD", "--", "fixture.txt")  # index back to HEAD
        git(self.project, "replace", head, fake)
        self.assertEqual(git(self.project, "show", "HEAD:fixture.txt"), smuggled)
        self.assertEqual(self.secrets(self.verify()), "failed")


class BoundInputsTests(BindingCase):
    """Inputs that change results without changing project bytes."""

    def test_interpreter_version_is_bound(self):
        self.record(self.verify())
        self.assertEqual(self.gate()["verdict"], "accepted")
        fake = mock.Mock(wraps=sys)
        fake.version_info = (9, 99, 0)
        with mock.patch.object(runtime, "sys", fake):
            verdict = self.gate()
        self.assertEqual(verdict["verdict"], "stale")
        self.assertTrue(any("interpreter" in r for r in verdict["reasons"]), verdict)

    def test_change_of_the_resolved_executable_is_bound(self):
        document = self.verify()
        self.record(document)
        other = shutil.which("git") or sys.executable
        with mock.patch.object(evidence, "resolve_executable", return_value=other):
            verdict = self.gate()
        self.assertEqual(verdict["verdict"], "stale")
        self.assertTrue(any("executables" in r for r in verdict["reasons"]), verdict)

    def test_every_bound_field_is_compared_including_new_ones(self):
        self.record(self.verify())
        current, _, _ = runtime.current_binding(self.project)
        current["binding"]["futureInput"] = "x"
        self.assertEqual(evidence.gate(self.home, current)["verdict"], "stale")

    def test_earlier_evidence_schemas_are_never_current(self):
        document = self.verify()
        for version in (1, 2):
            with self.subTest(schema=version):
                old = json.loads(json.dumps(document))
                old["schemaVersion"] = version
                self.record(old)
                verdict = self.gate()
                self.assertEqual(verdict["verdict"], "stale")
                self.assertIn("earlier SYNCODE format", verdict["reasons"][0])


class ValidatorFidelityTests(BindingCase):
    """A required validator judges the bytes the way the tool it stands for does."""

    def syntax(self):
        document = self.verify()
        return [c for c in document["checks"] if c["id"] == "python.syntax"][0]

    def test_python_source_cpython_rejects_is_not_passed(self):
        (self.project / "bad.py").write_bytes(b'x = "\xff"\n')  # invalid UTF-8, no cookie
        commit_all(self.project, "bad")
        self.assertEqual(self.syntax()["status"], "failed")

    def test_encodings_cpython_accepts_are_passed(self):
        (self.project / "bom.py").write_bytes(b"\xef\xbb\xbfx = 1\n")
        (self.project / "latin.py").write_bytes(b"# -*- coding: latin-1 -*-\nx = '\xe9'\n")
        commit_all(self.project, "encodings")
        self.assertEqual(self.syntax()["status"], "passed", self.syntax())

    @unittest.skipUnless(os.name == "posix", "the executable bit is POSIX state")
    def test_executable_bit_is_bound(self):
        write(self.project, "run.sh", "#!/bin/sh\necho ok\n")
        commit_all(self.project, "script")
        self.record(self.verify())
        self.assertEqual(self.gate()["verdict"], "accepted")
        os.chmod(self.project / "run.sh", 0o755)
        self.assertEqual(self.gate()["verdict"], "stale")


class ApprovedResolutionTests(BindingCase):
    """RV-04: the executable approved and bound is the one that runs."""

    def test_runner_never_resolves_again(self):
        marker = self.base / "ran-by.txt"
        config(self.project, commands=[{"id": "unit", "kind": "test", "run": [
            "python", "-c", f"import sys; open({str(marker)!r}, 'w').write(sys.executable)"]}])
        commit_all(self.project, "command")
        resolved = evidence.resolved_commands(runtime.load(self.project)[1].config.commands,
                                              self.project)
        approved = resolved[0]["resolved"]
        self.assertIsNotNone(approved)
        real = harness_checks.resolve_executable

        def only_git(name, root):  # Git (inventory) may be found; the command may not
            if name == "git":
                return real(name, root)
            raise AssertionError("resolved again before running")
        with mock.patch.object(harness_checks, "resolve_executable", only_git):
            facts, resolution = runtime.load(self.project)
            document = runtime.verify(facts, resolution, True, resolved=resolved)
        unit = [c for c in document["checks"] if c["id"] == "project.unit"][0]
        self.assertEqual(unit["status"], "passed", unit)
        self.assertTrue(marker.exists())

    def test_resolution_change_during_the_run_is_inconsistent(self):
        calls = []
        real = evidence.resolve_executable

        def moving(name, root):
            calls.append(name)
            found = real(name, root)
            return found if len(calls) == 1 else (found or "") + ".moved"
        with mock.patch.object(evidence, "resolve_executable", moving):
            document = self.verify()
        self.assertEqual(document["acceptance"]["view"], "inconsistent", document["acceptance"])
        self.assertIn("executables", document["acceptance"]["reason"])

    def test_unavailable_approved_executable_is_an_error_not_a_fallback(self):
        resolved = evidence.resolved_commands(runtime.load(self.project)[1].config.commands,
                                              self.project)
        resolved[0]["resolved"] = str(self.base / "missing" / "python.exe")
        facts, resolution = runtime.load(self.project)
        document = runtime.verify(facts, resolution, True, resolved=resolved)
        unit = [c for c in document["checks"] if c["id"] == "project.unit"][0]
        self.assertEqual(unit["status"], "error", unit)
        self.assertIn("no longer available", unit["summary"])


@unittest.skipUnless(git_available(), "git unavailable")
class PartialCloneTests(HarnessCase):
    """RV-05: inspection never fetches missing objects from a promisor remote."""

    def test_missing_committed_object_is_not_fetched(self):
        source = self.base / "source"
        source.mkdir()
        self.git_init(source)
        write(source, "README.md", "# demo\n")
        write(source, "fixture.txt", SUPPRESSED)
        commit_all(source, "base")
        git(source, "config", "uploadpack.allowFilter", "true")
        clone = self.base / "clone"
        made = subprocess.run(["git", "-c", "protocol.file.allow=always", "clone", "-q",
                               "--filter=blob:none", "--no-checkout", source.as_uri(), str(clone)],
                              capture_output=True)
        if made.returncode:
            self.skipTest("partial clone unsupported here")
        git(clone, "-c", "protocol.file.allow=always", "sparse-checkout", "set", "--no-cone",
            "/README.md")
        git(clone, "-c", "protocol.file.allow=always", "checkout", "-q")
        oid = git(source, "rev-parse", "HEAD:fixture.txt").strip()

        def present() -> bool:
            env = dict(os.environ, GIT_NO_LAZY_FETCH="1")
            return subprocess.run(["git", "cat-file", "-e", oid], cwd=clone, env=env,
                                  capture_output=True).returncode == 0
        self.assertFalse(present())
        (clone / "fixture.txt").write_text(SUPPRESSED, encoding="utf-8")
        facts, resolution = runtime.load(clone)
        document = runtime.verify(facts, resolution, commands_approved=False, run_commands=False)
        self.assertFalse(present(), "the object was fetched during verification")
        secrets = [c for c in document["checks"] if c["id"] == "security.secrets"][0]
        self.assertEqual(secrets["status"], "failed")  # an absent object never authorizes


if __name__ == "__main__":
    unittest.main()
