"""Bounded, commit-specific Python context. Never read the working tree."""
import json
import subprocess
import sys
from bisect import bisect_left
from dataclasses import dataclass
from itertools import zip_longest
from pathlib import Path, PurePosixPath

from .diff import Change, GitOutputLimit, git
from .privacy import sensitive_diff

MAX_BLOBS = 64
MAX_SOURCE = 256 * 1024
MAX_SNIPPETS = 8
MAX_CANDIDATES = 32
_PARSER = Path(__file__).with_name("_symbols.py")


@dataclass
class Source:
    lines: list[str]
    symbols: list
    calls: list
    imports: dict

    def relevant(self, anchors):
        """Return inner definitions first, then direct calls touching changed lines."""
        lines = sorted(anchors)

        def touches(item):
            _, start, end = item
            i = bisect_left(lines, start)
            return i < len(lines) and lines[i] <= end

        enclosing = sorted(filter(touches, self.symbols), key=lambda s: (s[2] - s[1], s[1]))
        return enclosing, list(filter(touches, self.calls))


def _modules(path, level, module):
    suffix = module.replace(".", "/")
    if level:
        parent = PurePosixPath(path).parents
        if level > len(parent):
            return []
        roots = [parent[level - 1]]
    else:
        roots = [PurePosixPath("."), PurePosixPath("src")]
    paths = []
    for root in roots:
        prefix = root / suffix
        if suffix:
            paths.append(str(prefix) + ".py")
        paths.append(str(prefix / "__init__.py"))
    return paths


class RepositoryContext:
    def __init__(self, repo: Path, base: str, head: str, max_chars: int = 6000):
        if not 1 <= max_chars <= 24000:
            raise ValueError("Context limit must be between 1 and 24000")
        self.repo = repo
        self.refs = {"LEFT": base, "RIGHT": head}
        self.max_chars = max_chars
        self.trees = {}
        self.cache = {}

    def _tree(self, ref):
        if ref not in self.trees:
            try:
                raw = git(self.repo, "ls-tree", "-rz", "--full-tree", ref, max_bytes=4_194_304)
                files = {}
                for entry in raw.split(b"\0"):
                    if not entry.endswith(b".py"):
                        continue
                    meta, path = entry.split(b"\t", 1)
                    mode, kind, oid = meta.split()
                    if mode in (b"100644", b"100755") and kind == b"blob":
                        name = path.decode("utf-8", "surrogateescape")
                        if not sensitive_diff(name, ""):
                            files[name] = oid.decode("ascii")
                self.trees[ref] = files
            except (GitOutputLimit, subprocess.SubprocessError, OSError):
                self.trees[ref] = None
        return self.trees[ref]

    def _read(self, oid):
        if oid in self.cache:
            return self.cache[oid]
        if len(self.cache) >= MAX_BLOBS:
            return None, "blob_budget"
        try:
            raw = git(self.repo, "cat-file", "blob", oid, max_bytes=MAX_SOURCE)
            text = raw.decode("utf-8")
            if sensitive_diff("", text):
                result = None, "sensitive_source"
            elif "\r" in text.replace("\r\n", ""):
                result = None, "unsupported_newlines"
            else:
                proc = subprocess.run([sys.executable, "-I", "-B", str(_PARSER)],
                                      input=raw, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                      timeout=3, check=True)
                result = Source(text.split("\n"), **json.loads(proc.stdout)), None
        except GitOutputLimit:
            result = None, "source_budget"
        except (subprocess.SubprocessError, ValueError, OSError):
            result = None, "source_unavailable"
        self.cache[oid] = result
        return result

    def _callee(self, files, path, source, name, notes):
        local, _, attr = name.partition(".")
        if local in source.imports:
            level, module, member = source.imports[local]
            if member and attr:
                module = ".".join(filter(None, (module, member)))
            target = attr or member
            paths = [p for p in _modules(path, level, module) if p in files]
            if len(paths) > 1:
                notes.add("ambiguous_module")
            if not target or len(paths) != 1:
                return None
            path = paths[0]
            source, error = self._read(files[path])
            if error:
                notes.add(error)
                return None
        elif not attr:
            target = name
        else:
            return None
        matches = [symbol for symbol in source.symbols if symbol[0] == target]
        if len(matches) == 1:
            return path, source, matches[0]
        return None

    def _candidates(self, side, path, anchors, notes):
        if not anchors:
            return
        files = self._tree(self.refs[side])
        if files is None or path not in files:
            notes.add("tree_unavailable" if files is None else "not_regular_python")
            return
        source, error = self._read(files[path])
        if error:
            notes.add(error)
            return
        enclosing, calls = source.relevant(anchors)
        names = list(dict.fromkeys(call[0] for call in calls))
        if max(len(enclosing), len(names)) > MAX_CANDIDATES:
            notes.add("candidate_budget")
        # Prefer the closest definition, then its callees, then larger scopes.
        if enclosing:
            yield side, path, source, enclosing[0], "enclosing"
        for name in names[:MAX_CANDIDATES]:
            found = self._callee(files, path, source, name, notes)
            if found:
                yield (side, *found, "callee")
        for symbol in enclosing[1:MAX_CANDIDATES]:
            yield side, path, source, symbol, "enclosing"

    def retrieve(self, change: Change):
        if not change.path.endswith(".py"):
            return [], ["unsupported_language"]
        snippets, notes, seen = [], set(), set()
        remaining = self.max_chars - 2  # compact JSON list brackets
        right = self._candidates("RIGHT", change.path, change.added_lines, notes)
        left = self._candidates("LEFT", change.path, change.deleted_lines, notes)
        for pair in zip_longest(right, left):
            for candidate in pair:
                if candidate is None:
                    continue
                side, path, src, (name, start, end), role = candidate
                key = side, path, start, end
                if key in seen:
                    continue
                seen.add(key)
                if len(snippets) == MAX_SNIPPETS:
                    notes.add("snippet_budget")
                    return snippets, sorted(notes)
                if end - start > remaining:
                    notes.add("context_budget")
                    continue
                oid = self.trees[self.refs[side]][path]
                snippet = dict(side=side, path=path, symbol=name, start=start, end=end,
                               role=role, blob=oid, code="\n".join(src.lines[start-1:end]))
                size = len(json.dumps(snippet, separators=(",", ":"))) + bool(snippets)
                if size > remaining:
                    notes.add("context_budget")
                    continue
                snippets.append(snippet)
                remaining -= size
        return snippets, sorted(notes)
