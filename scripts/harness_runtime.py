"""Harness Runtime: discover, resolve, compose, verify and explain (UI-independent).

Deterministic pipeline over a project directory:

1. ``discover``: facts from the file inventory (marker files, extensions, Git).
2. ``load_project_config``: ``.syncode/harness.json``, untrusted, strictly validated.
3. ``resolve``: global harnesses always; domain harnesses when their
   ``appliesWhen`` matches or the project enables them; dependencies in
   topological order with version checks; cycles, conflicts, incompatibilities,
   unknown ids and attempts to disable locked policies are explicit errors.
4. ``compose``: effective checks and params per layer (global -> domain ->
   project), each value annotated with the layer that set it.
5. ``verify``: run builtin validators and approved project commands; compute
   the acceptance state. Nothing skipped, blocked or unrun counts as passing.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sys

from cli_contract import SyncodeError
from harness_checks import (
    BUILTIN_NAMES, Context, Inventory, Result, inventory, run_builtin, run_command, snapshot,
)
from harness_registry import (
    HARNESS_DIR, ID_RE, PARAM_RE, SYNCODE_VERSION, Harness, Registry, load_registry,
    parse_version, satisfies, topological_order,
)
import harness_evidence as evidence
from path_safety import is_link_or_reparse

CONFIG_RELATIVE = ".syncode/harness.json"
MAX_CONFIG_BYTES = 64 * 1024
CONFIG_KEYS = frozenset({"schemaVersion", "syncode", "harnesses", "params", "checks", "commands"})
COMMAND_KEYS = frozenset({"id", "kind", "run", "timeout", "severity"})
COMMAND_ID = re.compile(r"[a-z][a-z0-9-]{0,40}\Z")
COMMAND_KINDS = ("test", "lint", "build", "check")
CHECK_OVERRIDES = ("required", "advisory", "off")
MARKERS = ("package.json", "pyproject.toml", "setup.py", "setup.cfg", "requirements.txt",
           "Cargo.toml", "go.mod", "pom.xml", "build.gradle", "Gemfile", "composer.json",
           "index.html", "AGENTS.md", "CLAUDE.md", "README.md")


class HarnessError(SyncodeError):
    default_code = "project-config-invalid"


# ------------------------------------------------------------------- discover
@dataclass(frozen=True)
class Facts:
    root: Path
    inventory: Inventory
    markers: tuple[str, ...]
    extensions: dict[str, int]
    has_config: bool

    def to_json(self) -> dict:
        return {
            "root": str(self.root), "git": self.inventory.git,
            "inventory": {"source": self.inventory.source, "files": len(self.inventory.files),
                          "links": len(self.inventory.links),
                          "complete": self.inventory.complete, "note": self.inventory.note,
                          "policy": self.inventory.descriptor()["policy"],
                          "ruleFiles": len(self.inventory.rules),
                          "problems": list(self.inventory.problems),
                          "excluded": dict(self.inventory.excluded)},
            "markers": list(self.markers), "extensions": dict(self.extensions),
            "projectConfig": self.has_config,
        }


def project_root(value: Path | None) -> Path:
    root = (value or Path.cwd()).expanduser().resolve()
    if not root.is_dir():
        raise HarnessError(f"Project directory does not exist: {root}", code="io-error")
    return root


def discover(root: Path) -> Facts:
    inv = inventory(root)
    extensions: dict[str, int] = {}
    for relative in inv.files:
        name = relative.rsplit("/", 1)[-1]
        if "." in name[1:]:
            ext = "." + name.rsplit(".", 1)[-1].lower()
            extensions[ext] = extensions.get(ext, 0) + 1
    markers = tuple(m for m in MARKERS if inv.has(m))
    top = dict(sorted(extensions.items(), key=lambda kv: (-kv[1], kv[0]))[:25])
    return Facts(root, inv, markers, top, (root / CONFIG_RELATIVE).is_file())


# --------------------------------------------------------- project configuration
@dataclass(frozen=True)
class ProjectConfig:
    enable: tuple[str, ...] = ()
    disable: tuple[str, ...] = ()
    params: dict = field(default_factory=dict)
    checks: dict = field(default_factory=dict)
    commands: tuple[dict, ...] = ()
    digest: str | None = None
    present: bool = False


def _ids(value, what: str) -> tuple[str, ...]:
    if not isinstance(value, list) or len(value) > 64 or len(set(map(str, value))) != len(value):
        raise HarnessError(f"Invalid {what} in {CONFIG_RELATIVE}")
    for item in value:
        if not isinstance(item, str) or not ID_RE.fullmatch(item):
            raise HarnessError(f"Invalid harness id in {what}: {item!r}")
    return tuple(value)


def _validate_command(entry) -> dict:
    if not isinstance(entry, dict) or not {"id", "kind", "run"} <= set(entry) <= COMMAND_KEYS:
        raise HarnessError("Invalid command fields (id, kind, run[, timeout, severity])")
    if not isinstance(entry["id"], str) or not COMMAND_ID.fullmatch(entry["id"]):
        raise HarnessError(f"Invalid command id: {entry['id']!r}")
    if entry["kind"] not in COMMAND_KINDS:
        raise HarnessError(f"Invalid command kind for {entry['id']}: {entry['kind']!r}")
    run = entry["run"]
    if (not isinstance(run, list) or not 1 <= len(run) <= 64
            or any(not isinstance(a, str) or not a or len(a) > 4096 or "\x00" in a for a in run)):
        raise HarnessError(f"Invalid run argv for {entry['id']} (list of 1-64 non-empty strings)")
    timeout = entry.get("timeout", 600)
    if type(timeout) is not int or not 1 <= timeout <= 3600:
        raise HarnessError(f"Invalid timeout for {entry['id']} (1-3600 seconds)")
    severity = entry.get("severity", "required")
    if severity not in ("required", "advisory"):
        raise HarnessError(f"Invalid severity for {entry['id']}")
    return {"id": entry["id"], "kind": entry["kind"], "run": list(run), "timeout": timeout,
            "severity": severity}


def load_project_config(root: Path) -> ProjectConfig:
    """Parse ``.syncode/harness.json``; absent is valid (empty configuration)."""
    path = root / CONFIG_RELATIVE
    for current in (root / ".syncode", path):
        if is_link_or_reparse(current):
            raise HarnessError(f"Links are not allowed for project configuration: {current}",
                               code="unsafe-path")
    if not path.exists():
        return ProjectConfig()
    if not path.is_file():
        raise HarnessError(f"{CONFIG_RELATIVE} is not a regular file")
    with open(path, "rb") as handle:
        raw = handle.read(MAX_CONFIG_BYTES + 1)
    if len(raw) > MAX_CONFIG_BYTES:
        raise HarnessError(f"{CONFIG_RELATIVE} exceeds {MAX_CONFIG_BYTES} bytes")
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeError, ValueError, RecursionError):
        raise HarnessError(f"{CONFIG_RELATIVE} is not valid UTF-8 JSON") from None
    if not isinstance(data, dict) or not set(data) <= CONFIG_KEYS or "schemaVersion" not in data:
        raise HarnessError(f"Invalid fields in {CONFIG_RELATIVE} "
                           f"(allowed: {', '.join(sorted(CONFIG_KEYS))})")
    if type(data["schemaVersion"]) is not int or data["schemaVersion"] != 1:
        raise HarnessError(f"Unsupported schemaVersion in {CONFIG_RELATIVE}")
    if "syncode" in data:
        try:
            compatible = satisfies(parse_version(SYNCODE_VERSION), data["syncode"])
        except SyncodeError:
            raise HarnessError(f"Invalid syncode version constraint in {CONFIG_RELATIVE}") from None
        if not compatible:
            raise HarnessError(f"{CONFIG_RELATIVE} requires SYNCODE {data['syncode']}; this is "
                               f"{SYNCODE_VERSION}", code="harness-incompatible")
    harnesses = data.get("harnesses", {})
    if not isinstance(harnesses, dict) or not set(harnesses) <= {"enable", "disable"}:
        raise HarnessError("harnesses must be an object with enable/disable lists")
    enable = _ids(harnesses.get("enable", []), "harnesses.enable")
    disable = _ids(harnesses.get("disable", []), "harnesses.disable")
    if set(enable) & set(disable):
        raise HarnessError("Contradictory configuration: a harness is both enabled and disabled: "
                           + ", ".join(sorted(set(enable) & set(disable))))
    params = data.get("params", {})
    if not isinstance(params, dict) or len(params) > 64:
        raise HarnessError("params must be an object keyed by harness id")
    for harness_id, values in params.items():
        if not ID_RE.fullmatch(harness_id) or not isinstance(values, dict) or len(values) > 20:
            raise HarnessError(f"Invalid params for {harness_id!r}")
        for key, value in values.items():
            if not PARAM_RE.fullmatch(key) or type(value) not in (int, bool, str):
                raise HarnessError(f"Invalid param {harness_id}.{key}")
    checks = data.get("checks", {})
    if not isinstance(checks, dict) or len(checks) > 100:
        raise HarnessError("checks must be an object keyed by check id")
    for check_id, override in checks.items():
        if (not isinstance(override, dict) or set(override) != {"severity"}
                or override["severity"] not in CHECK_OVERRIDES):
            raise HarnessError(f"Invalid override for check {check_id!r} "
                               "(expected {\"severity\": \"required|advisory|off\"})")
    commands = data.get("commands", [])
    if not isinstance(commands, list) or len(commands) > 20:
        raise HarnessError("commands must be a list of at most 20 entries")
    validated = tuple(_validate_command(entry) for entry in commands)
    if len({c["id"] for c in validated}) != len(validated):
        raise HarnessError("Duplicate command id")
    return ProjectConfig(enable, disable, params, checks, validated,
                         hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest(), True)


# -------------------------------------------------------------------- resolve
@dataclass(frozen=True)
class Applied:
    harness: Harness
    reason: str
    layer: str


@dataclass(frozen=True)
class EffectiveCheck:
    id: str
    harness: str
    builtin: str | None
    severity: str          # required | advisory | off
    locked: bool
    description: str
    source: str            # layer that set the severity
    command: dict | None = None


@dataclass(frozen=True)
class Resolution:
    applied: tuple[Applied, ...]
    checks: tuple[EffectiveCheck, ...]
    params: dict
    param_sources: dict
    config: ProjectConfig
    registry: Registry
    excluded: tuple[dict, ...]

    def harness_binding(self) -> list[dict]:
        return [{"id": a.harness.id, "version": a.harness.version, "digest": a.harness.digest}
                for a in self.applied]

    def explain(self) -> dict:
        return {
            "harnesses": [{"id": a.harness.id, "version": a.harness.version,
                           "layer": a.layer, "reason": a.reason} for a in self.applied],
            "excluded": list(self.excluded),
            "checks": [{"id": c.id, "harness": c.harness, "severity": c.severity,
                        "locked": c.locked, "source": c.source,
                        "kind": "command" if c.command else "builtin"} for c in self.checks],
            "params": {h: {k: {"value": v, "source": self.param_sources[h][k]}
                           for k, v in values.items()} for h, values in self.params.items()},
        }


def _matches(harness: Harness, facts: Facts) -> str | None:
    rule = harness.applies_when or {}
    for name in rule.get("anyFile", []):
        if facts.inventory.has(name):
            return f"matched file {name}"
    for ext in rule.get("anyExtension", []):
        if facts.extensions.get(ext) or any(f.lower().endswith(ext) for f in facts.inventory.files):
            return f"matched *{ext} files"
    return None


def _check_cycles(registry: Registry) -> None:
    state: dict[str, int] = {}

    def visit(node: str, trail: list[str]) -> None:
        if state.get(node) == 2:
            return
        if state.get(node) == 1:
            cycle = trail[trail.index(node):] + [node]
            raise HarnessError("Harness dependency cycle: " + " -> ".join(cycle),
                               code="harness-cycle")
        state[node] = 1
        for dep in sorted(registry.harnesses[node].requires):
            visit(dep, trail + [node])
        state[node] = 2

    for harness_id in sorted(registry.harnesses):
        visit(harness_id, [])


def resolve(facts: Facts, config: ProjectConfig, registry: Registry) -> Resolution:
    _check_cycles(registry)
    for harness_id in config.enable + config.disable:
        registry.get(harness_id)  # unknown ids are errors, never ignored
    reasons: dict[str, tuple[str, str]] = {}
    excluded = []
    for harness in sorted(registry.harnesses.values(), key=lambda h: h.id):
        if harness.id in config.disable:
            locked = [c.id for c in harness.checks if c.locked]
            if locked:
                raise HarnessError(
                    f"Harness {harness.id} cannot be disabled: it carries locked policies "
                    f"({', '.join(locked)})", code="policy-locked")
            excluded.append({"id": harness.id, "reason": "disabled by project configuration"})
            continue
        if harness.layer == "global":
            reasons[harness.id] = ("global harness (always applied)", "global")
        elif harness.id in config.enable:
            reasons[harness.id] = ("enabled by project configuration", "project")
        elif (why := _matches(harness, facts)) is not None:
            reasons[harness.id] = (why, "domain")
        else:
            excluded.append({"id": harness.id, "reason": "appliesWhen did not match"})
    # Dependency closure.
    pending = sorted(reasons)
    while pending:
        current = pending.pop(0)
        for dep, constraint in sorted(registry.get(current).requires.items()):
            target = registry.get(dep)
            if not satisfies(parse_version(target.version), constraint):
                raise HarnessError(f"{current} requires {dep} {constraint}, registry has "
                                   f"{target.version}", code="harness-incompatible")
            if dep in config.disable:
                raise HarnessError(f"Cannot disable {dep}: required by {current}",
                                   code="harness-conflict")
            if dep not in reasons:
                reasons[dep] = (f"dependency of {current}", "dependency")
                excluded = [e for e in excluded if e["id"] != dep]
                pending.append(dep)
    selected = set(reasons)
    for harness_id in sorted(selected):
        harness = registry.get(harness_id)
        if not satisfies(parse_version(SYNCODE_VERSION), harness.syncode):
            raise HarnessError(f"{harness_id} requires SYNCODE {harness.syncode}, this is "
                               f"{SYNCODE_VERSION}", code="harness-incompatible")
        clash = sorted(selected & set(harness.conflicts))
        if clash:
            raise HarnessError(f"Conflicting harnesses selected: {harness_id} conflicts with "
                               + ", ".join(clash), code="harness-conflict")
    # Topological order (dependencies first), ties by layer and id: deterministic.
    ordered = topological_order(registry, selected)
    applied = tuple(Applied(registry.get(h), *reasons[h]) for h in ordered)
    checks, params, sources = compose(applied, config)
    return Resolution(applied, checks, params, sources, config, registry, tuple(excluded))


# -------------------------------------------------------------------- compose
def compose(applied, config: ProjectConfig):
    known_checks = {}
    checks: list[EffectiveCheck] = []
    for item in applied:
        layer = "global" if item.harness.layer == "global" else "domain"
        for spec in item.harness.checks:
            known_checks[spec.id] = spec
            severity, source = spec.severity, f"{layer}:{item.harness.id}"
            override = config.checks.get(spec.id)
            if override is not None:
                wanted = override["severity"]
                if spec.locked and wanted != "required":
                    raise HarnessError(
                        f"Check {spec.id} is locked by harness {spec.harness}; the project "
                        f"cannot set it to {wanted!r}", code="policy-locked")
                severity, source = wanted, "project"
            checks.append(EffectiveCheck(spec.id, spec.harness, spec.builtin, severity,
                                         spec.locked, spec.description, source))
    applied_ids = {a.harness.id for a in applied}
    applied_by_id = {a.harness.id: a for a in applied}
    for check_id in config.checks:
        if check_id not in known_checks:
            raise HarnessError(f"Override for unknown or unapplied check: {check_id}",
                               code="harness-unknown")
    for command in config.commands:
        checks.append(EffectiveCheck(
            f"project.{command['id']}", "project", None, command["severity"], False,
            f"project {command['kind']} command: {' '.join(command['run'])}", "project",
            command))
    params: dict = {}
    sources: dict = {}
    for item in applied:
        params[item.harness.id] = dict(item.harness.params)
        layer = "global" if item.harness.layer == "global" else "domain"
        sources[item.harness.id] = {k: layer for k in item.harness.params}
    for harness_id, values in config.params.items():
        if harness_id not in applied_ids:
            raise HarnessError(f"Params for unapplied harness: {harness_id}",
                               code="harness-unknown")
        locked = [c.id for c in applied_by_id[harness_id].harness.checks if c.locked]
        if values and locked:
            # Params tune how a check runs; for locked policies they are part of
            # the policy (e.g. security.maxFileBytes=0 would skip every file).
            raise HarnessError(f"Params of {harness_id} are locked with its checks "
                               f"({', '.join(locked)})", code="policy-locked")
        for key, value in values.items():
            defaults = params[harness_id]
            if key not in defaults:
                raise HarnessError(f"Unknown param {harness_id}.{key}", code="harness-unknown")
            if type(value) is not type(defaults[key]):
                raise HarnessError(f"Param {harness_id}.{key} must be "
                                   f"{type(defaults[key]).__name__}")
            params[harness_id][key] = value
            sources[harness_id][key] = "project"
    return tuple(checks), params, sources


# --------------------------------------------------------------------- verify
def acceptance(results: list[dict]) -> dict:
    """``accepted`` only if every required check passed and at least one ran.

    Any other status of a required check (error, blocked, unsupported, and
    also skipped: "nothing to check" is not a pass) leaves it unresolved.
    """
    required = [r for r in results if r["severity"] == "required"]
    failed = [r["id"] for r in required if r["status"] == "failed"]
    unresolved = [r["id"] for r in required if r["status"] not in ("passed", "failed")]
    passed = [r["id"] for r in required if r["status"] == "passed"]
    if failed:
        return {"state": "rejected", "failed": failed, "unresolved": unresolved,
                "reason": f"{len(failed)} required check(s) failed"}
    if unresolved:
        return {"state": "incomplete", "failed": [], "unresolved": unresolved,
                "reason": f"{len(unresolved)} required check(s) did not produce a result"}
    if not passed:
        return {"state": "incomplete", "failed": [], "unresolved": [],
                "reason": "no required check passed; nothing was verified"}
    return {"state": "accepted", "failed": [], "unresolved": [],
            "reason": f"{len(passed)} required check(s) passed"}


EVIDENCE_SCHEMA = 3


def load(root: Path, registry_root: Path = HARNESS_DIR) -> tuple[Facts, Resolution]:
    registry = load_registry(registry_root, BUILTIN_NAMES)
    facts = discover(root)
    config = load_project_config(root)
    return facts, resolve(facts, config, registry)


def binding(facts: Facts, resolution: Resolution, state: dict,
            resolved: list[dict] | None = None) -> dict:
    """Every input the results depend on; gate recomputes and compares all of it.

    Invariant: evidence stays current only while every condition it was
    obtained under still holds. Bound: SYNCODE version, configuration (which
    includes parameters, check severities and command definitions), registry
    lock and applied harnesses, the inventory descriptor (policy, backend,
    coverage, honoured rules and the pinned HEAD commit that rule provenance
    and suppressions were decided against), the content, the Python version
    that compiles project files, and the commands with the executables they
    resolve to. Outside the guarantee (ADR-0011): the bytes of executables,
    dependencies and environment that project commands use, and SYNCODE's own
    code beyond its version.
    """
    commands = resolution.config.commands
    return {
        "syncodeVersion": SYNCODE_VERSION,
        "project": os.path.normcase(str(facts.root)),
        "configDigest": resolution.config.digest,
        "registryLock": resolution.registry.lock_digest,
        "harnesses": resolution.harness_binding(),
        "inventory": facts.inventory.descriptor(),
        "runtime": {"python": "%d.%d" % sys.version_info[:2]},
        "commandsDigest": evidence.commands_digest(commands, facts.root, resolved),
        "content": state,
    }


def current_binding(root: Path, registry_root: Path = HARNESS_DIR) -> tuple[dict, Facts, Resolution]:
    facts, resolution = load(root, registry_root)
    state = dict(snapshot(facts.inventory).summary(), consistent=True)
    return ({"projectRoot": str(root), "binding": binding(facts, resolution, state)},
            facts, resolution)


def _differences(start: dict, end: dict) -> list[str]:
    """Every bound input that differs between the start and the end of a run."""
    labels = dict(evidence.BINDING_LABELS, project="project root")
    reasons = [f"{labels.get(key, key)} changed"
               for key in sorted((set(start) | set(end)) - {"content"})
               if start.get(key) != end.get(key)]
    if start["content"] != end["content"]:
        reasons.append("project files changed")
    return reasons


def verify(facts: Facts, resolution: Resolution, commands_approved: bool,
           run_commands: bool = True, registry_root: Path = HARNESS_DIR,
           resolved: list[dict] | None = None) -> dict:
    """Run validators against one identified view; return the (unsigned) evidence.

    1. ``start``: a snapshot of the inventory resolved by ``load``; every byte a
       builtin validator reads is checked against it (see Context).
    2. Validators and approved commands run.
    3. ``end``: registry, configuration, inventory, rules and content are loaded
       again and compared with ``start``, including per-file modification times
       (content rewritten and restored during the run is detected).
    Any observed difference makes the verification indeterminate: ``incomplete``
    with ``view: inconsistent`` and ``content.consistent: false``, which the gate
    never treats as current evidence, whatever the checks said.

    Project commands read the live tree. SYNCODE observes it before and after;
    a same-privilege process that rewrites files and restores both bytes and
    timestamps between those observations is outside this guarantee.
    """
    start = snapshot(facts.inventory)
    commands = resolution.config.commands
    # One resolution: the one approved (caller), bound and executed (RV-04).
    resolved = (resolved if resolved is not None
                else evidence.resolved_commands(commands, facts.root))
    executables = {c["id"]: c["resolved"] for c in resolved}
    start_binding = binding(facts, resolution, dict(start.summary(), consistent=True), resolved)
    observations: list[str] = []
    results = []
    for check in resolution.checks:
        entry = {"id": check.id, "harness": check.harness, "severity": check.severity,
                 "locked": check.locked, "source": check.source}
        if check.severity == "off":
            result_status, summary, details = "skipped", "disabled by project configuration", []
        elif check.command is not None:
            if not commands_approved:
                result_status, summary, details = (
                    "blocked", "project commands are not approved: run `syncode trust` and "
                    "review them (the user must approve)", [])
            elif not run_commands:
                result_status, summary, details = "skipped", "commands not run (--no-commands)", []
            else:
                executable = executables.get(check.command["id"])
                if executable is None:
                    result = Result("error", "executable not found outside the project: "
                                             f"{check.command['run'][0]}")
                else:
                    result = run_command(facts.root, check.command, executable)
                result_status, summary, details = result.status, result.summary, result.details
        else:
            ctx = Context(facts.root, facts.inventory,
                          resolution.params.get(check.harness, {}),
                          [dict(c) for c in resolution.config.commands],
                          snapshot=start, observations=observations)
            result = run_builtin(check.builtin, ctx)
            result_status, summary, details = result.status, result.summary, result.details
        if result_status == "skipped" and check.severity == "required" and check.command is not None:
            # Not running a required command is not a neutral outcome.
            result_status = "blocked"
        entry.update(status=result_status, summary=summary, details=details)
        results.append(entry)
    view: list[str] = []
    if observations:
        view.append(f"{len(set(observations))} file(s) changed while validators read them: "
                    + ", ".join(sorted(set(observations))[:5]))
    try:
        end_facts, end_resolution = load(facts.root, registry_root)
        end = snapshot(end_facts.inventory)
        view += _differences(start_binding,
                             binding(end_facts, end_resolution, dict(end.summary(), consistent=True)))
        rewritten = sorted(p for p, stat in start.stats.items()
                           if p in end.stats and end.stats[p] != stat)
        if rewritten and start.digest == end.digest:
            view.append(f"{len(rewritten)} file(s) were rewritten during verification "
                        "(content restored): " + ", ".join(rewritten[:5]))
    except (OSError, ValueError) as error:
        view.append(f"the project could not be loaded again after verifying: {error}")
    verdict = acceptance(results)
    if view:
        verdict = {"state": "incomplete", "failed": verdict["failed"],
                   "unresolved": verdict["unresolved"], "view": "inconsistent",
                   "observed": verdict["state"],
                   "reason": "the project changed during verification, so the results do not "
                             "describe one state (" + "; ".join(view) + "); rerun verify "
                             "without concurrent edits and ignore generated files"}
    elif not start.complete and verdict["state"] == "accepted":
        verdict = {"state": "incomplete", "failed": [], "unresolved": [],
                   "reason": "the project inventory is incomplete: " + "; ".join(start.problems[:3])}
    verdict.setdefault("view", "consistent")
    return {
        "schemaVersion": EVIDENCE_SCHEMA, "product": "SYNCODE", "kind": "harness-evidence",
        "createdAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "binding": binding(facts, resolution, dict(start.summary(), consistent=not view), resolved),
        "harnesses": resolution.explain()["harnesses"],
        "checks": results,
        "acceptance": verdict,
    }
