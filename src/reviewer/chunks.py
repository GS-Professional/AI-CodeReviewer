"""Split retained unified diffs into bounded, independently anchored review units."""
import re

from .diff import Change, changed_lines

_HUNKS = re.compile(r"(?m)(?=^@@ -\d)")
_HEADER = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
MAX_CHUNKS = 64


class ChunkLimit(ValueError):
    """A file cannot fit without dropping changes."""


def oversized_hunk(change: Change, limit: int) -> bool:
    """Only a hunk that needs subdivision benefits from reading an AST."""
    if len(change.patch) <= limit:
        return False
    return any(len(h) > limit for h in _HUNKS.split(change.patch)[1:])


def _split_hunk(hunk: str, limit: int, boundaries: dict):
    """Split between physical lines, preserving Git's zero-length range convention."""
    header, _, body = hunk.partition("\n")
    match = _HEADER.match(header)
    if not match:
        raise ValueError("Invalid hunk header")
    old, removed, new, added = match.groups()
    left = int(old) + (removed == "0")
    right = int(new) + (added == "0")
    # Attach Git's no-newline marker to the line it annotates.
    lines = re.split(r"\n(?!\\ )", body.removesuffix("\n"))
    old_ranks = boundaries.get("LEFT", {})
    new_ranks = boundaries.get("RIGHT", {})
    index = 0
    while index < len(lines):
        start = index
        size = before = after = 0
        preferred = None
        while index < len(lines):
            line = lines[index]
            if not line.startswith(("+", "-", " ")):
                raise ValueError("Invalid hunk body")
            # Remember the latest cut of highest priority, but only use it if
            # the rest of the hunk will not fit. Keep '-' and '+' together
            # where possible and never produce an empty fragment.
            if boundaries and index > start and not (lines[index - 1][0] == "-" and line[0] == "+"):
                rank = max(old_ranks.get(left + before, 0) if line[0] != "+" else 0,
                           new_ranks.get(right + after, 0) if line[0] != "-" else 0)
                if rank and (preferred is None or rank >= preferred[0]):
                    preferred = (rank, index, before, after, header)
            a = before + (line[0] != "+")
            b = after + (line[0] != "-")
            candidate = f"@@ -{left - (a == 0)},{a} +{right - (b == 0)},{b} @@\n"
            if len(candidate) + size + len(line) + 1 > limit:
                if index == start:
                    raise ChunkLimit("Single diff line exceeds budget")
                if preferred is not None:
                    _, index, before, after, header = preferred
                break
            size += len(line) + 1
            before, after = a, b
            header = candidate
            index += 1
        if before != index - start or after != index - start:
            yield header + "\n".join(lines[start:index]) + "\n"
        left += before
        right += after


def split_change(change: Change, limit: int, *, boundaries: dict | None = None) -> list[Change]:
    if limit < 1:
        raise ValueError("Invalid patch budget")
    if len(change.patch) <= limit:
        return [change]
    # The prompt supplies the literal path independently of Git's file header.
    hunks = _HUNKS.split(change.patch)[1:]
    if not hunks:
        raise ChunkLimit("No hunk boundaries")
    chunks = []
    left, right = set(), set()

    def flush(text):
        if len(chunks) >= MAX_CHUNKS:
            raise ChunkLimit("Too many chunks")
        added, deleted = changed_lines(text)
        if left.intersection(deleted) or right.intersection(added):
            raise ValueError("Duplicate chunk anchor")
        left.update(deleted)
        right.update(added)
        chunks.append(Change(change.path, text, added, True, deleted_lines=deleted))

    buffer = ""
    for hunk in hunks:
        if buffer and len(buffer) + len(hunk) > limit:
            flush(buffer)
            buffer = ""
        if len(hunk) > limit:
            for fragment in _split_hunk(hunk, limit, boundaries or {}):
                flush(fragment)
        else:
            buffer += hunk
    if buffer:
        flush(buffer)
    if left != change.deleted_lines or right != change.added_lines:
        raise ValueError("Chunk anchors differ from original diff")
    return chunks
