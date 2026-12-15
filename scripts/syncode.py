#!/usr/bin/env python3
"""SYNCODE — local-first harness engineering CLI (stdlib only).

    python scripts/syncode.py <command> [options]

Harness commands (operate on --project, default: current directory):
  harness list | show ID | lock [--check]   registry of trusted harnesses
  discover                                  project facts used for resolution
  resolve                                   applied harnesses, reasons, effective checks
  verify [--no-record] [--no-commands]      run validators, record signed evidence
  gate                                      is the recorded evidence accepted for the current files?
  trust [--approve DIGEST | --revoke]       show or approve the project's commands (user decision)
  project init|plan|apply|status|uninstall|recover [--agents ...] [--hooks]
  diagnose                                  registry, global installation and project status
  hook stop | hook guard                    agent hook entry points (read JSON on stdin)

Global installation (unchanged contracts): ``sync`` and ``doctor`` forward to
scripts/sync.py and scripts/doctor.py.

Exit codes: 0 success / accepted; 1 error; 3 verification or gate not accepted;
2 from ``hook`` blocks the agent action (agent hook protocol).
"""
from __future__ import annotations

import argparse
import io
import json
import os
from pathlib import Path
import re
import sys

from cli_contract import (
    ArgumentContractError, ContractArgumentParser, SyncodeError, diagnostic, emit_json, envelope,
    error_object, resolve_home, wants_json,
)
import harness_evidence as evidence
import harness_project as project_lifecycle
from harness_checks import BUILTIN_NAMES
from harness_registry import (
    HARNESS_DIR, LOCK_NAME, SYNCODE_VERSION, compute_lock, load_registry, lock_text, verify_lock,
)
import harness_runtime as runtime

NOT_ACCEPTED = 3
MAX_HOOK_INPUT = 1024 * 1024


# --------------------------------------------------------------------- helpers
def _home(args) -> Path:
    return resolve_home(getattr(args, "home", None))


def _current_binding(root: Path) -> tuple[dict, runtime.Facts, runtime.Resolution]:
    return runtime.current_binding(root)


def _print_checks(checks: list[dict]) -> None:
    for check in checks:
        flag = " [locked]" if check.get("locked") else ""
        print(f"  {check['status'].upper():<11} {check['id']} ({check['severity']}{flag}): "
              f"{check['summary']}")
        for detail in check.get("details", [])[:10]:
            for line in str(detail).splitlines()[-5:]:
                print(f"      {line}")


# -------------------------------------------------------------------- commands
def cmd_harness(args) -> tuple[str, dict]:
    if args.action == "lock":
        lock = compute_lock(HARNESS_DIR)
        path = HARNESS_DIR / LOCK_NAME
        if args.check:
            digest = verify_lock(HARNESS_DIR)
            print(f"Registry lock is current ({digest[:12]}).")
            return "ok", {"lockDigest": digest}
        path.write_text(lock_text(lock), encoding="utf-8", newline="\n")
        print(f"Wrote {path}")
        return "ok", {"lock": lock}
    registry = load_registry(HARNESS_DIR, BUILTIN_NAMES)
    if args.action == "show":
        harness = registry.get(args.id)
        summary = harness.summary()
        print(f"{harness.id} {harness.version} [{harness.layer}] - {harness.title}")
        print(f"  {harness.description}")
        if harness.applies_when:
            print(f"  appliesWhen: {json.dumps(harness.applies_when)}")
        print(f"  requires: {json.dumps(harness.requires)}  skills: {', '.join(harness.skills) or '-'}")
        for check in harness.checks:
            print(f"  check {check.id} ({check.severity}{', locked' if check.locked else ''}): "
                  f"{check.description}")
        return "ok", {"harness": summary, "instructions": harness.instructions}
    items = [h.summary() for h in sorted(registry.harnesses.values(), key=lambda h: (h.layer != "global", h.id))]
    for item in items:
        print(f"{item['id']:<17} {item['version']:<7} {item['layer']:<7} {item['title']}")
    return "ok", {"syncodeVersion": SYNCODE_VERSION, "lockDigest": registry.lock_digest,
                  "harnesses": items}


def cmd_discover(args) -> tuple[str, dict]:
    facts = runtime.discover(runtime.project_root(args.project))
    data = facts.to_json()
    print(f"Project: {data['root']}")
    print(f"  Git: {data['git']}  inventory: {data['inventory']['files']} files "
          f"({data['inventory']['source']}{', incomplete' if not data['inventory']['complete'] else ''})")
    print(f"  markers: {', '.join(data['markers']) or '-'}")
    print(f"  config: {'present' if data['projectConfig'] else 'absent'}")
    return "ok", {"facts": data}


def cmd_resolve(args) -> tuple[str, dict]:
    root = runtime.project_root(args.project)
    facts, resolution = runtime.load(root)
    explained = resolution.explain()
    print(f"Project: {root}")
    for item in explained["harnesses"]:
        print(f"  APPLY   {item['id']} {item['version']} [{item['layer']}]: {item['reason']}")
    for item in explained["excluded"]:
        print(f"  SKIP    {item['id']}: {item['reason']}")
    print("Checks:")
    for check in explained["checks"]:
        print(f"  {check['severity']:<9} {check['id']} (set by {check['source']}"
              f"{', locked' if check['locked'] else ''})")
    return "ok", {"facts": facts.to_json(), **explained}


def cmd_verify(args) -> tuple[str, dict]:
    root = runtime.project_root(args.project)
    home = _home(args)
    facts, resolution = runtime.load(root)
    # Resolve once: this resolution is checked against the approval, bound into
    # the evidence and executed (never resolved again in between).
    resolved = evidence.resolved_commands(resolution.config.commands, root)
    trust = evidence.trust_status(home, root, resolution.config.commands, resolved)
    document = runtime.verify(facts, resolution, trust["state"] == "approved",
                              run_commands=not args.no_commands, resolved=resolved)
    document["trust"] = trust
    path = None if args.no_record else evidence.write_evidence(home, root, document)
    verdict = document["acceptance"]
    print(f"Project: {root}")
    _print_checks(document["checks"])
    print(f"Acceptance: {verdict['state'].upper()} - {verdict['reason']}")
    if trust["state"] in ("not-approved", "changed"):
        print("Project commands are not approved; review them with `syncode trust`.")
    elif trust["state"] == "error":
        print(f"Project commands were not run: the trust store is unreadable ({trust['message']}).")
    print(f"Evidence: {path}" if path else "Evidence: not recorded (--no-record)")
    status = "accepted" if verdict["state"] == "accepted" else verdict["state"]
    return status, {"evidence": document, "evidencePath": None if path is None else str(path)}


def locate_project(start: Path | None) -> tuple[Path, str]:
    """Nearest enclosing project: SYNCODE configuration or Git repository."""
    start = runtime.project_root(start)
    for candidate in (start, *start.parents):
        if (candidate / runtime.CONFIG_RELATIVE).is_file():
            return candidate, "SYNCODE configuration"
        if (candidate / ".git").exists():
            return candidate, "Git repository"
    return start, "directory (no Git repository or SYNCODE configuration above it)"


def cmd_inspect(args) -> tuple[str, dict]:
    """Read-only look at any project, without `project init`.

    Locates the enclosing project, resolves the harnesses, runs the built-in
    validators (they only read files) and reads the evidence gate. It never
    runs project commands, records evidence or writes anything: acceptance
    still requires `verify` with approved commands.
    """
    root, found = locate_project(args.project)
    facts, resolution = runtime.load(root)
    document = runtime.verify(facts, resolution, False, run_commands=False)
    current, _, _ = _current_binding(root)
    gate = evidence.gate(_home(args), current)
    commands = resolution.config.commands
    inv = facts.to_json()["inventory"]
    print(f"Project: {root} ({found})")
    print("Harnesses: " + ", ".join(a.harness.id for a in resolution.applied))
    print(f"Inventory: {inv['files']} files via {inv['source']}"
          + ("" if inv["complete"] else " - INCOMPLETE: " + "; ".join(inv["problems"][:3])))
    _print_checks(document["checks"])
    findings = [c["id"] for c in document["checks"]
                if c["severity"] == "required" and c["status"] in ("failed", "error")]
    summary = {"acceptance": "not-evaluated", "testsRun": False,
               "requiredFindings": findings, "inventoryComplete": inv["complete"],
               "commandsDeclared": len(commands)}
    print("Required findings: " + (", ".join(findings) or "none"))
    print("Tests run: none (inspect never runs project commands). Acceptance is not "
          "decided by inspect; `syncode verify` decides it.")
    if not resolution.config.present:
        print("No .syncode/harness.json: global and matched harnesses apply; no test "
              "commands are declared (`syncode project init` adds one to fill in).")
    elif commands:
        print(f"Project commands: {len(commands)} declared (`syncode trust` to review them, "
              "then `syncode verify`).")
    print(f"Evidence gate: {gate['verdict']}")
    return "ok", {"root": str(root), "foundBy": found, "summary": summary,
                  "inspection": document, "gate": gate}


def cmd_gate(args) -> tuple[str, dict]:
    root = runtime.project_root(args.project)
    current, _, _ = _current_binding(root)
    result = evidence.gate(_home(args), current)
    print(f"Gate: {result['verdict'].upper()}")
    for reason in result.get("reasons", []):
        if reason:
            print(f"  - {reason}")
    return result["verdict"], {"gate": result}


def cmd_trust(args) -> tuple[str, dict]:
    root = runtime.project_root(args.project)
    home = _home(args)
    config = runtime.load_project_config(root)
    if args.revoke:
        removed = evidence.revoke(home, root)
        print("Approval revoked." if removed else "No approval recorded for this project.")
        return "ok", {"revoked": removed}
    if args.approve:
        status = evidence.approve(home, root, config.commands, args.approve)
        print(f"Approved {len(config.commands)} command(s) for {root}.")
        return "ok", {"trust": status}
    status = evidence.trust_status(home, root, config.commands)
    if status["state"] == "error":
        raise SyncodeError(status["message"], code="integrity-mismatch")
    print(f"Project: {root}")
    if not config.commands:
        print("No commands declared in .syncode/harness.json.")
    resolved = evidence.resolved_commands(config.commands, root)
    for index, command in enumerate(resolved, 1):
        print(f"  {index}. {command['id']} ({command['kind']}, {command['severity']}, "
              f"{command['timeout']} s): " + " ".join(command["run"]))
        print(f"     runs: {command['resolved'] or 'NOT FOUND outside the project'}")
    print(f"Trust: {status['state']}")
    if status["state"] in ("not-approved", "changed"):
        print("Review the commands above. To approve exactly these, the user runs:")
        print(f"  syncode trust --project . --approve {status['commandsDigest']}")
    return "ok", {"trust": status, "commands": resolved}


def cmd_diagnose(args) -> tuple[str, dict]:
    import doctor
    home = _home(args)
    root = runtime.project_root(args.project)
    from harness_adapters import quote, syncode_argv
    report: dict = {"syncodeVersion": SYNCODE_VERSION,
                    "runtime": {"launcher": " ".join(quote(a) for a in syncode_argv()),
                                "python": sys.version.split()[0]}}
    try:
        report["registry"] = {"status": "ok", "lockDigest": verify_lock(HARNESS_DIR)}
    except SyncodeError as error:
        report["registry"] = {"status": "integrity-error", "message": str(error)}
    try:
        report["global"] = doctor.inspect(home, ("claude", "codex"))
    except (OSError, ValueError) as error:
        report["global"] = {"status": "error", "message": str(error)}
    report["project"] = project_lifecycle.status(root, home)
    print(f"Runtime: {report['runtime']['launcher']} (Python {report['runtime']['python']})")
    print(f"Registry: {report['registry']['status']}")
    glob = report["global"]
    if "clients" in glob:
        for name, client in glob["clients"].items():
            print(f"Global {name}: instructions {client['instructions']['status']}")
    print(f"Project {root}:")
    for line in project_lifecycle.describe_status(report["project"]):
        print(f"  {line}")
    return "ok", {"diagnose": report}


def cmd_project(args) -> tuple[str, dict]:
    root = runtime.project_root(args.project)
    agents = ("claude", "codex") if args.agents == "both" else (args.agents,)
    action = args.action
    if action == "init":
        created = project_lifecycle.init(root)
        print(f"Created {created}" if created else ".syncode/harness.json already exists; unchanged.")
        return "ok", {"created": None if created is None else str(created)}
    if action == "status":
        report = project_lifecycle.status(root, _home(args))
        for line in project_lifecycle.describe_status(report):
            print(line)
        return "ok", {"project": report}
    if action == "recover":
        outcome, kept = project_lifecycle.recover(root, _home(args))
        print(f"RECOVERED ({outcome})" if outcome else "NO PENDING TRANSACTION")
        for path in kept:
            print(f"KEEP {path} (its ownership could not be established after the "
                  "interruption; SYNCODE no longer claims it — review it)")
        return ("recovered" if outcome else "no-pending-transaction"), {"outcome": outcome,
                                                                        "kept": kept}
    uninstall = action == "uninstall"
    if action in ("plan", "apply", "uninstall"):
        # Hooks gate exactly this project, whatever directory a session starts
        # in; an explicit --home (isolated testing) is propagated as well.
        hook_args = ["--project", root.as_posix()]
        if args.home is not None:
            hook_args += ["--home", _home(args).as_posix()]
        result = project_lifecycle.run(root, agents, hooks=args.hooks, uninstall=uninstall,
                                       apply=(action == "apply" or (uninstall and args.apply)),
                                       hook_args=hook_args, home=_home(args),
                                       expect_plan=args.expect_plan)
        for change in result["changes"]:
            print(f"{'APPLY' if result['applied'] else 'PLAN'} {change['kind']} {change['path']}")
        for path in result.get("removals", []) if not result["applied"] else []:
            print(f"PLAN REMOVE {path} (created by SYNCODE, empty afterwards)")
        for path in result.get("removed", []):
            print(f"REMOVED {path} (created by SYNCODE, empty after removing its content)")
        for path in result.get("keptEmpty", []):
            print(f"KEEP {path} (empty, but SYNCODE has no record of creating it)")
        if not result["changes"] and not result.get("removals"):
            print("NO CHANGES")
        elif not result["applied"]:
            print(f"Plan fingerprint: {result['fingerprint']}")
            print("Preview only; nothing changed. Apply exactly this plan with "
                  f"`--expect-plan {result['fingerprint']}`"
                  + (" and --apply." if uninstall else "."))
        else:
            print(f"Backups of modified files: {result['backupDir']}")
        return result["status"], {"project": result}
    raise SyncodeError(f"Unknown project action: {action}", code="invalid-arguments")


# ----------------------------------------------------------------------- hooks
# Option abbreviations are disabled (StrictParser), so "--approve" is the only
# spelling; the "=" form and any quoting still contain it.
TRUST_APPROVE = re.compile(r"syncode.*\btrust\b.*--approve", re.I | re.S)
# "/./" and repeated separators are tolerated: .syncode/./trust.json, .syncode//evidence.
PROTECTED_TEXT = re.compile(
    r"\.syncode(?:[\\/]+\.)*[\\/]+(?:evidence|trust\.json|evidence\.key)", re.I)
HARNESS_CONFIG = re.compile(r"\.syncode(?:[\\/]+\.)*[\\/]+harness\.json\Z", re.I)
EDIT_TOOLS = ("Write", "Edit", "MultiEdit", "NotebookEdit")


def _hook_payload() -> dict:
    raw = sys.stdin.buffer.read(MAX_HOOK_INPUT + 1) if sys.stdin else b""
    if len(raw) > MAX_HOOK_INPUT:
        return {}
    try:
        data = json.loads(raw.decode("utf-8") or "{}")
    except (UnicodeError, ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def _hook_project(payload: dict, args) -> tuple[Path | None, str | None]:
    """(root, problem). Hooks installed by this version carry ``--project``.

    The installed project is the scope: a session in a subdirectory, or a
    payload ``cwd`` elsewhere, gates that project. Hooks written by an earlier
    version have no ``--project`` and fall back to CLAUDE_PROJECT_DIR / cwd.
    """
    configured = getattr(args, "project", None)
    candidate = configured or os.environ.get("CLAUDE_PROJECT_DIR") or payload.get("cwd")
    if not isinstance(candidate, (str, Path)) or not str(candidate):
        return None, "the hook has no project directory (reinstall with `project apply --hooks`)"
    try:
        root = Path(candidate).expanduser().resolve()
    except OSError:
        root = None
    if root is None or not root.is_dir():
        return None, f"the hook's project directory is unavailable: {candidate}"
    # The hook only runs where `project apply --hooks` installed it, so the
    # project opted in: a missing .syncode/harness.json must not disable the gate.
    return root, None


def hook_stop(args) -> int:
    """Block the end of a turn when the project has no current evidence.

    The hook is installed per project, so every project it runs in is gated,
    with or without .syncode/harness.json. Rejected or incomplete *current*
    evidence lets the agent stop: it has verified and must report the result;
    a hook cannot force a green build. Missing, stale (including a view that
    changed while verifying) or invalid evidence, and a hook that cannot
    evaluate the project, block once per stop cycle (``stop_hook_active``).
    """
    payload = _hook_payload()
    if payload.get("stop_hook_active") is True:
        return 0
    root, problem = _hook_project(payload, args)
    if root is None:
        diagnostic(f"SYNCODE gate is misconfigured: {problem}. Report this to the user; "
                   "`syncode project status` shows the installed hooks.")
        return 2
    try:
        current, _, _ = _current_binding(root)
        result = evidence.gate(_home(args), current)
    except Exception as error:  # noqa: BLE001 - the gate fails closed, whatever the cause
        diagnostic(f"SYNCODE gate could not evaluate the project: {error}. Run "
                   f"`{_verify_command(root, args)}` and report the result.")
        return 2
    if result["verdict"] in ("accepted", "rejected", "incomplete"):
        return 0
    reasons = "; ".join(r for r in result.get("reasons", []) if r)
    diagnostic(f"SYNCODE gate: {result['verdict']} ({reasons}). Before finishing, run "
               f"`{_verify_command(root, args)}` and report its acceptance state and any "
               "failing, blocked or unrun checks.")
    return 2


def hook_session(args) -> int:
    """SessionStart context (opt-in, read-only, never blocks).

    Prints which project and harnesses apply and the evidence gate, so the
    agent knows the acceptance criteria without `project init`. It runs no
    validators and no project commands, writes nothing and always exits 0.
    """
    payload = _hook_payload()
    start = getattr(args, "project", None) or payload.get("cwd") or os.environ.get("CLAUDE_PROJECT_DIR")
    try:
        root, found = locate_project(Path(start) if isinstance(start, str) and start else None)
        current, facts, resolution = _current_binding(root)
        gate = evidence.gate(_home(args), current)
    except Exception as error:  # noqa: BLE001 - context is advisory and never blocks
        print(f"SYNCODE: harness context unavailable here ({error}).")
        return 0
    harnesses = ", ".join(a.harness.id for a in resolution.applied)
    lines = [f"SYNCODE harness context for {root} ({found}).",
             f"Applicable harnesses: {harnesses}.",
             f"Recorded evidence: {gate['verdict']}. Before declaring work done, run "
             f"`{_verify_command(root, args)}` and report its acceptance state."]
    if not facts.inventory.complete:
        lines.append("The inventory is incomplete: " + "; ".join(facts.inventory.problems[:2]) + ".")
    if not resolution.config.present:
        lines.append("This project has no .syncode/harness.json, so no test commands are declared.")
    print("\n".join(lines))
    return 0


def _verify_command(root: Path, args) -> str:
    """Exact local command (hooks live in machine-local files, so paths are absolute)."""
    from harness_adapters import quote, syncode_argv
    argv = syncode_argv() + ["verify", "--project", root.as_posix()]
    if getattr(args, "home", None) is not None:
        argv += ["--home", _home(args).as_posix()]
    return " ".join(quote(token) for token in argv)


def hook_guard(args) -> int:
    """PreToolUse guard (Claude Code): deny self-approval and evidence tampering."""
    payload = _hook_payload()
    tool = payload.get("tool_name")
    data = payload.get("tool_input") if isinstance(payload.get("tool_input"), dict) else {}
    reason = None
    if tool in ("Bash", "PowerShell"):
        command = data.get("command") if isinstance(data.get("command"), str) else ""
        if TRUST_APPROVE.search(command):
            reason = "approving project commands is the user's decision"
        elif PROTECTED_TEXT.search(command):
            reason = "SYNCODE evidence and trust state must not be modified by the agent"
    elif tool in EDIT_TOOLS:
        target = data.get("file_path") or data.get("notebook_path") or ""
        if isinstance(target, str) and PROTECTED_TEXT.search(target.replace("\\", "/")):
            reason = "SYNCODE evidence and trust state must not be edited by the agent"
        elif isinstance(target, str) and HARNESS_CONFIG.search(target):
            print(json.dumps({"hookSpecificOutput": {
                "hookEventName": "PreToolUse", "permissionDecision": "ask",
                "permissionDecisionReason": "Changing the project harness configuration can "
                                            "weaken its checks; the user must confirm."}}))
            return 0
    if reason:
        diagnostic(f"SYNCODE guard blocked this action: {reason}.")
        return 2
    return 0


# ------------------------------------------------------------------------ main
class StrictParser(ContractArgumentParser):
    """No option abbreviations (``--appr`` must not mean ``--approve``)."""

    def __init__(self, *args, **kwargs):
        kwargs["allow_abbrev"] = False
        super().__init__(*args, **kwargs)


def _parser(json_errors: bool) -> ContractArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--project", type=Path, default=None, help="Project directory (default: cwd)")
    common.add_argument("--home", type=Path, default=None, help="Override home (testing)")
    common.add_argument("--format", choices=("text", "json"), default="text")
    parser = StrictParser(prog="syncode", description="SYNCODE harness CLI",
                          json_errors=json_errors)
    sub = parser.add_subparsers(dest="command", required=True)
    harness = sub.add_parser("harness", parents=[common], help="Harness registry")
    harness.add_argument("action", choices=("list", "show", "lock"))
    harness.add_argument("id", nargs="?")
    harness.add_argument("--check", action="store_true", help="With lock: verify, do not write")
    for name in ("discover", "resolve", "gate", "diagnose", "inspect"):
        sub.add_parser(name, parents=[common])
    verify = sub.add_parser("verify", parents=[common])
    verify.add_argument("--no-record", action="store_true")
    verify.add_argument("--no-commands", action="store_true",
                        help="Do not run project commands (required ones become blocked)")
    trust = sub.add_parser("trust", parents=[common])
    group = trust.add_mutually_exclusive_group()
    group.add_argument("--approve", metavar="DIGEST")
    group.add_argument("--revoke", action="store_true")
    proj = sub.add_parser("project", parents=[common])
    proj.add_argument("action", choices=("init", "plan", "apply", "status", "uninstall", "recover"))
    proj.add_argument("--agents", choices=("both", "claude", "codex"), default="both")
    proj.add_argument("--hooks", action="store_true", help="Include agent hooks (Stop gate, guard)")
    proj.add_argument("--apply", action="store_true", help="With uninstall: write the changes")
    proj.add_argument("--expect-plan", metavar="FINGERPRINT", default=None,
                      help="Apply only if the plan still has this fingerprint (from plan)")
    hook = sub.add_parser("hook", parents=[common])
    hook.add_argument("event", choices=("stop", "guard", "session"))
    return parser


COMMANDS = {"harness": cmd_harness, "discover": cmd_discover, "resolve": cmd_resolve,
            "verify": cmd_verify, "gate": cmd_gate, "trust": cmd_trust,
            "diagnose": cmd_diagnose, "project": cmd_project, "inspect": cmd_inspect}
HOOKS = {"stop": hook_stop, "guard": hook_guard, "session": hook_session}


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in ("sync", "doctor"):
        module = __import__(argv[0])
        return module.main(argv[1:])
    json_mode = wants_json(argv)
    status, data, error = "error", {}, None
    buffer = io.StringIO()
    try:
        args = _parser(json_mode).parse_args(argv)
        if args.command == "hook":
            return HOOKS[args.event](args)
        if args.command == "harness" and args.action == "show" and not args.id:
            raise SyncodeError("harness show requires a harness id", code="invalid-arguments")
        json_mode = args.format == "json"
        if json_mode:
            from contextlib import redirect_stdout
            with redirect_stdout(buffer):
                status, data = COMMANDS[args.command](args)
        else:
            status, data = COMMANDS[args.command](args)
    except (OSError, UnicodeError, ValueError, ArgumentContractError) as failure:
        error = failure
        if not json_mode:
            diagnostic(f"ERROR: {failure}")
    except KeyboardInterrupt as failure:
        if not json_mode:
            raise
        error = failure
    if json_mode:
        emit_json(envelope("error" if error else status, **data,
                           error=None if error is None else error_object(error)))
    if isinstance(error, KeyboardInterrupt):
        return 130
    if error is not None:
        return 1
    if status in ("rejected", "incomplete", "stale", "no-evidence", "invalid"):
        return NOT_ACCEPTED
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
