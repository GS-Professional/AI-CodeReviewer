"""Bounded read-only access to approved text blobs in pinned Git revisions."""
import json
import re
import subprocess
from pathlib import PurePosixPath

from .diff import git, GitOutputLimit
from .privacy import sensitive_diff

EXTENSIONS = frozenset((
    ".py", ".pyi", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".go", ".rs",
    ".java", ".kt", ".kts", ".c", ".h", ".cc", ".cpp", ".cxx", ".hpp", ".cs",
    ".rb", ".php", ".swift", ".scala", ".sh", ".sql", ".lua", ".dart",
    ".vue", ".svelte", ".html", ".css", ".scss", ".toml", ".yaml", ".yml", ".json",
    ".xml", ".md", ".rst", ".txt", ".gradle", ".proto",
))
NAMES = {"makefile", "dockerfile", "cmakelists.txt", "go.mod", "go.sum"}
EXCLUDED = {".git", "node_modules", "vendor", "dist", "build", "__pycache__", ".venv"}
IDENT = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]{2,63}\Z")
MAX_SOURCE = 256 * 1024
MAX_BLOBS = 64
MAX_RESULT = 12_000
MAX_SEARCHES = 128


def eligible(path):
    if not isinstance(path, str) or not path or len(path) > 512:
        return False
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in path) or "\\" in path:
        return False
    if path.startswith("/") or any(p in ("", ".", "..") for p in path.split("/")):
        return False
    p = PurePosixPath(path)
    return (not EXCLUDED.intersection(p.parts) and not sensitive_diff(path, "")
            and (p.suffix.lower() in EXTENSIONS or p.name.lower() in NAMES))


def _size(value):
    return len(json.dumps(value, ensure_ascii=True, separators=(",", ":")))


class RepositoryReader:
    def __init__(self, repo, base, head, blocked=()):
        self.repo = repo
        self.refs = {"LEFT": base, "RIGHT": head}
        self.blocked = set(blocked)
        self.trees = {}
        self.blobs = {}
        self.searches = 0
        self.structures = {}
        self.structural_scans = 0

    def tree(self, side):
        if side not in self.refs:
            raise ValueError("invalid_side")
        ref = self.refs[side]
        if ref not in self.trees:
            files = {}
            try:
                data = git(self.repo, "ls-tree", "-rz", "--full-tree", ref, max_bytes=4_194_304)
                for row in data.split(b"\0"):
                    if not row:
                        continue
                    meta, name = row.split(b"\t", 1)
                    mode, kind, oid = meta.split()
                    try:
                        path = name.decode("utf-8")
                    except UnicodeError:
                        continue
                    if mode in (b"100644", b"100755") and kind == b"blob" and eligible(path) and path not in self.blocked:
                        files[path] = oid.decode("ascii")
            except (GitOutputLimit, subprocess.SubprocessError, OSError):
                self.trees[ref] = None
            else:
                self.trees[ref] = files
        tree = self.trees[ref]
        if tree is None:
            raise ValueError("tree_unavailable")
        return tree

    def source(self, side, path):
        if not eligible(path) or path in self.blocked:
            raise ValueError("unavailable_path")
        oid = self.tree(side).get(path)
        if oid is None:
            raise ValueError("unavailable_path")
        if oid not in self.blobs:
            if len(self.blobs) >= MAX_BLOBS:
                raise ValueError("blob_budget")
            try:
                content = git(self.repo, "cat-file", "blob", oid, max_bytes=MAX_SOURCE).decode("utf-8")
                if "\0" in content or "\r" in content.replace("\r\n", "") or sensitive_diff(path, content):
                    self.blobs[oid] = (None, "blocked_source")
                else:
                    self.blobs[oid] = (content.split("\n"), None)
            except (GitOutputLimit, subprocess.SubprocessError, ValueError, OSError):
                self.blobs[oid] = (None, "source_unavailable")
        lines, error = self.blobs[oid]
        if error:
            raise ValueError(error)
        return oid, lines

    def snippet(self, side, path, start, end, *, role="investigation", symbol=""):
        if type(start) is not int or type(end) is not int or not 1 <= start <= end or end - start >= 60:
            raise ValueError("invalid_range")
        oid, lines = self.source(side, path)
        if start > len(lines):
            raise ValueError("invalid_range")
        end = min(end, len(lines))
        snippet = dict(side=side, path=path, blob=oid, start=start, end=end, role=role,
                       symbol=symbol or path, code="\n".join(lines[start-1:end]))
        if _size(snippet) > MAX_RESULT:
            raise ValueError("result_budget")
        return snippet

    def search(self, side, symbol, *, near="", exclude=None):
        if not isinstance(symbol, str) or not IDENT.fullmatch(symbol):
            raise ValueError("invalid_identifier")
        if not isinstance(near, str) or (near and not eligible(near)):
            raise ValueError("invalid_near_path")
        if self.searches >= MAX_SEARCHES:
            raise ValueError("search_budget")
        self.searches += 1
        parent = PurePosixPath(near).parent if near else None
        tree = self.tree(side)
        paths = sorted(tree, key=lambda p: (PurePosixPath(p).parent != parent,
                                            PurePosixPath(p).suffix != PurePosixPath(near).suffix, p))
        pattern = re.compile(r"(?<![A-Za-z0-9_$])" + re.escape(symbol) + r"(?![A-Za-z0-9_$])")
        snippets, scanned, partial = [], 0, False
        for path in paths:
            if path == exclude:
                continue
            if scanned >= 16 or len(snippets) >= 6:
                partial = True
                break
            scanned += 1
            try:
                _, lines = self.source(side, path)
                for i, line in enumerate(lines, 1):
                    if pattern.search(line):
                        snippet = self.snippet(side, path, max(1, i-2), i+2,
                                               role="lexical_reference", symbol=symbol)
                        if _size(snippets + [snippet]) > MAX_RESULT:
                            return dict(snippets=snippets, scanned=scanned, partial=True)
                        snippets.append(snippet)
                        break
            except ValueError:
                partial = True
                continue
        return dict(snippets=snippets, scanned=scanned, partial=partial)

    def execute(self, request):
        """Only validated structured read operations; never invoke model-selected commands."""
        if not isinstance(request, dict) or not isinstance(request.get("op"), str):
            raise ValueError("invalid_request")
        op = request["op"]
        fields = {"list_files": {"op", "side", "query"},
                  "read_lines": {"op", "side", "path", "start", "end"},
                  "search_symbol": {"op", "side", "symbol", "near"}}
        if op not in fields or set(request) != fields[op] or request["side"] not in ("LEFT", "RIGHT"):
            raise ValueError("invalid_request")
        side = request["side"]
        if op == "list_files":
            query = request["query"]
            if not isinstance(query, str) or len(query) > 120 or any(ord(c) < 32 for c in query):
                raise ValueError("invalid_query")
            matched = sorted(p for p in self.tree(side) if query.lower() in p.lower())
            paths = []
            for p in matched[:32]:
                if _size(paths + [p]) > MAX_RESULT:
                    break
                paths.append(p)
            return dict(paths=paths, partial=len(paths) != len(matched))
        if op == "read_lines":
            return dict(snippets=[self.snippet(side, request["path"], request["start"], request["end"])])
        return self.search(side, request["symbol"], near=request["near"])


_KEYWORDS = set(("return", "const", "class", "public", "private", "static", "function", "import",
                 "export", "string", "number", "boolean", "false", "true", "null", "undefined",
                 "void", "self", "this", "struct", "include", "package", "throw", "catch",
                 "async", "await", "int", "float", "double", "while", "break", "else"))


def lexical_context(reader, change, max_chars):
    """Language-neutral source windows and literal identifier references, not a call graph."""
    from .diff import iter_changed_lines
    snippets, notes, seen = [], {"lexical_heuristic"}, set()

    def add(s):
        key = s["side"], s["path"], s["start"], s["end"]
        if key not in seen and len(snippets) < 8:
            seen.add(key)
            if _size(snippets + [s]) <= max_chars:
                snippets.append(s)
            else:
                notes.add("context_budget")

    if not eligible(change.path):
        return [], ["unsupported_language"]
    for side, anchors in (("RIGHT", change.added_lines), ("LEFT", change.deleted_lines)):
        previous = 0
        for line in sorted(anchors):
            if line <= previous:
                continue
            try:
                s = reader.snippet(side, change.path, max(1, line-4), line+4, role="lexical_window")
                add(s)
                previous = s["end"]
            except ValueError:
                notes.add("lexical_source_unavailable")
                break
            if len(snippets) >= 4:
                break
    # Prioritize call-like tokens, then other changed identifiers; only a few
    # searches per chunk, bounded by the shared reader budget.
    search_terms = []
    for side, _, line in iter_changed_lines(change.patch):
        names = re.findall(r"([A-Za-z_$][A-Za-z0-9_$]{2,63})\s*\(", line)
        names += re.findall(r"\b[A-Za-z_$][A-Za-z0-9_$]{3,63}\b", line)
        for name in names:
            if name not in _KEYWORDS and (side, name) not in search_terms:
                search_terms.append((side, name))
            if len(search_terms) >= 3:
                break
        if len(search_terms) >= 3:
            break
    for side, name in search_terms:
        try:
            result = reader.search(side, name, near=change.path, exclude=change.path)
            if result["partial"]:
                notes.add("lexical_scan_partial")
            for s in result["snippets"]:
                add(s)
        except ValueError:
            notes.add("lexical_scan_partial")
    return snippets, sorted(notes)
