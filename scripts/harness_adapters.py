"""Agent adapters: render harnesses into Claude Code and Codex native surfaces.

One source (the harness registry) is rendered per agent:

* global instructions: the managed block of ``~/.claude/CLAUDE.md`` and
  ``~/.codex/AGENTS.md`` (written by sync.py);
* project instructions: a separate managed block in the project's
  ``CLAUDE.md`` / ``AGENTS.md`` (written by harness_project), without absolute
  paths so the files stay versionable;
* hooks: Claude Code ``.claude/settings.local.json`` (Stop gate + PreToolUse
  guard) and Codex ``.codex/hooks.json`` (Stop gate), merged without touching
  entries SYNCODE does not own.

``CAPABILITIES`` states what each mechanism really guarantees and how it was
verified. Pure functions: no disk writes here.
"""
from __future__ import annotations

import copy
from pathlib import Path
import re
import sys

from harness_checks import BUILTIN_NAMES
from harness_registry import HARNESS_DIR, ROOT, Registry, load_registry, topological_order

PROJECT_START = "<!-- syncode:harness:start -->"
PROJECT_END = "<!-- syncode:harness:end -->"
HOOK_MARK = "syncode.py"
# A handler is SYNCODE's only if its command runs `<...>syncode.py hook stop|guard`
# as SYNCODE renders it; a foreign hook merely mentioning syncode.py is not.
OURS = re.compile(r'(?:^|[\s"/\\])syncode\.py"?\s+hook\s+(?:stop|guard)(?:\s|$)')
SAFE_TOKEN = re.compile(r"[A-Za-z0-9_./:@%+=,-]+\Z")

# Facts from official documentation (fetched 2026-12-15) and from local runs; see
# docs/HARNESS_AGENTS.md for sources and the verification log.
CAPABILITIES = {
    "claude": {
        "globalInstructions": {"support": "supported", "mechanism": "~/.claude/CLAUDE.md managed block"},
        "projectInstructions": {"support": "supported", "mechanism": "CLAUDE.md managed block"},
        "skills": {"support": "supported", "mechanism": "~/.claude/skills/<name>/SKILL.md"},
        "stopGate": {"support": "supported", "mechanism": ".claude/settings.local.json Stop hook (exit 2 blocks)"},
        "toolGuard": {"support": "partial", "mechanism": "PreToolUse hook; pattern-based, not a sandbox"},
    },
    "codex": {
        "globalInstructions": {"support": "supported", "mechanism": "~/.codex/AGENTS.md managed block"},
        "projectInstructions": {"support": "supported", "mechanism": "AGENTS.md managed block"},
        "skills": {"support": "supported", "mechanism": "~/.agents/skills/<name>/SKILL.md"},
        "stopGate": {"support": "partial", "mechanism": ".codex/hooks.json Stop hook; runs only for trusted projects after the user approves the hook in /hooks"},
        "toolGuard": {"support": "unavailable", "mechanism": "not provided by SYNCODE for Codex in this release"},
    },
}


def quote(token: str) -> str:
    """Leave plain tokens bare (portable across bash, PowerShell and cmd)."""
    return token if SAFE_TOKEN.fullmatch(token) else '"' + token.replace('"', '\\"') + '"'


def _bundled_python(root: Path) -> Path | None:
    candidate = root.parent / "python" / "python.exe"
    return candidate if (root.parent / "python" / "python312._pth").is_file() and candidate.is_file() else None


def syncode_argv(root: Path = ROOT, executable: str | None = None) -> list[str]:
    """Absolute argv that runs this SYNCODE installation's CLI."""
    script = (root / "scripts" / "syncode.py").as_posix()
    bundled = _bundled_python(root)
    if bundled is not None:
        return [bundled.as_posix(), "-I", "-B", script]
    return [Path(executable or sys.executable).as_posix(), script]


def syncode_display_command(root: Path = ROOT) -> str:
    """Command shown in global instructions; stable per installation.

    A checkout uses ``python`` from PATH so the instructions do not depend on
    the interpreter that rendered them; a Desktop bundle uses its embedded Python.
    """
    script = quote((root / "scripts" / "syncode.py").as_posix())
    bundled = _bundled_python(root)
    if bundled is not None:
        return f"{quote(bundled.as_posix())} -I -B {script}"
    return f"python {script}"


def _expand(text: str, registry: Registry, root: Path) -> str:
    return (text.replace("{{SYNCODE}}", syncode_display_command(root))
                .replace("{{SKILLS}}", ", ".join(registry.skills())))


def global_instructions(target: str, registry: Registry | None = None, root: Path = ROOT) -> str:
    """Content of the global managed block (between markers) for one agent."""
    # Same validation as the runtime and the catalog (builtins included).
    registry = registry or load_registry(HARNESS_DIR, BUILTIN_NAMES)
    ordered = _global_order(registry)
    parts = [h.instructions for h in ordered if h.instructions]
    parts += [h.agent_instructions[target] for h in ordered if target in h.agent_instructions]
    return _expand("\n\n".join(parts), registry, root)


def _global_order(registry: Registry):
    """Global harnesses in the runtime's order (dependencies are always global:
    a global harness requiring a domain one is rejected by the registry)."""
    selected = [h.id for h in registry.harnesses.values() if h.layer == "global"]
    return [registry.harnesses[h] for h in topological_order(registry, selected)]


def project_block(resolution) -> str:
    """Project-level managed block: portable (no absolute paths)."""
    lines = [PROJECT_START, "## SYNCODE harness for this repository", "",
             "Generated by `syncode project apply` from `.syncode/harness.json`; edit that file, "
             "not this block.", "", "Applied harnesses:"]
    for item in resolution.applied:
        lines.append(f"- `{item.harness.id}` {item.harness.version}: {item.reason}")
    domain = [a.harness for a in resolution.applied if a.harness.layer == "domain"]
    for harness in domain:
        if harness.instructions:
            lines += ["", harness.instructions]
    required = [c for c in resolution.checks if c.severity == "required"]
    lines += ["", "### Acceptance", "",
              "A change is complete only when `syncode verify --project .` reports `accepted` "
              "(the SYNCODE command is defined in your global instructions). Required checks:"]
    lines += [f"- `{c.id}`{' (locked)' if c.locked else ''}" for c in required]
    lines.append(PROJECT_END)
    return "\n".join(lines) + "\n"


# ----------------------------------------------------------------------- hooks
def _command(argv: list[str]) -> str:
    return " ".join(quote(token) for token in argv)


def claude_hooks(argv: list[str], extra: list[str] = ()) -> dict:
    """Claude Code handlers. ``onFailure: block`` (documented since Claude Code
    2.1.295) makes a handler that cannot start, crashes or times out block the
    action instead of letting it proceed; older clients ignore the field and
    fail open, which the capability matrix states."""
    return {
        "Stop": [{"hooks": [{"type": "command",
                             "command": _command([*argv, "hook", "stop", *extra]),
                             "timeout": 600, "onFailure": "block"}]}],
        "PreToolUse": [{"matcher": "Bash|PowerShell|Write|Edit|MultiEdit|NotebookEdit",
                        "hooks": [{"type": "command",
                                   "command": _command([*argv, "hook", "guard", *extra]),
                                   "timeout": 30, "onFailure": "block"}]}],
    }


def codex_hooks(argv: list[str], extra: list[str] = ()) -> dict:
    command = _command([*argv, "hook", "stop", *extra])
    return {"Stop": [{"hooks": [{"type": "command", "command": command,
                                 "commandWindows": command, "timeout": 600}]}]}


def _is_ours(hook: dict) -> bool:
    command = hook.get("command") if isinstance(hook, dict) else None
    return isinstance(command, str) and OURS.search(command) is not None


def strip_hooks(settings: dict) -> dict:
    """Remove SYNCODE-owned hook handlers; keep everything else verbatim."""
    result = copy.deepcopy(settings)
    hooks = result.get("hooks")
    if not isinstance(hooks, dict):
        return result
    for event in list(hooks):
        groups = hooks[event]
        if not isinstance(groups, list):
            continue
        kept_groups = []
        for group in groups:
            if not isinstance(group, dict) or not isinstance(group.get("hooks"), list):
                kept_groups.append(group)
                continue
            handlers = [h for h in group["hooks"] if not _is_ours(h)]
            if handlers:
                kept_groups.append(dict(group, hooks=handlers))
            elif len(handlers) == len(group["hooks"]):
                kept_groups.append(group)
        if kept_groups:
            hooks[event] = kept_groups
        else:
            del hooks[event]
    if not hooks:
        del result["hooks"]
    return result


def merge_hooks(settings: dict, ours: dict) -> dict:
    """Replace SYNCODE handlers with ``ours``; other handlers are untouched."""
    result = strip_hooks(settings)
    hooks = result.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        raise ValueError("hooks is not an object")
    for event, groups in ours.items():
        existing = hooks.setdefault(event, [])
        if not isinstance(existing, list):
            raise ValueError(f"hooks.{event} is not a list")
        existing.extend(copy.deepcopy(groups))
    return result


def has_our_hooks(settings: dict) -> bool:
    hooks = settings.get("hooks") if isinstance(settings, dict) else None
    if not isinstance(hooks, dict):
        return False
    return any(_is_ours(h) for groups in hooks.values() if isinstance(groups, list)
               for g in groups if isinstance(g, dict) and isinstance(g.get("hooks"), list)
               for h in g["hooks"])
