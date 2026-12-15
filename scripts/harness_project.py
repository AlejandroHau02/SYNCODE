"""Project lifecycle: init, plan, apply, status, uninstall and recover.

Writes only these project files, through the crash-recoverable transaction
engine with its own scope (journal in ``.syncode/transaction``):

* ``CLAUDE.md`` / ``AGENTS.md``: a SYNCODE-owned managed block
  (``<!-- syncode:harness:start/end -->``); everything outside it is preserved;
* ``.claude/settings.local.json`` / ``.codex/hooks.json`` (``--hooks``): only
  SYNCODE-owned hook handlers are added, replaced or removed.

Plans are deterministic and idempotent; destinations are re-verified under the
lock; modified files get ``.bak.*`` backups; uninstall removes only SYNCODE
content and deletes a file only when nothing else remains in it.
"""
from __future__ import annotations

import json
from pathlib import Path

from cli_contract import SyncodeError
from harness_adapters import (
    PROJECT_END, PROJECT_START, claude_hooks, codex_hooks, has_our_hooks, merge_hooks,
    project_block, strip_hooks, syncode_argv,
)
import harness_evidence as evidence
import harness_runtime as runtime
from path_safety import is_link_or_reparse
from sync import Change, _read_existing, ensure_safe, verify_change, write_with_backup
from transaction import Scope, TransactionError, TransactionReport, apply_planned_transaction
import transaction

INSTRUCTIONS = {"claude": "CLAUDE.md", "codex": "AGENTS.md"}
HOOK_FILES = {"claude": ".claude/settings.local.json", "codex": ".codex/hooks.json"}
MANAGED = frozenset(INSTRUCTIONS.values()) | frozenset(HOOK_FILES.values())
STATE_GITIGNORE = "# SYNCODE local state (never committed)\nproject.lock\ntransaction/\nevidence/\n"
CONFIG_TEMPLATE = {
    "schemaVersion": 1,
    "harnesses": {"enable": [], "disable": []},
    "params": {},
    "checks": {},
    "commands": [],
}
MAX_MANAGED_BYTES = 1024 * 1024


def _allowed(relative: str) -> bool:
    return relative in MANAGED


PROJECT_SCOPE = Scope(".syncode/transaction", ".syncode/project.lock", _allowed,
                      (".claude", ".codex"))


# ----------------------------------------------------------------- managed text
def merge_block(existing: str, block: str) -> str:
    starts, ends = existing.count(PROJECT_START), existing.count(PROJECT_END)
    if starts != ends or starts > 1:
        raise SyncodeError("Malformed or repeated SYNCODE project markers; review manually",
                           code="managed-markers-invalid")
    if not starts:
        spacer = "\n\n" if existing and not existing.endswith("\n") else ("\n" if existing.strip() else "")
        return existing + spacer + block
    start, end = existing.index(PROJECT_START), existing.index(PROJECT_END)
    if end < start:
        raise SyncodeError("SYNCODE project markers are out of order",
                           code="managed-markers-invalid")
    return existing[:start] + block.rstrip("\n") + existing[end + len(PROJECT_END):]


def strip_block(existing: str) -> str:
    if PROJECT_START not in existing and PROJECT_END not in existing:
        return existing
    merged = merge_block(existing, "")
    # Remove the blank separation SYNCODE added; keep user text byte-for-byte otherwise.
    return merged.rstrip("\n") + "\n" if merged.strip() else ""


def _load_json_object(path: Path, text: str) -> dict:
    try:
        data = json.loads(text) if text.strip() else {}
    except ValueError:
        raise SyncodeError(f"{path.name} is not valid JSON; SYNCODE will not rewrite it "
                           "(fix or move it, then retry)", code="destination-conflict") from None
    if not isinstance(data, dict):
        raise SyncodeError(f"{path.name} is not a JSON object", code="destination-conflict")
    return data


def _json_text(data: dict) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


# ------------------------------------------------------------------------- plan
def _existing(root: Path, relative: str) -> tuple[str | None, str | None]:
    path = root / relative
    ensure_safe(path, root)
    if not path.exists():
        return None, None
    if path.stat().st_size > MAX_MANAGED_BYTES:
        raise SyncodeError(f"{relative} exceeds {MAX_MANAGED_BYTES} bytes",
                           code="destination-conflict")
    return _read_existing(path)


def _change(root: Path, relative: str, old: str | None, old_sha: str | None, new: str) -> Change | None:
    if old is not None and new == old:
        return None
    if old is None:
        return Change(root / relative, new, "CREATE")
    return Change(root / relative, new, "UPDATE", old, old_sha)


def build_plan(root: Path, agents: tuple[str, ...], hooks: bool, uninstall: bool,
               hook_args: list[str]) -> tuple[list[Change], list[str]]:
    """Return (changes, files_to_delete_if_empty_after_commit)."""
    resolution = None
    if not uninstall:
        _, resolution = runtime.load(root)
    changes: list[Change] = []
    empties: list[str] = []
    argv = syncode_argv()
    for agent in agents:
        relative = INSTRUCTIONS[agent]
        old, old_sha = _existing(root, relative)
        if uninstall:
            if old is not None:
                new = strip_block(old)
                change = _change(root, relative, old, old_sha, new)
                if change:
                    changes.append(change)
                    if not new:
                        empties.append(relative)
        else:
            change = _change(root, relative, old, old_sha,
                             merge_block(old or "", project_block(resolution)))
            if change:
                changes.append(change)
        relative = HOOK_FILES[agent]
        old, old_sha = _existing(root, relative)
        current = _load_json_object(root / relative, old) if old is not None else None
        if uninstall:
            if current is not None and has_our_hooks(current):
                stripped = strip_hooks(current)
                change = _change(root, relative, old, old_sha, _json_text(stripped))
                if change:
                    changes.append(change)
                    if not stripped:
                        empties.append(relative)
            continue
        if not hooks:
            continue  # plan/apply without --hooks never adds nor removes hooks
        ours = (claude_hooks if agent == "claude" else codex_hooks)(argv, hook_args)
        merged = merge_hooks(current or {}, ours)
        if current is not None and merged == current:
            continue
        changes.append(_change(root, relative, old, old_sha, _json_text(merged)))
    return changes, empties


def _prepare_state_dir(root: Path) -> None:
    state = root / ".syncode"
    if is_link_or_reparse(state):
        raise SyncodeError(f"Link not allowed: {state}", code="unsafe-path")
    ensure_safe(state / ".gitignore", root)
    state.mkdir(exist_ok=True)
    ignore = state / ".gitignore"
    if not ignore.exists():
        ignore.write_text(STATE_GITIGNORE, encoding="utf-8", newline="\n")


def _delete_if_empty(root: Path, relative: str) -> bool:
    path = root / relative
    ensure_safe(path, root)
    if not path.is_file():
        return False
    raw = path.read_bytes()
    if raw.strip() in (b"", b"{}"):
        path.unlink()
        return True
    return False


def _describe(changes: list[Change], root: Path) -> list[dict]:
    return [{"kind": c.kind, "path": c.path.relative_to(root).as_posix()} for c in changes]


def run(root: Path, agents: tuple[str, ...], hooks: bool, uninstall: bool, apply: bool,
        hook_args: list[str] | None = None) -> dict:
    hook_args = list(hook_args or [])
    workspace = root / PROJECT_SCOPE.work_dir
    if workspace.exists() or is_link_or_reparse(workspace):
        raise TransactionError("Unfinished project transaction; run `syncode project recover`",
                               code="transaction-pending")
    changes, empties = build_plan(root, agents, hooks, uninstall, hook_args)
    if not apply or not changes:
        return {"status": "unchanged" if not changes else "planned",
                "changes": _describe(changes, root), "applied": False, "removed": []}
    _prepare_state_dir(root)
    report = TransactionReport()

    def locked_plan():
        rebuilt, _ = build_plan(root, agents, hooks, uninstall, hook_args)
        if _describe(rebuilt, root) != _describe(changes, root) or [
                c.content for c in rebuilt] != [c.content for c in changes]:
            raise SyncodeError("Project files changed while planning; nothing was written. "
                               "Review the plan again.", code="stale-plan")
        return rebuilt

    try:
        applied = apply_planned_transaction(locked_plan, root, verify_change, write_with_backup,
                                            ensure_safe, report=report, scope=PROJECT_SCOPE)
    except TransactionError as error:
        raise _project_wording(error) from error
    removed = [rel for rel in empties if _delete_if_empty(root, rel)]
    return {"status": "applied", "changes": _describe(applied, root), "applied": True,
            "removed": removed, "outcome": report.outcome}


def _project_wording(error: TransactionError) -> TransactionError:
    """The shared engine speaks of sync.py; in a project the command differs."""
    if "sync.py --recover" not in str(error):
        return error
    return TransactionError(str(error).replace("sync.py --recover", "syncode project recover"),
                            code=error.code)


def recover(root: Path) -> str | None:
    report = TransactionReport()
    try:
        return transaction.recover(root, ensure_safe, report, scope=PROJECT_SCOPE)
    except TransactionError as error:
        raise _project_wording(error) from error


def init(root: Path) -> Path | None:
    path = root / runtime.CONFIG_RELATIVE
    _prepare_state_dir(root)
    ensure_safe(path, root)
    if path.exists():
        return None
    with path.open("x", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(CONFIG_TEMPLATE, indent=2) + "\n")
    return path


# ----------------------------------------------------------------------- status
def status(root: Path, home: Path) -> dict:
    report: dict = {"root": str(root), "files": {}, "transaction": "clear"}
    workspace = root / PROJECT_SCOPE.work_dir
    if workspace.exists() or is_link_or_reparse(workspace):
        report["transaction"] = "pending-recovery"
    for agent in ("claude", "codex"):
        for relative, kind in ((INSTRUCTIONS[agent], "instructions"), (HOOK_FILES[agent], "hooks")):
            try:
                text, _ = _existing(root, relative)
            except (OSError, ValueError, UnicodeError):
                report["files"][relative] = "unsafe-or-unreadable"
                continue
            if text is None:
                state = "absent"
            elif kind == "instructions":
                count = text.count(PROJECT_START)
                state = ("unmanaged" if count == 0 and PROJECT_END not in text
                         else "managed" if count == 1 and text.count(PROJECT_END) == 1
                         else "markers-invalid")
            else:
                try:
                    state = "hooks-installed" if has_our_hooks(_load_json_object(root / relative, text)) else "no-syncode-hooks"
                except SyncodeError:
                    state = "invalid-json"
            report["files"][relative] = state
    try:
        facts, resolution = runtime.load(root)
        report["config"] = "present" if resolution.config.present else "absent"
        report["harnesses"] = [a.harness.id for a in resolution.applied]
        report["trust"] = evidence.trust_status(home, root, resolution.config.commands)["state"]
        from harness_checks import state_digest
        current = {"projectRoot": str(root),
                   "binding": runtime.binding(facts, resolution, state_digest(facts.inventory))}
        report["gate"] = evidence.gate(home, current)["verdict"]
        if any(state == "managed" for rel, state in report["files"].items() if rel in INSTRUCTIONS.values()):
            expected = project_block(resolution)
            for rel in INSTRUCTIONS.values():
                if report["files"][rel] == "managed":
                    text, _ = _existing(root, rel)
                    if merge_block(text, expected) != text:
                        report["files"][rel] = "managed-outdated"
    except (OSError, ValueError) as error:
        report["config"] = "error"
        report["error"] = {"code": getattr(error, "code", "operation-failed"), "message": str(error)}
    return report


def describe_status(report: dict) -> list[str]:
    lines = [f"transaction: {report['transaction']}", f"config: {report.get('config')}"]
    if "error" in report:
        lines.append(f"error: {report['error']['code']}: {report['error']['message']}")
    if report.get("harnesses"):
        lines.append("harnesses: " + ", ".join(report["harnesses"]))
    for rel, state in report["files"].items():
        lines.append(f"{rel}: {state}")
    if "trust" in report:
        lines.append(f"commands trust: {report['trust']}")
    if "gate" in report:
        lines.append(f"evidence gate: {report['gate']}")
    return lines
