"""Split retained unified diffs into bounded, independently anchored review units."""
import re

from .diff import Change, changed_lines

_HEADER = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
MAX_CHUNKS = 64


class ChunkLimit(ValueError):
    """A file cannot fit without dropping changes."""


def _split_hunk(hunk: str, limit: int):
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
    index = 0
    while index < len(lines):
        start = index
        size = before = after = 0
        while index < len(lines):
            line = lines[index]
            if not line.startswith(("+", "-", " ")):
                raise ValueError("Invalid hunk body")
            a = before + (line[0] != "+")
            b = after + (line[0] != "-")
            candidate = f"@@ -{left - (a == 0)},{a} +{right - (b == 0)},{b} @@\n"
            if len(candidate) + size + len(line) + 1 > limit:
                if index == start:
                    raise ChunkLimit("Single diff line exceeds budget")
                break
            size += len(line) + 1
            before, after = a, b
            header = candidate
            index += 1
        if before != index - start or after != index - start:
            yield header + "\n".join(lines[start:index]) + "\n"
        left += before
        right += after


def split_change(change: Change, limit: int) -> list[Change]:
    if limit < 1:
        raise ValueError("Invalid patch budget")
    if len(change.patch) <= limit:
        return [change]
    # The prompt supplies the literal path independently of Git's file header.
    hunks = re.split(r"(?m)(?=^@@ -\d)", change.patch)[1:]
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
            for fragment in _split_hunk(hunk, limit):
                flush(fragment)
        else:
            buffer += hunk
    if buffer:
        flush(buffer)
    if left != change.deleted_lines or right != change.added_lines:
        raise ValueError("Chunk anchors differ from original diff")
    return chunks
