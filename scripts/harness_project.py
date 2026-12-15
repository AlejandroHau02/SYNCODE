"""Project lifecycle: init, plan, apply, status, uninstall and recover.

Writes only these project files, through the crash-recoverable transaction
engine with its own scope (journal in ``.syncode/transaction``, transient,
ignored by Git and never inventoried):

* ``CLAUDE.md`` / ``AGENTS.md``: a SYNCODE-owned managed block
  (``<!-- syncode:harness:start/end -->``); every byte outside it, including
  CRLF line endings, is preserved;
* ``.claude/settings.local.json`` / ``.codex/hooks.json`` (``--hooks``): only
  SYNCODE-owned hook handlers are added, replaced or removed.

Backups of modified files and the record of files SYNCODE created live in the
user's SYNCODE home (``<home>/.syncode/projects/<key>/``), never in the
working tree. Plans have a fingerprint that ``--expect-plan`` binds to the
apply; destinations are re-verified under the project lock; uninstall deletes
a file only when SYNCODE created it and nothing else remains in it.
"""
from __future__ import annotations

from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path

from cli_contract import SyncodeError
from harness_adapters import (
    PROJECT_END, PROJECT_START, claude_hooks, codex_hooks, has_our_hooks, merge_hooks,
    project_block, strip_hooks, syncode_argv,
)
from harness_checks import (
    LEGACY_STATE_GITIGNORE, STATE_GITIGNORE, committed_blobs, git_head, is_git_repository,
    matches_commit,
)
import harness_evidence as evidence
import harness_runtime as runtime
from path_safety import is_link_or_reparse
from sync import Change, ensure_safe, verify_change, write_with_backup
from transaction import (
    Scope, TransactionError, TransactionReport, apply_planned_transaction, exclusive_home_lock,
)
import transaction

INSTRUCTIONS = {"claude": "CLAUDE.md", "codex": "AGENTS.md"}
HOOK_FILES = {"claude": ".claude/settings.local.json", "codex": ".codex/hooks.json"}
MANAGED = frozenset(INSTRUCTIONS.values()) | frozenset(HOOK_FILES.values())
CONFIG_TEMPLATE = {
    "schemaVersion": 1,
    "harnesses": {"enable": [], "disable": []},
    "params": {},
    "checks": {},
    "commands": [],
}
MAX_MANAGED_BYTES = 1024 * 1024
PLAN_PREFIX = "syncode-project-plan-v1:sha256:"
STORE = ".syncode/projects"
RECORD = "project.json"


def _allowed(relative: str) -> bool:
    return relative in MANAGED


PROJECT_SCOPE = Scope(".syncode/transaction", ".syncode/project.lock", _allowed,
                      (".claude", ".codex"))


# --------------------------------------------------------------- private store
def store_dir(home: Path, root: Path) -> Path:
    """``<home>/.syncode/projects/<key>``: backups and ownership of one project."""
    key = hashlib.sha256(evidence.project_key(root).encode("utf-8")).hexdigest()[:24]
    return home / STORE / key


def scope_for(home: Path, root: Path) -> Scope:
    # Every folder from the SYNCODE home down to the backups is checked for links.
    return replace(PROJECT_SCOPE, backup_dir=store_dir(home, root) / "backups", backup_base=home)


def _read_record(home: Path, root: Path) -> dict | None:
    """``{"created": [...], "pending": {...}|None}`` or None when absent.

    ``pending`` is the durable intent of an operation that has not finished
    recording ownership: written under the project lock before any project
    file changes, replaced by the final record under that same lock, and
    reconciled from the files' bytes if the process stops in between.
    """
    path = store_dir(home, root) / RECORD
    ensure_safe(path, home)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError, RecursionError):
        raise SyncodeError(f"SYNCODE project record is corrupt: {path}",
                           code="integrity-mismatch") from None

    def names(value) -> bool:
        return isinstance(value, list) and all(isinstance(c, str) and c in MANAGED for c in value)

    created = data.get("created") if isinstance(data, dict) else None
    pending = data.get("pending") if isinstance(data, dict) else None
    valid = names(created) and (pending is None or (
        isinstance(pending, dict) and set(pending) == {"owned", "expect", "remove"}
        and names(pending["owned"]) and names(pending["remove"])
        and isinstance(pending["expect"], dict) and names(list(pending["expect"]))
        and all(v is None or (isinstance(v, str) and len(v) == 64)
                for v in pending["expect"].values())))
    if not valid:
        raise SyncodeError(f"SYNCODE project record has an unexpected structure: {path}",
                           code="integrity-mismatch")
    return {"root": str(root), "created": sorted(set(created)), "pending": pending}


def _write_record(home: Path, root: Path, created: set[str], pending: dict | None = None) -> None:
    path = store_dir(home, root) / RECORD
    data = {"root": str(root), "created": sorted(created)}
    if pending is not None:
        data["pending"] = pending
    evidence._atomic_write(path, home, (json.dumps(data, indent=2) + "\n").encode("utf-8"))


def _sha_of(root: Path, relative: str) -> str | None:
    path = root / relative
    ensure_safe(path, root)
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def _remove_empty(root: Path, relatives, expect: dict) -> list[str]:
    """Delete SYNCODE-created files left empty, re-verifying their bytes."""
    removed = []
    for relative in relatives:
        path = root / relative
        ensure_safe(path, root)
        if not path.is_file():
            continue
        raw = path.read_bytes()
        if (hashlib.sha256(raw).hexdigest() == expect.get(relative)
                and _empty(relative, raw.decode("utf-8", "replace"))):
            path.unlink()
            removed.append(relative)
    return removed


def _reconcile(home: Path, root: Path, record: dict | None) -> tuple[str | None, list[str]]:
    """Finish or drop an interrupted ownership intent (project lock held).

    Returns the outcome and the planned removals that were kept. The content
    batch committed iff every planned destination that is not a removal holds
    its planned bytes (with only removals, iff each one is gone or unchanged);
    otherwise it never applied or was rolled back and ownership stays as it
    was. Recovery never deletes: a planned removal that is gone is done; one
    still present may be SYNCODE's file or one the user recreated (even with
    the same bytes), so the file is kept, SYNCODE stops claiming it and the
    path is reported.
    """
    pending = record and record["pending"]
    if not pending:
        return None, []
    if (root / PROJECT_SCOPE.work_dir).exists():
        return None, []  # the transaction itself must be recovered first
    current = {rel: _sha_of(root, rel) for rel in pending["expect"]}
    removals = set(pending["remove"])
    writes = [rel for rel in pending["expect"] if rel not in removals]
    if writes:
        committed = all(current[rel] == pending["expect"][rel] for rel in writes)
    else:
        committed = all(current[rel] in (None, pending["expect"][rel]) for rel in removals)
    kept = sorted(rel for rel in removals if _sha_of(root, rel) is not None)
    owned = set(pending["owned"]) if committed else set(record["created"])
    _write_record(home, root, owned - set(kept))
    return ("ownership-completed" if committed else "ownership-rolled-back"), kept


# ----------------------------------------------------------------- managed text
def _newline(text: str) -> str:
    return "\r\n" if "\r\n" in text else "\n"


def merge_block(existing: str, block: str) -> str:
    """Insert or replace the managed block; bytes outside it are untouched.

    The block adopts the file's newline style. Appending separates the block by
    one blank line (and terminates a last line that had no newline).
    """
    starts, ends = existing.count(PROJECT_START), existing.count(PROJECT_END)
    if starts != ends or starts > 1:
        raise SyncodeError("Malformed or repeated SYNCODE project markers; review manually",
                           code="managed-markers-invalid")
    nl = _newline(existing)
    block = block.replace("\r\n", "\n").replace("\n", nl)
    if not starts:
        if not existing:
            return block
        return existing + (nl if existing.endswith("\n") else nl + nl) + block
    start, end = existing.index(PROJECT_START), existing.index(PROJECT_END)
    if end < start:
        raise SyncodeError("SYNCODE project markers are out of order",
                           code="managed-markers-invalid")
    return existing[:start] + block.rstrip("\r\n") + existing[end + len(PROJECT_END):]


def _drop_break(text: str) -> str:
    return text[:-2] if text.endswith("\r\n") else text[:-1] if text.endswith("\n") else text


def strip_block(existing: str) -> str:
    """Remove the managed block and the separation SYNCODE added; keep the rest."""
    if PROJECT_START not in existing and PROJECT_END not in existing:
        return existing
    merge_block(existing, "")  # validates the markers
    nl = _newline(existing)
    start, end = existing.index(PROJECT_START), existing.index(PROJECT_END)
    before, after = existing[:start], existing[end + len(PROJECT_END):]
    if after.startswith(nl):
        after = after[len(nl):]
    elif after.startswith("\n"):
        after = after[1:]
    # merge_block separated the block by one line break after the text's own
    # final break: drop exactly one when two remain (any newline style).
    shorter = _drop_break(before)
    if shorter != before and _drop_break(shorter) != shorter:
        before = shorter
    return before + after  # every byte that was not SYNCODE's, blanks included


def _load_json_object(path: Path, text: str) -> dict:
    try:
        data = json.loads(text) if text.strip() else {}
    except (ValueError, RecursionError):
        raise SyncodeError(f"{path.name} is not valid JSON; SYNCODE will not rewrite it "
                           "(fix or move it, then retry)", code="destination-conflict") from None
    if not isinstance(data, dict):
        raise SyncodeError(f"{path.name} is not a JSON object", code="destination-conflict")
    return data


def _json_text(data: dict, nl: str = "\n") -> str:
    return (json.dumps(data, indent=2, ensure_ascii=False) + "\n").replace("\n", nl)


# ------------------------------------------------------------------------- plan
def _existing(root: Path, relative: str) -> tuple[str | None, str | None]:
    """Exact text (no newline translation) and raw SHA-256, or (None, None)."""
    path = root / relative
    ensure_safe(path, root)
    if not path.exists():
        return None, None
    if path.stat().st_size > MAX_MANAGED_BYTES:
        raise SyncodeError(f"{relative} exceeds {MAX_MANAGED_BYTES} bytes",
                           code="destination-conflict")
    raw = path.read_bytes()
    try:
        return raw.decode("utf-8"), hashlib.sha256(raw).hexdigest()
    except UnicodeError:
        raise SyncodeError(f"{relative} is not UTF-8 text; SYNCODE will not rewrite it",
                           code="destination-conflict") from None


def _change(root: Path, relative: str, old: str | None, old_sha: str | None, new: str) -> Change | None:
    if old is not None and new == old:
        return None
    if old is None:
        return Change(root / relative, new, "CREATE")
    return Change(root / relative, new, "UPDATE", old, old_sha)


def _empty(relative: str, text: str) -> bool:
    if relative in INSTRUCTIONS.values():
        return not text.strip()
    try:
        return json.loads(text or "{}") == {}
    except (ValueError, RecursionError):
        return False


def build_plan(root: Path, agents: tuple[str, ...], hooks: bool, uninstall: bool,
               hook_args: list[str], created: set[str] | None = None
               ) -> tuple[list[Change], list[str], list[str]]:
    """Return (changes, removals, kept_empty).

    ``removals``: files SYNCODE created that are empty after the plan and will
    be deleted. ``kept_empty``: empty files of unknown ownership that are left.
    """
    resolution = None
    if not uninstall:
        _, resolution = runtime.load(root)
    created = created or set()
    changes: list[Change] = []
    removals: list[str] = []
    kept: list[str] = []
    argv = syncode_argv()

    def after_uninstall(relative: str, text: str | None) -> None:
        if text is None or not _empty(relative, text):
            return
        (removals if relative in created else kept).append(relative)

    for agent in agents:
        relative = INSTRUCTIONS[agent]
        old, old_sha = _existing(root, relative)
        if uninstall:
            new = strip_block(old) if old is not None else None
            if old is not None:
                change = _change(root, relative, old, old_sha, new)
                if change:
                    changes.append(change)
            after_uninstall(relative, new)
        else:
            change = _change(root, relative, old, old_sha,
                             merge_block(old or "", project_block(resolution)))
            if change:
                changes.append(change)
        relative = HOOK_FILES[agent]
        if not hooks and not uninstall:
            continue  # plan/apply without --hooks never reads, adds nor removes hooks
        old, old_sha = _existing(root, relative)
        current = _load_json_object(root / relative, old) if old is not None else None
        nl = _newline(old or "")
        if uninstall:
            new = old
            if current is not None and has_our_hooks(current):
                new = _json_text(strip_hooks(current), nl)
                change = _change(root, relative, old, old_sha, new)
                if change:
                    changes.append(change)
            after_uninstall(relative, new)
            continue
        ours = (claude_hooks if agent == "claude" else codex_hooks)(argv, hook_args)
        merged = merge_hooks(current or {}, ours)
        if current is not None and merged == current:
            continue
        changes.append(_change(root, relative, old, old_sha, _json_text(merged, nl)))
    return changes, removals, kept


def fingerprint(root: Path, agents, hooks: bool, uninstall: bool, hook_args,
                changes: list[Change], removals: list[str]) -> str:
    """Identity of exactly this batch (shown by plan, checked by --expect-plan)."""
    ops = [{"kind": c.kind, "path": c.path.relative_to(root).as_posix(),
            "newSha256": hashlib.sha256(c.content.encode("utf-8")).hexdigest(),
            "oldSha256": c.old_sha256} for c in changes]
    document = {"v": 1, "root": evidence.project_key(root), "agents": list(agents),
                "hooks": bool(hooks), "uninstall": bool(uninstall), "hookArgs": list(hook_args),
                "ops": ops, "remove": sorted(removals)}
    raw = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return PLAN_PREFIX + hashlib.sha256(raw.encode("ascii")).hexdigest()


def _prepare_state_dir(root: Path) -> None:
    """Create ``.syncode/`` (needed for the lock file) without other writes."""
    state = root / ".syncode"
    if is_link_or_reparse(state):
        raise SyncodeError(f"Link not allowed: {state}", code="unsafe-path")
    ensure_safe(state / ".gitignore", root)
    state.mkdir(exist_ok=True)


def _publish_exclusive(path: Path, base: Path, data: bytes) -> bool:
    """Create ``path`` atomically only if absent (complete file or nothing)."""
    ensure_safe(path, base)
    temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    ensure_safe(temp, base)
    with open(temp, "xb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    try:
        os.link(temp, path)
        return True
    except FileExistsError:
        return False
    finally:
        temp.unlink()


def _ensure_state_ignore(root: Path) -> None:
    """``.syncode/.gitignore`` keeps local state out of Git (atomic publish).

    An untracked copy written by an earlier version (unanchored patterns) is
    replaced atomically; a committed one is left for the user to update.
    """
    ignore = root / ".syncode" / ".gitignore"
    ensure_safe(ignore, root)
    if not ignore.exists():
        _publish_exclusive(ignore, root, STATE_GITIGNORE.encode("ascii"))
        return
    if is_link_or_reparse(ignore) or not ignore.is_file() or ignore.stat().st_size > 4096:
        return
    raw = ignore.read_bytes()
    if raw.replace(b"\r\n", b"\n") != LEGACY_STATE_GITIGNORE.encode("ascii"):
        return
    heads = (committed_blobs(root, [".syncode/.gitignore"], git_head(root))
             if is_git_repository(root) else {})
    if heads and matches_commit(raw, heads.get(".syncode/.gitignore")):
        return
    temp = ignore.with_name(f".gitignore.{os.getpid()}.tmp")
    ensure_safe(temp, root)
    with open(temp, "xb") as handle:
        handle.write(STATE_GITIGNORE.encode("ascii"))
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temp, ignore)


def _describe(changes: list[Change], root: Path) -> list[dict]:
    return [{"kind": c.kind, "path": c.path.relative_to(root).as_posix()} for c in changes]


def run(root: Path, agents: tuple[str, ...], hooks: bool, uninstall: bool, apply: bool,
        hook_args: list[str] | None = None, *, home: Path,
        expect_plan: str | None = None) -> dict:
    hook_args = list(hook_args or [])
    workspace = root / PROJECT_SCOPE.work_dir
    if workspace.exists() or is_link_or_reparse(workspace):
        raise TransactionError("Unfinished project transaction; run `syncode project recover`",
                               code="transaction-pending")
    record = _read_record(home, root)
    if record and record["pending"]:
        # Never plan or apply over another operation's unfinished intent; only
        # `project recover` resolves it (a preview stays free of effects).
        raise TransactionError("An earlier project operation did not finish recording "
                               "ownership; run `syncode project recover`",
                               code="transaction-pending")
    created = set(record["created"]) if record else set()
    changes, removals, kept = build_plan(root, agents, hooks, uninstall, hook_args, created)
    planned = fingerprint(root, agents, hooks, uninstall, hook_args, changes, removals)
    result = {"changes": _describe(changes, root), "removals": removals, "keptEmpty": kept,
              "fingerprint": planned, "removed": [], "applied": False,
              "backupDir": str(scope_for(home, root).backup_dir)}
    if expect_plan is not None and expect_plan != planned:
        raise SyncodeError("The project plan changed since it was reviewed; nothing was "
                           "written. Review the current plan and confirm it again.",
                           code="stale-plan")
    if not apply or (not changes and not removals):
        result["status"] = "unchanged" if not changes and not removals else "planned"
        return result
    _prepare_state_dir(root)
    scope = scope_for(home, root)
    report = TransactionReport()
    owned = set(created)
    if uninstall:
        owned -= {INSTRUCTIONS[a] for a in agents} | {HOOK_FILES[a] for a in agents}
    else:
        owned |= {c.path.relative_to(root).as_posix() for c in changes if c.kind == "CREATE"}
    state = {"intent": None, "removed": [], "finishing": False}

    def locked_plan():
        # Ownership read again under the lock: a concurrent operation that
        # committed in between must not have its record overwritten.
        current = _read_record(home, root)
        if (set(current["created"]) if current else set()) != created or (current and current["pending"]):
            raise SyncodeError("Another SYNCODE operation changed this project while planning; "
                               "nothing was written. Review the plan again.", code="stale-plan")
        rebuilt, again, _ = build_plan(root, agents, hooks, uninstall, hook_args, created)
        if fingerprint(root, agents, hooks, uninstall, hook_args, rebuilt, again) != planned:
            raise SyncodeError("Project files changed while planning; nothing was written. "
                               "Review the plan again.", code="stale-plan")
        _ensure_state_ignore(root)
        expect = {c.path.relative_to(root).as_posix():
                  hashlib.sha256(c.content.encode("utf-8")).hexdigest() for c in rebuilt}
        for relative in again:
            expect.setdefault(relative, _sha_of(root, relative))
        intent = {"owned": sorted(owned), "expect": expect, "remove": sorted(again)}
        # Durable intent before any project file changes (same lock as the batch).
        _write_record(home, root, created, intent)
        state["intent"] = intent
        return rebuilt

    def finish(applied):
        # Under the same lock, right after the commit point: no window between.
        intent = state["intent"]
        state["finishing"] = True  # from here files may have changed even without a batch
        state["removed"] = _remove_empty(root, intent["remove"], intent["expect"])
        _write_record(home, root, set(intent["owned"]))

    try:
        applied = apply_planned_transaction(locked_plan, root, verify_change, write_with_backup,
                                            ensure_safe, report=report, scope=scope,
                                            after_commit=finish)
    except BaseException as error:
        unchanged = (not state["finishing"]
                     and report.outcome in ("not-started", "rolled-back"))
        if state["intent"] is not None and unchanged:
            _drop_own_intent(home, root, state["intent"])
        if isinstance(error, TransactionError):
            raise _project_wording(error) from error
        if state["intent"] is not None and not unchanged and isinstance(error, (OSError, ValueError)):
            raise SyncodeError(f"Changes were applied, but recording SYNCODE's ownership did "
                               f"not finish ({error}); run `syncode project recover`",
                               code="recovery-required") from error
        raise
    result.update(changes=_describe(applied, root), applied=True, outcome=report.outcome,
                  status="applied", removed=state["removed"])
    return result


def _drop_own_intent(home: Path, root: Path, intent: dict) -> None:
    """Withdraw this operation's intent after a failure that changed nothing.

    The batch's lock is already released, so the record is changed only under
    the project lock again and only if it still holds exactly this intent:
    another operation (or `project recover`) may have resolved it and
    published ownership meanwhile. If that cannot be done, the intent stays
    for `project recover`, which decides from the files' bytes.
    """
    try:
        with exclusive_home_lock(root, ensure_safe, PROJECT_SCOPE):
            current = _read_record(home, root)
            if current and current["pending"] == intent:
                _write_record(home, root, set(current["created"]))
    except (TransactionError, SyncodeError, OSError, ValueError):
        pass


def _project_wording(error: TransactionError) -> TransactionError:
    """The shared engine speaks of sync.py; in a project the command differs."""
    if "sync.py --recover" not in str(error):
        return error
    return TransactionError(str(error).replace("sync.py --recover", "syncode project recover"),
                            code=error.code)


def recover(root: Path, home: Path) -> tuple[str | None, list[str]]:
    """Recover an interrupted transaction, then finish or drop its ownership intent.

    Returns the outcome (None when nothing was pending) and the paths kept
    because their ownership could not be established. Idempotent.
    """
    report = TransactionReport()
    try:
        outcome = transaction.recover(root, ensure_safe, report, scope=scope_for(home, root))
    except TransactionError as error:
        raise _project_wording(error) from error
    kept: list[str] = []
    record = _read_record(home, root)
    if record and record["pending"]:
        _prepare_state_dir(root)
        with exclusive_home_lock(root, ensure_safe, PROJECT_SCOPE):
            reconciled, kept = _reconcile(home, root, _read_record(home, root))
        outcome = outcome or reconciled
    return outcome, kept


def init(root: Path) -> Path | None:
    """Create ``.syncode/harness.json`` atomically; never overwrite."""
    path = root / runtime.CONFIG_RELATIVE
    _prepare_state_dir(root)
    ensure_safe(path, root)
    _ensure_state_ignore(root)  # also updates an untracked copy from an earlier version
    if path.exists():
        return None
    data = (json.dumps(CONFIG_TEMPLATE, indent=2) + "\n").encode("utf-8")
    return path if _publish_exclusive(path, root, data) else None


# ----------------------------------------------------------------------- status
LEGACY_BACKUP_GLOBS = ("CLAUDE.md.bak.*", "AGENTS.md.bak.*", ".claude/settings.local.json.bak.*",
                       ".codex/hooks.json.bak.*")


def backups(home: Path, root: Path) -> dict:
    """Backups SYNCODE keeps for this project, and historical in-tree copies.

    In-tree ``*.bak.*`` files written by earlier versions are listed, never moved
    or deleted: the user decides (they may hold personal settings).
    """
    folder = scope_for(home, root).backup_dir
    private = []
    if folder.is_dir() and not is_link_or_reparse(folder):
        private = sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*.bak.*")
                         if p.is_file() and not p.name.startswith("."))
    legacy = sorted({p.relative_to(root).as_posix() for pattern in LEGACY_BACKUP_GLOBS
                     for p in root.glob(pattern) if p.is_file()})
    return {"directory": str(folder), "private": private, "legacyInTree": legacy}


def status(root: Path, home: Path) -> dict:
    report: dict = {"root": str(root), "files": {}, "transaction": "clear"}
    workspace = root / PROJECT_SCOPE.work_dir
    if workspace.exists() or is_link_or_reparse(workspace):
        report["transaction"] = "pending-recovery"
    try:
        record = _read_record(home, root)
        if record and record["pending"]:
            report["transaction"] = "pending-recovery"  # ownership intent not finished
    except (OSError, ValueError) as error:
        report["transaction"] = "record-error"
        report["recordError"] = str(error)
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
                    state = ("hooks-installed" if has_our_hooks(_load_json_object(root / relative, text))
                             else "no-syncode-hooks")
                except SyncodeError:
                    state = "invalid-json"
            report["files"][relative] = state
    try:
        report["backups"] = backups(home, root)
    except OSError as error:
        report["backups"] = {"error": str(error)}
    try:
        current, facts, resolution = runtime.current_binding(root)
        report["config"] = "present" if resolution.config.present else "absent"
        report["harnesses"] = [a.harness.id for a in resolution.applied]
        report["trust"] = evidence.trust_status(home, root, resolution.config.commands)["state"]
        report["inventory"] = facts.to_json()["inventory"]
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
    inv = report.get("inventory")
    if inv and not inv.get("complete", True):
        lines.append("inventory: incomplete (" + "; ".join(inv.get("problems", [])[:3]) + ")")
    found = report.get("backups") or {}
    if found.get("private"):
        lines.append(f"backups: {len(found['private'])} in {found['directory']}")
    if found.get("legacyInTree"):
        lines.append("legacy in-tree backups (review, then delete or ignore them): "
                     + ", ".join(found["legacyInTree"]))
    return lines
