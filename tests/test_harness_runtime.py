"""Harness Runtime: discovery, layered composition, locked policies and validators."""
from __future__ import annotations

import json
import sys
import unittest

import sys as _sys
from pathlib import Path as _Path

_sys.path.insert(0, str(_Path(__file__).resolve().parent))
from harness_support import HarnessCase, commit_all, config, git_available, python_command, write

import harness_runtime as runtime
from harness_runtime import acceptance

FAKE_KEY = "AKIA" + "ABCDEFGHIJKLMNOP"   # assembled at runtime: no literal secret in this file


def applied(resolution):
    return {a.harness.id: a.reason for a in resolution.applied}


class DiscoveryTests(HarnessCase):
    def resolve(self):
        return runtime.load(self.project)[1]

    def test_project_without_identifiable_framework_gets_only_global_harnesses(self):
        write(self.project, "notes.txt", "hello\n")
        resolution = self.resolve()
        self.assertEqual(set(applied(resolution)),
                         {"engineering-core", "architecture", "testing", "security", "git",
                          "documentation"})
        self.assertIn({"id": "python", "reason": "appliesWhen did not match"}, resolution.excluded)

    def test_python_node_and_frontend_projects(self):
        write(self.project, "pyproject.toml", "[project]\nname='x'\n")
        write(self.project, "web/package.json", "{}")  # not at the root: no node match
        write(self.project, "web/index.html", "<html lang='en'></html>")
        reasons = applied(self.resolve())
        self.assertEqual(reasons["python"], "matched file pyproject.toml")
        self.assertEqual(reasons["frontend"], "matched *.html files")
        self.assertNotIn("node", reasons)

    def test_explicit_enable_and_disable(self):
        write(self.project, "app.py", "x = 1\n")
        config(self.project, harnesses={"enable": ["node"], "disable": ["documentation"]})
        resolution = self.resolve()
        reasons = applied(resolution)
        self.assertEqual(reasons["node"], "enabled by project configuration")
        self.assertNotIn("documentation", reasons)
        self.assertNotIn("docs.readme", [c.id for c in resolution.checks])

    def test_global_harnesses_come_first_and_resolution_is_deterministic(self):
        write(self.project, "app.py", "x = 1\n")
        first = self.resolve().explain()
        second = self.resolve().explain()
        self.assertEqual(first, second)
        layers = [h["layer"] for h in first["harnesses"]]
        self.assertEqual(layers, sorted(layers, key=lambda layer: layer != "global"))

    @unittest.skipUnless(git_available(), "git unavailable")
    def test_git_inventory_respects_gitignore_and_skips_nested_repositories(self):
        self.git_init()
        write(self.project, ".gitignore", "build/\n")
        write(self.project, "build/out.py", "this is not python(\n")
        write(self.project, "src/ok.py", "x = 1\n")
        nested = self.project / "vendor"
        nested.mkdir()
        self.git_init(nested)
        write(nested, "bad.py", "def (\n")
        facts, resolution = runtime.load(self.project)
        self.assertEqual(facts.inventory.source, "git")
        self.assertIn("src/ok.py", facts.inventory.files)
        self.assertNotIn("build/out.py", facts.inventory.files)
        self.assertFalse(any(f.startswith("vendor/") for f in facts.inventory.files))


class CompositionTests(HarnessCase):
    def assert_code(self, code, **fields):
        config(self.project, **fields)
        with self.assertRaises(Exception) as caught:
            runtime.load(self.project)
        self.assertEqual(getattr(caught.exception, "code", None), code, caught.exception)

    def test_locked_policy_cannot_be_disabled_or_downgraded(self):
        self.assert_code("policy-locked", harnesses={"disable": ["security"]})
        self.assert_code("policy-locked", checks={"security.secrets": {"severity": "off"}})
        self.assert_code("policy-locked", checks={"security.env-files": {"severity": "advisory"}})
        # Params of a harness with locked checks are part of its policy:
        # maxFileBytes=0 would otherwise make the secrets scan skip every file.
        self.assert_code("policy-locked", params={"security": {"maxFileBytes": 0}})
        self.assert_code("policy-locked", params={"security": {"maxFileBytes": 2048}})

    def test_required_dependency_cannot_be_disabled(self):
        self.assert_code("harness-conflict", harnesses={"disable": ["engineering-core"]})

    def test_contradictory_and_invalid_configurations(self):
        self.assert_code("project-config-invalid",
                         harnesses={"enable": ["node"], "disable": ["node"]})
        self.assert_code("harness-unknown", harnesses={"enable": ["ghost"]})
        self.assert_code("harness-unknown", checks={"ghost.check": {"severity": "off"}})
        self.assert_code("harness-unknown", harnesses={"enable": ["python"]},
                         params={"python": {"ghost": 1}})
        self.assert_code("project-config-invalid", harnesses={"enable": ["python"]},
                         params={"python": {"maxFiles": "many"}})
        self.assert_code("project-config-invalid", commands=[{"id": "t", "kind": "test",
                                                              "run": "pytest"}])
        self.assert_code("project-config-invalid", hooks={"stop": True})
        self.assert_code("harness-incompatible", syncode=">=9.0.0")

    def test_corrupt_configuration_files(self):
        write(self.project, ".syncode/harness.json", "{not json")
        with self.assertRaises(runtime.HarnessError):
            runtime.load(self.project)
        write(self.project, ".syncode/harness.json", json.dumps({"schemaVersion": 2}))
        with self.assertRaises(runtime.HarnessError):
            runtime.load(self.project)
        write(self.project, ".syncode/harness.json", "x" * (runtime.MAX_CONFIG_BYTES + 1))
        with self.assertRaises(runtime.HarnessError):
            runtime.load(self.project)

    def test_project_layer_overrides_are_annotated(self):
        config(self.project, checks={"docs.readme": {"severity": "required"},
                                     "testing.declared": {"severity": "advisory"}},
               harnesses={"enable": ["python"]}, params={"python": {"maxFiles": 2048}})
        explained = runtime.load(self.project)[1].explain()
        checks = {c["id"]: c for c in explained["checks"]}
        self.assertEqual((checks["docs.readme"]["severity"], checks["docs.readme"]["source"]),
                         ("required", "project"))
        self.assertEqual(checks["security.secrets"]["source"], "global:security")
        self.assertEqual(explained["params"]["python"]["maxFiles"],
                         {"value": 2048, "source": "project"})


class AcceptanceTests(unittest.TestCase):
    def r(self, status, severity="required"):
        return {"id": f"c.{status}-{severity}", "severity": severity, "status": status}

    def test_states(self):
        self.assertEqual(acceptance([self.r("passed")])["state"], "accepted")
        self.assertEqual(acceptance([self.r("passed"), self.r("failed")])["state"], "rejected")
        for status in ("error", "blocked", "unsupported"):
            self.assertEqual(acceptance([self.r("passed"), self.r(status)])["state"], "incomplete")
        # Advisory failures never block; skipped required checks never count as passing.
        self.assertEqual(acceptance([self.r("passed"), self.r("failed", "advisory")])["state"],
                         "accepted")
        self.assertEqual(acceptance([self.r("skipped")])["state"], "incomplete")
        # ...not even next to a passing one (e.g. node enabled without package.json).
        mixed = acceptance([self.r("passed"), self.r("skipped")])
        self.assertEqual((mixed["state"], mixed["unresolved"]), ("incomplete", ["c.skipped-required"]))
        self.assertEqual(acceptance([self.r("passed"), self.r("skipped", "advisory")])["state"],
                         "accepted")
        self.assertEqual(acceptance([])["state"], "incomplete")


class ValidatorTests(HarnessCase):
    """Reproducible defects that the harness controls must detect."""

    def verify(self, approved=True):
        facts, resolution = runtime.load(self.project)
        return runtime.verify(facts, resolution, approved)

    def checks(self, document):
        return {c["id"]: c for c in document["checks"]}

    def baseline(self, commands=None):
        write(self.project, "README.md", "# demo\n")
        config(self.project, commands=commands if commands is not None else [
            {"id": "unit", "kind": "test", "run": python_command("print('ok')")}])

    def test_clean_project_is_accepted(self):
        self.baseline()
        write(self.project, "src/app.py", "def f():\n    return 1\n")
        document = self.verify()
        self.assertEqual(document["acceptance"]["state"], "accepted", document["checks"])

    def test_python_syntax_error_is_rejected_with_location(self):
        self.baseline()
        write(self.project, "src/broken.py", "def f(:\n    pass\n")
        document = self.verify()
        check = self.checks(document)["python.syntax"]
        self.assertEqual((document["acceptance"]["state"], check["status"]), ("rejected", "failed"))
        self.assertTrue(any(d.startswith("src/broken.py:1") for d in check["details"]))

    def test_python_files_are_compiled_never_executed(self):
        self.baseline()
        marker = self.base / "executed.txt"
        write(self.project, "evil.py", f"open({str(marker)!r}, 'w').write('x')\n")
        self.verify()
        self.assertFalse(marker.exists())

    def test_secret_is_detected_without_disclosing_it(self):
        self.baseline()
        write(self.project, "settings.py", f"KEY = '{FAKE_KEY}'\n")
        document = self.verify()
        check = self.checks(document)["security.secrets"]
        self.assertEqual(check["status"], "failed")
        self.assertEqual(check["details"], ["settings.py:1: aws-access-key-id"])
        self.assertNotIn(FAKE_KEY, json.dumps(document))

    def test_suppression_counts_only_in_committed_content(self):
        # HD-10: a suppression must be attributable to a reviewed commit; an
        # agent adding the marker next to a live credential does not pass.
        self.git_init()
        self.baseline()
        write(self.project, "fixture.py", f"KEY = '{FAKE_KEY}'  # syncode: allow-secret\n")
        check = self.checks(self.verify())["security.secrets"]
        self.assertEqual(check["status"], "failed")
        self.assertIn("suppression not honoured", check["details"][0])
        commit_all(self.project)
        check = self.checks(self.verify())["security.secrets"]
        self.assertEqual(check["status"], "passed")
        self.assertIn("1 suppressed", check["summary"])
        self.assertEqual(check["details"], ["fixture.py:1: aws-access-key-id "
                                            "(suppressed in committed content)"])

    def test_env_file_and_conflict_markers(self):
        self.baseline()
        write(self.project, ".env", "TOKEN=x\n")
        write(self.project, ".env.example", "TOKEN=\n")
        write(self.project, "merge.txt", "a\n<<<<<<< HEAD\nb\n=======\nc\n>>>>>>> other\n")
        checks = self.checks(self.verify())
        self.assertEqual(checks["security.env-files"]["details"], [".env: tracked or not ignored"])
        self.assertEqual(checks["git.conflict-markers"]["details"], ["merge.txt:2"])

    def test_node_placeholder_test_script_is_reported(self):
        self.baseline()
        write(self.project, "package.json",
              json.dumps({"name": "x", "scripts": {"test": "echo \"Error: no test specified\""}}))
        checks = self.checks(self.verify())
        self.assertEqual(checks["node.package-json"]["status"], "passed")
        self.assertEqual(checks["node.test-script"]["status"], "failed")
        write(self.project, "package.json", "{broken")
        self.assertEqual(self.checks(self.verify())["node.package-json"]["status"], "failed")

    def test_html_without_lang(self):
        self.baseline()
        write(self.project, "index.html", "<!doctype html><html><body></body></html>")
        self.assertEqual(self.checks(self.verify())["frontend.html-lang"]["status"], "failed")

    def test_missing_test_declaration_rejects(self):
        self.baseline(commands=[])
        document = self.verify()
        self.assertEqual(document["acceptance"]["state"], "rejected")
        self.assertEqual(document["acceptance"]["failed"], ["testing.declared"])

    def test_unapproved_commands_are_blocked_never_run(self):
        marker = self.base / "ran.txt"
        self.baseline([{"id": "unit", "kind": "test",
                        "run": python_command(f"open({str(marker)!r}, 'w')")}])
        document = self.verify(approved=False)
        self.assertEqual(self.checks(document)["project.unit"]["status"], "blocked")
        self.assertEqual(document["acceptance"]["state"], "incomplete")
        self.assertFalse(marker.exists())

    def test_failing_missing_and_slow_commands(self):
        self.baseline([
            {"id": "fails", "kind": "test", "run": python_command("import sys; sys.exit(4)")},
            {"id": "missing", "kind": "lint", "run": ["definitely-not-a-real-tool-xyz"]},
            {"id": "slow", "kind": "check", "run": python_command("import time; time.sleep(5)"),
             "timeout": 1},
        ])
        checks = self.checks(self.verify())
        self.assertEqual((checks["project.fails"]["status"], checks["project.fails"]["summary"][:6]),
                         ("failed", "exit 4"))
        self.assertEqual(checks["project.missing"]["status"], "error")
        self.assertEqual(checks["project.slow"]["status"], "error")

    def test_files_changed_during_verification_make_it_incomplete(self):
        self.baseline([{"id": "unit", "kind": "test",
                        "run": python_command("open('generated.txt', 'w').write('x')")}])
        document = self.verify()
        self.assertEqual(document["acceptance"]["state"], "incomplete")
        self.assertIn("changed during verification", document["acceptance"]["reason"])
        self.assertEqual(document["acceptance"]["view"], "inconsistent")
        self.assertFalse(document["binding"]["content"]["consistent"])

    def test_disabled_check_is_skipped_not_passed(self):
        self.baseline()
        config(self.project, checks={"docs.readme": {"severity": "off"}},
               commands=[{"id": "unit", "kind": "test", "run": python_command("pass")}])
        check = self.checks(self.verify())["docs.readme"]
        self.assertEqual((check["status"], check["severity"]), ("skipped", "off"))

    def test_pyproject_validation_is_unsupported_without_tomllib(self):
        self.baseline()
        write(self.project, "pyproject.toml", "[project\n")
        status = self.checks(self.verify())["python.pyproject"]["status"]
        self.assertEqual(status, "failed" if sys.version_info >= (3, 11) else "unsupported")

    def test_verification_is_deterministic(self):
        self.baseline()
        write(self.project, "a.py", "x = 1\n")
        first, second = self.verify(), self.verify()
        for doc in (first, second):
            doc.pop("createdAt")
            for check in doc["checks"]:
                if check["id"].startswith("project."):
                    check["summary"] = check["summary"].split(" in ")[0]
        self.assertEqual(first, second)


if __name__ == "__main__":
    unittest.main()
