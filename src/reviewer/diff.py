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

def git(repo: Path, *args: str) -> bytes:
    env = dict(os.environ, GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0")
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "core.quotePath=true", *args], check=True,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60, env=env,
    ).stdout

def revision(repo: Path, ref: str) -> str:
    return git(repo, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}").decode().strip()

def added_lines(patch: str) -> frozenset[int]:
    result = set()
    current = remaining = 0
    for line in patch.split("\n"):
        match = re.match(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", line)
        if match:
            current = int(match.group(1))
            remaining = int(match.group(2) or 1)
        elif remaining and line.startswith(("+", " ")):
            if line.startswith("+"):
                result.add(current)
            current += 1
            remaining -= 1
    return frozenset(result)

def changes(repo: Path, base: str, head: str) -> list[Change]:
    # Resolve caller inputs too, so no option-like ref can reach git diff.
    base, head = revision(repo, base), revision(repo, head)
    opts = ("--no-renames", "--no-ext-diff", "--no-textconv", "--no-color", "--ignore-submodules=none")
    paths = git(repo, "diff", *opts, "--name-only", "-z", base, head, "--")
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
                        "--unified=3", base, head, "--", path).decode("utf-8")
        except UnicodeError:
            result.append(Change(path, "", frozenset(), False, "non_utf8"))
            continue
        lines = added_lines(patch)
        reason = None if lines else ("binary" if "Binary files " in patch or "GIT binary patch" in patch else "no_added_lines")
        result.append(Change(path, patch, lines, bool(lines), reason))
    return result
