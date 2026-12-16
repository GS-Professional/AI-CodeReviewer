"""Static Python class lookup. No imports or class construction in reviewed code."""
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .context import Source

MAX_CLASSES = 24
MAX_PARENTS = 8
_OBJECT = ("", "object")


@dataclass
class CallTarget:
    path: str
    source: "Source"
    symbol: list
    evidence: dict


class UnknownOrder(Exception):
    """A static method resolution order cannot be established."""


def _merge(sequences):
    """C3 merge. A valid next head cannot occur in any remaining tail."""
    sequences = [list(seq) for seq in sequences if seq]
    result = []
    while sequences:
        tails = {item for seq in sequences for item in seq[1:]}
        candidate = next((seq[0] for seq in sequences if seq[0] not in tails), None)
        if candidate is None:
            raise UnknownOrder("inconsistent_mro")
        result.append(candidate)
        for seq in sequences:
            if seq[0] == candidate:
                seq.pop(0)
        sequences = [seq for seq in sequences if seq]
    return result


def _linearize(root, sources, resolve_base):
    """Compute a bounded order keyed by file and qualified class name."""
    orders = {_OBJECT: [_OBJECT]}
    visiting = set()

    def visit(key):
        if key in orders:
            return orders[key]
        if key in visiting:
            raise UnknownOrder("inheritance_cycle")
        visiting.add(key)
        path, name = key
        source = sources[key]
        bases = source.bases.get(name)
        if bases is None or None in bases:
            raise UnknownOrder("dynamic_base")
        if len(bases) > MAX_PARENTS:
            raise UnknownOrder("inheritance_budget")
        parents = []
        for base in bases:
            if base == "object" and base not in source.definitions and base not in source.imports:
                parents.append(_OBJECT)
                continue
            found = resolve_base(path, source, base)
            if found is None:
                raise UnknownOrder("unresolved_base")
            parent_path, parent_source, (parent_name, _, _) = found
            if parent_name not in parent_source.classes:
                raise UnknownOrder("unresolved_base")
            parent = parent_path, parent_name
            if parent not in sources and len(sources) >= MAX_CLASSES:
                raise UnknownOrder("inheritance_budget")
            sources[parent] = parent_source
            parents.append(parent)
        if len(set(parents)) != len(parents):
            raise UnknownOrder("duplicate_base")
        parents = parents or [_OBJECT]
        orders[key] = [key] + _merge([visit(parent) for parent in parents] + [parents])
        visiting.remove(key)
        return orders[key]

    return visit(root)


def resolve_method(owner, method, basis, resolve_base, notes):
    """Look for the first definition. Never step past an ambiguous override."""
    path, source, (name, _, _) = owner
    if name not in source.classes:
        return None
    root = path, name
    sources = {root: source}
    evidence = {"receiver_hint": basis} if basis else {}

    def lookup(key, index):
        current_path, cls = key
        current = sources[key]
        qualified = f"{cls}.{method}"
        matches = current.definitions.get(qualified, ())
        if len(matches) > 1:
            raise UnknownOrder("ambiguous_symbol")
        if method in current.shadows.get(cls, ()) or qualified in current.classes:
            raise UnknownOrder("shadowed_method")
        if not matches:
            return None
        if index:
            evidence["dispatch"] = dict(path=path, receiver=name, mro_index=index)
        return CallTarget(current_path, current, matches[0], evidence)

    try:
        if basis != "super":
            local = lookup(root, 0)
            if local:
                return local
        if method.startswith("__") and not method.endswith("__"):
            return None  # Private names are mangled relative to their declaring class.
        order = _linearize(root, sources, resolve_base)
        for index, key in enumerate(order[1:], 1):
            if key == _OBJECT:
                break
            inherited = lookup(key, index)
            if inherited:
                return inherited
    except UnknownOrder as exc:
        notes.add(str(exc))
    return None
