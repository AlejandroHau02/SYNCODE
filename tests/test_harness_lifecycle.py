"""Project lifecycle hardening (audit HD-07, HD-08): private backups, byte
preservation, bound plans, ownership and locking. Synthetic projects only."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness_support import HarnessCase, config, git_available, write  # noqa: E402

import harness_checks  # noqa: E402
import harness_project as lifecycle  # noqa: E402
import sync  # noqa: E402
import transaction  # noqa: E402

CRLF_RULES = b"# Team rules\r\n\r\nUse tabs.\r\n"


class LifecycleCase(HarnessCase):
    def setUp(self):
        super().setUp()
        write(self.project, "README.md", "# demo\n")
        config(self.project)

    def proj(self, action, *extra):
        return self.run_project("project", action, *extra)

    def store(self) -> Path:
        return lifecycle.scope_for(self.home, self.project).backup_dir


class PrivateBackupTests(LifecycleCase):
    @unittest.skipUnless(git_available(), "git unavailable")
    def test_backups_never_reach_git_or_the_inventory(self):
        self.git_init()
        (self.project / "AGENTS.md").write_bytes(CRLF_RULES)
        before = harness_checks.inventory(self.project).files
        code, doc = self.proj("apply", "--hooks")
        self.assertEqual(doc["status"], "applied", doc)
        status = subprocess.run(["git", "status", "--porcelain", "--untracked-files=all"],
                                cwd=self.project, capture_output=True, text=True).stdout
        self.assertNotIn(".bak.", status)
        backups = list(self.store().glob("AGENTS.md.bak.*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_bytes(), CRLF_RULES)
        after = harness_checks.inventory(self.project).files
        self.assertFalse([f for f in after if ".bak." in f])
        self.assertTrue(set(before) <= set(after))

    def test_backup_is_published_from_its_own_folder(self):
        # A hardlink never crosses volumes: the prepared copy sits next to the backup.
        write(self.project, "AGENTS.md", "# rules\n")
        real_link = os.link
        pairs = []

        def link(src, dst, *args, **kwargs):
            pairs.append((Path(src), Path(dst)))
            return real_link(src, dst, *args, **kwargs)
        with mock.patch.object(transaction.os, "link", link):
            self.proj("apply", "--agents", "codex")
        backups = [(s, d) for s, d in pairs if ".bak." in d.name]
        self.assertTrue(backups)
        for src, dst in backups:
            self.assertEqual(src.parent, dst.parent)
            self.assertTrue(dst.is_relative_to(self.home))

    def test_interrupted_apply_recovers_and_removes_the_new_backup(self):
        write(self.project, "AGENTS.md", "# rules\n")
        original = (self.project / "AGENTS.md").read_bytes()
        real_backups = transaction._backups

        def crash(*args, **kwargs):
            real_backups(*args, **kwargs)
            raise KeyboardInterrupt  # stop after the backup, before the commit
        with mock.patch.object(transaction, "_backups", crash), \
                mock.patch.object(transaction, "_rollback", side_effect=RuntimeError("power loss")):
            with self.assertRaises(KeyboardInterrupt):
                lifecycle.run(self.project, ("codex",), hooks=False, uninstall=False, apply=True,
                              home=self.home)
        self.assertTrue(list(self.store().glob("AGENTS.md.bak.*")))
        code, doc = self.proj("recover")
        self.assertEqual((code, doc["status"]), (0, "recovered"), doc)
        self.assertEqual((self.project / "AGENTS.md").read_bytes(), original)
        self.assertFalse(list(self.store().glob("AGENTS.md.bak.*")))

    def test_linked_backup_folder_is_refused(self):
        import tempfile
        write(self.project, "AGENTS.md", "# rules\n")
        outside = Path(tempfile.mkdtemp(dir=self.base))
        store = lifecycle.store_dir(self.home, self.project)
        store.mkdir(parents=True)
        try:
            os.symlink(outside, store / "backups", target_is_directory=True)
        except OSError:
            import subprocess
            if os.name != "nt" or subprocess.run(["cmd", "/C", "mklink", "/J", str(store / "backups"),
                                                  str(outside)], capture_output=True).returncode:
                self.skipTest("cannot create a link")
        code, doc = self.proj("apply", "--agents", "codex")
        self.assertEqual(code, 1, doc)
        self.assertEqual(list(outside.iterdir()), [])
        self.assertEqual((self.project / "AGENTS.md").read_text("utf-8"), "# rules\n")

    def test_legacy_in_tree_backups_are_listed_never_touched(self):
        legacy = write(self.project, "CLAUDE.md.bak.20260101T000000Z", "old personal notes\n")
        code, doc = self.proj("status")
        self.assertEqual(doc["project"]["backups"]["legacyInTree"], ["CLAUDE.md.bak.20260101T000000Z"])
        self.proj("apply")
        self.assertEqual(legacy.read_text(encoding="utf-8"), "old personal notes\n")


class BytePreservationTests(LifecycleCase):
    def test_crlf_file_round_trips_byte_for_byte(self):
        (self.project / "AGENTS.md").write_bytes(CRLF_RULES)
        self.proj("apply", "--agents", "codex")
        applied = (self.project / "AGENTS.md").read_bytes()
        self.assertTrue(applied.startswith(CRLF_RULES))
        self.assertNotIn(b"\n", applied.replace(b"\r\n", b""), "block must adopt CRLF")
        self.proj("uninstall", "--agents", "codex", "--apply")
        self.assertEqual((self.project / "AGENTS.md").read_bytes(), CRLF_RULES)

    def test_trailing_blank_lines_and_text_after_the_block_survive(self):
        write(self.project, "AGENTS.md", "# rules\n\n\n")
        self.proj("apply", "--agents", "codex")
        self.proj("uninstall", "--agents", "codex", "--apply")
        self.assertEqual((self.project / "AGENTS.md").read_text(encoding="utf-8"), "# rules\n\n\n")

    def test_file_without_final_newline_gains_only_that_newline(self):
        write(self.project, "AGENTS.md", "# rules")
        self.proj("apply", "--agents", "codex")
        self.proj("uninstall", "--agents", "codex", "--apply")
        self.assertEqual((self.project / "AGENTS.md").read_text(encoding="utf-8"), "# rules\n")

    def test_mixed_newlines_round_trip(self):
        (self.project / "AGENTS.md").write_bytes(b"a\r\nb\n")
        self.proj("apply", "--agents", "codex")
        self.proj("uninstall", "--agents", "codex", "--apply")
        self.assertEqual((self.project / "AGENTS.md").read_bytes(), b"a\r\nb\n")

    def test_crlf_hook_file_keeps_its_newlines(self):
        settings = json.dumps({"permissions": {"allow": []}}, indent=2).replace("\n", "\r\n") + "\r\n"
        (self.project / ".claude").mkdir()
        (self.project / ".claude/settings.local.json").write_bytes(settings.encode())
        self.proj("apply", "--agents", "claude", "--hooks")
        raw = (self.project / ".claude/settings.local.json").read_bytes()
        self.assertNotIn(b"\n", raw.replace(b"\r\n", b""))


class OwnershipTests(LifecycleCase):
    def test_preexisting_empty_files_are_kept_on_uninstall(self):
        write(self.project, "CLAUDE.md", "")
        write(self.project, ".claude/settings.local.json", "{}\n")
        self.proj("apply", "--agents", "claude", "--hooks")
        code, doc = self.proj("uninstall", "--agents", "claude", "--apply")
        self.assertEqual(doc["status"], "applied", doc)
        self.assertTrue((self.project / "CLAUDE.md").exists())
        self.assertTrue((self.project / ".claude/settings.local.json").exists())
        self.assertEqual(sorted(doc["project"]["keptEmpty"]),
                         [".claude/settings.local.json", "CLAUDE.md"])

    def test_files_created_by_syncode_are_removed(self):
        self.proj("apply", "--agents", "claude", "--hooks")
        code, doc = self.proj("uninstall", "--agents", "claude", "--apply")
        self.assertEqual(sorted(doc["project"]["removed"]),
                         [".claude/settings.local.json", "CLAUDE.md"])
        self.assertFalse((self.project / "CLAUDE.md").exists())

    def test_foreign_hook_that_mentions_syncode_is_preserved(self):
        foreign = {"hooks": {"Stop": [{"hooks": [
            {"type": "command", "command": "python tools/my_syncode.py hook stop"}]}]}}
        write(self.project, ".codex/hooks.json", json.dumps(foreign))
        self.proj("apply", "--agents", "codex", "--hooks")
        self.proj("uninstall", "--agents", "codex", "--apply")
        self.assertEqual(json.loads((self.project / ".codex/hooks.json").read_text("utf-8")), foreign)

    def test_apply_without_hooks_never_reads_hook_files(self):
        write(self.project, ".claude/settings.local.json", "{not json")
        code, doc = self.proj("apply", "--agents", "claude")
        self.assertEqual(doc["status"], "applied", doc)
        self.assertEqual((self.project / ".claude/settings.local.json").read_text("utf-8"), "{not json")


class OwnershipRecoveryTests(LifecycleCase):
    """RV-02: ownership is recorded durably with the batch and recoverable."""

    def record(self):
        path = lifecycle.store_dir(self.home, self.project) / lifecycle.RECORD
        return json.loads(path.read_text("utf-8")) if path.exists() else None

    def test_ownership_write_failure_after_commit_is_recovered(self):
        # Reproduction on 2e707b1: AGENTS.md was created, the journal was gone,
        # `recover` returned None and the ownership record was missing.
        real = lifecycle._write_record

        def fail_final(home, root, created, pending=None):
            if pending is None:
                raise OSError("disk full")
            return real(home, root, created, pending)
        with mock.patch.object(lifecycle, "_write_record", fail_final):
            code, doc = self.proj("apply", "--agents", "codex")
        self.assertEqual((code, doc["error"]["code"]), (1, "recovery-required"), doc)
        self.assertTrue((self.project / "AGENTS.md").exists())
        self.assertIsNotNone(self.record()["pending"])
        code, doc = self.proj("status")
        self.assertEqual(doc["project"]["transaction"], "pending-recovery")
        code, doc = self.proj("recover")
        self.assertEqual((code, doc["status"], doc["outcome"]),
                         (0, "recovered", "ownership-completed"), doc)
        self.assertEqual(self.record()["created"], ["AGENTS.md"])
        self.assertNotIn("pending", self.record())
        code, doc = self.proj("uninstall", "--agents", "codex", "--apply")
        self.assertFalse((self.project / "AGENTS.md").exists())  # owned, so removed

    def test_failure_before_commit_leaves_ownership_unchanged(self):
        def boom(change, home, create_backup=True):
            raise OSError("disk full")
        with mock.patch.object(lifecycle, "write_with_backup", boom):
            code, doc = self.proj("apply", "--agents", "codex")
        self.assertEqual(code, 1)
        self.assertFalse((self.project / "AGENTS.md").exists())
        self.assertEqual(self.record()["created"], [])
        self.assertNotIn("pending", self.record())

    def test_crash_mid_batch_recovers_files_and_drops_the_intent(self):
        real = sync.write_with_backup

        def crash(change, home, create_backup=True):
            real(change, home, create_backup)
            raise KeyboardInterrupt
        with mock.patch.object(lifecycle, "write_with_backup", crash), \
                mock.patch.object(transaction, "_rollback", side_effect=RuntimeError("power loss")), \
                mock.patch.object(lifecycle, "_write_record", wraps=lifecycle._write_record) as rec:
            with self.assertRaises(KeyboardInterrupt):
                lifecycle.run(self.project, ("codex",), hooks=False, uninstall=False, apply=True,
                              home=self.home)
        self.assertIsNotNone(self.record()["pending"])
        code, doc = self.proj("recover")
        self.assertEqual((code, doc["status"]), (0, "recovered"), doc)
        self.assertFalse((self.project / "AGENTS.md").exists())
        self.assertEqual(self.record()["created"], [])
        self.assertNotIn("pending", self.record())

    def test_removals_and_ownership_happen_under_the_batch_lock(self):
        self.proj("apply", "--agents", "codex")
        held = []
        real = lifecycle._remove_empty

        def probe(root, relatives, expect):
            try:
                with transaction.exclusive_home_lock(self.project, sync.ensure_safe,
                                                     lifecycle.PROJECT_SCOPE):
                    held.append(False)
            except transaction.TransactionError as error:
                held.append(error.code == "lock-busy")
            return real(root, relatives, expect)
        with mock.patch.object(lifecycle, "_remove_empty", probe):
            code, doc = self.proj("uninstall", "--agents", "codex", "--apply")
        self.assertEqual(held, [True])
        self.assertFalse((self.project / "AGENTS.md").exists())


class ConcurrentOwnershipTests(LifecycleCase):
    def record(self):
        path = lifecycle.store_dir(self.home, self.project) / lifecycle.RECORD
        return json.loads(path.read_text("utf-8"))

    def test_ownership_committed_concurrently_is_never_overwritten(self):
        # Review finding: a run that read the record before another operation
        # committed would write its stale ownership back.
        real = lifecycle.build_plan
        raced = []

        def plan_then_race(*args, **kwargs):
            result = real(*args, **kwargs)
            if not raced:
                raced.append(True)
                lifecycle.run(self.project, ("claude",), hooks=False, uninstall=False,
                              apply=True, home=self.home)
            return result
        with mock.patch.object(lifecycle, "build_plan", plan_then_race):
            code, doc = self.proj("apply", "--agents", "codex")
        self.assertEqual((code, doc["error"]["code"]), (1, "stale-plan"), doc)
        self.assertIn("CLAUDE.md", self.record()["created"])
        code, doc = self.proj("apply", "--agents", "codex")
        self.assertEqual(code, 0, doc)
        self.assertTrue({"CLAUDE.md", "AGENTS.md"} <= set(self.record()["created"]))

    def test_plan_never_finishes_a_pending_operation(self):
        real = lifecycle._write_record

        def fail_final(home, root, created, pending=None):
            if pending is None:
                raise OSError("disk full")
            return real(home, root, created, pending)
        with mock.patch.object(lifecycle, "_write_record", fail_final):
            self.proj("apply", "--agents", "codex")
        before = self.record()
        code, doc = self.proj("plan", "--agents", "codex")
        self.assertEqual((code, doc["error"]["code"]), (1, "transaction-pending"), doc)
        self.assertEqual(self.record(), before)


class BlankPreservationTests(LifecycleCase):
    def test_blank_only_file_round_trips_byte_for_byte(self):
        # Reproduction on 2e707b1: six bytes of blanks came back as an empty file.
        blanks = b" \t \t\r\n"  # six bytes: spaces, tabs and CRLF
        (self.project / "AGENTS.md").write_bytes(blanks)
        code, doc = self.proj("plan", "--agents", "codex")
        self.proj("apply", "--agents", "codex", "--expect-plan", doc["project"]["fingerprint"])
        code, doc = self.proj("uninstall", "--agents", "codex")
        code, doc = self.proj("uninstall", "--agents", "codex", "--apply", "--expect-plan",
                              doc["project"]["fingerprint"])
        self.assertEqual(doc["status"], "applied", doc)
        self.assertEqual((self.project / "AGENTS.md").read_bytes(), blanks)


class BoundPlanTests(LifecycleCase):
    def test_reviewed_plan_applies_only_if_unchanged(self):
        write(self.project, "AGENTS.md", "# rules\n")
        code, doc = self.proj("plan", "--agents", "codex")
        reviewed = doc["project"]["fingerprint"]
        write(self.project, "AGENTS.md", "# rules, edited after review\n")
        code, doc = self.proj("apply", "--agents", "codex", "--expect-plan", reviewed)
        self.assertEqual((code, doc["error"]["code"]), (1, "stale-plan"))
        self.assertEqual((self.project / "AGENTS.md").read_text("utf-8"),
                         "# rules, edited after review\n")
        code, doc = self.proj("plan", "--agents", "codex")
        code, doc = self.proj("apply", "--agents", "codex", "--expect-plan",
                              doc["project"]["fingerprint"])
        self.assertEqual(doc["status"], "applied", doc)

    def test_concurrent_operation_is_refused_without_writes(self):
        write(self.project, "AGENTS.md", "# rules\n")
        (self.project / ".syncode").mkdir(exist_ok=True)
        scope = lifecycle.scope_for(self.home, self.project)
        with transaction.exclusive_home_lock(self.project, sync.ensure_safe, scope):
            code, doc = self.proj("apply", "--agents", "codex")
        self.assertEqual((code, doc["error"]["code"]), (1, "lock-busy"))
        self.assertEqual((self.project / "AGENTS.md").read_text("utf-8"), "# rules\n")

    def test_init_is_atomic_and_never_overwrites(self):
        (self.project / ".syncode" / "harness.json").unlink()
        code, doc = self.proj("init")
        self.assertTrue(doc["created"])
        self.assertEqual((self.project / ".syncode/.gitignore").read_text("utf-8"),
                         harness_checks.STATE_GITIGNORE)
        code, doc = self.proj("init")
        self.assertIsNone(doc["created"])
        self.assertFalse([p for p in (self.project / ".syncode").iterdir() if p.name.endswith(".tmp")])


if __name__ == "__main__":
    unittest.main()
