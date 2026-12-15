## Harness verification

SYNCODE command on this machine: `{{SYNCODE}}`.

- `{{SYNCODE}} verify --project .` runs the harness validators that apply to the repository and records evidence bound to the current files; `{{SYNCODE}} gate --project .` reports whether that evidence is still accepted.
- Before declaring a substantive change complete, run verify and report its acceptance (`accepted`, `rejected` or `incomplete`) with the failing, blocked or unrun checks. Never present skipped, blocked or unrun checks as passing.
- Approving project commands (`trust --approve`), editing `.syncode/evidence/` and changing SYNCODE state in the home directory are the user's decisions: never do them yourself.
