"""Read immutable Git revisions without executing repository code."""
import os
import re
import subprocess
from pathlib import Path
from dataclasses import dataclass

@dataclass(frozen=True)
class Change:
    path: str
    patch: str
    added_lines: frozenset[int]
    reviewable: bool
    skip_reason: str | None = None
    deleted_lines: frozenset[int] = frozenset()

def git(repo: Path, *args: str) -> bytes:
    env = dict(os.environ, GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0")
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "core.quotePath=true", *args], check=True,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60, env=env,
    ).stdout

def revision(repo: Path, ref: str) -> str:
    return git(repo, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}").decode().strip()

def changed_lines(patch: str) -> tuple[frozenset[int], frozenset[int]]:
    added, deleted = set(), set()
    old = new = old_remaining = new_remaining = 0
    for line in patch.split("\n"):
        match = re.match(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", line)
        if match:
            old, new = int(match[1]), int(match[3])
            old_remaining, new_remaining = int(match[2] or 1), int(match[4] or 1)
        elif line.startswith("+") and new_remaining:
            added.add(new)
            new += 1
            new_remaining -= 1
        elif line.startswith("-") and old_remaining:
            deleted.add(old)
            old += 1
            old_remaining -= 1
        elif line.startswith(" ") and old_remaining and new_remaining:
            old += 1
            new += 1
            old_remaining -= 1
            new_remaining -= 1
    return frozenset(added), frozenset(deleted)

def added_lines(patch: str) -> frozenset[int]:
    return changed_lines(patch)[0]

def changes(repo: Path, base: str, head: str) -> list[Change]:
    # Resolve caller inputs too, so no option-like ref can reach git diff.
    base, head = revision(repo, base), revision(repo, head)
    opts = ("--no-renames", "--no-ext-diff", "--no-textconv", "--no-color", "--ignore-submodules=none")
    paths = git(repo, "diff", *opts, "--no-relative", "--name-only", "-z", base, head, "--")
    result = []
    for raw in paths.split(b"\0"):
        if not raw:
            continue
        path = os.fsdecode(raw)
        try:
            raw.decode("utf-8")
            patch = git(repo, "--literal-pathspecs", "diff", *opts, "--no-relative",
                        "--src-prefix=a/", "--dst-prefix=b/", "--output-indicator-new=+",
                        "--output-indicator-old=-", "--output-indicator-context= ",
                        "--submodule=short", "--unified=3", base, head, "--", path).decode("utf-8")
        except UnicodeError:
            result.append(Change(path, "", frozenset(), False, "non_utf8"))
            continue
        if re.search(r"^(?:index .* 160000|(?:new file|deleted file|old|new) mode 160000)$", patch, re.MULTILINE):
            result.append(Change(path, patch, frozenset(), False, "submodule"))
            continue
        added, deleted = changed_lines(patch)
        reason = None if added or deleted else ("binary" if "Binary files " in patch or "GIT binary patch" in patch else "metadata_only")
        result.append(Change(path, patch, added, bool(added or deleted), reason, deleted))
    return result
