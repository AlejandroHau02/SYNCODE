"""Project lifecycle, agent adapters, global integration and CLI contract."""
from __future__ import annotations

import io
import json
from pathlib import Path
import shutil
import unittest
from unittest.mock import patch

import sys as _sys
from pathlib import Path as _Path

_sys.path.insert(0, str(_Path(__file__).resolve().parent))
from harness_support import HarnessCase, ROOT, config, symlinks_supported, write

import harness_adapters as adapters
import harness_project as lifecycle
import harness_registry as reg
import sync
import transaction

USER_SETTINGS = {
    "permissions": {"allow": ["Bash(npm test)"]},
    "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "echo user-stop"}]}],
              "PostToolUse": [{"matcher": "Write", "hooks": [{"type": "command",
                                                              "command": "user-format"}]}]},
}


class LifecycleCase(HarnessCase):
    def setUp(self):
        super().setUp()
        write(self.project, "README.md", "# demo\n")
        write(self.project, "app.py", "x = 1\n")
        config(self.project)

    def proj(self, action, *extra):
        return self.run_project("project", action, *extra)

    def tree(self):
        return {p.relative_to(self.project).as_posix(): p.read_bytes()
                for p in sorted(self.project.rglob("*")) if p.is_file()}


class ApplyTests(LifecycleCase):
    def test_plan_is_read_only_and_apply_is_idempotent(self):
        before = self.tree()
        code, doc = self.proj("plan", "--hooks")
        self.assertEqual((code, doc["status"]), (0, "planned"))
        self.assertEqual(self.tree(), before)
        self.assertEqual({c["path"] for c in doc["project"]["changes"]},
                         {"CLAUDE.md", "AGENTS.md", ".claude/settings.local.json",
                          ".codex/hooks.json"})
        code, doc = self.proj("apply", "--hooks")
        self.assertEqual((code, doc["status"]), (0, "applied"))
        code, doc = self.proj("apply", "--hooks")
        self.assertEqual((code, doc["status"]), (0, "unchanged"))
        self.assertFalse((self.project / ".syncode" / "transaction").exists())

    def test_user_content_is_preserved_and_backed_up(self):
        write(self.project, "AGENTS.md", "# Team rules\n\nUse tabs.\n")
        write(self.project, ".claude/settings.local.json", json.dumps(USER_SETTINGS))
        self.proj("apply", "--hooks")
        agents = (self.project / "AGENTS.md").read_text(encoding="utf-8")
        self.assertTrue(agents.startswith("# Team rules\n\nUse tabs.\n"))
        self.assertIn(adapters.PROJECT_START, agents)
        self.assertNotIn(str(ROOT), agents)  # versionable: no absolute paths
        settings = json.loads((self.project / ".claude/settings.local.json").read_text("utf-8"))
        self.assertEqual(settings["permissions"], USER_SETTINGS["permissions"])
        commands = [h["command"] for g in settings["hooks"]["Stop"] for h in g["hooks"]]
        self.assertIn("echo user-stop", commands)
        self.assertTrue(any("syncode.py" in c and "hook stop" in c for c in commands))
        self.assertEqual(settings["hooks"]["PostToolUse"], USER_SETTINGS["hooks"]["PostToolUse"])
        # HD-07: backups live in the private store, never in the working tree.
        self.assertFalse(list(self.project.rglob("*.bak.*")))
        store = lifecycle.scope_for(self.home, self.project).backup_dir
        self.assertTrue(list(store.glob("AGENTS.md.bak.*")))
        self.assertTrue(list((store / ".claude").glob("settings.local.json.bak.*")))

    def test_update_after_configuration_change(self):
        self.proj("apply")
        config(self.project, harnesses={"enable": ["node"]})
        code, doc = self.run_project("project", "status")
        self.assertEqual(doc["project"]["files"]["CLAUDE.md"], "managed-outdated")
        code, doc = self.proj("apply")
        self.assertEqual({c["kind"] for c in doc["project"]["changes"]}, {"UPDATE"})
        self.assertIn("Node.js harness", (self.project / "CLAUDE.md").read_text(encoding="utf-8"))

    def test_conflicts_fail_closed_without_writes(self):
        write(self.project, ".claude/settings.local.json", "{ not json")
        before = self.tree()
        code, doc = self.proj("apply", "--hooks", "--agents", "claude")
        self.assertEqual((code, doc["error"]["code"]), (1, "destination-conflict"))
        self.assertEqual(self.tree(), before)
        write(self.project, ".claude/settings.local.json", "{}")
        write(self.project, "CLAUDE.md", f"{adapters.PROJECT_START}\n{adapters.PROJECT_START}\n")
        code, doc = self.proj("apply", "--agents", "claude")
        self.assertEqual(doc["error"]["code"], "managed-markers-invalid")

    def test_invalid_project_config_blocks_apply(self):
        config(self.project, harnesses={"disable": ["security"]})
        code, doc = self.proj("apply")
        self.assertEqual((code, doc["error"]["code"]), (1, "policy-locked"))
        self.assertFalse((self.project / "CLAUDE.md").exists())

    def test_unsafe_destination_is_rejected(self):
        if not symlinks_supported(self.base):
            self.skipTest("symlink privilege unavailable")
        outside = self.base / "outside.md"
        outside.write_text("outside\n", encoding="utf-8")
        (self.project / "CLAUDE.md").symlink_to(outside)
        code, doc = self.proj("apply", "--agents", "claude")
        self.assertEqual(doc["error"]["code"], "unsafe-path")
        self.assertEqual(outside.read_text(encoding="utf-8"), "outside\n")


class UninstallTests(LifecycleCase):
    def test_uninstall_removes_only_syncode_content(self):
        write(self.project, "AGENTS.md", "# Team rules\n")
        write(self.project, ".claude/settings.local.json", json.dumps(USER_SETTINGS))
        self.proj("apply", "--hooks")
        code, doc = self.proj("uninstall")
        self.assertEqual(doc["status"], "planned")     # preview by default
        code, doc = self.proj("uninstall", "--apply")
        self.assertEqual(doc["status"], "applied")
        self.assertEqual((self.project / "AGENTS.md").read_text(encoding="utf-8"), "# Team rules\n")
        self.assertFalse((self.project / "CLAUDE.md").exists())        # created by SYNCODE
        self.assertFalse((self.project / ".codex/hooks.json").exists())  # only ours inside
        settings = json.loads((self.project / ".claude/settings.local.json").read_text("utf-8"))
        self.assertEqual(settings, USER_SETTINGS)
        code, doc = self.proj("uninstall", "--apply")
        self.assertEqual(doc["status"], "unchanged")


class RecoveryTests(LifecycleCase):
    def test_failure_mid_apply_rolls_back(self):
        write(self.project, "AGENTS.md", "# Team rules\n")
        before = self.tree()
        real = sync.write_with_backup
        calls = []

        def flaky(change, home, create_backup=True):
            calls.append(change.path.name)
            if len(calls) == 2:
                raise OSError("disk full")
            return real(change, home, create_backup)

        with patch.object(lifecycle, "write_with_backup", flaky):
            code, doc = self.proj("apply")
        self.assertEqual(code, 1)
        after = {k: v for k, v in self.tree().items() if not k.startswith(".syncode/")}
        self.assertEqual(after, {k: v for k, v in before.items() if not k.startswith(".syncode/")})

    def test_interrupted_apply_is_detected_and_recovered(self):
        write(self.project, "AGENTS.md", "# Team rules\n")
        original = (self.project / "AGENTS.md").read_bytes()
        real = sync.write_with_backup

        def crash(change, home, create_backup=True):
            real(change, home, create_backup)
            raise KeyboardInterrupt  # abrupt stop after a write

        with patch.object(lifecycle, "write_with_backup", crash), \
                patch.object(transaction, "_rollback", side_effect=RuntimeError("power loss")):
            with self.assertRaises(KeyboardInterrupt):
                lifecycle.run(self.project, ("codex",), hooks=False, uninstall=False, apply=True,
                              home=self.home)
        self.assertTrue((self.project / ".syncode" / "transaction").exists())
        code, doc = self.run_project("project", "status")
        self.assertEqual(doc["project"]["transaction"], "pending-recovery")
        code, doc = self.proj("apply")
        self.assertEqual(doc["error"]["code"], "transaction-pending")
        code, doc = self.proj("recover")
        self.assertEqual((code, doc["status"]), (0, "recovered"))
        self.assertEqual((self.project / "AGENTS.md").read_bytes(), original)
        self.assertFalse((self.project / ".syncode" / "transaction").exists())

    def test_tampered_journal_cannot_target_files_outside_the_scope(self):
        workspace = self.project / ".syncode" / "transaction"
        workspace.mkdir(parents=True)
        (workspace / "journal.json").write_text(json.dumps({
            "version": 1, "state": "pending", "createdDirs": [],
            "entries": [{"path": "../outside.txt", "oldSha256": None, "newSha256": "0" * 64,
                         "snapshot": None, "backup": None, "originalMode": None}]}),
            encoding="utf-8")
        code, doc = self.proj("recover")
        self.assertEqual((code, doc["error"]["code"]), (1, "recovery-blocked"))

    def test_home_scope_allow_list_is_unchanged(self):
        self.assertTrue(transaction.HOME_SCOPE.allowed(".claude/CLAUDE.md"))
        self.assertFalse(transaction.HOME_SCOPE.allowed("CLAUDE.md"))
        self.assertFalse(lifecycle.PROJECT_SCOPE.allowed(".claude/CLAUDE.md"))
        self.assertFalse(lifecycle.PROJECT_SCOPE.allowed(".syncode/harness.json"))


class AdapterTests(unittest.TestCase):
    def test_global_block_renders_every_global_harness_once_per_agent(self):
        registry = reg.load_registry()
        for target in ("claude", "codex"):
            text = adapters.global_instructions(target, registry)
            for harness in registry.harnesses.values():
                heading = harness.instructions.splitlines()[0]
                if harness.layer == "global":
                    self.assertEqual(text.count(heading), 1, harness.id)
                else:
                    self.assertNotIn(heading, text)
            self.assertIn("scripts/syncode.py verify --project .", text)
            self.assertNotIn("{{", text)
            self.assertNotIn("hub-", text)  # legacy specialists are no longer recommended
        self.assertIn("Claude Code adapter", adapters.global_instructions("claude", registry))
        self.assertIn("Codex adapter", adapters.global_instructions("codex", registry))

    def test_sync_global_block_uses_the_registry(self):
        block = sync.global_block("codex")
        self.assertTrue(block.startswith(sync.START) and block.rstrip().endswith(sync.END))
        self.assertIn("## Security harness", block)

    def test_hook_merge_and_strip_preserve_foreign_handlers(self):
        ours = adapters.claude_hooks(["python", "C:/x/scripts/syncode.py"])
        merged = adapters.merge_hooks(USER_SETTINGS, ours)
        self.assertEqual(adapters.merge_hooks(merged, ours), merged)   # idempotent
        self.assertEqual(adapters.strip_hooks(merged), USER_SETTINGS)
        self.assertTrue(adapters.has_our_hooks(merged))
        self.assertFalse(adapters.has_our_hooks(USER_SETTINGS))

    def test_command_quoting(self):
        self.assertEqual(adapters.quote("C:/Users/a/python.exe"), "C:/Users/a/python.exe")
        self.assertEqual(adapters.quote("C:/Program Files/py.exe"), '"C:/Program Files/py.exe"')

    def test_capability_matrix_is_honest(self):
        self.assertEqual(adapters.CAPABILITIES["codex"]["stopGate"]["support"], "partial")
        self.assertEqual(adapters.CAPABILITIES["codex"]["toolGuard"]["support"], "unavailable")


class CliTests(LifecycleCase):
    def test_json_contract_and_exit_codes(self):
        code, doc = self.cli("harness", "list", "--format", "json")
        self.assertEqual((code, doc["schemaVersion"], doc["status"]), (0, 1, "ok"))
        code, doc = self.run_project("resolve")
        self.assertIn("harnesses", doc)
        code, doc = self.run_project("verify")
        self.assertEqual((code, doc["status"]), (3, "rejected"))  # no test command declared
        code, doc = self.cli("harness", "show", "ghost", "--format", "json")
        self.assertEqual((code, doc["error"]["code"]), (1, "harness-unknown"))
        code, doc = self.cli("verify", "--bogus", "--format", "json")
        self.assertEqual((code, doc["error"]["code"]), (1, "invalid-arguments"))

    def test_sync_and_doctor_are_forwarded(self):
        code, out = self.cli("sync", "--target", "codex", "--home", str(self.home))
        self.assertEqual(code, 0)
        self.assertIn("Preview only", out)
        self.assertEqual(list(self.home.iterdir()), [])

    def test_init_does_not_overwrite_and_diagnose_reports(self):
        before = (self.project / ".syncode/harness.json").read_bytes()
        code, doc = self.run_project("project", "init")
        self.assertIsNone(doc["created"])
        self.assertEqual((self.project / ".syncode/harness.json").read_bytes(), before)
        code, doc = self.run_project("diagnose")
        self.assertEqual(doc["diagnose"]["registry"]["status"], "ok")
        self.assertEqual(doc["diagnose"]["project"]["gate"], "no-evidence")


if __name__ == "__main__":
    unittest.main()
