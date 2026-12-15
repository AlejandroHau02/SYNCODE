"""Regression tests for the hardening audit P1 findings (HD-01, HD-02) and HD-10.

HD-01: exclusion rules must come from committed ``.gitignore`` files; rules of
unknown provenance can hide files from locked scans and make the inventory
incomplete instead. HD-02: evidence must describe the exact view validators
read; a view that changed during verification never yields current evidence.

Every scenario uses inert names and fake credentials in temporary repositories.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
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
OK_COMMAND = [{"id": "unit", "kind": "test", "run": python_command("print('ok')")}]


@unittest.skipUnless(git_available(), "git unavailable")
class RuleProvenanceTests(HarnessCase):
    """HD-01: which .gitignore rules may exclude files from the inventory."""

    def setUp(self):
        super().setUp()
        self.git_init()
        write(self.project, "README.md", "# demo\n")
        config(self.project, commands=OK_COMMAND)
        commit_all(self.project, "base")

    def inv(self):
        return harness_checks.inventory(self.project)

    def assert_untrusted(self, inv, rule):
        self.assertFalse(inv.complete, inv)
        self.assertTrue(any(rule in problem for problem in inv.problems), inv.problems)

    def test_untracked_self_ignoring_rule_cannot_certify_a_hidden_secret(self):
        # Reproduction: before the fix this inventory was complete, the secret
        # was invisible to security.secrets and verify returned `accepted`.
        write(self.project, "src/.gitignore", "*\n")
        write(self.project, "src/creds.txt", f"key = {FAKE_KEY}\n")
        inv = self.inv()
        self.assertNotIn("src/creds.txt", inv.files)
        self.assert_untrusted(inv, "src/.gitignore")
        facts, resolution = runtime.load(self.project)
        document = runtime.verify(facts, resolution, commands_approved=True)
        self.assertNotEqual(document["acceptance"]["state"], "accepted")
        evidence.write_evidence(self.home, self.project, document)
        current, _, _ = runtime.current_binding(self.project)
        self.assertEqual(evidence.gate(self.home, current)["verdict"], "stale")

    def test_skip_worktree_rule_staged_but_missing_on_disk_is_untrusted(self):
        # Review finding: Git reads a skip-worktree rule file from the index.
        write(self.project, ".gitignore", "build/\n")
        commit_all(self.project, "rules")
        write(self.project, ".gitignore", "build/\n*.pem\n")
        git(self.project, "add", ".gitignore")
        git(self.project, "update-index", "--skip-worktree", ".gitignore")
        (self.project / ".gitignore").unlink()
        write(self.project, "key.pem", f"key = {FAKE_KEY}\n")
        self.assert_untrusted(self.inv(), ".gitignore (missing from disk")

    def test_committed_rule_deleted_from_disk_is_not_a_problem(self):
        write(self.project, ".gitignore", "build/\n")
        commit_all(self.project, "rules")
        (self.project / ".gitignore").unlink()
        self.assertTrue(self.inv().complete, self.inv().problems)

    @unittest.skipUnless(os.path.normcase("A") == "a", "case-insensitive file system")
    def test_case_variant_rule_file_is_untrusted(self):
        write(self.project, "d/.GITIGNORE", "secret.txt\n")
        write(self.project, "d/secret.txt", f"key = {FAKE_KEY}\n")
        self.assert_untrusted(self.inv(), "d/.GITIGNORE")

    def test_syncode_state_rules_only_cover_runtime_paths(self):
        write(self.project, ".syncode/.gitignore", harness_checks.STATE_GITIGNORE)
        write(self.project, ".syncode/notes/evidence/aws.txt", "x\n")
        write(self.project, ".syncode/project.lock.pem", "x\n")
        write(self.project, ".syncode/evidence/latest.json", "{}\n")
        inv = self.inv()
        self.assertTrue(inv.complete, inv.problems)
        self.assertIn(".syncode/notes/evidence/aws.txt", inv.files)
        self.assertIn(".syncode/project.lock.pem", inv.files)
        self.assertNotIn(".syncode/evidence/latest.json", inv.files)

    def test_legacy_untracked_state_rules_are_flagged_and_migrated_by_init(self):
        write(self.project, ".syncode/.gitignore", harness_checks.LEGACY_STATE_GITIGNORE)
        self.assert_untrusted(self.inv(), "earlier SYNCODE")
        import harness_project
        harness_project.init(self.project)
        self.assertEqual((self.project / ".syncode/.gitignore").read_text("utf-8"),
                         harness_checks.STATE_GITIGNORE)
        self.assertTrue(self.inv().complete, self.inv().problems)

    def test_committed_runtime_state_is_a_visible_problem(self):
        write(self.project, ".syncode/evidence/notes.txt", f"key = {FAKE_KEY}\n")
        git(self.project, "add", "-f", ".syncode/evidence/notes.txt")
        commit_all(self.project, "forced")
        self.assert_untrusted(self.inv(), "runtime state is committed")

    def test_submodule_is_counted_not_dropped_silently(self):
        inner = self.base / "inner"
        inner.mkdir()
        self.git_init(inner)
        write(inner, "b.txt", "b\n")
        commit_all(inner, "inner")
        git(self.project, "-c", "protocol.file.allow=always", "submodule", "add", "-q",
            str(inner), "sub")
        inv = self.inv()
        self.assertIn(("submodule", 1), inv.excluded)
        self.assertFalse([f for f in inv.files if f.startswith("sub/")])

    def test_modified_committed_rule_is_untrusted(self):
        write(self.project, ".gitignore", "build/\n")
        commit_all(self.project)
        write(self.project, ".gitignore", "build/\nsecret.txt\n")
        self.assert_untrusted(self.inv(), ".gitignore")

    def test_staged_but_uncommitted_rule_is_untrusted(self):
        write(self.project, ".gitignore", "secret.txt\n")
        git(self.project, "add", ".gitignore")
        self.assert_untrusted(self.inv(), ".gitignore")

    def test_committed_rules_apply_and_keep_the_inventory_complete(self):
        write(self.project, ".gitignore", "build/\n")
        write(self.project, "build/out.txt", "generated\n")
        write(self.project, "app.py", "x = 1\n")
        commit_all(self.project)
        inv = self.inv()
        self.assertTrue(inv.complete, inv.problems)
        self.assertNotIn("build/out.txt", inv.files)
        self.assertIn("app.py", inv.files)
        self.assertEqual([path for path, _ in inv.rules], [".gitignore"])

    def test_rule_hidden_by_a_committed_parent_rule_is_still_detected(self):
        write(self.project, ".gitignore", ".gitignore\n")  # ignores every nested rule file
        git(self.project, "add", "-f", ".gitignore")
        commit_all(self.project)
        write(self.project, "sub/.gitignore", "*\n")
        write(self.project, "sub/creds.txt", f"key = {FAKE_KEY}\n")
        self.assert_untrusted(self.inv(), "sub/.gitignore")

    def test_rules_inside_ignored_directories_are_not_consulted(self):
        write(self.project, ".gitignore", "node_modules/\n")
        commit_all(self.project)
        write(self.project, "node_modules/pkg/.gitignore", "*\n")
        write(self.project, "node_modules/pkg/index.js", "module.exports = 1\n")
        inv = self.inv()
        self.assertTrue(inv.complete, inv.problems)
        self.assertNotIn("node_modules/pkg/index.js", inv.files)

    def test_crlf_checkout_of_a_committed_rule_is_trusted(self):
        write(self.project, ".gitignore", "build/\n")
        commit_all(self.project)
        (self.project / ".gitignore").write_bytes(b"build/\r\n")
        self.assertTrue(self.inv().complete)

    def test_local_exclude_sources_never_apply(self):
        write(self.project, "creds.txt", f"key = {FAKE_KEY}\n")
        write(self.project, ".git/info/exclude", "creds.txt\n")
        excludes = write(self.base, "global-excludes", "creds.txt\n")
        git(self.project, "config", "core.excludesFile", str(excludes))
        inv = self.inv()
        self.assertIn("creds.txt", inv.files)
        self.assertTrue(inv.complete)

    def test_syncode_generated_rule_files_are_recognized(self):
        runtime_dir = self.project / ".syncode"
        write(self.project, ".syncode/.gitignore", harness_checks.STATE_GITIGNORE)
        write(self.project, ".syncode/evidence/.gitignore", harness_checks.EVIDENCE_GITIGNORE)
        self.assertTrue(self.inv().complete, self.inv().problems)
        write(self.project, ".syncode/.gitignore", harness_checks.STATE_GITIGNORE + "harness.json\n")
        self.assert_untrusted(self.inv(), ".syncode/.gitignore")
        self.assertTrue(runtime_dir.is_dir())

    def test_nested_repository_is_excluded_and_counted(self):
        nested = self.project / "vendor-repo"
        nested.mkdir()
        self.git_init(nested)
        write(nested, "inner.txt", "inner\n")
        inv = self.inv()
        self.assertNotIn("vendor-repo/inner.txt", inv.files)
        self.assertEqual(dict(inv.excluded).get("nested-repository"), 1)

    def test_listing_bound_stops_git_before_reading_everything(self):
        for index in range(30):
            write(self.project, f"many/f{index}.txt", "x\n")
        with mock.patch.object(harness_checks, "MAX_LISTED", 10):
            inv = self.inv()
        self.assertFalse(inv.complete)
        self.assertTrue(any("more than" in p for p in inv.problems), inv.problems)


@unittest.skipUnless(git_available(), "git unavailable")
class RepositoryStateTests(HarnessCase):
    def test_repository_without_commits(self):
        self.git_init()
        write(self.project, "app.py", "x = 1\n")
        self.assertTrue(harness_checks.inventory(self.project).complete)
        write(self.project, ".gitignore", "build/\n")  # nothing in HEAD can vouch for it
        inv = harness_checks.inventory(self.project)
        self.assertFalse(inv.complete)
        self.assertTrue(inv.git)

    def test_git_failure_in_a_marked_repository_is_visible(self):
        (self.project / ".git").mkdir()  # a marker Git does not accept as a repository
        write(self.project, "app.py", "x = 1\n")
        inv = harness_checks.inventory(self.project)
        self.assertEqual((inv.source, inv.git, inv.complete), ("walk", False, False))
        result = harness_checks.check_git_repository(harness_checks.Context(self.project, inv))
        self.assertEqual(result.status, "error")


class ViewIdentityTests(HarnessCase):
    """HD-02: the evidence identity is the view the validators actually read."""

    def setUp(self):
        super().setUp()
        write(self.project, "README.md", "# demo\n")
        self.app = write(self.project, "app.py", "x = 1\n")
        past = 1_600_000_000_000_000_000
        os.utime(self.app, ns=(past, past))
        config(self.project, commands=OK_COMMAND)

    def during(self, action):
        """Run ``action`` while the conflict-markers validator executes."""
        original = harness_checks.BUILTINS["conflict-markers"]

        def wrapped(ctx):
            action()
            return original(ctx)
        return mock.patch.dict(harness_checks.BUILTINS, {"conflict-markers": wrapped})

    def verify(self):
        facts, resolution = runtime.load(self.project)
        return runtime.verify(facts, resolution, commands_approved=True)

    def gate_after(self, document):
        evidence.write_evidence(self.home, self.project, document)
        current, _, _ = runtime.current_binding(self.project)
        return evidence.gate(self.home, current)

    def assert_indeterminate(self, document, fragment):
        acceptance = document["acceptance"]
        self.assertEqual((acceptance["state"], acceptance["view"]), ("incomplete", "inconsistent"))
        self.assertIn(fragment, acceptance["reason"])
        self.assertFalse(document["binding"]["content"]["consistent"])
        self.assertEqual(self.gate_after(document)["verdict"], "stale")

    def test_stable_view_is_accepted_and_current(self):
        document = self.verify()
        self.assertEqual(document["acceptance"]["state"], "accepted", document["acceptance"])
        self.assertEqual(self.gate_after(document)["verdict"], "accepted")

    def test_bytes_changed_and_restored_with_timestamps_during_a_read(self):
        # ABA with restored mtime: equal end digests and stats; only the bound
        # read reveals that a validator saw other bytes. Before the fix: accepted.
        original = self.app.read_bytes()
        stat = self.app.stat()

        def tamper():
            self.app.write_bytes(b"<<<<<<< HEAD\n")
        restore_after = harness_checks.BUILTINS["conflict-markers"]

        def wrapped(ctx):
            tamper()
            try:
                return restore_after(ctx)
            finally:
                self.app.write_bytes(original)
                os.utime(self.app, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        with mock.patch.dict(harness_checks.BUILTINS, {"conflict-markers": wrapped}):
            document = self.verify()
        self.assert_indeterminate(document, "changed while validators read them")

    def test_command_that_rewrites_and_restores_a_file(self):
        code = ("from pathlib import Path; p = Path('app.py'); o = p.read_bytes(); "
                "p.write_bytes(b'x = 2\\n'); p.write_bytes(o)")
        config(self.project, commands=[{"id": "unit", "kind": "test", "run": python_command(code)}])
        self.assert_indeterminate(self.verify(), "rewritten during verification")

    def test_configuration_changed_during_verification(self):
        def change():
            config(self.project, commands=OK_COMMAND, checks={"docs.readme": {"severity": "off"}})
        with self.during(change):
            document = self.verify()
        self.assert_indeterminate(document, "project configuration changed")

    def test_file_added_during_verification(self):
        with self.during(lambda: write(self.project, "late.py", "y = 1\n")):
            document = self.verify()
        self.assert_indeterminate(document, "project files changed")

    def test_rejected_result_from_a_changing_view_is_not_current_evidence(self):
        write(self.project, "broken.py", "def (\n")
        with self.during(lambda: write(self.project, "late.txt", "z\n")):
            document = self.verify()
        self.assertEqual(document["acceptance"]["observed"], "rejected")
        self.assert_indeterminate(document, "project files changed")
        payload = json.dumps({"stop_hook_active": False, "cwd": str(self.project)})
        code, _ = self.cli("hook", "stop", "--project", str(self.project),
                           "--home", str(self.home), stdin=payload)
        self.assertEqual(code, 2, "an indeterminate result must not let the agent stop")

    def test_earlier_evidence_format_is_stale_not_current(self):
        document = self.verify()
        path = evidence.write_evidence(self.home, self.project, document)
        signed = json.loads(path.read_text(encoding="utf-8"))
        body = {k: v for k, v in signed.items() if k != "mac"}
        body["schemaVersion"] = 1
        body["mac"] = evidence.sign(body, evidence._key(self.home, create=False))
        path.write_text(json.dumps(body), encoding="utf-8")
        current, _, _ = runtime.current_binding(self.project)
        result = evidence.gate(self.home, current)
        self.assertEqual(result["verdict"], "stale")
        self.assertIn("earlier SYNCODE format", result["reasons"][0])

    @unittest.skipUnless(git_available(), "git unavailable")
    def test_head_is_bound_and_a_new_commit_needs_reverification(self):
        # RV-01: rule provenance and suppressions are decided against HEAD, so
        # HEAD is part of the evidence; a legitimate re-verification restores it.
        self.git_init()
        commit_all(self.project, "before")
        document = self.verify()
        self.assertEqual(document["acceptance"]["state"], "accepted", document["acceptance"])
        head = git(self.project, "rev-parse", "HEAD").strip()
        self.assertEqual(document["binding"]["inventory"]["head"], head)
        evidence.write_evidence(self.home, self.project, document)
        commit_all(self.project, "history only, same tree")
        current, _, _ = runtime.current_binding(self.project)
        verdict = evidence.gate(self.home, current)
        self.assertEqual(verdict["verdict"], "stale")
        self.assertTrue(any("HEAD" in r for r in verdict["reasons"]), verdict)
        evidence.write_evidence(self.home, self.project, self.verify())
        current, _, _ = runtime.current_binding(self.project)
        self.assertEqual(evidence.gate(self.home, current)["verdict"], "accepted")


class CoverageTests(HarnessCase):
    """HD-10: reduced coverage is explicit, never a silent pass."""

    def ctx(self):
        inv = harness_checks.inventory(self.project)
        return harness_checks.Context(self.project, inv, snapshot=harness_checks.snapshot(inv),
                                      observations=[])

    @unittest.skipUnless(os.name == "nt", "junctions are a Windows feature")
    def test_junction_is_recorded_and_never_followed(self):
        import subprocess
        outside = self.base / "outside"
        write(outside, "creds.txt", f"key = {FAKE_KEY}\n")
        write(self.project, "app.py", "x = 1\n")
        made = subprocess.run(["cmd", "/C", "mklink", "/J", str(self.project / "linked"),
                               str(outside)], capture_output=True)
        if made.returncode:
            self.skipTest("could not create a junction")
        for repository in (False, True):
            with self.subTest(git=repository):
                if repository:
                    self.git_init()
                inv = harness_checks.inventory(self.project)
                self.assertFalse([f for f in inv.files if f.startswith("linked/")])
                if not repository:
                    self.assertIn("linked", inv.links)
                result = harness_checks.check_secrets(self.ctx())
                self.assertEqual(result.status, "passed", result.details)

    def test_secret_beyond_the_old_size_limit_is_found(self):
        write(self.project, "big.txt", "a" * (2 * 1024 * 1024) + f"\nkey = {FAKE_KEY}\n")
        result = harness_checks.check_secrets(self.ctx())
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.details, ["big.txt:2: aws-access-key-id"])

    def test_secret_in_a_very_long_line_is_found(self):
        write(self.project, "min.js", "a" * (3 * 1024 * 1024) + f" {FAKE_KEY} " + "b" * 10)
        self.assertEqual(harness_checks.check_secrets(self.ctx()).status, "failed")

    def test_binary_files_are_skipped_by_declared_policy(self):
        (self.project / "blob.bin").write_bytes(b"\0\1" + FAKE_KEY.encode())
        write(self.project, "ok.txt", "fine\n")
        result = harness_checks.check_secrets(self.ctx())
        self.assertEqual(result.status, "passed")
        self.assertIn("1 binary file(s) skipped by policy", result.summary)

    def test_unreadable_file_makes_locked_scan_an_error(self):
        write(self.project, "a.txt", "fine\n")
        ctx = self.ctx()
        real_open = harness_checks._open_nofollow

        def failing(path):
            if Path(path).name == "a.txt":
                raise PermissionError("denied")
            return real_open(path)
        with mock.patch.object(harness_checks, "_open_nofollow", failing):
            result = harness_checks.check_secrets(ctx)
        self.assertEqual(result.status, "error")
        self.assertEqual(result.details, ["a.txt: unreadable"])

    def test_html_check_covers_every_page_and_reports_unreadable(self):
        for index in range(510):
            write(self.project, f"pages/p{index}.html", "<html lang=\"en\"></html>\n")
        write(self.project, "pages/zz.html", "<html></html>\n")
        result = harness_checks.check_html_lang(self.ctx())
        self.assertEqual((result.status, result.details), ("failed", ["pages/zz.html: <html> without lang"]))


if __name__ == "__main__":
    unittest.main()
