"""Harness Registry: trusted, versioned harness definitions with an integrity lock.

A harness lives in ``harnesses/<id>/`` with a strict ``harness.json`` manifest
(schemaVersion 1) and the text files it references. ``harnesses/REGISTRY.lock.json``
pins the SHA-256 of every file of every harness; loading verifies it and fails
closed (``registry-integrity``) on any added, removed or altered file.

Only the harnesses shipped with SYNCODE are trusted. Projects can configure
them (see harness_runtime) but never define new ones. Stdlib only; no network,
no subprocess, no code execution.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path, PurePosixPath
import re

from cli_contract import SyncodeError
from path_safety import is_link_or_reparse

ROOT = Path(__file__).resolve().parents[1]
HARNESS_DIR = ROOT / "harnesses"
LOCK_NAME = "REGISTRY.lock.json"
SYNCODE_VERSION = "0.5.0"
AGENTS = ("claude", "codex")
LAYERS = ("global", "domain")
SEVERITIES = ("required", "advisory")
MAX_TEXT_BYTES = 64 * 1024
MAX_HARNESSES = 64
ID_RE = re.compile(r"[a-z][a-z0-9-]{1,40}\Z")
CHECK_ID_RE = re.compile(r"[a-z][a-z0-9-]{1,40}\.[a-z][a-z0-9-]{1,60}\Z")
PARAM_RE = re.compile(r"[a-zA-Z][a-zA-Z0-9]{0,40}\Z")
VERSION_RE = re.compile(r"(0|[1-9]\d{0,5})\.(0|[1-9]\d{0,5})\.(0|[1-9]\d{0,5})\Z")
CLAUSE_RE = re.compile(r"(>=|<=|==|>|<|\^)?(\d+\.\d+\.\d+)\Z")
MANIFEST_KEYS = frozenset({
    "schemaVersion", "id", "version", "title", "description", "layer", "appliesWhen",
    "requires", "conflicts", "compatibility", "instructions", "agentInstructions",
    "skills", "checks", "params", "tools",
})
CHECK_KEYS = frozenset({"id", "builtin", "severity", "locked", "description"})


class RegistryError(SyncodeError):
    default_code = "harness-invalid"


# --------------------------------------------------------------------- versions
def parse_version(value: str) -> tuple[int, int, int]:
    match = VERSION_RE.fullmatch(value) if isinstance(value, str) else None
    if not match:
        raise RegistryError(f"Invalid version (expected MAJOR.MINOR.PATCH): {value!r}")
    return tuple(int(part) for part in match.groups())  # type: ignore[return-value]


def parse_constraint(text: str) -> tuple[tuple[str, tuple[int, int, int]], ...]:
    """``">=1.0.0 <2.0.0"``, ``"^1.2.0"``, ``"==1.0.0"`` or ``"*"`` (space-separated AND)."""
    if not isinstance(text, str) or not text.strip() or len(text) > 100:
        raise RegistryError(f"Invalid version constraint: {text!r}")
    if text.strip() == "*":
        return ()
    clauses = []
    for token in text.split():
        match = CLAUSE_RE.fullmatch(token)
        if not match:
            raise RegistryError(f"Invalid version constraint: {text!r}")
        clauses.append((match.group(1) or "==", parse_version(match.group(2))))
    return tuple(clauses)


def satisfies(version: tuple[int, int, int], constraint: str) -> bool:
    for op, bound in parse_constraint(constraint):
        ok = {
            ">=": version >= bound, "<=": version <= bound, ">": version > bound,
            "<": version < bound, "==": version == bound,
            "^": version >= bound and version[0] == bound[0],
        }[op]
        if not ok:
            return False
    return True


# ------------------------------------------------------------------- data model
@dataclass(frozen=True)
class CheckSpec:
    id: str
    builtin: str
    severity: str
    locked: bool
    description: str
    harness: str


@dataclass(frozen=True)
class Harness:
    id: str
    version: str
    title: str
    description: str
    layer: str
    applies_when: dict | None
    requires: dict[str, str]
    conflicts: tuple[str, ...]
    syncode: str
    agents: tuple[str, ...]
    instructions: str
    agent_instructions: dict[str, str]
    skills: tuple[str, ...]
    checks: tuple[CheckSpec, ...]
    params: dict
    tools: tuple[dict, ...]
    digest: str

    def summary(self) -> dict:
        return {
            "id": self.id, "version": self.version, "title": self.title,
            "description": self.description, "layer": self.layer,
            "requires": dict(self.requires), "conflicts": list(self.conflicts),
            "agents": list(self.agents), "skills": list(self.skills),
            "checks": [{"id": c.id, "severity": c.severity, "locked": c.locked,
                        "description": c.description} for c in self.checks],
            "params": dict(self.params), "tools": [dict(t) for t in self.tools],
            "appliesWhen": self.applies_when, "digest": self.digest,
        }


@dataclass(frozen=True)
class Registry:
    harnesses: dict[str, Harness] = field(default_factory=dict)
    lock_digest: str = ""

    def get(self, harness_id: str) -> Harness:
        if harness_id not in self.harnesses:
            raise RegistryError(f"Unknown harness: {harness_id}", code="harness-unknown")
        return self.harnesses[harness_id]

    def skills(self) -> tuple[str, ...]:
        return tuple(sorted({s for h in self.harnesses.values() for s in h.skills}))


# ------------------------------------------------------------------ file access
def _normalized_bytes(raw: bytes) -> bytes:
    """Line endings do not change identity (Git may check out CRLF on Windows)."""
    return raw.replace(b"\r\n", b"\n")


def _safe_relative(value: str) -> PurePosixPath:
    if (not isinstance(value, str) or not value or "\\" in value or ":" in value
            or value.startswith("/") or len(value) > 200):
        raise RegistryError(f"Invalid harness file reference: {value!r}")
    path = PurePosixPath(value)
    if any(part in ("", ".", "..") for part in value.split("/")):
        raise RegistryError(f"Invalid harness file reference: {value!r}")
    return path


def _read_file(directory: Path, relative: str) -> bytes:
    """Read a referenced file: inside the harness directory, regular, bounded."""
    path = directory.joinpath(*_safe_relative(relative).parts)
    current = path
    while current != directory:
        if is_link_or_reparse(current):
            raise RegistryError(f"Links are not allowed in harness files: {current}",
                                code="registry-integrity")
        current = current.parent
    if not path.is_file():
        raise RegistryError(f"Missing harness file: {path}")
    raw = path.read_bytes()
    if len(raw) > MAX_TEXT_BYTES:
        raise RegistryError(f"Harness file exceeds {MAX_TEXT_BYTES} bytes: {path}")
    return raw


def _text(directory: Path, relative: str) -> str:
    try:
        return _normalized_bytes(_read_file(directory, relative)).decode("utf-8").strip()
    except UnicodeError:
        raise RegistryError(f"Harness file is not UTF-8: {directory / relative}") from None


def _harness_files(directory: Path) -> list[str]:
    """Every file under a harness directory (links rejected), POSIX-relative."""
    files = []
    for path in sorted(directory.rglob("*")):
        if is_link_or_reparse(path):
            raise RegistryError(f"Links are not allowed in harness directories: {path}",
                                code="registry-integrity")
        if path.is_file():
            files.append(path.relative_to(directory).as_posix())
    return files


def file_digests(directory: Path) -> dict[str, str]:
    return {rel: hashlib.sha256(_normalized_bytes(_read_file(directory, rel))).hexdigest()
            for rel in _harness_files(directory)}


def _canonical_digest(value) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(raw.encode("ascii")).hexdigest()


# ------------------------------------------------------------------- validation
def _string(data: dict, key: str, limit: int = 300) -> str:
    value = data[key]
    if not isinstance(value, str) or not value.strip() or len(value) > limit or "\x00" in value:
        raise RegistryError(f"Invalid {key} in harness {data.get('id')!r}")
    return value


def _string_list(value, what: str, pattern: re.Pattern | None = None, limit: int = 20) -> tuple:
    if not isinstance(value, list) or len(value) > limit:
        raise RegistryError(f"Invalid {what}")
    for item in value:
        if not isinstance(item, str) or not item or len(item) > 100 or (
                pattern is not None and not pattern.fullmatch(item)):
            raise RegistryError(f"Invalid {what} entry: {item!r}")
    if len(set(value)) != len(value):
        raise RegistryError(f"Duplicate {what} entry")
    return tuple(value)


def _applies_when(value, harness_id: str, layer: str):
    if layer == "global":
        if value is not None:
            raise RegistryError(f"Global harness {harness_id} cannot declare appliesWhen")
        return None
    if not isinstance(value, dict) or set(value) != {"anyFile", "anyExtension"}:
        raise RegistryError(f"Domain harness {harness_id} needs appliesWhen.anyFile/anyExtension")
    files = _string_list(value["anyFile"], "appliesWhen.anyFile")
    for name in files:
        _safe_relative(name)
    extensions = _string_list(value["anyExtension"], "appliesWhen.anyExtension",
                              re.compile(r"\.[a-z0-9]{1,10}\Z"))
    if not files and not extensions:
        raise RegistryError(f"Domain harness {harness_id} has empty appliesWhen")
    return {"anyFile": list(files), "anyExtension": list(extensions)}


def _params(value, harness_id: str) -> dict:
    if not isinstance(value, dict) or len(value) > 20:
        raise RegistryError(f"Invalid params in harness {harness_id}")
    for key, item in value.items():
        if not PARAM_RE.fullmatch(key) or type(item) not in (int, bool, str):
            raise RegistryError(f"Invalid param {key!r} in harness {harness_id}")
        if isinstance(item, str) and len(item) > 200:
            raise RegistryError(f"Param {key!r} too long in harness {harness_id}")
    return dict(value)


def load_harness(directory: Path, builtins: frozenset[str] | None = None) -> Harness:
    raw = _read_file(directory, "harness.json")
    try:
        data = json.loads(_normalized_bytes(raw).decode("utf-8"))
    except (UnicodeError, ValueError, RecursionError):
        raise RegistryError(f"Invalid JSON manifest: {directory / 'harness.json'}") from None
    if not isinstance(data, dict) or set(data) != MANIFEST_KEYS:
        raise RegistryError(f"Invalid manifest fields: {directory / 'harness.json'}")
    if type(data["schemaVersion"]) is not int or data["schemaVersion"] != 1:
        raise RegistryError(f"Unsupported harness schemaVersion in {directory}")
    harness_id = data["id"]
    if not isinstance(harness_id, str) or not ID_RE.fullmatch(harness_id):
        raise RegistryError(f"Invalid harness id: {harness_id!r}")
    if harness_id != directory.name:
        raise RegistryError(f"Harness id {harness_id!r} does not match directory {directory.name!r}")
    parse_version(data["version"])
    layer = data["layer"]
    if layer not in LAYERS:
        raise RegistryError(f"Invalid layer for {harness_id}: {layer!r}")
    requires = data["requires"]
    if not isinstance(requires, dict) or len(requires) > 20:
        raise RegistryError(f"Invalid requires in {harness_id}")
    for dep, constraint in requires.items():
        if not ID_RE.fullmatch(dep) or dep == harness_id:
            raise RegistryError(f"Invalid dependency {dep!r} in {harness_id}")
        parse_constraint(constraint)
    conflicts = _string_list(data["conflicts"], f"conflicts of {harness_id}", ID_RE)
    if harness_id in conflicts:
        raise RegistryError(f"Harness {harness_id} conflicts with itself")
    compat = data["compatibility"]
    if not isinstance(compat, dict) or set(compat) != {"syncode", "agents"}:
        raise RegistryError(f"Invalid compatibility in {harness_id}")
    parse_constraint(compat["syncode"])
    agents = _string_list(compat["agents"], f"agents of {harness_id}")
    if not agents or any(agent not in AGENTS for agent in agents):
        raise RegistryError(f"Invalid agents in {harness_id}")
    instruction_files = _string_list(data["instructions"], f"instructions of {harness_id}", limit=8)
    instructions = "\n\n".join(_text(directory, rel) for rel in instruction_files)
    agent_files = data["agentInstructions"]
    if not isinstance(agent_files, dict) or any(k not in agents for k in agent_files):
        raise RegistryError(f"Invalid agentInstructions in {harness_id}")
    agent_instructions = {agent: _text(directory, rel) for agent, rel in agent_files.items()}
    skills = _string_list(data["skills"], f"skills of {harness_id}", ID_RE)
    if not isinstance(data["checks"], list) or len(data["checks"]) > 30:
        raise RegistryError(f"Invalid checks in {harness_id}")
    checks = []
    for entry in data["checks"]:
        if not isinstance(entry, dict) or set(entry) != CHECK_KEYS:
            raise RegistryError(f"Invalid check fields in {harness_id}")
        if not isinstance(entry["id"], str) or not CHECK_ID_RE.fullmatch(entry["id"]):
            raise RegistryError(f"Invalid check id in {harness_id}: {entry['id']!r}")
        if builtins is not None and entry["builtin"] not in builtins:
            raise RegistryError(f"Unknown builtin validator {entry['builtin']!r} in {harness_id}")
        if entry["severity"] not in SEVERITIES or type(entry["locked"]) is not bool:
            raise RegistryError(f"Invalid severity/locked for {entry['id']}")
        if entry["locked"] and entry["severity"] != "required":
            raise RegistryError(f"Locked check {entry['id']} must be required")
        checks.append(CheckSpec(entry["id"], entry["builtin"], entry["severity"], entry["locked"],
                                _string(entry, "description", 400), harness_id))
    if len({c.id for c in checks}) != len(checks):
        raise RegistryError(f"Duplicate check id in {harness_id}")
    tools = data["tools"]
    if not isinstance(tools, list) or len(tools) > 10 or any(
            not isinstance(t, dict) or set(t) != {"name", "use", "purpose"}
            or t["use"] not in ("required", "optional")
            or not all(isinstance(t[k], str) and 0 < len(t[k]) <= 200 for k in t)
            for t in tools):
        raise RegistryError(f"Invalid tools in {harness_id}")
    return Harness(
        id=harness_id, version=data["version"], title=_string(data, "title", 80),
        description=_string(data, "description", 400), layer=layer,
        applies_when=_applies_when(data["appliesWhen"], harness_id, layer),
        requires=dict(requires), conflicts=conflicts, syncode=compat["syncode"], agents=agents,
        instructions=instructions, agent_instructions=agent_instructions, skills=skills,
        checks=tuple(checks), params=_params(data["params"], harness_id),
        tools=tuple(dict(t) for t in tools),
        digest=_canonical_digest(file_digests(directory)),
    )


# ------------------------------------------------------------------------- lock
def compute_lock(root: Path = HARNESS_DIR) -> dict:
    harnesses = {}
    for directory in _harness_dirs(root):
        files = file_digests(directory)
        manifest = json.loads(_normalized_bytes(_read_file(directory, "harness.json")))
        harnesses[directory.name] = {
            "version": manifest.get("version"), "files": files,
            "digest": _canonical_digest(files),
        }
    return {"schemaVersion": 1, "harnesses": harnesses}


def _harness_dirs(root: Path) -> list[Path]:
    if is_link_or_reparse(root) or not root.is_dir():
        raise RegistryError(f"Harness registry directory is missing or unsafe: {root}",
                            code="registry-integrity")
    dirs = []
    for entry in sorted(root.iterdir()):
        if entry.name == LOCK_NAME:
            continue
        if is_link_or_reparse(entry) or not entry.is_dir():
            raise RegistryError(f"Unexpected entry in harness registry: {entry}",
                                code="registry-integrity")
        dirs.append(entry)
    if len(dirs) > MAX_HARNESSES:
        raise RegistryError("Too many harnesses", code="registry-integrity")
    return dirs


def lock_text(lock: dict) -> str:
    return json.dumps(lock, indent=2, sort_keys=True) + "\n"


def verify_lock(root: Path = HARNESS_DIR) -> str:
    """Return the lock digest; raise ``registry-integrity`` on any drift."""
    lock_path = root / LOCK_NAME
    if is_link_or_reparse(lock_path) or not lock_path.is_file():
        raise RegistryError(f"Missing registry lock: {lock_path}", code="registry-integrity")
    try:
        recorded = json.loads(_normalized_bytes(lock_path.read_bytes()))
    except (UnicodeError, ValueError, RecursionError):
        raise RegistryError("Registry lock is not valid JSON", code="registry-integrity") from None
    actual = compute_lock(root)
    if recorded != actual:
        changed = sorted(
            set(recorded.get("harnesses", {}) if isinstance(recorded, dict) else {})
            ^ set(actual["harnesses"])
            | {name for name, entry in actual["harnesses"].items()
               if isinstance(recorded, dict)
               and recorded.get("harnesses", {}).get(name) != entry}
        )
        raise RegistryError(
            "Harness registry does not match REGISTRY.lock.json (changed: "
            f"{', '.join(changed) or 'lock structure'}); review the change and run "
            "`syncode harness lock` deliberately",
            code="registry-integrity",
        )
    return _canonical_digest(actual)


def load_registry(root: Path = HARNESS_DIR, builtins: frozenset[str] | None = None,
                  check_lock: bool = True) -> Registry:
    lock_digest = verify_lock(root) if check_lock else _canonical_digest(compute_lock(root))
    harnesses = {}
    for directory in _harness_dirs(root):
        harness = load_harness(directory, builtins)
        harnesses[harness.id] = harness
    for harness in harnesses.values():
        for dep in harness.requires:
            if dep not in harnesses:
                raise RegistryError(f"{harness.id} requires unknown harness {dep}",
                                    code="harness-unknown")
            if harness.layer == "global" and harnesses[dep].layer != "global":
                # Globals always apply: a domain dependency would silently become
                # global in every project and be missing from global instructions.
                raise RegistryError(f"Global harness {harness.id} cannot require domain "
                                    f"harness {dep}", code="harness-invalid")
        for other in harness.conflicts:
            if other not in harnesses:
                raise RegistryError(f"{harness.id} conflicts with unknown harness {other}",
                                    code="harness-unknown")
    return Registry(harnesses, lock_digest)


def topological_order(registry: Registry, selected) -> list[str]:
    """Dependencies first; among ready harnesses, global before domain, then id.

    The single ordering used by the runtime (resolution) and by the adapters
    (global instructions), so both always agree.
    """
    selected = set(selected)
    ordered: list[str] = []
    while len(ordered) < len(selected):
        ready = sorted((h for h in selected - set(ordered)
                        if set(registry.get(h).requires) & selected <= set(ordered)),
                       key=lambda h: (registry.get(h).layer != "global", h))
        if not ready:
            raise RegistryError("Harness dependency cycle among: " + ", ".join(sorted(selected - set(ordered))),
                                code="harness-cycle")
        ordered.append(ready[0])
    return ordered
