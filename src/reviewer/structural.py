"""Conservative named-function and call-shape indexing for JS/TS and C-family source.

This is not compiler-level name binding. Unsupported constructs fall back to
lexical context; source is never imported, compiled or executed.
"""
import re
from dataclasses import dataclass
from pathlib import PurePosixPath

JS = {".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx"}
C_FAMILY = {".c", ".h", ".cc", ".cpp", ".cxx", ".hpp", ".java", ".cs"}
IDENT = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]*\Z")
WORD = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]*|[0-9]+|=>|::|&&|\|\|")
CONTROL = {"if", "else", "while", "for", "switch", "catch", "return", "throw",
           "sizeof", "alignof", "decltype", "static_assert", "new", "delete",
           "typeof", "with", "do", "try", "function", "assert"}
QUALIFIERS = {"const", "noexcept", "override", "final", "volatile", "mutable"}
MAX_TOKENS = 50_000


@dataclass(frozen=True)
class Region:
    name: str
    start: int
    end: int
    declaration: int


def _tokens(text, js):
    """Tokenize only enough to identify balanced declarations and call shapes."""
    out = []
    i, line = 0, 1
    while i < len(text):
        ch = text[i]
        if ch.isspace():
            line += ch == "\n"
            i += 1
            continue
        if text.startswith("//", i):
            end = text.find("\n", i)
            i = len(text) if end < 0 else end
            continue
        if text.startswith("/*", i):
            end = text.find("*/", i+2)
            if end < 0:
                return None
            line += text.count("\n", i, end+2)
            i = end+2
            continue
        # Raw C++ strings and nested template interpolation are not modeled.
        if text.startswith('R"', i) and not js:
            return None
        if ch in ("'", '"', "`"):
            if ch == "`" and not js:
                return None
            j = i+1
            while j < len(text):
                if ch == "`" and text.startswith("${", j):
                    return None
                if text[j] == "\\":
                    j += 2
                    continue
                if text[j] == ch:
                    break
                j += 1
            if j >= len(text):
                return None
            line += text.count("\n", i, j+1)
            i = j+1
            out.append(("<literal>", line))
            continue
        if js and ch == "/" and (not out or out[-1][0] in {"=", "(", "[", "{", ",", ";", "return", "=>", ":"}):
            # JS regex literals require context-sensitive tokenization; prefer
            # the lexical fallback rather than interpreting regex braces.
            return None
        m = WORD.match(text, i)
        if m:
            out.append((m.group(), line))
            i = m.end()
        else:
            out.append((ch, line))
            i += 1
        if len(out) > MAX_TOKENS:
            return None
    return out


def index(path, text):
    suffix = PurePosixPath(path).suffix.lower()
    if suffix not in JS | C_FAMILY:
        return (), ()
    tokens = _tokens(text, suffix in JS)
    if not tokens:
        return (), ()
    values = [v for v, _ in tokens]
    pairs, stack = {}, []
    closes = {")": "(", "]": "[", "}": "{"}
    for i, v in enumerate(values):
        if v in closes.values():
            stack.append((v, i))
        elif v in closes:
            if not stack or stack[-1][0] != closes[v]:
                return (), ()
            _, start = stack.pop()
            pairs[start] = i
            pairs[i] = start
    if stack:
        return (), ()
    regions, declarations = [], set()
    for body, token in enumerate(values):
        if token != "{" or body < 3:
            continue
        end = pairs[body]
        j = body - 1
        while j >= 0 and values[j] in QUALIFIERS:
            j -= 1
        if j < 0:
            continue
        if j >= 2 and values[j-1] == ":" and IDENT.fullmatch(values[j]) and values[j-2] == ")":
            j -= 2
        name_idx = None
        if suffix in JS and values[j] == "=>":
            param = j-1
            if param < 0:
                continue
            first = pairs[param] if values[param] == ")" else param
            if first >= 2 and values[first-1] == "=" and IDENT.fullmatch(values[first-2]):
                name_idx = first-2
        elif values[j] == ")":
            opening = pairs[j]
            if opening < 1:
                continue
            candidate = opening-1
            name = values[candidate]
            prev = values[candidate-1] if candidate else ""
            if not IDENT.fullmatch(name) or name in CONTROL:
                continue
            if suffix in JS:
                if prev in ("function", "*", "{", "}", ";", "async", "static", "get", "set"):
                    name_idx = candidate
            elif prev and (IDENT.fullmatch(prev) or prev in ("::", "*", "&", ">", "~")):
                if prev not in CONTROL:
                    name_idx = candidate
        if name_idx is None:
            continue
        name, declaration = tokens[name_idx]
        if name in CONTROL:
            continue
        start = declaration
        # Keep same-line prefixes; multiline declarations start at the name.
        regions.append(Region(name, start, tokens[end][1], declaration))
        declarations.add(name_idx)
    calls = [(v, line) for i, (v, line) in enumerate(tokens[:-1])
             if i not in declarations and i+1 < len(tokens) and values[i+1] == "("
             and IDENT.fullmatch(v) and v not in CONTROL]
    return tuple(regions), tuple(calls)


def structural_context(reader, change, max_chars):
    """Retrieve enclosing named definitions and call candidates, then fall back."""
    from .repository import _size, lexical_context
    suffix = PurePosixPath(change.path).suffix.lower()
    if suffix not in JS | C_FAMILY:
        return lexical_context(reader, change, max_chars)
    snippets, seen, notes = [], set(), {"structural_heuristic"}
    targets = []

    def add(snippet):
        key = snippet["side"], snippet["path"], snippet["start"], snippet["end"]
        if key in seen:
            return
        seen.add(key)
        if len(snippets) < 8 and _size(snippets + [snippet]) <= max_chars:
            snippets.append(snippet)
        else:
            notes.add("context_budget")

    def parsed(side, path):
        oid, lines = reader.source(side, path)
        key = (oid, PurePosixPath(path).suffix.lower())
        if key not in reader.structures:
            reader.structures[key] = index(path, "\n".join(lines))
        return reader.structures[key]

    for side, anchors in (("RIGHT", change.added_lines), ("LEFT", change.deleted_lines)):
        if not anchors:
            continue
        try:
            regions, calls = parsed(side, change.path)
        except ValueError:
            notes.add("structural_source_unavailable")
            continue
        touched = sorted((r for r in regions if any(r.start <= n <= r.end for n in anchors)),
                         key=lambda r: (r.end-r.start, r.start))
        for region in touched[:2]:
            if (side, region.name) not in targets:
                targets.append((side, region.name))
            if region.end-region.start < 60:
                try:
                    add(reader.snippet(side, change.path, region.start, region.end,
                                       role="structural_definition", symbol=region.name))
                except ValueError:
                    notes.add("structural_source_unavailable")
        for name, line in calls:
            if line in anchors and (side, name) not in targets:
                targets.append((side, name))

    # Bounded scan for call-shaped syntax, not just text in comments/strings.
    for side, name in targets[:4]:
        if reader.structural_scans >= 64:
            notes.add("structural_scan_budget")
            break
        reader.structural_scans += 1
        try:
            tree = reader.tree(side)
        except ValueError:
            notes.add("structural_scan_partial")
            continue
        parent = PurePosixPath(change.path).parent
        paths = sorted((p for p in tree if PurePosixPath(p).suffix.lower() in JS | C_FAMILY),
                       key=lambda p: (PurePosixPath(p).parent != parent, p))
        for path in paths[:16]:
            try:
                regions, calls = parsed(side, path)
                if path != change.path:
                    matches = [r for r in regions if r.name == name and r.end-r.start < 60]
                    if len(matches) == 1:
                        r = matches[0]
                        add(reader.snippet(side, path, r.start, r.end,
                                           role="structural_definition_candidate", symbol=name))
                for call, line in calls:
                    if call == name:
                        add(reader.snippet(side, path, max(1, line-2), line+2,
                                           role="structural_call_candidate", symbol=name))
                        break
            except ValueError:
                notes.add("structural_scan_partial")
            if len(snippets) >= 8:
                break
        if len(paths) > 16:
            notes.add("structural_scan_partial")
    # Keep any residual budget for the established lexical strategy.
    extra, extra_notes = lexical_context(reader, change, max_chars)
    for snippet in extra:
        add(snippet)
    return snippets, sorted(notes | set(extra_notes))
