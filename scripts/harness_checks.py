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
import subprocess
import sys
import threading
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
# Entries ending in "/" are folders; the others are exact paths.
EXCLUDED_PREFIXES = (".syncode/evidence/", ".syncode/transaction/", ".syncode/project.lock")
WALK_PRUNE = frozenset({".git", "node_modules", ".venv", "venv", "__pycache__", "target",
                        "dist", "build", ".tox", ".mypy_cache", ".pytest_cache"})
# Hardened, read-only Git invocation: repository-local configuration must not be
# able to make SYNCODE execute commands (core.fsmonitor) or write (optional locks).
GIT_HARDENING = ("-c", "core.fsmonitor=false", "-c", "core.untrackedCache=false",
                 "-c", "core.hooksPath=", "--no-optional-locks")


# ------------------------------------------------------------------- inventory
# Contract (docs/ADR-0011.md, "Inventario"): what the project state is.
#
# Git backend (``.git`` at the root and Git answers): every tracked file present
# in the working tree plus every untracked file not excluded by ``.gitignore``
# rules. Rules count only when every ``.gitignore`` Git consults is identical
# (modulo CRLF) to its committed version in HEAD; an untracked, modified,
# staged-only or unreadable rule file leaves the inventory incomplete, so it
# cannot support ``accepted``. ``.git/info/exclude`` and ``core.excludesFile``
# never apply. Untracked nested repositories, links (recorded, never followed)
# and SYNCODE's own runtime state are excluded by policy and counted.
#
# Walk backend (no ``.git``): every file except pruned dependency/build folders
# and nested repositories. A Git failure in a directory with ``.git`` also
# walks, but the inventory is marked incomplete: it is not the Git file set.
INVENTORY_POLICY = "syncode-inventory-v3"
DIGEST_ALGORITHM = "sha256-path-content-mode-v3"
RULE_FILE = ".gitignore"
MAX_LISTED = 4 * MAX_FILES
MAX_RULE_BYTES = 1024 * 1024
MAX_LINE_BYTES = 1024 * 1024
BINARY_PROBE = 8192
# Rule files SYNCODE writes itself, at fixed paths, with fixed content: they only
# ignore SYNCODE's runtime state (never inventoried anyway). Trusted only when
# their bytes are exactly these (CRLF tolerated).
# Anchored: only SYNCODE's runtime paths, never a same-named folder deeper down.
STATE_GITIGNORE = "# SYNCODE local state (never committed)\n/project.lock\n/transaction/\n/evidence/\n"
# Written by earlier versions (unanchored: it also ignored e.g. .syncode/x/evidence/).
# Trusted only when committed; `project init|apply` replace an untracked copy.
LEGACY_STATE_GITIGNORE = "# SYNCODE local state (never committed)\nproject.lock\ntransaction/\nevidence/\n"
EVIDENCE_GITIGNORE = "# SYNCODE evidence is local and never committed\n*\n"
SYNCODE_RULES = {".syncode/.gitignore": STATE_GITIGNORE.encode("ascii")}


@dataclass(frozen=True)
class Inventory:
    root: Path
    files: tuple[str, ...]
    source: str            # "git" or "walk"
    complete: bool
    note: str = ""
    git: bool = False      # the Git backend produced this inventory
    links: tuple[str, ...] = ()
    rules: tuple[tuple[str, str], ...] = ()   # (path, sha256) of honoured .gitignore files
    problems: tuple[str, ...] = ()
    excluded: tuple[tuple[str, int], ...] = ()
    # Commit every Git object lookup of this inventory used (rule provenance,
    # suppressions): pinned once, so HEAD moving during a run cannot mix states.
    head: str | None = None

    def has(self, relative: str) -> bool:
        return relative in self._set

    @property
    def _set(self) -> frozenset[str]:
        cached = self.__dict__.get("_cached_set")
        if cached is None:
            cached = frozenset(self.files)
            object.__setattr__(self, "_cached_set", cached)
        return cached

    def descriptor(self) -> dict:
        """Inventory identity bound into evidence (gate compares it).

        Policy exclusion counts are informative (Facts) and deliberately not
        bound: SYNCODE's own evidence writes and generated folders such as
        ``__pycache__`` change them without changing the inventoried content.
        """
        rules = hashlib.sha256("".join(f"{p}\0{h}\n" for p, h in self.rules)
                               .encode("utf-8", "surrogateescape")).hexdigest()
        return {"policy": INVENTORY_POLICY, "backend": self.source, "git": self.git,
                "head": self.head, "complete": self.complete, "rules": rules,
                "ruleFiles": len(self.rules), "problems": list(self.problems[:10])}


def _excluded(relative: str) -> bool:
    return any(relative.startswith(p) or relative == p.rstrip("/") if p.endswith("/")
               else relative == p for p in EXCLUDED_PREFIXES)


def _is_rule_name(relative: str) -> bool:
    # Case-insensitive file systems (Windows, default macOS) let Git open
    # ".GITIGNORE" when it asks for ".gitignore": every spelling is a candidate.
    return relative.rsplit("/", 1)[-1].lower() == RULE_FILE


def _git_env() -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    # Objects as stored: no replace refs (they would let local refs redefine what
    # a commit contains) and no on-demand fetch from a promisor remote (Git 2.44+;
    # older Git in a partial clone is refused in _git_inventory).
    env.update(GIT_TERMINAL_PROMPT="0", GIT_CONFIG_NOSYSTEM="1", GIT_OPTIONAL_LOCKS="0",
               GIT_NO_REPLACE_OBJECTS="1", GIT_NO_LAZY_FETCH="1", LC_ALL="C")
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


def _git_argv(root: Path) -> list[str] | None:
    git = resolve_executable("git", root)
    if git is None or (os.name == "nt" and git.lower().endswith((".bat", ".cmd"))):
        return None
    # --work-tree pins the scanned tree to the project root (core.worktree in
    # the repository's config cannot redirect it).
    return [git, *GIT_HARDENING, "--work-tree", str(root)]


def _git(root: Path, *args: str, stdin_data: bytes | None = None) -> subprocess.CompletedProcess | None:
    argv = _git_argv(root)
    if argv is None:
        return None
    try:
        return subprocess.run([*argv, *args], cwd=root, capture_output=True,
                              input=stdin_data if stdin_data is not None else b"",
                              timeout=GIT_TIMEOUT, env=_git_env(), check=False)
    except (OSError, subprocess.SubprocessError):
        return None


def _git_names(root: Path, args: list[str], limit: int) -> tuple[list[str], bool] | None:
    """NUL-separated output read incrementally: (names, truncated), None on failure.

    Never holds more than ``limit`` names: Git is stopped as soon as the
    listing exceeds it, so a huge tree cannot exhaust memory before the bound.
    """
    argv = _git_argv(root)
    if argv is None:
        return None
    try:
        process = subprocess.Popen([*argv, *args], cwd=root, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                   env=_git_env())
    except OSError:
        return None
    timer = threading.Timer(GIT_TIMEOUT, process.kill)
    timer.start()
    names: list[bytes] = []
    pending = b""
    truncated = False
    try:
        while True:
            chunk = process.stdout.read(1 << 16)
            if not chunk:
                break
            parts = (pending + chunk).split(b"\0")
            pending = parts.pop()
            names.extend(parts)
            if len(names) > limit:
                truncated = True
                process.kill()
                break
        process.stdout.close()
        returncode = process.wait()
    finally:
        timer.cancel()
    if not truncated and (returncode != 0 or pending):
        return None
    return [n.decode("utf-8", "surrogateescape") for n in names[:limit]], truncated


def is_git_repository(root: Path) -> bool:
    marker = root / ".git"
    return marker.exists() and not is_link_or_reparse(marker)


def git_head(root: Path) -> str | None:
    """The commit HEAD names now (None: no repository, or no commit yet).

    Bound into evidence through the inventory descriptor (ADR-0011): rule
    provenance and suppressions are decided against this commit.
    """
    if not is_git_repository(root):
        return None
    result = _git(root, "rev-parse", "--verify", "-q", "HEAD^{commit}")
    if result is None or result.returncode != 0:
        return None
    head = result.stdout.decode("ascii", "replace").strip()
    return head if re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", head) else None


def _blob_ids(raw: bytes, algorithm: str) -> set[str]:
    """Git blob ids of ``raw`` as stored, and with CRLF normalized to LF."""
    ids = set()
    for data in {raw, raw.replace(b"\r\n", b"\n")}:
        digest = hashlib.new(algorithm)
        digest.update(b"blob %d\0" % len(data))
        digest.update(data)
        ids.add(digest.hexdigest())
    return ids


def committed_blobs(root: Path, paths, commit: str | None) -> dict | None:
    """Blob id per path in ``commit`` (None when absent); None if Git fails.

    ``commit`` is the pinned commit id, never the symbolic HEAD. Without a
    commit nothing is committed. ``cat-file --batch-check`` reads objects only:
    no filters, no hooks, no working-tree access, no replace refs and no lazy
    fetch (see _git_env); an object missing locally counts as absent.
    """
    paths = list(paths)
    answer = {p: None for p in paths}
    queried = [p for p in paths if "\n" not in p and "\r" not in p]
    if not queried or not commit:
        return answer
    data = "".join(f"{commit}:{p}\n" for p in queried).encode("utf-8", "surrogateescape")
    result = _git(root, "cat-file", "--batch-check=%(objectname) %(objecttype)", stdin_data=data)
    if result is None or result.returncode != 0:
        return None
    lines = result.stdout.decode("ascii", "replace").splitlines()
    if len(lines) != len(queried):
        return None
    for path, line in zip(queried, lines):
        oid, _, kind = line.partition(" ")
        if kind == "blob" and re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", oid):
            answer[path] = oid
    return answer


def matches_commit(raw: bytes, oid: str | None) -> bool:
    if not oid:
        return False
    return oid in _blob_ids(raw, "sha1" if len(oid) == 40 else "sha256")


def _read_limited(path: Path, limit: int) -> bytes | None:
    """At most ``limit`` bytes; None when larger. Never follows a final link."""
    with _open_nofollow(path) as handle:
        raw = handle.read(limit + 1)
    return raw if len(raw) <= limit else None


def _open_nofollow(path: Path):
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    return os.fdopen(os.open(path, flags), "rb")


def _exclusion_rules(root: Path, listed: list[str], head: str | None) -> tuple[tuple, list[str]]:
    """Every ``.gitignore`` Git consulted, and whether HEAD vouches for it.

    Git reads the rule file of every directory it enters. Those files are
    tracked or untracked-visible (both in ``listed``) or ignored, possibly by
    themselves: an ignored listing restricted to rule files with
    ``--directory`` names exactly those Git read (ignored directories are
    collapsed and never entered, so rules inside them are never consulted).
    """
    candidates = {n for n in listed if _is_rule_name(n)}
    specs = [":(icase)" + RULE_FILE, ":(icase,glob)**/" + RULE_FILE]
    ignored = _git_names(root, ["ls-files", "-z", "--others", "--ignored", "--directory",
                                "--exclude-per-directory=" + RULE_FILE, "--", *specs], MAX_LISTED)
    # The index too: a skip-worktree rule file absent from disk is read by Git
    # from the index, so its staged version must also be the committed one.
    staged = _git_names(root, ["ls-files", "-z", "--stage", "--", *specs], MAX_LISTED)
    if ignored is None or ignored[1] or staged is None or staged[1]:
        return (), ["could not enumerate the .gitignore files Git consulted"]
    candidates |= {n for n in ignored[0] if not n.endswith("/") and _is_rule_name(n)}
    index: dict[str, str | None] = {}
    for entry in staged[0]:
        meta, _, relative = entry.partition("\t")
        fields = meta.split()
        oid = fields[1] if len(fields) == 3 and fields[2] == "0" else None  # conflicts: None
        index[relative] = oid if relative not in index else None
    untrusted: list[str] = []
    contents: dict[str, bytes] = {}
    absent: dict[str, str | None] = {}
    # A rule file inside SYNCODE's excluded runtime state (the evidence folder)
    # can only affect paths that are never inventoried: it is not a rule source.
    for relative in sorted(c for c in candidates | set(index) if not _excluded(c)):
        path = root / relative
        if not path.exists() and not is_link_or_reparse(path):
            if relative in index:
                absent[relative] = index[relative]  # Git may read the staged blob
            continue  # an untracked deleted rule file is not consulted
        try:
            if is_link_or_reparse(path) or not path.is_file() or not _inside(path, root):
                raise OSError("not a regular file inside the project")
            raw = _read_limited(path, MAX_RULE_BYTES)
        except OSError:
            raw = None
        if raw is None:
            untrusted.append(f"{relative} (unreadable, linked or too large)")
        else:
            contents[relative] = raw
    heads = committed_blobs(root, [*contents, *absent], head) if contents or absent else {}
    if heads is None:
        return (), ["could not compare .gitignore files with HEAD"]
    for relative, oid in absent.items():
        if oid is None or oid != heads.get(relative):
            untrusted.append(f"{relative} (missing from disk; the staged version differs from HEAD)")
    rules = []
    for relative, raw in contents.items():
        if (matches_commit(raw, heads.get(relative))
                or raw.replace(b"\r\n", b"\n") == SYNCODE_RULES.get(relative)):
            rules.append((relative, hashlib.sha256(raw).hexdigest()))
        elif raw.replace(b"\r\n", b"\n") == LEGACY_STATE_GITIGNORE.encode("ascii"):
            untrusted.append(f"{relative} (written by an earlier SYNCODE: run "
                             "`syncode project init` to update it)")
        else:
            untrusted.append(relative)
    problems = []
    if untrusted:
        shown = ", ".join(sorted(untrusted)[:5]) + (f" (+{len(untrusted) - 5})" if len(untrusted) > 5 else "")
        problems.append("exclusion rules not committed in HEAD (untracked, modified or staged "
                        f".gitignore can hide files): {shown}; commit or remove them")
    return tuple(sorted(rules)), problems


def _classify(root: Path, names) -> tuple[list[str], list[str], dict]:
    files, links, excluded = [], [], {}

    def skip(reason):
        excluded[reason] = excluded.get(reason, 0) + 1

    for relative in names:
        if not relative:
            continue
        if relative.endswith("/"):
            skip("nested-repository")  # Git lists untracked nested repositories as "dir/"
            continue
        if _excluded(relative):
            continue  # SYNCODE runtime state: never part of the project state
        path = root / relative
        if is_link_or_reparse(path):
            links.append(relative)  # recorded (target digested), never followed
        elif path.is_file():
            if _inside(path, root):
                files.append(relative)
            else:
                skip("outside-root")
        elif path.is_dir():
            skip("submodule")  # a gitlink: a separate repository, counted like nested ones
        # Absent (deleted tracked) paths are simply not part of the state.
    return files, links, excluded


def _limit(files: list[str], links: list[str], problems: list[str], truncated: bool):
    if truncated or len(files) + len(links) > MAX_FILES:
        problems.append(f"more than {MAX_FILES} files")
        keep = MAX_FILES
        files, links = files[:keep], links[:max(0, keep - len(files))]
    return files, links


def _lazy_fetch_possible(root: Path) -> bool:
    """A partial clone whose Git predates GIT_NO_LAZY_FETCH (2.44) could fetch
    missing objects from the network during a lookup."""
    promisor = _git(root, "config", "--get-regexp",
                    r"^(extensions\.partialclone|remote\..*\.promisor)$")
    if promisor is None or promisor.returncode != 0 or not promisor.stdout.strip():
        return False
    version = _git(root, "version")
    found = re.search(rb"(\d+)\.(\d+)", version.stdout if version else b"")
    return found is None or (int(found[1]), int(found[2])) < (2, 44)


def _git_inventory(root: Path) -> Inventory | None:
    problems: list[str] = []
    head = git_head(root)  # pinned before listing: every object lookup uses this commit
    if head is not None and _lazy_fetch_possible(root):
        head = None
        problems.append("partial clone with Git older than 2.44: committed objects are not "
                        "read (a lookup could fetch from the network); upgrade Git")
    listing = _git_names(root, ["ls-files", "-z", "--cached", "--others",
                                "--exclude-per-directory=" + RULE_FILE], MAX_LISTED)
    if listing is None:
        return None
    names, truncated = listing
    unique = sorted(set(names))
    files, links, excluded = _classify(root, unique)
    rules, rule_problems = _exclusion_rules(root, unique, head)
    problems += rule_problems
    # Runtime state is excluded because SYNCODE rewrites it; committed, it would
    # be project content hidden from the scans.
    tracked = _git_names(root, ["ls-files", "-z", "--cached", "--", ".syncode/evidence",
                                ".syncode/transaction", ".syncode/project.lock"], MAX_LISTED)
    if tracked is None:
        problems.append("could not check whether SYNCODE runtime state is committed")
    elif [n for n in tracked[0] if _excluded(n)]:
        problems.append("SYNCODE runtime state is committed (.syncode/evidence, .syncode/"
                        "transaction or .syncode/project.lock): remove it from Git")
    files, links = _limit(files, links, problems, truncated)
    return Inventory(root, tuple(files), "git", not problems, "; ".join(problems), git=True,
                     links=tuple(links), rules=rules, problems=tuple(problems),
                     excluded=tuple(sorted(excluded.items())), head=head)


def _walk_inventory(root: Path, problems: list[str]) -> Inventory:
    files: list[str] = []
    links: list[str] = []
    excluded: dict[str, int] = {}
    truncated = False

    def skip(reason):
        excluded[reason] = excluded.get(reason, 0) + 1

    def failed(error: OSError):
        problems.append(f"could not list {error.filename or 'a directory'}")

    for current, dirs, names in os.walk(root, followlinks=False, onerror=failed):
        here = Path(current)
        kept = []
        for d in sorted(dirs):
            relative = (here / d).relative_to(root).as_posix()
            if is_link_or_reparse(here / d):
                links.append(relative)
            elif d in WALK_PRUNE:
                skip("pruned-directory")
            elif (here / d / ".git").exists():
                skip("nested-repository")
            else:
                kept.append(d)
        dirs[:] = kept
        found, linked, other = _classify(root, sorted((here / n).relative_to(root).as_posix()
                                                     for n in names))
        files += found
        links += linked
        for reason, count in other.items():
            excluded[reason] = excluded.get(reason, 0) + count
        if len(files) + len(links) > MAX_FILES:
            truncated = True
            break
    files.sort()
    links.sort()
    files, links = _limit(files, links, problems, truncated)
    return Inventory(root, tuple(files), "walk", not problems, "; ".join(problems), git=False,
                     links=tuple(links), problems=tuple(problems),
                     excluded=tuple(sorted(excluded.items())))


def inventory(root: Path) -> Inventory:
    """Files that make up the project state: deterministic, bounded, explicit."""
    root = root.resolve()
    if is_git_repository(root):
        built = _git_inventory(root)
        if built is not None:
            return built
        return _walk_inventory(root, ["Git could not list this repository; the directory was "
                                      "walked instead, which is not the Git file set"])
    return _walk_inventory(root, [])


# -------------------------------------------------------------------- snapshot
@dataclass
class Snapshot:
    """Content identity of an inventory, with per-file hashes for bound reads."""

    inventory: Inventory
    digest: str
    complete: bool
    hashes: dict            # path -> (sha256, size)
    stats: dict             # path -> (mtime_ns, size): detects rewrites during verify
    problems: list

    def summary(self) -> dict:
        return {"algorithm": DIGEST_ALGORITHM, "digest": self.digest,
                "files": len(self.inventory.files), "links": len(self.inventory.links),
                "complete": self.complete, "source": self.inventory.source,
                "problems": self.problems[:10]}


def snapshot(inv: Inventory) -> Snapshot:
    """SHA-256 over (path, content hash) of every inventory entry, in order."""
    digest = hashlib.sha256()
    total = 0
    complete = inv.complete
    problems = list(inv.problems)
    hashes: dict = {}
    stats: dict = {}
    entries = sorted([(p, False) for p in inv.files] + [(p, True) for p in inv.links])
    for relative, is_link in entries:
        path = inv.root / relative
        if is_link:
            try:
                target = os.readlink(path)
            except OSError:
                target, complete = "\0unreadable", False
                problems.append(f"{relative}: link target unreadable")
            token = "link:" + hashlib.sha256(os.fsencode(target)).hexdigest()
        else:
            file_hash = hashlib.sha256()
            size = 0
            try:
                with _open_nofollow(path) as handle:
                    while block := handle.read(1 << 20):
                        size += len(block)
                        total += len(block)
                        if total > MAX_DIGEST_BYTES:
                            break
                        file_hash.update(block)
                    info = os.fstat(handle.fileno())
                # The executable bit is content on POSIX (Git records it, and a
                # project command's result can depend on it).
                executable = os.name == "posix" and bool(info.st_mode & 0o111)
                stats[relative] = (info.st_mtime_ns, info.st_size, executable)
                hashes[relative] = (file_hash.hexdigest(), size)
                token = file_hash.hexdigest() + (":x" if executable else "")
            except OSError:
                complete = False
                problems.append(f"{relative}: unreadable")
                token = "unreadable"
            if total > MAX_DIGEST_BYTES:
                complete = False
                problems.append(f"project content exceeds {MAX_DIGEST_BYTES} bytes")
                break
        digest.update(relative.encode("utf-8", "surrogateescape") + b"\0"
                      + token.encode("ascii") + b"\n")
    return Snapshot(inv, digest.hexdigest(), complete, hashes, stats, problems)


def state_digest(inv: Inventory) -> dict:
    return snapshot(inv).summary()


# --------------------------------------------------------------------- context
@dataclass
class Context:
    """What one builtin validator sees.

    With a ``snapshot``, every byte a validator reads is checked against the
    hash the snapshot recorded for that file: a validator never certifies
    content other than the content the evidence is bound to. A mismatch is
    recorded in ``observations`` and makes the verification indeterminate.
    """

    root: Path
    inventory: Inventory
    params: dict = field(default_factory=dict)
    commands: list = field(default_factory=list)
    snapshot: Snapshot | None = None
    observations: list | None = None
    _cache: dict = field(default_factory=dict)
    _problems: dict = field(default_factory=dict)
    _cached_bytes: int = 0

    def problem(self, relative: str) -> str | None:
        """Why the last read of ``relative`` yielded no content, if it did not."""
        return self._problems.get(relative)

    def _bound(self, relative: str, sha: str | None, size: int) -> bool:
        if self.snapshot is None:
            return True
        expected = self.snapshot.hashes.get(relative)
        if sha is None:  # oversized read: only a lower bound of the size is known
            ok = expected is not None and expected[1] >= size
        else:
            ok = expected == (sha, size)
        if not ok:
            self._problems[relative] = "changed while verifying"
            if self.observations is not None:
                self.observations.append(relative)
        return ok

    def data(self, relative: str, max_bytes: int = DEFAULT_MAX_FILE_BYTES) -> bytes | None:
        """Exact bytes bound to the snapshot, or None (oversized, unreadable, changed)."""
        path = self.root / relative
        try:
            if is_link_or_reparse(path) or not _inside(path, self.root):
                raise OSError("link")
            with _open_nofollow(path) as handle:
                raw = handle.read(max_bytes + 1)
        except OSError:
            self._problems[relative] = "unreadable"
            return None
        if len(raw) > max_bytes:
            if self._bound(relative, None, len(raw)):
                self._problems[relative] = f"larger than {max_bytes} bytes"
            return None
        return raw if self._bound(relative, hashlib.sha256(raw).hexdigest(), len(raw)) else None

    def text(self, relative: str, max_bytes: int = DEFAULT_MAX_FILE_BYTES) -> str | None:
        """Decoded text, or None for binary, oversized, unreadable or changed files."""
        key = (relative, max_bytes)
        if key in self._cache:
            return self._cache[key]
        value = None
        path = self.root / relative
        try:
            if is_link_or_reparse(path) or not _inside(path, self.root):
                raise OSError("link")
            with _open_nofollow(path) as handle:
                raw = handle.read(max_bytes + 1)
            if len(raw) > max_bytes:
                if self._bound(relative, None, len(raw)):
                    self._problems[relative] = f"larger than {max_bytes} bytes"
            elif self._bound(relative, hashlib.sha256(raw).hexdigest(), len(raw)):
                if b"\0" in raw[:BINARY_PROBE]:
                    self._problems[relative] = "binary"
                else:
                    value = raw.decode("utf-8", "replace")
        except OSError:
            self._problems[relative] = "unreadable"
        size = len(value) if value else 0
        if self._cached_bytes + size <= MAX_TEXT_CACHE_BYTES:
            self._cache[key] = value
            self._cached_bytes += size
        return value

    def lines(self, relative: str):
        """Every line of a text file, streamed with bounded memory.

        Binary files (NUL in the first 8 KiB) yield nothing and are marked
        ``binary``. A line longer than 1 MiB is yielded in overlapping windows
        under the same number. The whole file is hashed and bound to the
        snapshot; check ``problem()`` after iterating.
        """
        self._problems.pop(relative, None)
        path = self.root / relative
        file_hash = hashlib.sha256()
        size = 0
        try:
            if is_link_or_reparse(path) or not _inside(path, self.root):
                raise OSError("link")
            with _open_nofollow(path) as handle:
                first = handle.read(BINARY_PROBE)
                binary = b"\0" in first
                pending = first
                number = 1
                chunk = first
                while True:
                    file_hash.update(chunk)
                    size += len(chunk)
                    if not binary:
                        parts = pending.split(b"\n")
                        pending = parts.pop()
                        for part in parts:
                            yield number, part.rstrip(b"\r").decode("utf-8", "replace")
                            number += 1
                        if len(pending) > MAX_LINE_BYTES:
                            yield number, pending.decode("utf-8", "replace")
                            pending = pending[-1024:]
                    chunk = handle.read(1 << 20)
                    if not chunk:
                        break
                    if not binary:
                        pending += chunk
                if not binary and pending:
                    yield number, pending.rstrip(b"\r").decode("utf-8", "replace")
        except OSError:
            self._problems[relative] = "unreadable"
            return
        if self._bound(relative, file_hash.hexdigest(), size) and binary:
            self._problems[relative] = "binary"

    def committed(self, relative: str) -> bool:
        """The file's current bytes are its committed HEAD version (reviewable)."""
        if not self.inventory.git:
            return False
        path = self.root / relative
        try:
            raw = _read_limited(path, 16 * 1024 * 1024)
        except OSError:
            return False
        if raw is None or not self._bound(relative, hashlib.sha256(raw).hexdigest(), len(raw)):
            return False
        heads = committed_blobs(self.root, [relative], self.inventory.head)
        return bool(heads) and matches_commit(raw, heads.get(relative))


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


def _unreadable(problem: str | None) -> bool:
    return problem is not None and problem not in ("binary",) and not problem.startswith("larger")


def check_secrets(ctx: Context) -> Result:
    """Stream every non-binary file completely (no size cut-off).

    Binary files are skipped by declared policy and counted. Unreadable or
    changed files make the result ``error``: coverage of a locked check is
    never silently reduced. A ``syncode: allow-secret`` marker is honoured only
    in committed content (the file's bytes equal HEAD), so a suppression is
    attributable to a reviewed commit; elsewhere it is reported as a finding.
    """
    findings, suppressed, errors = [], [], []
    scanned = binary = 0
    for relative in ctx.inventory.files:
        local, marked, seen = [], [], set()
        for number, line in ctx.lines(relative):
            if number in seen:
                continue
            for name, pattern in SECRET_PATTERNS:
                if pattern.search(line):
                    seen.add(number)
                    (marked if ALLOW_SECRET in line else local).append(f"{relative}:{number}: {name}")
                    break
        problem = ctx.problem(relative)
        if problem == "binary":
            binary += 1
            continue
        if problem:
            errors.append(f"{relative}: {problem}")
            continue
        scanned += 1
        # Location and pattern only: never the matched value.
        findings += local
        if marked:
            if ctx.committed(relative):
                suppressed += [f"{m} (suppressed in committed content)" for m in marked]
            else:
                findings += [f"{m} (suppression not honoured: file differs from HEAD)"
                             for m in marked]
    note = f"; {len(suppressed)} suppressed with '{ALLOW_SECRET}' in committed files" if suppressed else ""
    note += f"; {binary} binary file(s) skipped by policy" if binary else ""
    if findings:
        return Result("failed", f"{len(findings)} credential pattern(s) found{note}",
                      findings + errors + suppressed)
    if errors:
        return Result("error", f"{len(errors)} file(s) could not be scanned{note}",
                      errors + suppressed)
    return Result("passed", f"no credential patterns in {scanned} text file(s){note}", suppressed)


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
    findings, errors = [], []
    for relative in ctx.inventory.files:
        hit = None
        for number, line in ctx.lines(relative):
            if hit is None and CONFLICT.match(line):
                hit = number
        problem = ctx.problem(relative)
        if problem and problem != "binary":
            errors.append(f"{relative}: {problem}")
        elif hit is not None:
            findings.append(f"{relative}:{hit}")
    if findings:
        return Result("failed", f"conflict markers in {len(findings)} file(s)", findings + errors)
    if errors:
        return Result("error", f"{len(errors)} file(s) could not be read", errors)
    return Result("passed", "no conflict markers")


def check_git_repository(ctx: Context) -> Result:
    if ctx.inventory.git:
        return Result("passed", "Git repository (inventory listed by Git)")
    if is_git_repository(ctx.root):
        return Result("error", "a .git marker exists but Git could not list the repository",
                      list(ctx.inventory.problems))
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
    # Point at the project's own test entry points (names only: nothing is
    # read or run), so the missing declaration is actionable.
    hints = [name for name in ("package.json", "pyproject.toml", "Cargo.toml", "go.mod", "pom.xml")
             if ctx.inventory.has(name)]
    if any(f.startswith(("tests/", "test/")) or f.rsplit("/", 1)[-1].startswith("test_")
           for f in ctx.inventory.files):
        hints.append("test files")
    return Result("failed", "no test command declared in .syncode/harness.json "
                            "(commands[].kind = \"test\"); no tests were run",
                  ["test entry points found: " + ", ".join(hints)] if hints else [])


def check_python_syntax(ctx: Context) -> Result:
    limit = int(ctx.params.get("maxFiles", 5000))
    files = [f for f in ctx.inventory.files if f.endswith(".py")]
    if not files:
        return Result("skipped", "no Python files")
    if len(files) > limit:
        return Result("error", f"{len(files)} Python files exceed maxFiles={limit}")
    errors, unread = [], []
    for relative in files:
        source = ctx.data(relative)
        if source is None:
            problem = ctx.problem(relative) or "unreadable"
            (unread if _unreadable(problem) else errors).append(f"{relative}: {problem}")
            continue
        try:
            # The exact bytes, as CPython reads a module: PEP 263 coding cookies,
            # a UTF-8 BOM and invalid encodings are judged by the compiler, not by
            # a lenient decode. compile() never executes the module.
            compile(source, relative, "exec", dont_inherit=True)
        except SyntaxError as error:
            errors.append(f"{relative}:{error.lineno}: {error.msg}")
        except ValueError as error:  # e.g. NUL bytes
            errors.append(f"{relative}: {error}")
    version = ".".join(map(str, sys.version_info[:2]))
    if errors:
        return Result("failed", f"{len(errors)} of {len(files)} Python file(s) do not compile "
                                f"(Python {version})", errors + unread)
    if unread:
        return Result("error", f"{len(unread)} Python file(s) could not be read", unread)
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
    except (ValueError, RecursionError) as error:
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
    """Advisory heuristic: an ``<html>`` start tag without a ``lang`` attribute."""
    pages = [f for f in ctx.inventory.files if f.lower().endswith((".html", ".htm"))]
    if not pages:
        return Result("skipped", "no HTML documents")
    missing, unread = [], []
    for relative in pages:
        text = ctx.text(relative)
        if text is None:
            unread.append(f"{relative}: {ctx.problem(relative) or 'unreadable'}")
            continue
        if re.search(r"<html\b", text, re.I) and not HTML_LANG.search(text):
            missing.append(f"{relative}: <html> without lang")
    if missing:
        return Result("failed", f"{len(missing)} HTML document(s) without lang", missing + unread)
    if unread:
        return Result("error", f"{len(unread)} HTML document(s) could not be read", unread)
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
# Output and process contract (docs/HARNESS_GUIDE.md, "Comandos"):
# * output is drained while the command runs and only the last
#   MAX_RETAINED_BYTES are kept in memory (no temporary file, no unbounded
#   growth); secrets are masked over that window BEFORE the final cut to
#   MAX_OUTPUT_CHARS, and truncation is stated with the byte count;
# * Windows: the command is created suspended and assigned to a Job Object
#   before it runs, so every descendant is in the job; POSIX: the command
#   leads a new process group (a descendant that starts its own session
#   escapes it, documented);
# * after the command exits or times out, remaining descendants are stopped
#   and their termination is confirmed within CLEANUP_TIMEOUT seconds; an
#   unconfirmed cleanup is an explicit ``error``.
MAX_RETAINED_BYTES = 64 * 1024
CLEANUP_TIMEOUT = 10


def redact(text: str) -> str:
    """Mask high-confidence secrets (same patterns as security.secrets).

    Scope: the patterns of SECRET_PATTERNS only; other credentials, values in
    other formats or printed environment variables are not recognised.
    """
    for name, pattern in SECRET_PATTERNS:
        text = pattern.sub(f"[redacted {name}]", text)
    return text


def _pipe_ready(fd: int, wait: float) -> bool:
    """True when a read on ``fd`` will not block (data, end of file or error)."""
    if os.name == "nt":
        import msvcrt
        available = ctypes.c_ulong(0)
        if not _k32.PeekNamedPipe(msvcrt.get_osfhandle(fd), None, 0, None,
                                  ctypes.byref(available), None):
            return True  # broken pipe (writers gone) or error: the read returns at once
        if available.value:
            return True
        time.sleep(wait)
        return False
    import select
    return bool(select.select([fd], [], [], wait)[0])


class _Drain(threading.Thread):
    """Read a pipe to EOF keeping only a bounded tail in memory.

    Reads the raw descriptor only when a read cannot block, so ``cancel()``
    ends the thread within one poll interval even while a process outside the
    supervised tree keeps the pipe open (never a blocking read, never a close
    racing a reader).
    """

    POLL = 0.05

    def __init__(self, stream):
        super().__init__(daemon=True)
        self.stream = stream
        self.fd = stream.fileno()
        self.tail = bytearray()
        self.total = 0
        self.eof = False
        self._cancel = threading.Event()
        self._lock = threading.Lock()

    def run(self):
        try:
            while not self._cancel.is_set():
                if not _pipe_ready(self.fd, self.POLL):
                    continue
                chunk = os.read(self.fd, 1 << 16)
                if not chunk:
                    self.eof = True
                    break
                with self._lock:
                    self.total += len(chunk)
                    self.tail += chunk
                    if len(self.tail) > MAX_RETAINED_BYTES:
                        del self.tail[:-MAX_RETAINED_BYTES]
        except (OSError, ValueError):
            self.eof = True  # broken pipe: every writer is gone

    def cancel(self, wait: float = 2.0) -> None:
        self._cancel.set()
        self.join(wait)

    def text(self) -> str:
        with self._lock:
            retained, total = bytes(self.tail), self.total
        text = retained.decode("utf-8", "replace").replace("\r\n", "\n")
        text = "".join(ch if ch in "\n\t" or ch.isprintable() else "?" for ch in text)
        text = redact(text)  # mask over the whole retained window, then cut
        if total > len(retained) or len(text) > MAX_OUTPUT_CHARS:
            body = text[-(MAX_OUTPUT_CHARS - 100):]
            text = (f"[output truncated: {total} bytes produced; last {len(body)} "
                    "characters kept]\n") + body
        return text


if os.name == "nt":
    import ctypes
    from ctypes import wintypes

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _k32.CreateJobObjectW.restype = wintypes.HANDLE
    _k32.CreateJobObjectW.argtypes = (wintypes.LPVOID, wintypes.LPCWSTR)
    _k32.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID,
                                             wintypes.DWORD)
    _k32.QueryInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID,
                                               wintypes.DWORD, wintypes.LPVOID)
    _k32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    _k32.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
    _k32.CloseHandle.argtypes = (wintypes.HANDLE,)
    _k32.PeekNamedPipe.argtypes = (wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD,
                                   wintypes.LPVOID, ctypes.POINTER(ctypes.c_ulong), wintypes.LPVOID)
    _k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    _k32.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
    _k32.OpenThread.restype = wintypes.HANDLE
    _k32.OpenThread.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    _k32.ResumeThread.argtypes = (wintypes.HANDLE,)
    _k32.ResumeThread.restype = wintypes.DWORD

    class _IoCounters(ctypes.Structure):
        _fields_ = [(n, ctypes.c_ulonglong) for n in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

    class _BasicLimit(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64),
                    ("PerJobUserTimeLimit", ctypes.c_int64), ("LimitFlags", wintypes.DWORD),
                    ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t),
                    ("ActiveProcessLimit", wintypes.DWORD), ("Affinity", ctypes.c_size_t),
                    ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]

    class _ExtendedLimit(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", _BasicLimit), ("IoInfo", _IoCounters),
                    ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t)]

    class _Accounting(ctypes.Structure):
        _fields_ = [("TotalUserTime", ctypes.c_int64), ("TotalKernelTime", ctypes.c_int64),
                    ("ThisPeriodTotalUserTime", ctypes.c_int64),
                    ("ThisPeriodTotalKernelTime", ctypes.c_int64),
                    ("TotalPageFaultCount", wintypes.DWORD), ("TotalProcesses", wintypes.DWORD),
                    ("ActiveProcesses", wintypes.DWORD),
                    ("TotalTerminatedProcesses", wintypes.DWORD)]

    class _ThreadEntry(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                    ("th32ThreadID", wintypes.DWORD), ("th32OwnerProcessID", wintypes.DWORD),
                    ("tpBasePri", ctypes.c_long), ("tpDeltaPri", ctypes.c_long),
                    ("dwFlags", wintypes.DWORD)]

    _k32.Thread32First.argtypes = (wintypes.HANDLE, ctypes.POINTER(_ThreadEntry))
    _k32.Thread32Next.argtypes = (wintypes.HANDLE, ctypes.POINTER(_ThreadEntry))
    _INVALID = wintypes.HANDLE(-1).value


class _Supervisor:
    """Contain a command's process tree and confirm that it is gone."""

    CREATE_SUSPENDED = 0x00000004

    def __init__(self):
        self.job = None

    def popen_kwargs(self) -> dict:
        if os.name == "nt":
            return {"creationflags": self.CREATE_SUSPENDED}
        return {"start_new_session": True}

    def attach(self, process: subprocess.Popen) -> None:
        """Windows: job assignment before the first instruction runs."""
        self.process = process
        if os.name != "nt":
            return
        job = _k32.CreateJobObjectW(None, None)
        if not job:
            raise OSError(ctypes.get_last_error(), "CreateJobObject failed")
        self.job = job
        info = _ExtendedLimit()
        info.BasicLimitInformation.LimitFlags = 0x2000  # KILL_ON_JOB_CLOSE
        if not _k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
            raise OSError(ctypes.get_last_error(), "SetInformationJobObject failed")
        if not _k32.AssignProcessToJobObject(job, int(process._handle)):
            raise OSError(ctypes.get_last_error(), "AssignProcessToJobObject failed")
        resumed = 0
        snap = _k32.CreateToolhelp32Snapshot(0x4, 0)  # TH32CS_SNAPTHREAD
        if snap == _INVALID:
            raise OSError(ctypes.get_last_error(), "CreateToolhelp32Snapshot failed")
        try:
            entry = _ThreadEntry()
            entry.dwSize = ctypes.sizeof(entry)
            more = _k32.Thread32First(snap, ctypes.byref(entry))
            while more:
                if entry.th32OwnerProcessID == process.pid:
                    thread = _k32.OpenThread(0x0002, False, entry.th32ThreadID)  # SUSPEND_RESUME
                    if thread:
                        if _k32.ResumeThread(thread) != 0xFFFFFFFF:
                            resumed += 1
                        _k32.CloseHandle(thread)
                more = _k32.Thread32Next(snap, ctypes.byref(entry))
        finally:
            _k32.CloseHandle(snap)
        if not resumed:
            raise OSError(0, "could not resume the contained command")

    def alive(self) -> int:
        """Processes of the tree still running (the reaped leader excluded on POSIX)."""
        if os.name == "nt":
            info = _Accounting()
            if not _k32.QueryInformationJobObject(self.job, 1, ctypes.byref(info),
                                                  ctypes.sizeof(info), None):
                return -1
            return int(info.ActiveProcesses)
        pgid = self.process.pid
        if sys.platform.startswith("linux") and os.path.isdir("/proc"):
            count = 0
            for entry in os.listdir("/proc"):
                if not entry.isdigit():
                    continue
                try:
                    with open(f"/proc/{entry}/stat", "rb") as handle:
                        fields = handle.read().rsplit(b")", 1)[1].split()
                except OSError:
                    continue
                if int(fields[2]) == pgid and fields[0] != b"Z":
                    count += 1
            return count
        try:
            os.killpg(pgid, 0)
            return 1
        except ProcessLookupError:
            return 0
        except PermissionError:
            return 1

    def terminate(self) -> None:
        if os.name == "nt":
            if self.job:
                _k32.TerminateJobObject(self.job, 1)
            return
        try:
            os.killpg(self.process.pid, 9)
        except OSError:
            pass

    def settle(self) -> int:
        """Stop what is left and wait until nothing runs; return how many lingered."""
        lingering = self.alive()
        if lingering:
            self.terminate()
        deadline = time.monotonic() + CLEANUP_TIMEOUT
        while self.alive() != 0 and time.monotonic() < deadline:
            time.sleep(0.05)
        return lingering

    def close(self) -> None:
        if os.name == "nt" and self.job:
            _k32.CloseHandle(self.job)  # KILL_ON_JOB_CLOSE: nothing survives the handle
            self.job = None


def run_command(root: Path, command: dict, executable: str | None = None) -> Result:
    """Run one approved project command: no shell, literal argv, bounded, supervised.

    ``executable`` is the path resolved when the commands were approved and
    bound (verify passes it); it is never resolved again, so a PATH change in
    between cannot launch a different program. Without it, it is resolved here.
    """
    argv = list(command["run"])
    if executable is not None:
        if not os.path.isfile(executable):
            return Result("error", f"the approved executable is no longer available: {executable}")
    else:
        executable = resolve_executable(argv[0], root)
    if executable is None:
        return Result("error", f"executable not found outside the project: {argv[0]} "
                               "(bare names are searched only in absolute PATH entries "
                               "outside the project; declare a relative path explicitly)")
    if os.name == "nt" and executable.lower().endswith((".bat", ".cmd")):
        # Batch files reparse their arguments through cmd.exe; refuse implicit use.
        return Result("unsupported", f"{argv[0]} resolves to a batch file; declare the "
                                     "interpreter explicitly, e.g. [\"cmd\", \"/c\", ...]")
    supervisor = _Supervisor()
    started = time.monotonic()
    try:
        process = subprocess.Popen([executable, *argv[1:]], cwd=root, shell=False,
                                   stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, **supervisor.popen_kwargs())
    except OSError as error:
        return Result("error", f"could not start: {error.strerror or type(error).__name__}")
    try:
        supervisor.attach(process)
    except OSError as error:
        process.kill()
        process.wait()
        process.stdout.close()
        supervisor.close()
        return Result("error", "could not contain the command's process tree before it ran "
                               f"({error.strerror or error}); it was stopped unrun")
    drain = _Drain(process.stdout)
    drain.start()
    timed_out = False
    try:
        try:
            returncode = process.wait(timeout=command["timeout"])
        except subprocess.TimeoutExpired:
            timed_out = True
            supervisor.terminate()
            try:
                returncode = process.wait(timeout=CLEANUP_TIMEOUT)
            except subprocess.TimeoutExpired:
                returncode = None
        elapsed = round(time.monotonic() - started, 2)
        lingering = supervisor.settle()
        remaining = supervisor.alive()
        drain.join(CLEANUP_TIMEOUT)
    finally:
        supervisor.close()
    if drain.is_alive():  # a pipe holder outside the supervised tree
        remaining = remaining or 1
        drain.cancel()   # ends within one poll interval: no blocking read to wait for
    if not drain.is_alive():
        try:
            process.stdout.close()
        except OSError:
            pass
    text = drain.text()
    details = [text] if text else []
    if remaining != 0 or returncode is None:
        return Result("error", "could not confirm that the command's processes stopped "
                               f"(cleanup did not finish within {CLEANUP_TIMEOUT} s)", details)
    note = f"; {lingering} lingering process(es) stopped after it exited" if lingering and not timed_out else ""
    if timed_out:
        return Result("error", f"timed out after {command['timeout']} s; its process tree "
                               "was stopped", details)
    if returncode == 0:
        return Result("passed", f"exit 0 in {elapsed} s{note}", details)
    return Result("failed", f"exit {returncode} in {elapsed} s{note}", details)
