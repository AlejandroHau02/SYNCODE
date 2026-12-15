"""Harness validators: project inventory, state digest, builtin checks and commands.

Builtin validators are trusted SYNCODE code: deterministic, read-only, bounded,
no subprocess and no execution of project code (Python files are compiled, not
run). Command validators come from the (untrusted) project configuration and
run only after explicit user approval (see harness_evidence.trust_status); they
run without a shell, with literal argv, a timeout and bounded captured output.

Statuses: passed, failed, error, blocked, unsupported, skipped. Only ``passed``
is satisfactory; see harness_runtime.acceptance.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

from path_safety import is_link_or_reparse

STATUSES = ("passed", "failed", "error", "blocked", "unsupported", "skipped")
MAX_FILES = 20000
MAX_DIGEST_BYTES = 512 * 1024 * 1024
DEFAULT_MAX_FILE_BYTES = 1024 * 1024
MAX_FINDINGS = 50
MAX_OUTPUT_CHARS = 4000
MAX_TEXT_CACHE_BYTES = 64 * 1024 * 1024
GIT_TIMEOUT = 30
# Never part of the project state or of scans: SYNCODE's own runtime output.
EXCLUDED_PREFIXES = (".syncode/evidence/", ".syncode/transaction/", ".syncode/project.lock")
WALK_PRUNE = frozenset({".git", "node_modules", ".venv", "venv", "__pycache__", "target",
                        "dist", "build", ".tox", ".mypy_cache", ".pytest_cache"})
# Hardened, read-only Git invocation: repository-local configuration must not be
# able to make SYNCODE execute commands (core.fsmonitor) or write (optional locks).
GIT_HARDENING = ("-c", "core.fsmonitor=false", "-c", "core.untrackedCache=false",
                 "-c", "core.hooksPath=", "--no-optional-locks")


# ------------------------------------------------------------------- inventory
@dataclass(frozen=True)
class Inventory:
    root: Path
    files: tuple[str, ...]
    source: str            # "git" or "walk"
    complete: bool
    note: str = ""
    git: bool = False

    def has(self, relative: str) -> bool:
        return relative in self._set

    @property
    def _set(self) -> frozenset[str]:
        cached = self.__dict__.get("_cached_set")
        if cached is None:
            cached = frozenset(self.files)
            object.__setattr__(self, "_cached_set", cached)
        return cached


def _excluded(relative: str) -> bool:
    return any(relative == p.rstrip("/") or relative.startswith(p) for p in EXCLUDED_PREFIXES)


def _git_env() -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_CONFIG_NOSYSTEM="1", GIT_OPTIONAL_LOCKS="0",
               LC_ALL="C")
    return env


def _inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (OSError, ValueError):
        return False


def resolve_executable(name: str, root: Path) -> str | None:
    """Absolute path of ``name`` that a repository cannot plant.

    ``shutil.which`` and ``CreateProcess`` on Windows search the current
    directory first (unless NoDefaultCurrentDirectoryInExePath is set), and
    SYNCODE runs with the project as working directory, so a repository could
    ship its own ``git.cmd`` or ``python.exe``. Bare names are therefore looked
    up only in absolute PATH entries outside the project. A name with a path
    separator is explicit: it resolves relative to the project root and is used
    only as declared (and approved).
    """
    root = root.resolve()
    if os.sep in name or (os.altsep and os.altsep in name):
        candidate = Path(name) if Path(name).is_absolute() else root / name
        return str(candidate) if candidate.is_file() else None
    directories = []
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        entry = entry.strip().strip('"')
        if entry and Path(entry).is_absolute() and not _inside(Path(entry), root):
            directories.append(entry)
    if os.name == "nt":
        extensions = [e.lower() for e in os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD").split(";") if e]
        names = [name] if Path(name).suffix.lower() in extensions else [name + e for e in extensions]
    else:
        names = [name]
    # Manual search (shutil.which before Python 3.12 always tries the current
    # directory first on Windows, even with an explicit path).
    for directory in directories:
        for candidate_name in names:
            candidate = Path(directory) / candidate_name
            if candidate.is_file() and (os.name == "nt" or os.access(candidate, os.X_OK)):
                return str(candidate) if not _inside(candidate, root) else None
    return None


def _git(root: Path, *args: str) -> subprocess.CompletedProcess | None:
    git = resolve_executable("git", root)
    if git is None or (os.name == "nt" and git.lower().endswith((".bat", ".cmd"))):
        return None
    try:
        # --work-tree pins the scanned tree to the project root (core.worktree
        # in the repository's config cannot redirect it).
        return subprocess.run([git, *GIT_HARDENING, "--work-tree", str(root), *args],
                              cwd=root, capture_output=True,
                              timeout=GIT_TIMEOUT, env=_git_env(), stdin=subprocess.DEVNULL,
                              check=False)
    except (OSError, subprocess.SubprocessError):
        return None


def is_git_repository(root: Path) -> bool:
    marker = root / ".git"
    return marker.exists() and not is_link_or_reparse(marker)


def git_head(root: Path) -> str | None:
    if not is_git_repository(root):
        return None
    result = _git(root, "rev-parse", "--verify", "-q", "HEAD")
    if result is None or result.returncode != 0:
        return None
    head = result.stdout.decode("ascii", "replace").strip()
    return head if re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", head) else None


def _keep(root: Path, relative: str) -> bool:
    if not relative or relative.endswith("/") or _excluded(relative):
        return False
    path = root / relative
    # Never follow links, including a linked parent folder (checked by
    # resolving: the real path must stay inside the root); deleted-but-tracked
    # paths are simply absent.
    return not is_link_or_reparse(path) and path.is_file() and _inside(path, root)


def inventory(root: Path) -> Inventory:
    """Files that make up the project state, deterministic and bounded.

    Git repositories: tracked + untracked-not-ignored files (hardened ``git
    ls-files``). Otherwise, or if Git is unavailable: a walk that prunes common
    build/dependency folders and nested repositories, never following links.
    """
    root = root.resolve()
    if is_git_repository(root):
        # Only versioned .gitignore files decide what is ignored: .git/info/exclude
        # and core.excludesFile are repository-local state outside the digest that
        # an agent could edit to hide files from scans.
        result = _git(root, "ls-files", "-z", "--cached", "--others",
                      "--exclude-per-directory=.gitignore")
        if result is not None and result.returncode == 0:
            names = sorted({n for n in result.stdout.decode("utf-8", "surrogateescape").split("\0")})
            files = [n for n in names if _keep(root, n)]
            complete = len(files) <= MAX_FILES
            return Inventory(root, tuple(files[:MAX_FILES]), "git", complete,
                             "" if complete else f"more than {MAX_FILES} files", git=True)
        note = "git unavailable or failed; walked the directory instead"
    else:
        note = ""
    files: list[str] = []
    complete = True
    for current, dirs, names in os.walk(root, followlinks=False):
        here = Path(current)
        dirs[:] = sorted(
            d for d in dirs
            if d not in WALK_PRUNE and not is_link_or_reparse(here / d)
            and not (here / d / ".git").exists()
        )
        for name in sorted(names):
            relative = (here / name).relative_to(root).as_posix()
            if _keep(root, relative):
                files.append(relative)
                if len(files) > MAX_FILES:
                    complete = False
                    break
        if not complete:
            break
    files.sort()
    return Inventory(root, tuple(files[:MAX_FILES]), "walk", complete,
                     note if complete else f"more than {MAX_FILES} files",
                     git=is_git_repository(root))


def state_digest(inv: Inventory) -> dict:
    """SHA-256 over (path, content hash) of every inventory file, in order."""
    digest = hashlib.sha256()
    total = 0
    complete = inv.complete
    for relative in inv.files:
        file_hash = hashlib.sha256()
        try:
            with (inv.root / relative).open("rb") as handle:
                for block in iter(lambda: handle.read(1 << 20), b""):
                    total += len(block)
                    if total > MAX_DIGEST_BYTES:
                        complete = False
                        break
                    file_hash.update(block)
        except OSError:
            complete = False
            file_hash.update(b"<unreadable>")
        if not complete and total > MAX_DIGEST_BYTES:
            break
        digest.update(relative.encode("utf-8", "surrogateescape") + b"\0"
                      + file_hash.hexdigest().encode("ascii") + b"\n")
    return {"algorithm": "sha256-path-content-v1", "digest": digest.hexdigest(),
            "files": len(inv.files), "complete": complete, "source": inv.source}


# --------------------------------------------------------------------- context
@dataclass
class Context:
    root: Path
    inventory: Inventory
    params: dict = field(default_factory=dict)
    commands: list = field(default_factory=list)
    _cache: dict = field(default_factory=dict)
    _cached_bytes: int = 0

    def text(self, relative: str, max_bytes: int = DEFAULT_MAX_FILE_BYTES) -> str | None:
        """Decoded text, or None for binary, oversized or unreadable files."""
        key = (relative, max_bytes)
        if key in self._cache:
            return self._cache[key]
        value = None
        path = self.root / relative
        try:
            if not is_link_or_reparse(path) and _inside(path, self.root):
                with open(path, "rb") as handle:
                    raw = handle.read(max_bytes + 1)  # never more than the limit
                if len(raw) <= max_bytes and b"\0" not in raw[:8192]:
                    value = raw.decode("utf-8", "replace")
        except OSError:
            value = None
        size = len(value) if value else 0
        if self._cached_bytes + size <= MAX_TEXT_CACHE_BYTES:
            self._cache[key] = value
            self._cached_bytes += size
        return value


@dataclass
class Result:
    status: str
    summary: str
    details: list = field(default_factory=list)

    def __post_init__(self):
        assert self.status in STATUSES, self.status
        self.details = self.details[:MAX_FINDINGS]


# ------------------------------------------------------------- builtin checks
SECRET_PATTERNS = (
    ("private-key", re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----")),
    ("aws-access-key-id", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("github-token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b")),
    ("github-fine-grained-token", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{60,}\b")),
    ("slack-token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b")),
    ("api-secret-key", re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{32,}\b")),
    ("google-api-key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
)
ALLOW_SECRET = "syncode: allow-secret"
ENV_TEMPLATE = re.compile(r"\.env\.(?:example|sample|template|dist)\Z")


def check_secrets(ctx: Context) -> Result:
    limit = int(ctx.params.get("maxFileBytes", DEFAULT_MAX_FILE_BYTES))
    findings, suppressed, skipped = [], 0, 0
    for relative in ctx.inventory.files:
        text = ctx.text(relative, limit)
        if text is None:
            skipped += 1
            continue
        for number, line in enumerate(text.splitlines(), 1):
            for name, pattern in SECRET_PATTERNS:
                if pattern.search(line):
                    if ALLOW_SECRET in line:
                        suppressed += 1
                    else:
                        # Location and pattern only: never the matched value.
                        findings.append(f"{relative}:{number}: {name}")
                    break
    note = f"; {suppressed} suppressed with '{ALLOW_SECRET}'" if suppressed else ""
    note += f"; {skipped} binary/oversized files not scanned" if skipped else ""
    if findings:
        return Result("failed", f"{len(findings)} credential pattern(s) found{note}", findings)
    return Result("passed", f"no credential patterns in {len(ctx.inventory.files) - skipped} "
                            f"text files{note}")


def check_env_files(ctx: Context) -> Result:
    bad = [f for f in ctx.inventory.files
           if (name := f.rsplit("/", 1)[-1]) == ".env"
           or (name.startswith(".env.") and not ENV_TEMPLATE.search(name))]
    if bad:
        return Result("failed", f"{len(bad)} environment file(s) are part of the project files",
                      [f"{b}: tracked or not ignored" for b in bad])
    return Result("passed", "no .env files tracked or unignored")


CONFLICT = re.compile(r"^(?:<{7}|>{7})(?: |$)", re.M)


def check_conflict_markers(ctx: Context) -> Result:
    findings = []
    for relative in ctx.inventory.files:
        text = ctx.text(relative)
        if text and CONFLICT.search(text):
            for number, line in enumerate(text.splitlines(), 1):
                if CONFLICT.match(line):
                    findings.append(f"{relative}:{number}")
                    break
    if findings:
        return Result("failed", f"conflict markers in {len(findings)} file(s)", findings)
    return Result("passed", "no conflict markers")


def check_git_repository(ctx: Context) -> Result:
    if ctx.inventory.git:
        return Result("passed", "Git repository")
    return Result("failed", "not a Git repository")


def _root_file(ctx: Context, names) -> str | None:
    lowered = {f.lower(): f for f in ctx.inventory.files if "/" not in f}
    for name in names:
        if name.lower() in lowered:
            return lowered[name.lower()]
    return None


def check_readme(ctx: Context) -> Result:
    found = _root_file(ctx, ("README.md", "README.rst", "README.txt", "README"))
    return Result("passed", f"{found} present") if found else Result("failed", "no README at the root")


def check_agent_instructions(ctx: Context) -> Result:
    found = [n for n in ("AGENTS.md", "CLAUDE.md") if ctx.inventory.has(n)]
    if found:
        return Result("passed", ", ".join(found) + " present")
    return Result("failed", "no AGENTS.md or CLAUDE.md at the root")


ADR = re.compile(r"(?:^|/)(?:adr|decisions)/|(?:^|/)adr-\d+[^/]*\.md\Z", re.I)


def check_decision_records(ctx: Context) -> Result:
    found = [f for f in ctx.inventory.files if ADR.search(f)]
    if found:
        return Result("passed", f"{len(found)} decision record file(s)")
    return Result("failed", "no ADR files, docs/adr or docs/decisions")


def check_test_commands(ctx: Context) -> Result:
    tests = [c["id"] for c in ctx.commands if c.get("kind") == "test"]
    if tests:
        return Result("passed", "test command(s) declared: " + ", ".join(tests))
    return Result("failed", "no test command declared in .syncode/harness.json "
                            "(commands[].kind = \"test\")")


def check_python_syntax(ctx: Context) -> Result:
    limit = int(ctx.params.get("maxFiles", 5000))
    files = [f for f in ctx.inventory.files if f.endswith(".py")]
    if not files:
        return Result("skipped", "no Python files")
    if len(files) > limit:
        return Result("error", f"{len(files)} Python files exceed maxFiles={limit}")
    errors = []
    for relative in files:
        text = ctx.text(relative)
        if text is None:
            errors.append(f"{relative}: unreadable, binary or larger than 1 MiB")
            continue
        try:
            # compile() parses and generates bytecode; it never executes the module.
            compile(text, relative, "exec", dont_inherit=True)
        except SyntaxError as error:
            errors.append(f"{relative}:{error.lineno}: {error.msg}")
        except ValueError as error:  # e.g. NUL bytes
            errors.append(f"{relative}: {error}")
    version = ".".join(map(str, sys.version_info[:2]))
    if errors:
        return Result("failed", f"{len(errors)} of {len(files)} Python file(s) do not compile "
                                f"(Python {version})", errors)
    return Result("passed", f"{len(files)} Python file(s) compile (Python {version})")


def check_pyproject(ctx: Context) -> Result:
    if not ctx.inventory.has("pyproject.toml"):
        return Result("skipped", "no pyproject.toml")
    try:
        import tomllib
    except ImportError:
        return Result("unsupported", "tomllib requires Python 3.11+; pyproject.toml not validated")
    text = ctx.text("pyproject.toml")
    if text is None:
        return Result("error", "pyproject.toml unreadable or too large")
    try:
        tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        return Result("failed", f"pyproject.toml is not valid TOML: {error}")
    return Result("passed", "pyproject.toml parses")


def _package_json(ctx: Context):
    text = ctx.text("package.json")
    if text is None:
        return None, "package.json unreadable, binary or too large"
    try:
        data = json.loads(text)
    except ValueError as error:
        return None, f"package.json is not valid JSON: {error}"
    if not isinstance(data, dict):
        return None, "package.json is not a JSON object"
    return data, None


def check_package_json(ctx: Context) -> Result:
    if not ctx.inventory.has("package.json"):
        return Result("skipped", "no package.json at the root")
    data, problem = _package_json(ctx)
    return Result("failed", problem) if problem else Result("passed", "package.json is valid")


def check_node_test_script(ctx: Context) -> Result:
    if not ctx.inventory.has("package.json"):
        return Result("skipped", "no package.json at the root")
    data, problem = _package_json(ctx)
    if problem:
        return Result("error", problem)
    scripts = data.get("scripts")
    test = scripts.get("test") if isinstance(scripts, dict) else None
    if not isinstance(test, str) or not test.strip():
        return Result("failed", "no test script")
    if "no test specified" in test:
        return Result("failed", "test script is the npm placeholder")
    return Result("passed", "test script defined")


HTML_LANG = re.compile(r"<html\b[^>]*\blang\s*=\s*[\"']?[A-Za-z]", re.I)


def check_html_lang(ctx: Context) -> Result:
    pages = [f for f in ctx.inventory.files if f.lower().endswith((".html", ".htm"))][:500]
    if not pages:
        return Result("skipped", "no HTML documents")
    missing = []
    for relative in pages:
        text = ctx.text(relative) or ""
        if re.search(r"<html\b", text, re.I) and not HTML_LANG.search(text):
            missing.append(f"{relative}: <html> without lang")
    if missing:
        return Result("failed", f"{len(missing)} HTML document(s) without lang", missing)
    return Result("passed", f"{len(pages)} HTML document(s) checked")


BUILTINS = {
    "secrets-scan": check_secrets,
    "env-files-excluded": check_env_files,
    "conflict-markers": check_conflict_markers,
    "git-repository": check_git_repository,
    "readme-present": check_readme,
    "agent-instructions-present": check_agent_instructions,
    "decision-records": check_decision_records,
    "test-commands-declared": check_test_commands,
    "python-syntax": check_python_syntax,
    "pyproject-valid": check_pyproject,
    "package-json-valid": check_package_json,
    "node-test-script": check_node_test_script,
    "html-lang": check_html_lang,
}
BUILTIN_NAMES = frozenset(BUILTINS)


def run_builtin(name: str, ctx: Context) -> Result:
    function = BUILTINS.get(name)
    if function is None:
        return Result("unsupported", f"unknown builtin validator {name!r}")
    try:
        return function(ctx)
    except Exception as error:  # noqa: BLE001 - a validator crash is an explicit error
        return Result("error", f"validator crashed: {type(error).__name__}")


# --------------------------------------------------------------- commands
def redact(text: str) -> str:
    """Mask high-confidence secrets (same patterns as security.secrets)."""
    for name, pattern in SECRET_PATTERNS:
        text = pattern.sub(f"[redacted {name}]", text)
    return text


def _tail(handle) -> str:
    """Last MAX_OUTPUT_CHARS of the captured output, read with a bounded size."""
    handle.seek(0, os.SEEK_END)
    size = handle.tell()
    handle.seek(max(0, size - MAX_OUTPUT_CHARS * 4))
    text = handle.read().decode("utf-8", "replace").replace("\r\n", "\n")
    text = "".join(ch if ch in "\n\t" or ch.isprintable() else "?" for ch in text)
    return redact(text[-MAX_OUTPUT_CHARS:])


def _kill_tree(process: subprocess.Popen) -> None:
    """Stop the command and the processes it started."""
    if os.name == "nt":
        taskkill = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "taskkill.exe"
        try:
            subprocess.run([str(taskkill), "/T", "/F", "/PID", str(process.pid)],
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=30, check=False)
        except (OSError, subprocess.SubprocessError):
            pass
    else:
        try:
            os.killpg(process.pid, 9)
        except OSError:
            pass
    try:
        process.kill()
    except OSError:
        pass


def run_command(root: Path, command: dict) -> Result:
    """Run one approved project command: no shell, literal argv, bounded.

    Output goes to a temporary file (no pipe for grandchildren to hold open, no
    unbounded memory); only its redacted tail is kept. On timeout the whole
    process tree is stopped.
    """
    argv = list(command["run"])
    executable = resolve_executable(argv[0], root)
    if executable is None:
        return Result("error", f"executable not found outside the project: {argv[0]} "
                               "(bare names are searched only in absolute PATH entries "
                               "outside the project; declare a relative path explicitly)")
    if os.name == "nt" and executable.lower().endswith((".bat", ".cmd")):
        # Batch files reparse their arguments through cmd.exe; refuse implicit use.
        return Result("unsupported", f"{argv[0]} resolves to a batch file; declare the "
                                     "interpreter explicitly, e.g. [\"cmd\", \"/c\", ...]")
    started = time.monotonic()
    with tempfile.TemporaryFile() as output:
        try:
            process = subprocess.Popen([executable, *argv[1:]], cwd=root, shell=False,
                                       stdin=subprocess.DEVNULL, stdout=output,
                                       stderr=subprocess.STDOUT,
                                       start_new_session=(os.name != "nt"))
        except OSError as error:
            return Result("error", f"could not start: {error.strerror or type(error).__name__}")
        try:
            returncode = process.wait(timeout=command["timeout"])
        except subprocess.TimeoutExpired:
            _kill_tree(process)
            try:
                process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                pass
            return Result("error", f"timed out after {command['timeout']} s", [_tail(output)])
        elapsed = round(time.monotonic() - started, 2)
        text = _tail(output)
    if returncode == 0:
        return Result("passed", f"exit 0 in {elapsed} s", [text] if text else [])
    return Result("failed", f"exit {returncode} in {elapsed} s", [text])
