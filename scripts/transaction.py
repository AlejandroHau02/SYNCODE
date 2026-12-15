"""Crash-recoverable, fail-closed batch installation for the Engineering Hub.

A transaction records *all* original bytes and expected new hashes before writing
any destination. On an ordinary error, it rolls back immediately. If interrupted
mid-operation, a later explicit --recover restores the prior state only if
destinations still match the transaction's expected old/new bytes.

There is no claim of multi-file atomic visibility or protection against hostile
concurrent local filesystem mutation; those limitations are documented.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import tempfile
import time
from datetime import datetime, timezone
from secrets import token_hex

from cli_contract import SyncodeError
from path_safety import is_link_or_reparse

WORK_DIR = ".ai-engineering-hub-transaction"
LOCK_FILE = ".ai-engineering-hub.sync.lock"
LOCK_MARKER = b"AI_ENGINEERING_HUB_SYNC_LOCK_v1\n"
JOURNAL = "journal.json"
MAX_JOURNAL_BYTES = 1024 * 1024
MAX_FILES = 300
MAX_ORIGINAL_BYTES = 16 * 1024 * 1024
HEX64 = re.compile(r"[0-9a-f]{64}\Z")
BACKUP_RE = re.compile(r"[\w.-]+\.bak\.[0-9TZ]+-[0-9a-f]{16}\Z")
SKILL_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*\Z")
AGENT_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\Z")


@dataclass(frozen=True)
class Scope:
    """Where a transaction may write: workspace, lock and managed destinations.

    ``HOME_SCOPE`` is the historical global installation (unchanged). Other
    scopes (e.g. a project, see harness_project) reuse the same journal,
    rollback and recovery logic with their own fixed allow-list; journal paths
    are always re-validated against the scope while recovering.
    """

    work_dir: str
    lock_file: str
    allowed: object            # callable(str) -> bool, POSIX path relative to the root
    created_roots: tuple
    # Where final backups go. None (home scope): next to the destination, as
    # before. A project scope uses a private per-project folder in the SYNCODE
    # home, so backups never land in the repository's working tree.
    backup_dir: "Path | None" = None
    # Trusted folder above backup_dir: path safety is checked from here down.
    backup_base: "Path | None" = None


class TransactionError(SyncodeError):
    """Transaction was rejected or needs explicit recovery.

    Still a ValueError. The default contract code covers journal/snapshot
    validation during rollback or recovery; other failures pass a code.
    """

    default_code = "recovery-blocked"


# Outcome of the destination files for one transaction (see the CLI contract):
#   not-started      no destination was modified by this attempt;
#   rolled-back      destinations may have been written and were restored;
#   committed        every destination was written and verified, and the
#                    committed journal was recorded (the commit point);
#   recovery-pending destinations may be partially applied; the journal is
#                    preserved and `sync.py --recover` is required;
#   unknown          (normally recovery only) the workspace held no journal and no
#                    recovery data; nothing was restored and the earlier
#                    result cannot be determined from the workspace.
OUTCOMES = ("not-started", "rolled-back", "committed", "recovery-pending", "unknown")
CLEANUP_RETRY_DELAY = 0.25
# "rolled-back" is terminal: destinations were restored and only the workspace
# cleanup remains (its snapshots may already be gone).
JOURNAL_STATES = ("preparing", "pending", "committed", "rolled-back")


def _describe(error: BaseException) -> str:
    """Error detail safe for contract messages; hide unexpected exception text."""
    if isinstance(error, (OSError, SyncodeError)):
        return str(error)
    return type(error).__name__


@dataclass
class TransactionReport:
    """Mutable outcome holder, filled in even when an exception propagates."""

    outcome: str = "not-started"


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


@contextmanager
def exclusive_home_lock(home: Path, ensure_safe, scope: "Scope | None" = None):
    """Serialize applying and recovering across independent Python processes.

    Keep a fixed, validated lock file in home so a process killed mid-write
    releases its OS advisory lock automatically. Never unlink the lock path:
    unlinking could let two processes lock different inodes.
    """
    lock_path = home / (scope or HOME_SCOPE).lock_file
    ensure_safe(lock_path, home)
    flags = (os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
             | getattr(os, "O_BINARY", 0))
    # This file deliberately persists, including after a clean installation.
    fd = os.open(lock_path, flags, 0o600)
    acquired = False
    try:
        ensure_safe(lock_path, home)
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise TransactionError(
                "Installation lock is not a regular file",
                code="lock-unexpected",
            )
        if os.name == "nt":
            import msvcrt
            os.lseek(fd, 0, os.SEEK_SET)
            try:
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            except OSError:
                raise TransactionError(
                    "Another installation/recovery is active; do not recover concurrently",
                    code="lock-busy",
                ) from None
        else:
            import fcntl
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise TransactionError(
                    "Another installation/recovery is active; do not recover concurrently",
                    code="lock-busy",
                ) from None
        acquired = True
        size = os.fstat(fd).st_size
        if size == 0:
            os.write(fd, LOCK_MARKER)
            os.fsync(fd)
        else:
            os.lseek(fd, 0, os.SEEK_SET)
            if os.read(fd, len(LOCK_MARKER) + 1) != LOCK_MARKER:
                raise TransactionError(
                    f"Unexpected existing installation lock contents: {lock_path}",
                    code="lock-unexpected",
                )
        yield
    finally:
        try:
            if acquired:
                if os.name == "nt":
                    import msvcrt
                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def _scope_lock(home: Path, ensure_safe, scope: "Scope | None"):
    """The home scope keeps the historical two-argument call (tests patch it)."""
    if scope is None or scope is HOME_SCOPE:
        return exclusive_home_lock(home, ensure_safe)
    return exclusive_home_lock(home, ensure_safe, scope)


def _flush_parent(directory: Path) -> None:
    """Durably flush directories where POSIX permits; Windows may not allow it."""
    if os.name == "nt":
        return
    fd = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _relative(path: Path, home: Path) -> str:
    try:
        relative = path.relative_to(home)
    except ValueError:
        raise TransactionError("Transaction destination escapes home", code="unsafe-path") from None
    return relative.as_posix()


def _allowed_relative(value: str) -> bool:
    """Do not trust journal path strings while recovering."""
    if not isinstance(value, str) or "\\" in value or not value or "%" in value:
        return False
    parts = PurePosixPath(value).parts
    if any(part in ("", ".", "..") for part in value.split("/")):
        return False
    if parts in ((".claude", "CLAUDE.md"), (".codex", "AGENTS.md")):
        return True
    if len(parts) == 4 and parts[0:2] in (
        (".claude", "skills"), (".agents", "skills")
    ):
        return parts[3] == "SKILL.md" and bool(SKILL_RE.fullmatch(parts[2]))
    if len(parts) == 3 and parts[0:2] in (
        (".claude", "agents"), (".codex", "agents")
    ):
        extension = ".md" if parts[0] == ".claude" else ".toml"
        filename = parts[2]
        return filename.endswith(extension) and bool(AGENT_RE.fullmatch(filename))
    return False


HOME_SCOPE = Scope(WORK_DIR, LOCK_FILE, _allowed_relative, (".claude", ".agents", ".codex"))


def _read_journal(directory: Path, home: Path, ensure_safe, scope: "Scope | None" = None) -> dict:
    scope = scope or HOME_SCOPE
    ensure_safe(directory / JOURNAL, home)
    journal = directory / JOURNAL
    if not journal.is_file():
        raise TransactionError(f"Incomplete transaction directory without journal: {directory}. "
                               "Inspect it manually before removal.")
    raw = journal.read_bytes()
    if len(raw) > MAX_JOURNAL_BYTES:
        raise TransactionError("Transaction journal exceeds size limit")
    try:
        data = json.loads(raw)
    except (UnicodeError, ValueError):
        raise TransactionError("Invalid transaction journal") from None
    if not isinstance(data, dict) or set(data) != {"version", "state", "entries", "createdDirs"}:
        raise TransactionError("Invalid transaction journal fields")
    if type(data["version"]) is not int or data["version"] != 1 or data["state"] not in JOURNAL_STATES:
        raise TransactionError("Invalid transaction state/version")
    if not isinstance(data["entries"], list) or len(data["entries"]) > MAX_FILES:
        raise TransactionError("Invalid transaction entry count")
    if not isinstance(data["createdDirs"], list) or len(data["createdDirs"]) > 5000:
        raise TransactionError("Invalid created directory list")
    seen = set()
    for index, record in enumerate(data["entries"]):
        if not isinstance(record, dict) or set(record) != (
            {"path", "oldSha256", "newSha256", "snapshot", "backup", "originalMode"}
        ):
            raise TransactionError("Invalid transaction entry structure")
        rel = record["path"]
        if not scope.allowed(rel) or rel in seen:
            raise TransactionError("Unsafe or duplicate transaction destination")
        seen.add(rel)
        if not isinstance(record["newSha256"], str) or not HEX64.fullmatch(record["newSha256"]):
            raise TransactionError("Invalid new-file hash")
        old = record["oldSha256"]
        if old is not None and (not isinstance(old, str) or not HEX64.fullmatch(old)):
            raise TransactionError("Invalid old-file hash")
        snapshot, backup, mode = (record["snapshot"], record["backup"], record["originalMode"])
        if old is None:
            if snapshot is not None or backup is not None or mode is not None:
                raise TransactionError("New file unexpectedly has a backup")
        elif (snapshot != f"before-{index:04d}.bin"
              or not isinstance(backup, str) or not BACKUP_RE.fullmatch(backup)
              or not backup.startswith(Path(rel).name + ".bak.")
              or type(mode) is not int or not 0 <= mode <= 0o7777):
            raise TransactionError("Invalid original file metadata")
    if any(not isinstance(name, str) for name in data["createdDirs"]):
        raise TransactionError("Invalid created directory record")
    if len(data["createdDirs"]) != len(set(data["createdDirs"])):
        raise TransactionError("Duplicate directory records")
    for rel in data["createdDirs"]:
        if (not isinstance(rel, str) or rel.split("/")[0] not in scope.created_roots
            or "\\" in rel or any(part in ("", ".", "..") for part in rel.split("/"))
            or rel == scope.work_dir):
            raise TransactionError("Unsafe created directory path")
        if not any(item_path.startswith(rel + "/") for item_path in seen):
            raise TransactionError("Created directory is unrelated to managed changes")
    return data


def _save_journal(directory: Path, state: dict) -> None:
    raw = (json.dumps(state, sort_keys=True, indent=2) + "\n").encode("utf-8")
    if len(raw) > MAX_JOURNAL_BYTES:
        raise TransactionError("Transaction journal size limit exceeded", code="transaction-limit")
    temp = directory / (JOURNAL + ".tmp")
    # A stale temp file can only come from an interrupted earlier save in this
    # workspace (always written under the home lock); never follow a link.
    if temp.exists() and not is_link_or_reparse(temp) and temp.is_file():
        temp.unlink()
    with temp.open("xb") as handle:
        handle.write(raw)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temp, directory / JOURNAL)
    _flush_parent(directory)


def _snapshot(directory: Path, index: int, raw: bytes) -> str:
    if len(raw) > MAX_ORIGINAL_BYTES:
        raise TransactionError("Existing file exceeds 16 MiB transaction snapshot limit",
                               code="transaction-limit")
    name = f"before-{index:04d}.bin"
    with (directory / name).open("xb") as handle:
        handle.write(raw)
        handle.flush()
        os.fsync(handle.fileno())
    return name


def _new_dirs(path: Path, home: Path) -> list[str]:
    dirs = []
    parent = path.parent
    while parent != home:
        if not parent.exists():
            dirs.append(_relative(parent, home))
        parent = parent.parent
    return dirs


def _backup_path(record: dict, home: Path, scope: "Scope | None") -> tuple[Path, Path]:
    """(backup path, base it must stay inside) for a journal record."""
    if scope is not None and scope.backup_dir is not None:
        parent = PurePosixPath(record["path"]).parent
        return (scope.backup_dir / Path(*parent.parts) / record["backup"],
                scope.backup_base or scope.backup_dir)
    return (home / Path(record["path"])).with_name(record["backup"]), home


def _backups(data: dict, directory: Path, home: Path, ensure_safe,
             scope: "Scope | None" = None) -> None:
    """Preserve old versions as .bak.* files on successful apply."""
    for index, item in enumerate(data["entries"]):
        if item["snapshot"] is None:
            continue
        backup, base = _backup_path(item, home, scope)
        external = scope is not None and scope.backup_dir is not None
        ensure_safe(backup, base)
        if backup.exists():
            raise TransactionError(
                f"Backup path already exists: {backup}",
                code="destination-conflict",
            )
        snapshot = directory / item["snapshot"]
        original = snapshot.read_bytes()
        if _sha(original) != item["oldSha256"]:
            raise TransactionError(
                "Snapshot hash changed before final backup",
                code="integrity-mismatch",
            )
        # Write a complete, separate copy, then publish it atomically with an
        # EXCLUSIVE hardlink. An interruption cannot leave a partially written
        # final .bak file; the original snapshot stays separate and available
        # for rollback. An external backup folder gets its prepared copy in
        # that same folder: a hardlink never crosses volumes.
        if not external:
            prepared = directory / f"backup-ready-{index:04d}.bin"
        else:
            backup.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            ensure_safe(backup, base)
            prepared = backup.with_name(f".{backup.name}.ready")
            if prepared.exists() and not is_link_or_reparse(prepared) and prepared.is_file():
                prepared.unlink()  # left by an interrupted earlier attempt of this backup
        try:
            with prepared.open("xb") as out:
                out.write(original)
                out.flush()
                os.fsync(out.fileno())
            os.chmod(prepared, item["originalMode"] if not external else 0o600)
            os.link(prepared, backup)
        finally:
            if external and prepared.exists():
                prepared.unlink()
        if external and _sha(backup.read_bytes()) != item["oldSha256"]:
            raise TransactionError(f"Backup verification failed: {backup}",
                                   code="integrity-mismatch")
        print(f"BACKUP {backup}")


def _cleanup(directory: Path) -> None:
    """Remove the workspace, deleting the journal LAST.

    A partial failure therefore leaves either the journal (recover can redo
    the cleanup) or an empty directory (recover removes it), never recovery
    data without its journal.
    """
    if is_link_or_reparse(directory) or not directory.is_dir():
        raise TransactionError("Unsafe transaction workspace", code="unsafe-path")
    for entry in directory.iterdir():
        if entry.name == JOURNAL:
            continue
        if entry.is_dir() and not is_link_or_reparse(entry):
            shutil.rmtree(entry)
        else:
            entry.unlink()
    journal = directory / JOURNAL
    if journal.exists():
        journal.unlink()
    directory.rmdir()


def _cleanup_with_retry(directory: Path) -> None:
    """Retry once after a short pause (transient Windows scanner/indexer locks)."""
    try:
        _cleanup(directory)
    except Exception:
        time.sleep(CLEANUP_RETRY_DELAY)
        _cleanup(directory)


def _is_empty_workspace(directory: Path) -> bool:
    """No journal and nothing but an unpublished journal temp file.

    Such a workspace carries no recovery data: either the first journal was
    never recorded (no destination written yet) or a cleanup removed the
    journal last and stopped before rmdir. Removing it loses nothing.
    """
    if is_link_or_reparse(directory) or not directory.is_dir():
        return False
    entries = list(directory.iterdir())
    if any(entry.name != JOURNAL + ".tmp" for entry in entries):
        return False
    return all(
        not is_link_or_reparse(entry) and entry.is_file()
        and entry.stat().st_size <= MAX_JOURNAL_BYTES
        for entry in entries
    )


def _restore_bytes(destination: Path, raw: bytes, mode: int, home: Path, ensure_safe) -> None:
    ensure_safe(destination, home)
    parent = destination.parent
    if not parent.is_dir():
        raise TransactionError(f"Restore parent is absent or unsafe: {parent}")
    temp_name = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", dir=parent, delete=False
        ) as handle:
            temp_name = Path(handle.name)
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp_name, mode)
        ensure_safe(destination, home)
        os.replace(temp_name, destination)
    finally:
        if temp_name is not None and temp_name.exists():
            temp_name.unlink()


_CLEANUP_FAILED_MESSAGES = {
    "committed": "Changes were committed and verified, but",
    "rolled-back": "Changes were rolled back, but",
    "not-started": "No destination was modified, but",
    "unknown": "No destination was modified by this recovery, but",
}


def _finish(directory: Path, outcome: str, report: TransactionReport) -> str:
    """Record a terminal outcome first, then remove the workspace.

    The outcome survives a cleanup failure (including a failed final rmdir
    after the journal was deleted): the caller always learns whether the batch
    was committed or rolled back, with an explicit ``cleanup-failed`` error.
    """
    report.outcome = outcome
    try:
        _cleanup_with_retry(directory)
    except Exception as cleanup_error:
        raise TransactionError(
            f"{_CLEANUP_FAILED_MESSAGES[outcome]} the transaction workspace could not be "
            f"removed ({_describe(cleanup_error)}). Do not re-apply; run "
            "sync.py --recover to finish cleanup.",
            code="cleanup-failed",
        ) from cleanup_error
    return outcome


def _rollback(directory: Path, home: Path, ensure_safe,
              report: TransactionReport | None = None, scope: "Scope | None" = None) -> str:
    """Finish or revert a journaled transaction; return its destination outcome.

    ``report.outcome`` is updated as soon as the outcome is known, so it stays
    accurate when cleanup (or anything after it) raises.
    """
    report = report if report is not None else TransactionReport()
    ensure_safe(directory / JOURNAL, home)
    if _is_empty_workspace(directory):
        return _finish(directory, "unknown", report)
    data = _read_journal(directory, home, ensure_safe, scope)
    if data["state"] == "committed":
        # Already past the commit point: never revert, only finish cleanup.
        return _finish(directory, "committed", report)
    if data["state"] == "preparing":
        return _finish(directory, "not-started", report)
    if data["state"] == "rolled-back":
        return _finish(directory, "rolled-back", report)

    # Verify every destination/snapshot/backup before reverting ANY files.
    # Never overwrite user modifications or act on tampered journal paths.
    actions = []
    for record in data["entries"]:
        dest = home / Path(record["path"])
        ensure_safe(dest, home)
        if record["oldSha256"] is not None:
            snapshot_path = directory / record["snapshot"]
            ensure_safe(snapshot_path, home)
            original = snapshot_path.read_bytes()
            if len(original) > MAX_ORIGINAL_BYTES or _sha(original) != record["oldSha256"]:
                raise TransactionError(f"Missing or corrupted rollback snapshot for {dest}")
        else:
            original = None
        existing = dest.read_bytes() if dest.exists() else None
        old_hash = record["oldSha256"]
        new_hash = record["newSha256"]
        if existing is None:
            if old_hash is not None:
                raise TransactionError(f"Original file disappeared; refusing rollback: {dest}")
            action = "untouched"
        else:
            current = _sha(existing)
            if old_hash is not None and current == old_hash:
                action = "untouched"
            elif current == new_hash:
                action = "restore" if old_hash is not None else "delete"
            else:
                raise TransactionError(
                    f"File has unrecognized changes; preserve journal and inspect: {dest}"
                )
        backup = None
        if record["backup"]:
            backup, base = _backup_path(record, home, scope)
            try:
                ensure_safe(backup, base)
            except (OSError, ValueError):
                backup = None  # never touched through a link; restoring proceeds
        if backup is not None:
            if backup.exists() and _sha(backup.read_bytes()) != old_hash:
                raise TransactionError(f"Backup file changed; manual recovery required: {backup}")
        actions.append((record, dest, original, action, backup))

    # Roll back in reverse order. Leave the journal intact until all actions
    # succeed so a failure can be retried safely using --recover.
    for record, dest, original, action, backup in reversed(actions):
        if action == "delete":
            ensure_safe(dest, home)
            if _sha(dest.read_bytes()) != record["newSha256"]:
                raise TransactionError(f"Destination changed during rollback: {dest}")
            dest.unlink()
        elif action == "restore":
            if _sha(dest.read_bytes()) != record["newSha256"]:
                raise TransactionError(f"Destination changed during rollback: {dest}")
            _restore_bytes(dest, original, record["originalMode"], home, ensure_safe)
        if backup is not None and backup.exists():
            backup.unlink()
    for name in sorted(set(data["createdDirs"]), key=lambda x: len(x.split("/")), reverse=True):
        folder = home / Path(name)
        ensure_safe(folder / ".placeholder", home)
        if folder.is_dir():
            try:
                folder.rmdir()
            except OSError:
                pass  # Leave a directory if unrelated user data appeared.
    # Record the terminal state before deleting snapshots: if cleanup stops
    # midway, --recover finishes it instead of failing on missing snapshots.
    data["state"] = "rolled-back"
    _save_journal(directory, data)
    return _finish(directory, "rolled-back", report)


def recover(home: Path, ensure_safe, report: TransactionReport | None = None,
            scope: "Scope | None" = None) -> str | None:
    """Explicit recovery; refuse concurrent installation and unknown modifications.

    Return None when there is nothing to recover, otherwise the outcome of the
    recovered transaction ("rolled-back", "committed", "not-started" or
    "unknown" for an empty, journal-less workspace). The
    result keeps the truthiness of the former bool return value. When it
    raises, ``report.outcome`` keeps any terminal outcome already reached.
    """
    scope = scope or HOME_SCOPE
    directory = home / scope.work_dir
    ensure_safe(directory / JOURNAL, home)
    if not directory.exists():
        return None
    with _scope_lock(home, ensure_safe, scope):
        # Recheck after acquiring the process-wide lock.
        ensure_safe(directory / JOURNAL, home)
        if not directory.exists():
            return None
        return _rollback(directory, home, ensure_safe, report, scope)


def apply_transaction(changes, home: Path, verify_change, write_change, ensure_safe,
                      report: TransactionReport | None = None,
                      scope: "Scope | None" = None) -> None:
    """Exclusive, crash-recoverable application of an approved batch.

    ``report.outcome`` describes the destinations whether this returns or raises.
    """
    report = report if report is not None else TransactionReport()
    report.outcome = "not-started"
    if not changes:
        return
    with _scope_lock(home, ensure_safe, scope):
        _apply_transaction_locked(changes, home, verify_change, write_change, ensure_safe, report,
                                  scope)


def apply_planned_transaction(plan, home: Path, verify_change, write_change, ensure_safe,
                              report: TransactionReport | None = None,
                              scope: "Scope | None" = None, after_commit=None):
    """Build and apply a batch under ONE acquisition of the exclusive home lock.

    ``plan()`` runs while the lock is held and after the pending-transaction
    check, before the workspace is created or any destination is touched; it
    returns the changes to apply or raises to reject (e.g. a stale bound plan).
    The lock is not re-entrant, so callers must not take it themselves.
    ``after_commit(changes)`` runs under the same lock once the batch is
    committed (or when it was empty); its failures leave the batch committed.
    Returns the changes that were applied (possibly empty).
    """
    report = report if report is not None else TransactionReport()
    report.outcome = "not-started"
    scope = scope or HOME_SCOPE
    with _scope_lock(home, ensure_safe, scope):
        directory = home / scope.work_dir
        # Validate parents through the journal path: ensure_safe(directory)
        # would reject an existing workspace directory as "not a regular file"
        # (unsafe-path) instead of reporting the pending transaction.
        ensure_safe(directory / JOURNAL, home)
        if directory.exists() or is_link_or_reparse(directory):
            raise TransactionError(
                "Unfinished installation transaction; inspect and run sync.py --recover "
                "before planning new changes",
                code="transaction-pending",
            )
        changes = plan()
        if changes:
            _apply_transaction_locked(changes, home, verify_change, write_change,
                                      ensure_safe, report, scope)
        if after_commit is not None:
            after_commit(changes)
        return changes


def _apply_transaction_locked(changes, home: Path, verify_change, write_change, ensure_safe,
                              report: TransactionReport | None = None,
                              scope: "Scope | None" = None):
    """Stage preimages first; write, then commit or revert the entire batch."""
    report = report if report is not None else TransactionReport()
    if not changes:
        return
    if len(changes) > MAX_FILES:
        raise TransactionError(f"Refusing transaction of more than {MAX_FILES} files",
                               code="transaction-limit")
    scope = scope or HOME_SCOPE
    directory = home / scope.work_dir
    ensure_safe(directory / JOURNAL, home)
    if directory.exists() or is_link_or_reparse(directory):
        raise TransactionError("Unfinished transaction exists; run sync.py --recover",
                               code="transaction-pending")

    # Exclusive mkdir is the single-writer lock for this home.
    directory.mkdir(mode=0o700)
    journal = {"version": 1, "state": "preparing", "entries": [], "createdDirs": []}
    # Phases: created -> preparing -> pending (destinations may change) -> committed.
    phase = "created"
    try:
        _save_journal(directory, journal)
        phase = "preparing"
        created = []
        for index, change in enumerate(changes):
            verify_change(change, home)
            rel = _relative(change.path, home)
            if not scope.allowed(rel):
                raise TransactionError(
                    f"Unsupported managed destination: {rel}",
                    code="unsafe-path",
                )
            raw = change.path.read_bytes() if change.path.exists() else None
            # Bind the snapshot to the bytes the plan was built from: a change
            # between the last verify and this read must not be journaled as
            # the "original" (and later restored or backed up as such).
            planned_old = getattr(change, "old_sha256", None)
            if planned_old is not None and (raw is None or _sha(raw) != planned_old):
                raise TransactionError(
                    f"Destination changed since planning: {change.path}",
                    code="destination-changed",
                )
            new_bytes = change.content.encode("utf-8")
            before = _snapshot(directory, index, raw) if raw is not None else None
            backup = (f"{change.path.name}.bak."
                      f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')}-{token_hex(8)}"
                      if raw is not None else None)
            journal["entries"].append({
                "path": rel, "oldSha256": _sha(raw) if raw is not None else None,
                "newSha256": _sha(new_bytes), "snapshot": before, "backup": backup,
                "originalMode": stat.S_IMODE(change.path.stat().st_mode) if raw is not None else None,
            })
            created.extend(_new_dirs(change.path, home))
        journal["createdDirs"] = list(dict.fromkeys(created))
        # Final preflight before recording the durable intent. Backup paths are
        # checked too: an unsafe backup folder must stop the batch before any write.
        for change in changes:
            verify_change(change, home)
        for entry in journal["entries"]:
            if entry["backup"]:
                ensure_safe(*_backup_path(entry, home, scope))
        journal["state"] = "pending"
        phase = "pending"
        _save_journal(directory, journal)
        for change in changes:
            verify_change(change, home)
            write_change(change, home, create_backup=False)
        # Verify all final bytes before creating backups or marking committed.
        for item in journal["entries"]:
            destination = home / Path(item["path"])
            ensure_safe(destination, home)
            if not destination.is_file() or _sha(destination.read_bytes()) != item["newSha256"]:
                raise TransactionError(f"Post-write integrity mismatch: {destination}",
                                       code="integrity-mismatch")
        _backups(journal, directory, home, ensure_safe, scope)
        journal["state"] = "committed"
        # The commit point is the atomic replacement inside _save_journal. A
        # later failure in that call (e.g. a POSIX directory fsync) is handled
        # below: _rollback re-reads the journal and never reverts a commit.
        _save_journal(directory, journal)
        phase = "committed"
    except BaseException as original:
        if phase == "created":
            # The first journal was never recorded and no destination was
            # written. This process created the workspace exclusively under
            # the lock, so remove it. If that fails, the workspace holds at
            # most journal.json.tmp, which --recover removes safely.
            try:
                _cleanup(directory)
            except Exception as cleanup_error:
                if not isinstance(original, Exception):
                    # Keep KeyboardInterrupt/SystemExit semantics (a bare
                    # `raise` here would re-raise the cleanup error instead).
                    raise original from cleanup_error
                raise TransactionError(
                    f"Install aborted before any write ({type(original).__name__}); "
                    f"workspace cleanup failed ({_describe(cleanup_error)}). "
                    "No destination was modified; run sync.py --recover to remove "
                    "the empty transaction workspace.",
                    code="cleanup-failed",
                ) from original
            raise
        # Preparation cannot have touched target files; after "pending" the
        # destinations may be partially written until rollback succeeds.
        # _rollback re-reads the journal: if the committed journal was already
        # recorded (e.g. a directory fsync failed after the atomic replace),
        # it reports "committed" and never reverts.
        report.outcome = "recovery-pending" if phase == "pending" else "not-started"
        try:
            _rollback(directory, home, ensure_safe, report, scope)
        except Exception as rollback_error:
            if not isinstance(original, Exception):
                # Defect fix: an interrupt must stay an interrupt (exit 130)
                # even when rollback or its cleanup fails; report.outcome and
                # the preserved journal carry the recovery state.
                raise original from rollback_error
            if getattr(rollback_error, "code", None) == "cleanup-failed":
                # Terminal outcome already recorded; keep the original cause.
                raise TransactionError(
                    f"Install failed ({type(original).__name__}). {rollback_error}",
                    code="cleanup-failed",
                ) from original
            raise TransactionError(
                f"Install interrupted ({type(original).__name__}); "
                f"rollback incomplete ({_describe(rollback_error)}). "
                "Transaction preserved; run sync.py --recover after inspection.",
                code="recovery-required",
            ) from original
        raise

    # Past the commit point: destinations and backups are final. Never roll
    # back. Retry the workspace removal once (transient Windows file locks);
    # otherwise report the committed state with an explicit cleanup error.
    _finish(directory, "committed", report)
