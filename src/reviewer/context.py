"""Bounded, commit-specific Python context. Never read the working tree."""
import json
import subprocess
import sys
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field
from itertools import islice, zip_longest
from pathlib import Path, PurePosixPath

from .callers import CallerIndex
from .diff import Change, GitOutputLimit, git
from .inheritance import CallTarget, resolve_method
from .privacy import sensitive_diff
from .repository import RepositoryReader, lexical_context
from .structural import structural_context

MAX_BLOBS = 64
MAX_SOURCE = 256 * 1024
MAX_SNIPPETS = 8
MAX_CANDIDATES = 32
MAX_IMPORT_HOPS = 4
_PARSER = Path(__file__).with_name("_symbols.py")


@dataclass
class Source:
    lines: list[str]
    symbols: list
    calls: list
    imports: dict
    statements: list[int]
    classes: list[str] = field(default_factory=list)
    bases: dict = field(default_factory=dict)
    shadows: dict = field(default_factory=dict)
    body_calls: list = field(default_factory=list)
    definitions: dict = field(init=False, repr=False)

    def __post_init__(self):
        self.definitions = {}
        for symbol in self.symbols:
            self.definitions.setdefault(symbol[0], []).append(symbol)

    def relevant(self, anchors):
        """Return inner definitions first, then direct calls touching changed lines."""
        lines = sorted(anchors)

        def touches(item):
            _, start, end = item[:3]
            i = bisect_left(lines, start)
            return i < len(lines) and lines[i] <= end

        enclosing = sorted(filter(touches, self.symbols), key=lambda s: (s[2] - s[1], s[1]))
        return enclosing, list(filter(touches, self.calls))


def _definition_counts(symbols, units, field):
    """Count chunks touching each definition, ignoring empty sides.

    Git emits non-overlapping hunks in line order. Between the first and last
    touched chunk, every nonempty chunk on this side intersects the definition.
    """
    spans = [(min(lines), max(lines)) for unit in units if (lines := getattr(unit, field))]
    starts = [a for a, _ in spans]
    ends = [b for _, b in spans]
    for _, start, end in symbols:
        yield bisect_right(starts, end) - bisect_left(ends, start)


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
    def __init__(self, repo: Path, base: str, head: str, max_chars: int = 6000, *,
                 include_callers=False, include_tests=False, test_depth=1, lexical=False, structured=False):
        if type(test_depth) is not int or test_depth not in (1, 2) or (test_depth == 2 and not include_tests):
            raise ValueError("Test depth must be 1 or 2 and depth 2 requires test retrieval")
        if not 1 <= max_chars <= 24000:
            raise ValueError("Context limit must be between 1 and 24000")
        self.repo = repo
        self.refs = {"LEFT": base, "RIGHT": head}
        self.max_chars = max_chars
        self.trees = {}
        self.cache = {}
        self.include_callers = include_callers
        self.include_tests = include_tests
        self.test_depth = test_depth
        self.caller_indexes = {}
        self.preferred = set()
        self.blocked = set()
        self.lexical = lexical
        self.structured = structured
        self.reader = RepositoryReader(repo, base, head) if lexical or structured else None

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
                        if name not in self.blocked and not sensitive_diff(name, ""):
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
                command = [sys.executable, "-I", "-B", str(_PARSER)]
                if self.include_tests:
                    command.append("--include-tests")
                    if self.test_depth == 2:
                        command.append("--include-helpers")
                proc = subprocess.run(command, input=raw, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                      timeout=3, check=True)
                result = Source(text.split("\n"), **json.loads(proc.stdout)), None
        except GitOutputLimit:
            result = None, "source_budget"
        except (subprocess.SubprocessError, ValueError, OSError):
            result = None, "source_unavailable"
        self.cache[oid] = result
        return result

    def _callee(self, files, path, source, name, notes, *, read=None, basis=None):
        """Resolve callers and callees with the same revision and read budget."""
        def resolve(current_path, current, symbol):
            return self._resolve(files, current_path, current, symbol, notes, read=read)

        if not basis:
            direct = resolve(path, source, name)
            if direct:
                _, current, (qualified, _, _) = direct
                cls, _, member = qualified.rpartition(".")
                if member in current.shadows.get(cls, ()) and qualified not in current.classes:
                    notes.add("shadowed_method")
                    return None
                return CallTarget(*direct, {})
            if "." not in name:
                return None
        owner, _, method = name.rpartition(".")
        found = resolve(path, source, owner)
        if found is None:
            return None
        return resolve_method(found, method, basis, resolve, notes)

    def _resolve(self, files, path, source, name, notes, *, read=None):
        """Follow only explicit imports, including aliases re-exported by packages."""
        read = read or self._read
        seen = set()
        for hop in range(MAX_IMPORT_HOPS + 1):
            if (path, name) in seen:
                notes.add("import_cycle")
                return None
            seen.add((path, name))
            matches = source.definitions.get(name, ())
            aliases = [a for a in source.imports if name == a or name.startswith(a + ".")]
            if len(matches) > 1 or (matches and aliases):
                notes.add("ambiguous_symbol")
                return None
            if matches:
                return path, source, matches[0]
            if not aliases:
                return None
            if hop == MAX_IMPORT_HOPS:
                notes.add("import_depth")
                return None
            alias = max(aliases, key=len)
            binding = source.imports[alias]
            if binding is None:
                notes.add("ambiguous_symbol")
                return None
            level, module, member = binding
            attr = name[len(alias):].lstrip(".")
            # 'from pkg import child' can reference a submodule or a class.
            # Prefer an explicit binding in pkg before trying pkg/child.py.
            options = [(module, ".".join(filter(None, (member, attr))))]
            if member and attr:
                options.append((".".join(filter(None, (module, member))), attr))
            for mod, target in options:
                paths = [p for p in _modules(path, level, mod) if p in files]
                if len(paths) > 1:
                    notes.add("ambiguous_module")
                    return None
                if not paths or not target:
                    continue
                candidate = paths[0]
                other, error = read(files[candidate])
                if error:
                    notes.add(error)
                    return None
                if len(options) > 1 and mod == module:
                    if (candidate, target) in seen or (
                        member not in other.imports and
                        member not in other.definitions
                    ):
                        continue
                path, source, name = candidate, other, target
                break
            else:
                return None
        return None

    def _source(self, side, path, notes):
        files = self._tree(self.refs[side])
        if files is None or path not in files:
            notes.add("tree_unavailable" if files is None else "not_regular_python")
            return None
        source, error = self._read(files[path])
        if error:
            notes.add(error)
        return source

    def exclude_sensitive(self, changes):
        """Keep sensitive changes out of both trees, even as indirect context."""
        blocked = {change.path for change in changes if sensitive_diff(change.path, change.patch)}
        if not blocked.issubset(self.blocked):
            self.blocked.update(blocked)
            self.trees.clear()
            self.caller_indexes.clear()
            if self.reader is not None:
                self.reader.blocked.update(blocked)
                self.reader.trees.clear()

    def prime(self, change: Change):
        """Reserve the same planning inputs before either strategy reads imports."""
        if change.path.endswith(".py"):
            self.preferred.add(change.path)
            if change.deleted_lines:
                self._source("LEFT", change.path, set())
            if change.added_lines:
                self._source("RIGHT", change.path, set())

    def boundaries(self, change: Change):
        """Map line numbers to split priorities without exposing source text."""
        hints, notes = {}, set()
        if not change.path.endswith(".py"):
            return hints, ["unsupported_language"]
        for side, anchors in (("LEFT", change.deleted_lines), ("RIGHT", change.added_lines)):
            if not anchors:
                continue
            source = self._source(side, change.path, notes)
            if source is None:
                continue
            ranks = dict.fromkeys(source.statements, 1)
            ranks.update((start, 2) for _, start, _ in source.symbols)
            hints[side] = ranks
        return hints, sorted(notes)

    def fragments_more(self, change, ordinary, proposed, sides):
        """Reject a plan that spreads any indexed definition over more requests."""
        for side in sides:
            source = self._source(side, change.path, set())
            if source is None:
                continue
            field = "added_lines" if side == "RIGHT" else "deleted_lines"
            touched, _ = source.relevant(getattr(change, field))
            previous = _definition_counts(touched, ordinary, field)
            current = _definition_counts(touched, proposed, field)
            if any(new > old for old, new in zip(previous, current, strict=True)):
                return True
        return False

    def _uses(self, side, path, enclosing, anchors, notes, *, tests=False):
        if side not in self.caller_indexes:
            files = self.trees[self.refs[side]]
            self.caller_indexes[side] = CallerIndex(files, self.preferred | {path},
                                                    self._read, self._callee, callers=self.include_callers,
                                                    tests=self.include_tests, test_depth=self.test_depth)
        index = self.caller_indexes[side]
        if index.notes:
            notes.add("caller_scan_partial")
        # A method edit should not pull in unrelated uses of the whole class.
        # Treat construction as a use when the initializer itself changes.
        targets = []
        covered = set()
        constructors = set()
        for symbol in enclosing[:MAX_CANDIDATES]:
            name = symbol[0]
            if name not in covered or name in constructors:
                targets.append(symbol)
            if name.endswith(".__init__"):
                constructors.add(name.rpartition(".")[0])
            while "." in name:
                name = name.rpartition(".")[0]
                covered.add(name)
        lookup = index.lookup_tests if tests else index.lookup
        for site in lookup(path, targets):
            caller_path, _, (_, start, end), _, _ = site
            if caller_path == path and any(start <= n <= end for n in anchors):
                continue
            yield site

    def caller_stats(self):
        return {side: index.stats() for side, index in self.caller_indexes.items()}

    def _candidates(self, side, path, anchors, notes, included_tests):
        if not anchors:
            return
        source = self._source(side, path, notes)
        if source is None:
            return
        files = self.trees[self.refs[side]]
        enclosing, calls = source.relevant(anchors)
        names = list(dict.fromkeys((call[0], call[3]) for call in calls))
        if max(len(enclosing), len(names)) > MAX_CANDIDATES:
            notes.add("candidate_budget")
        if self.include_tests and enclosing:
            tests = self._uses(side, path, enclosing, anchors, notes, tests=True)
            for test in islice(tests, MAX_SNIPPETS):
                yield (side, *test[:3], "test", *test[3:])
                if side in included_tests:
                    break
        # With caller lookup enabled, offer a use on each side before a
        # long enclosing definition can consume the entire context budget.
        callers = iter(())
        if self.include_callers and enclosing:
            callers = self._uses(side, path, enclosing, anchors, notes)
            if side in included_tests:
                # Keep both caller slots available for additional examples.
                test_path, start, end = included_tests[side]
                callers = (s for s in callers if s[0] != test_path or s[2][1] < start or s[2][2] > end)
            first = next(callers, None)
            if first:
                yield (side, *first[:3], "caller", *first[3:])
        if enclosing:
            yield side, path, source, enclosing[0], "enclosing", None, None
        for name, basis in names[:MAX_CANDIDATES]:
            found = self._callee(files, path, source, name, notes, basis=basis)
            if found:
                yield side, found.path, found.source, found.symbol, "callee", None, found.evidence
        second = next(callers, None)
        if second:
            yield (side, *second[:3], "caller", *second[3:])
        for symbol in enclosing[1:MAX_CANDIDATES]:
            yield side, path, source, symbol, "enclosing", None, None

    def retrieve(self, change: Change):
        if not change.path.endswith(".py"):
            if self.structured:
                return structural_context(self.reader, change, self.max_chars)
            if self.reader is not None:
                return lexical_context(self.reader, change, self.max_chars)
            return [], ["unsupported_language"]
        snippets, notes, seen = [], set(), set()
        included_tests = {}
        remaining = self.max_chars - 2  # compact JSON list brackets
        right = self._candidates("RIGHT", change.path, change.added_lines, notes, included_tests)
        left = self._candidates("LEFT", change.path, change.deleted_lines, notes, included_tests)
        for pair in zip_longest(right, left):
            for candidate in pair:
                if candidate is None:
                    continue
                side, path, src, (name, start, end), role, target, evidence = candidate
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
                if target:
                    snippet["target"] = target
                if evidence:
                    snippet.update(evidence)
                size = len(json.dumps(snippet, separators=(",", ":"))) + bool(snippets)
                if size > remaining:
                    notes.add("context_budget")
                    continue
                if role == "test":
                    included_tests[side] = path, start, end
                snippets.append(snippet)
                remaining -= size
        return snippets, sorted(notes)
