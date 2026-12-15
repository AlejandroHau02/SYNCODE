"""Evidence, gate and command trust for harness verification.

State that a repository must not control lives OUTSIDE the repository, in
``<home>/.syncode/``:

* ``trust.json``: per-project SHA-256 of the exact command set the user approved;
* ``evidence.key``: local HMAC-SHA256 key used to sign evidence records.

Evidence is written to ``<project>/.syncode/evidence/latest.json`` (ignored by
Git through a generated ``.gitignore``). The HMAC detects edited, forged or
copied evidence by anything that cannot read the key; it is not a defence
against a process of the same user that reads it (documented in ADR-0011).
"""
from __future__ import annotations

from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import tempfile
import time

from cli_contract import SyncodeError
from harness_checks import EVIDENCE_GITIGNORE, resolve_executable
from path_safety import is_link_or_reparse
from sync import ensure_safe
from transaction import Scope, TransactionError, exclusive_home_lock

STATE_DIR = ".syncode"
TRUST_FILE = "trust.json"
KEY_FILE = "evidence.key"
EVIDENCE_DIR = ".syncode/evidence"
EVIDENCE_FILE = "latest.json"
MAX_STATE_BYTES = 1024 * 1024
MAX_EVIDENCE_BYTES = 4 * 1024 * 1024
# Version 2 binds the inventory policy, the honoured exclusion rules and the
# consistency of the validated view; version 1 records cannot prove them.
EVIDENCE_SCHEMA = 3
BINDING_LABELS = {"syncodeVersion": "SYNCODE version", "configDigest": "project configuration",
                  "registryLock": "harness registry", "harnesses": "applied harnesses",
                  "inventory": "inventory policy, exclusion rules, coverage or commit (HEAD)",
                  "runtime": "Python interpreter of the validators",
                  "commandsDigest": "project commands or the executables they resolve to"}


def _canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def project_key(root: Path) -> str:
    return os.path.normcase(str(root.resolve()))


def _atomic_write(path: Path, base: Path, data: bytes, mode: int = 0o600) -> None:
    ensure_safe(path, base)
    path.parent.mkdir(parents=True, exist_ok=True)
    ensure_safe(path, base)
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp, mode)
        ensure_safe(path, base)
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def _read_bounded(path: Path, base: Path, limit: int) -> bytes | None:
    ensure_safe(path, base)
    if not path.exists():
        return None
    with open(path, "rb") as handle:
        raw = handle.read(limit + 1)
    if len(raw) > limit:
        raise SyncodeError(f"File exceeds {limit} bytes: {path}", code="integrity-mismatch")
    return raw


# ----------------------------------------------------------------------- trust
# What an approval covers (docs/ADR-0011.md): every command's id, kind, argv,
# timeout and severity, in execution order, plus the executable each argv[0]
# resolves to when the user reviews it. It does not cover the executable's
# bytes, scripts it loads, dependencies, interpreter behaviour or the inherited
# environment: those remain the project owner's responsibility. Revocation
# governs future runs; evidence already recorded keeps describing that run.
TRUST_ALGORITHM = 2
STATE_LOCK_TIMEOUT = 10.0
STATE_SCOPE = Scope(".syncode/state-work", ".syncode/state.lock", lambda _rel: False, ())


def resolved_commands(commands, root: Path) -> list[dict]:
    """Commands in execution order with the executable a run would use now."""
    out = []
    for c in commands:
        executable = resolve_executable(c["run"][0], root)
        out.append({"id": c["id"], "kind": c["kind"], "run": list(c["run"]),
                    "timeout": c["timeout"], "severity": c["severity"],
                    "resolved": None if executable is None else os.path.normcase(executable)})
    return out


def commands_digest(commands, root: Path, resolved: list[dict] | None = None) -> str | None:
    """Identity of the commands as they would run: approved, bound into
    evidence and executed from one resolution (``resolved``) when given."""
    if not commands:
        return None
    resolved = resolved if resolved is not None else resolved_commands(commands, root)
    return hashlib.sha256(_canonical({"v": TRUST_ALGORITHM, "commands": resolved})).hexdigest()


@contextmanager
def _state_lock(home: Path):
    """Serialize trust-store and key mutations across processes (bounded wait)."""
    state = home / STATE_DIR
    ensure_safe(state / TRUST_FILE, home)
    state.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + STATE_LOCK_TIMEOUT
    with ExitStack() as stack:
        while True:
            try:
                stack.enter_context(exclusive_home_lock(home, ensure_safe, STATE_SCOPE))
                break
            except TransactionError as error:
                if error.code != "lock-busy" or time.monotonic() > deadline:
                    raise SyncodeError("SYNCODE state is locked by another process; retry",
                                       code="lock-busy") from None
                time.sleep(0.05)
        yield


def _load_trust(home: Path) -> dict:
    raw = _read_bounded(home / STATE_DIR / TRUST_FILE, home, MAX_STATE_BYTES)
    if raw is None:
        return {"schemaVersion": 1, "projects": {}}
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeError, ValueError, RecursionError):
        raise SyncodeError("SYNCODE trust store is corrupt; inspect or remove "
                           f"{home / STATE_DIR / TRUST_FILE}", code="integrity-mismatch") from None
    if (not isinstance(data, dict) or set(data) != {"schemaVersion", "projects"}
            or data["schemaVersion"] != 1 or not isinstance(data["projects"], dict)):
        raise SyncodeError("SYNCODE trust store has an unexpected structure",
                           code="integrity-mismatch")
    return data


def trust_status(home: Path, root: Path, commands, resolved: list[dict] | None = None) -> dict:
    """Approval state; a store that cannot be read is ``error`` (commands stay blocked)."""
    digest = commands_digest(commands, root, resolved)
    if digest is None:
        return {"state": "none", "commandsDigest": None}
    try:
        entry = _load_trust(home)["projects"].get(project_key(root))
    except (OSError, SyncodeError) as error:
        return {"state": "error", "commandsDigest": digest, "message": str(error)}
    if not isinstance(entry, dict):
        return {"state": "not-approved", "commandsDigest": digest}
    if entry.get("commandsSha256") != digest:
        return {"state": "changed", "commandsDigest": digest,
                "approvedDigest": entry.get("commandsSha256")}
    return {"state": "approved", "commandsDigest": digest, "approvedAt": entry.get("approvedAt")}


def approve(home: Path, root: Path, commands, expected: str) -> dict:
    """Record approval only for the exact command set the user reviewed."""
    digest = commands_digest(commands, root)
    if digest is None:
        raise SyncodeError("The project declares no commands to approve", code="invalid-arguments")
    if expected != digest:
        raise SyncodeError("The project commands (or the executables they resolve to) changed "
                           "since they were shown; review them again (nothing was approved)",
                           code="stale-plan")
    with _state_lock(home):
        data = _load_trust(home)
        data["projects"][project_key(root)] = {
            "commandsSha256": digest,
            "approvedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        _atomic_write(home / STATE_DIR / TRUST_FILE, home,
                      (json.dumps(data, indent=2, sort_keys=True) + "\n").encode("utf-8"))
    return trust_status(home, root, commands)


def revoke(home: Path, root: Path) -> bool:
    with _state_lock(home):
        data = _load_trust(home)
        removed = data["projects"].pop(project_key(root), None) is not None
        if removed:
            _atomic_write(home / STATE_DIR / TRUST_FILE, home,
                          (json.dumps(data, indent=2, sort_keys=True) + "\n").encode("utf-8"))
    return removed


# ------------------------------------------------------------------------ keys
def _parse_key(raw: bytes, path: Path) -> bytes:
    text = raw.decode("ascii", "replace").strip()
    if len(text) != 64 or any(c not in "0123456789abcdef" for c in text):
        raise SyncodeError(f"Evidence key is corrupt: {path}", code="integrity-mismatch")
    return bytes.fromhex(text)


def _key(home: Path, create: bool) -> bytes | None:
    """The local HMAC key. Created once, under the state lock, by atomic publish:
    a concurrent reader sees no key or the whole key, never a partial file."""
    path = home / STATE_DIR / KEY_FILE
    raw = _read_bounded(path, home, 1024)
    if raw is not None or not create:
        return None if raw is None else _parse_key(raw, path)
    with _state_lock(home):
        raw = _read_bounded(path, home, 1024)
        if raw is None:
            raw = secrets.token_hex(32).encode("ascii") + b"\n"
            _atomic_write(path, home, raw)
    return _parse_key(raw, path)


def sign(document: dict, key: bytes) -> str:
    return "hmac-sha256:" + hmac.new(key, _canonical(document), hashlib.sha256).hexdigest()


# -------------------------------------------------------------------- evidence
def write_evidence(home: Path, root: Path, document: dict) -> Path:
    key = _key(home, create=True)
    signed = dict(document, mac=sign(document, key))
    directory = root / EVIDENCE_DIR
    ignore = directory / ".gitignore"
    ensure_safe(ignore, root)
    if not ignore.exists():
        _atomic_write(ignore, root, EVIDENCE_GITIGNORE.encode("ascii"), 0o644)
    path = directory / EVIDENCE_FILE
    _atomic_write(path, root, (json.dumps(signed, indent=2, sort_keys=True) + "\n").encode("utf-8"),
                  0o644)
    return path


def read_evidence(home: Path, root: Path) -> tuple[dict | None, str | None]:
    """Return (document, problem). ``problem`` is set for invalid evidence."""
    path = root / EVIDENCE_DIR / EVIDENCE_FILE
    for current in (root / STATE_DIR, root / EVIDENCE_DIR, path):
        if is_link_or_reparse(current):
            return None, f"link in evidence path: {current}"
    try:
        raw = _read_bounded(path, root, MAX_EVIDENCE_BYTES)
    except (OSError, SyncodeError) as error:
        return None, f"evidence unreadable: {error}"
    if raw is None:
        return None, None
    try:
        document = json.loads(raw.decode("utf-8"))
    except (UnicodeError, ValueError, RecursionError):
        return None, "evidence is not valid JSON (corrupt or truncated)"
    if (not isinstance(document, dict) or document.get("kind") != "harness-evidence"
            or document.get("schemaVersion") not in (1, 2, EVIDENCE_SCHEMA)
            or not isinstance(document.get("mac"), str)
            or not isinstance(document.get("binding"), dict)
            or not isinstance(document.get("acceptance"), dict)):
        return None, "evidence has an unexpected structure"
    try:
        key = _key(home, create=False)
    except (OSError, SyncodeError) as error:
        return None, f"evidence key unavailable: {error}"
    if key is None:
        return None, "no local evidence key: the evidence was not produced on this machine"
    body = {k: v for k, v in document.items() if k != "mac"}
    if not hmac.compare_digest(document["mac"], sign(body, key)):
        return None, "evidence signature mismatch: edited, forged or produced elsewhere"
    return document, None


def gate(home: Path, current_binding: dict) -> dict:
    """Compare recorded evidence with the current project state.

    Only evidence bound to one consistent view of a complete inventory, under
    the same configuration, registry, harnesses, inventory policy and rules,
    and to the same content and HEAD commit, is current: every bound field is compared.
    """
    root = Path(current_binding["projectRoot"])
    document, problem = read_evidence(home, root)
    if problem:
        return {"verdict": "invalid", "reasons": [problem]}
    if document is None:
        return {"verdict": "no-evidence",
                "reasons": ["no recorded verification: run `syncode verify --project .`"]}
    recorded = document["binding"]
    if recorded.get("project") != current_binding["binding"]["project"]:
        return {"verdict": "invalid", "reasons": ["evidence belongs to another project directory"]}
    if document.get("schemaVersion") != EVIDENCE_SCHEMA:
        return {"verdict": "stale", "recorded": document["acceptance"],
                "reasons": ["evidence was recorded by an earlier SYNCODE format that does not bind "
                            "every input of its results (commit, rules, view, interpreter, "
                            "commands); run verify again"]}
    expected = current_binding["binding"]
    reasons = []
    # Every bound input is compared, including any added later: evidence stays
    # current only while all the conditions it was obtained under still hold.
    for key in sorted((set(recorded) | set(expected)) - {"project", "content"}):
        if recorded.get(key) != expected.get(key):
            reasons.append(f"{BINDING_LABELS.get(key, key)} changed since verification")
    content = recorded.get("content") or {}
    if content.get("consistent") is not True:
        reasons.append("the recorded verification saw the project change while it ran; it "
                       "describes no single state")
    if ({k: v for k, v in content.items() if k != "consistent"}
            != {k: v for k, v in expected["content"].items() if k != "consistent"}):
        reasons.append("project files changed since verification")
    if not expected["content"].get("complete", False):
        problems = expected["content"].get("problems") or []
        reasons.append("current project state could not be fully identified"
                       + (": " + "; ".join(problems[:3]) if problems else ""))
    if reasons:
        return {"verdict": "stale", "reasons": reasons, "recorded": document["acceptance"]}
    state = document["acceptance"].get("state")
    if state not in ("accepted", "rejected", "incomplete"):
        return {"verdict": "invalid", "reasons": ["unknown acceptance state in evidence"]}
    return {"verdict": state, "reasons": [document["acceptance"].get("reason", "")],
            "createdAt": document.get("createdAt"), "acceptance": document["acceptance"]}
