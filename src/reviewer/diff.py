"""Read immutable Git revisions without executing repository code."""
import subprocess
from pathlib import Path
from dataclasses import dataclass
import re

@dataclass(frozen=True)
class Change:
    path: str
    patch: str
    added_lines: frozenset[int]
    reviewable: bool

def git(repo: Path, *args: str) -> bytes:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60,
    ).stdout

def revision(repo: Path, ref: str) -> str:
    return git(repo, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}").decode().strip()

def added_lines(patch: str) -> frozenset[int]:
    result = set()
    current = None
    for line in patch.splitlines():
        match = re.match(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@", line)
        if match:
            current = int(match.group(1))
        elif current is not None:
            if line.startswith("+"):
                result.add(current)
                current += 1
            elif line.startswith(" "):
                current += 1
    return frozenset(result)

def changes(repo: Path, base: str, head: str) -> list[Change]:
    paths = git(repo, "diff", "--no-renames", "--name-only", "-z", base, head, "--")
    result = []
    for raw in paths.split(b"\0"):
        if not raw:
            continue
        path = raw.decode("utf-8", errors="strict")
        patch = git(repo, "--literal-pathspecs", "diff", "--no-renames", "--no-ext-diff",
                    "--no-textconv", "--no-color", base, head, "--", path).decode("utf-8", errors="strict")
        lines = added_lines(patch)
        result.append(Change(path, patch, lines, bool(lines)))
    return result
