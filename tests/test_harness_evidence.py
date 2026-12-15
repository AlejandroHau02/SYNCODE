"""Evidence, gate, command trust and agent hooks (including adversarial cases)."""
from __future__ import annotations

import json
import shutil
import unittest

import sys as _sys
from pathlib import Path as _Path

_sys.path.insert(0, str(_Path(__file__).resolve().parent))
from harness_support import HarnessCase, config, python_command, write

import harness_evidence as evidence


class EvidenceCase(HarnessCase):
    def setUp(self):
        super().setUp()
        write(self.project, "README.md", "# demo\n")
        write(self.project, "app.py", "x = 1\n")
        config(self.project, commands=[{"id": "unit", "kind": "test",
                                        "run": python_command("print('ok')")}])

    def verify(self):
        return self.run_project("verify")

    def gate(self):
        code, doc = self.run_project("gate")
        return code, doc["gate"]["verdict"]

    def evidence_path(self):
        return self.project / ".syncode" / "evidence" / "latest.json"


class GateTests(EvidenceCase):
    def test_no_evidence_means_not_accepted(self):
        self.assertEqual(self.gate(), (3, "no-evidence"))

    def test_accepted_then_stale_after_code_change_then_current_again(self):
        self.approve()
        code, doc = self.verify()
        self.assertEqual((code, doc["status"]), (0, "accepted"), doc)
        self.assertEqual(self.gate(), (0, "accepted"))
        original = (self.project / "app.py").read_bytes()
        write(self.project, "app.py", "x = 2\n")
        self.assertEqual(self.gate(), (3, "stale"))
        (self.project / "app.py").write_bytes(original)
        self.assertEqual(self.gate(), (0, "accepted"))

    def test_config_change_makes_evidence_stale(self):
        self.approve()
        self.verify()
        config(self.project, checks={"docs.readme": {"severity": "off"}},
               commands=[{"id": "unit", "kind": "test", "run": python_command("print('ok')")}])
        code, doc = self.run_project("gate")
        self.assertEqual(doc["gate"]["verdict"], "stale")
        self.assertTrue(any("configuration" in r for r in doc["gate"]["reasons"]))

    def test_evidence_is_never_committed(self):
        self.approve()
        self.verify()
        ignore = self.project / ".syncode" / "evidence" / ".gitignore"
        self.assertIn("*", ignore.read_text(encoding="utf-8").splitlines())

    def test_rejected_verification_is_reported_as_rejected(self):
        write(self.project, "broken.py", "def (\n")
        self.approve()
        code, doc = self.verify()
        self.assertEqual((code, doc["status"]), (3, "rejected"))
        self.assertEqual(self.gate(), (3, "rejected"))


class TamperTests(EvidenceCase):
    def test_forged_acceptance_is_invalid(self):
        write(self.project, "broken.py", "def (\n")
        self.approve()
        self.verify()
        path = self.evidence_path()
        document = json.loads(path.read_text(encoding="utf-8"))
        document["acceptance"] = {"state": "accepted", "reason": "trust me", "failed": [],
                                  "unresolved": []}
        path.write_text(json.dumps(document), encoding="utf-8")
        self.assertEqual(self.gate(), (3, "invalid"))

    def test_truncated_or_corrupt_evidence_is_invalid(self):
        self.approve()
        self.verify()
        raw = self.evidence_path().read_bytes()
        self.evidence_path().write_bytes(raw[: len(raw) // 2])
        self.assertEqual(self.gate(), (3, "invalid"))
        self.evidence_path().write_text('{"kind": "harness-evidence"}', encoding="utf-8")
        self.assertEqual(self.gate(), (3, "invalid"))

    def test_evidence_from_another_machine_or_project_is_invalid(self):
        self.approve()
        self.verify()
        other = self.base / "other"
        shutil.copytree(self.project, other)
        code, doc = self.cli("gate", "--project", str(other), "--home", str(self.home),
                             "--format", "json")
        self.assertEqual(doc["gate"]["verdict"], "invalid")
        self.assertIn("another project", doc["gate"]["reasons"][0])
        stranger = self.base / "stranger-home"
        stranger.mkdir()
        code, doc = self.cli("gate", "--project", str(self.project), "--home", str(stranger),
                             "--format", "json")
        self.assertEqual(doc["gate"]["verdict"], "invalid")

    def test_hand_written_evidence_without_key_is_invalid(self):
        write(self.project, ".syncode/evidence/latest.json", json.dumps({
            "schemaVersion": 1, "kind": "harness-evidence", "binding": {},
            "acceptance": {"state": "accepted"}, "mac": "hmac-sha256:" + "0" * 64}))
        self.assertEqual(self.gate(), (3, "invalid"))


class TrustTests(EvidenceCase):
    def test_approval_requires_the_exact_digest(self):
        code, doc = self.run_project("trust", "--approve", "0" * 64)
        self.assertEqual((code, doc["error"]["code"]), (1, "stale-plan"))
        self.assertFalse((self.home / ".syncode" / "trust.json").exists())

    def test_changed_commands_invalidate_approval(self):
        self.approve()
        config(self.project, commands=[{"id": "unit", "kind": "test",
                                        "run": python_command("print('changed')")}])
        code, doc = self.run_project("trust")
        self.assertEqual(doc["trust"]["state"], "changed")
        code, doc = self.verify()
        checks = {c["id"]: c for c in doc["evidence"]["checks"]}
        self.assertEqual(checks["project.unit"]["status"], "blocked")
        self.assertEqual(doc["status"], "incomplete")

    def test_repository_cannot_approve_itself(self):
        # A trust file inside the repository is ignored: trust lives in the home.
        write(self.project, ".syncode/trust.json", json.dumps({"schemaVersion": 1, "projects": {
            evidence.project_key(self.project): {"commandsSha256": "x"}}}))
        code, doc = self.run_project("trust")
        self.assertEqual(doc["trust"]["state"], "not-approved")

    def test_revoke_and_corrupt_store(self):
        self.approve()
        code, doc = self.run_project("trust", "--revoke")
        self.assertTrue(doc["revoked"])
        (self.home / ".syncode" / "trust.json").write_text("{corrupt", encoding="utf-8")
        code, doc = self.run_project("trust")
        self.assertEqual((code, doc["error"]["code"]), (1, "integrity-mismatch"))
        # verify never runs commands on an unreadable store; the state is explicit.
        code, doc = self.verify()
        self.assertEqual(doc["evidence"]["trust"]["state"], "error")
        unit = [c for c in doc["evidence"]["checks"] if c["id"] == "project.unit"][0]
        self.assertEqual(unit["status"], "blocked")


class StopHookTests(EvidenceCase):
    def hook(self, payload: dict, event="stop"):
        payload = {"cwd": str(self.project), **payload}
        return self.cli("hook", event, "--home", str(self.home), stdin=json.dumps(payload))[0]

    def test_agent_claiming_done_without_evidence_is_blocked_once(self):
        self.assertEqual(self.hook({"stop_hook_active": False}), 2)
        # Claude Code / Codex mark the continuation; never loop forever.
        self.assertEqual(self.hook({"stop_hook_active": True}), 0)

    def test_current_evidence_allows_stop_even_if_rejected(self):
        self.approve()
        self.verify()
        self.assertEqual(self.hook({}), 0)
        write(self.project, "broken.py", "def (\n")
        self.assertEqual(self.hook({}), 2)          # stale: changed after verification
        self.verify()                                # rejected but current and reported
        self.assertEqual(self.hook({}), 0)

    def test_block_message_gives_the_exact_local_verify_command(self):
        # Found by a real Claude Code run: "syncode verify" alone is not runnable
        # when the global instructions are absent or outdated.
        from unittest.mock import patch
        import syncode
        messages = []
        with patch.object(syncode, "diagnostic", messages.append):
            self.assertEqual(self.hook({}), 2)
        self.assertIn("scripts/syncode.py verify --project " + self.project.as_posix(), messages[0])
        self.assertIn("--home " + self.home.as_posix(), messages[0])

    def test_codex_shaped_stop_payload(self):
        payload = {"session_id": "s", "turn_id": "t", "hook_event_name": "Stop", "model": "m",
                   "transcript_path": None, "stop_hook_active": False,
                   "last_assistant_message": "All done."}
        self.assertEqual(self.hook(payload), 2)
        self.approve()
        self.verify()
        self.assertEqual(self.hook(payload), 0)

    def test_removing_the_harness_config_does_not_disable_the_gate(self):
        # The hook is installed per project: deleting the config (e.g. with a
        # shell command the guard does not see) must not end the gating.
        (self.project / ".syncode" / "harness.json").unlink()
        self.assertEqual(self.hook({}), 2)

    def test_malformed_hook_input_is_an_explicit_failure_not_a_crash(self):
        # HD-06: without a usable project the hook used to exit 0 (fail open).
        from unittest.mock import patch
        import syncode
        messages = []
        with patch.object(syncode, "diagnostic", messages.append):
            code, _ = self.cli("hook", "stop", "--home", str(self.home), stdin="not json")
        self.assertEqual(code, 2)
        self.assertIn("misconfigured", messages[0])

    def test_deeply_nested_json_blocks_instead_of_crashing_open(self):
        # Review finding: json.loads raises RecursionError (not ValueError); the
        # hook used to crash with exit 1, which agents treat as "proceed".
        nested = "[" * 100000
        for relative in (".syncode/evidence/latest.json", ".syncode/harness.json"):
            with self.subTest(relative=relative):
                target = self.project / relative
                saved = target.read_bytes() if target.exists() else None
                write(self.project, relative, nested)
                try:
                    self.assertEqual(self.hook({}), 2)
                finally:
                    target.unlink()
                    if saved is not None:
                        target.write_bytes(saved)
        code, _ = self.cli("hook", "stop", "--project", str(self.project), "--home",
                           str(self.home), stdin=nested)
        self.assertEqual(code, 2)

    def test_installed_project_scope_wins_over_the_session_directory(self):
        # A session in a subdirectory (or any payload cwd) gates the installed project.
        (self.project / "sub").mkdir()
        payload = json.dumps({"cwd": str(self.project / "sub"), "stop_hook_active": False})
        args = ("hook", "stop", "--project", str(self.project), "--home", str(self.home))
        self.assertEqual(self.cli(*args, stdin=payload)[0], 2)
        self.approve()
        self.verify()
        self.assertEqual(self.cli(*args, stdin=payload)[0], 0)


class GuardHookTests(EvidenceCase):
    def guard(self, tool, tool_input):
        return self.cli("hook", "guard", "--home", str(self.home),
                        stdin=json.dumps({"tool_name": tool, "tool_input": tool_input}))

    def test_self_approval_and_evidence_tampering_are_denied(self):
        self.assertEqual(self.guard("Bash", {"command": "python C:/s/scripts/syncode.py trust "
                                                        "--project . --approve abc"})[0], 2)
        self.assertEqual(self.guard("PowerShell", {"command": "Remove-Item .syncode\\evidence\\latest.json"})[0], 2)
        self.assertEqual(self.guard("Write", {"file_path": str(self.project / ".syncode/evidence/latest.json")})[0], 2)
        self.assertEqual(self.guard("Edit", {"file_path": str(self.home / ".syncode/trust.json")})[0], 2)

    def test_harness_config_edit_asks_the_user(self):
        code, out = self.guard("Edit", {"file_path": str(self.project / ".syncode/harness.json")})
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["hookSpecificOutput"]["permissionDecision"], "ask")

    def test_ordinary_actions_are_not_decided(self):
        for tool, data in (("Bash", {"command": "python -m unittest"}),
                           ("Write", {"file_path": str(self.project / "app.py")}),
                           ("Bash", {"command": "python scripts/syncode.py trust --project ."})):
            self.assertEqual(self.guard(tool, data), (0, ""))


if __name__ == "__main__":
    unittest.main()
