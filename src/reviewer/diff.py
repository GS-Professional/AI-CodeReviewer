"""Read immutable Git revisions without executing repository code."""
import os
import re
import subprocess
import threading
import signal
import time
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

class GitOutputLimit(RuntimeError):
    """Git stdout or review workload exceeded a configured limit."""

def git(repo: Path, *args: str, max_bytes: int = 1_048_576, timeout: float = 60) -> bytes:
    if max_bytes < 1 or timeout <= 0:
        raise ValueError("Invalid Git limits")
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0", GIT_NO_REPLACE_OBJECTS="1")
    cmd = ["git", "-C", str(repo), "-c", "core.quotePath=true", *args]
    deadline = time.monotonic() + timeout
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            env=env, start_new_session=(os.name == "posix"))
    data, errors = [], []
    def read():
        try:
            data.append(proc.stdout.read(max_bytes + 1))
        except Exception as exc:
            errors.append(exc)
    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    def stop():
        try:
            if os.name == "posix":
                os.killpg(proc.pid, signal.SIGKILL)
            elif proc.poll() is None:
                proc.kill()
        except ProcessLookupError:
            pass
        proc.wait(timeout=5)
    try:
        reader.join(max(0, deadline - time.monotonic()))
        if reader.is_alive():
            stop()
            raise subprocess.TimeoutExpired(cmd, timeout)
        if errors:
            stop()
            raise errors[0]
        if len(data[0]) > max_bytes:
            stop()
            raise GitOutputLimit("Git stdout budget exceeded")
        code = proc.wait(timeout=max(0, deadline - time.monotonic()))
        if code:
            raise subprocess.CalledProcessError(code, cmd)
        return data[0]
    finally:
        if proc.poll() is None:
            stop()
        reader.join(1)
        if not reader.is_alive():
            proc.stdout.close()

def revision(repo: Path, ref: str) -> str:
    return git(repo, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}").decode().strip()

def iter_changed_lines(patch: str):
    """Yield the side, absolute number and source text for each changed line."""
    old = new = old_remaining = new_remaining = 0
    for line in patch.split("\n"):
        match = re.match(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", line)
        if match:
            old, new = int(match[1]), int(match[3])
            old_remaining, new_remaining = int(match[2] or 1), int(match[4] or 1)
        elif line.startswith("+") and new_remaining:
            yield "RIGHT", new, line[1:].removesuffix("\r")
            new += 1
            new_remaining -= 1
        elif line.startswith("-") and old_remaining:
            yield "LEFT", old, line[1:].removesuffix("\r")
            old += 1
            old_remaining -= 1
        elif line.startswith(" ") and old_remaining and new_remaining:
            old += 1
            new += 1
            old_remaining -= 1
            new_remaining -= 1


def changed_lines(patch: str) -> tuple[frozenset[int], frozenset[int]]:
    added, deleted = set(), set()
    for side, line, _ in iter_changed_lines(patch):
        (added if side == "RIGHT" else deleted).add(line)
    return frozenset(added), frozenset(deleted)

def added_lines(patch: str) -> frozenset[int]:
    return changed_lines(patch)[0]

def changes(repo: Path, base: str, head: str, *, max_files: int = 2000,
            max_patch_bytes: int = 1_048_576, max_total_bytes: int = 16_777_216) -> list[Change]:
    if min(max_files, max_patch_bytes, max_total_bytes) < 1:
        raise ValueError("Invalid ingestion limits")
    # Resolve caller inputs too, so no option-like ref can reach git diff.
    base, head = revision(repo, base), revision(repo, head)
    opts = ("--no-renames", "--no-ext-diff", "--no-textconv", "--no-color", "--ignore-submodules=none")
    paths = git(repo, "diff", *opts, "--no-relative", "--name-only", "-z", base, head, "--")
    entries = paths.rstrip(b"\0").split(b"\0") if paths else []
    if len(entries) > max_files:
        raise GitOutputLimit("Changed-file count exceeds limit; review not started")
    result = []
    total = 0
    for raw in entries:
        if not raw:
            continue
        path = os.fsdecode(raw)
        if total >= max_total_bytes:
            result.append(Change(path, "", frozenset(), False, "ingestion_total_budget"))
            continue
        try:
            raw.decode("utf-8")
            patch = git(repo, "--literal-pathspecs", "diff", *opts, "--no-relative",
                        "--src-prefix=a/", "--dst-prefix=b/", "--output-indicator-new=+",
                        "--output-indicator-old=-", "--output-indicator-context= ",
                        "--submodule=short", "--unified=3", base, head, "--", path,
                        max_bytes=min(max_patch_bytes, max_total_bytes-total))
            total += len(patch)
            patch = patch.decode("utf-8")
        except GitOutputLimit:
            result.append(Change(path, "", frozenset(), False, "ingestion_patch_budget"))
            continue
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
