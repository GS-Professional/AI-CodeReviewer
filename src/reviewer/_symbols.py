"""Parse one source blob in a short-lived isolated interpreter. Never import it."""
import ast
import json
import sys
from collections import Counter

DEFINITIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


def _bindings(node):
    """Count potential writes without importing or evaluating reviewed code."""
    names = Counter()
    stack = list(ast.iter_child_nodes(node))
    while stack:
        child = stack.pop()
        if isinstance(child, DEFINITIONS):
            names[child.name] += 1
            continue
        if isinstance(child, ast.Lambda):
            continue
        if isinstance(child, ast.arg):
            names[child.arg] += 1
        elif isinstance(child, ast.Name) and isinstance(child.ctx, (ast.Store, ast.Del)):
            names[child.id] += 1
        elif isinstance(child, ast.alias):
            names[child.asname or child.name.split(".")[0]] += 1
        elif isinstance(child, (ast.Global, ast.Nonlocal)):
            names.update(child.names)
        elif isinstance(child, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and child.name:
            names[child.name] += 1
        elif isinstance(child, ast.MatchMapping) and child.rest:
            names[child.rest] += 1
        stack.extend(ast.iter_child_nodes(child))
    return names


def _dotted(node):
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        return ".".join([node.id, *reversed(parts)])
    return None


def _annotation(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        if all(part.isidentifier() for part in node.value.split(".")):
            return node.value
        return None
    return _dotted(node)


def _instances(node, bindings):
    """Infer a receiver only from a single binding in the current scope."""
    known = {}
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        args = node.args
        for arg in args.posonlyargs + args.args + args.kwonlyargs:
            annotation = _annotation(arg.annotation)
            if annotation and bindings[arg.arg] == 1 and arg.arg not in ("self", "cls"):
                known[arg.arg] = (annotation, "annotation", (node.body[0].lineno, 0))
    for stmt in node.body:
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1:
            target = stmt.targets[0]
        elif isinstance(stmt, ast.AnnAssign):
            target = stmt.target
        else:
            continue
        if not isinstance(target, ast.Name) or bindings[target.id] != 1:
            continue
        value = stmt.value
        if isinstance(value, ast.Call):
            receiver = _dotted(value.func)
            basis = "constructor"
        elif isinstance(value, ast.Name) and value.id in known:
            receiver, basis, _ = known[value.id]
        else:
            continue
        if isinstance(stmt, ast.AnnAssign) and _annotation(stmt.annotation) != receiver:
            continue
        if receiver:
            known[target.id] = (receiver, basis, (stmt.end_lineno, stmt.end_col_offset))
    return known


class Index(ast.NodeVisitor):
    def __init__(self, *, include_helpers=False):
        self.include_helpers = include_helpers
        self.scope = []
        self.name_chars = 0
        self.symbols = []
        self.classes = []
        self.bases = {}
        self.shadows = {}
        self.module_bindings = {}
        self.instances = {}
        self.in_expression_scope = 0
        self.calls = []
        self.body_scope = None
        self.body_calls = []
        self.imports = {}
        self.statements = set()
        self.shadowed = []
        self.receiver = None

    def visit(self, node):
        if isinstance(node, ast.stmt) and not isinstance(node, DEFINITIONS):
            self.statements.add(node.lineno)
        return super().visit(node)

    def visit_Module(self, node):
        self.module_bindings = _bindings(node)
        self.instances = _instances(node, self.module_bindings)
        self.generic_visit(node)

    def expression_scope(self, node):
        # Lambdas and comprehensions can shadow names in the containing scope.
        self.in_expression_scope += 1
        self.generic_visit(node)
        self.in_expression_scope -= 1

    visit_Lambda = visit_ListComp = visit_SetComp = visit_DictComp = visit_GeneratorExp = expression_scope

    def definition(self, node):
        parent = self.scope[-1] if self.scope else None
        self.scope.append(node)
        start = min([node.lineno] + [d.lineno for d in node.decorator_list])
        name = ".".join(item.name for item in self.scope)
        self.name_chars += len(name)
        if self.name_chars > 512 * 1024:
            raise ValueError("Symbol index exceeds budget")
        self.symbols.append((name, start, node.end_lineno))
        previous = self.receiver, self.instances, self.body_scope
        self.body_scope = None
        self.instances = {}
        self.receiver = None
        function = not isinstance(node, ast.ClassDef)
        if not function:
            self.classes.append(name)
            # Only top-level classes with static bases have a reliable lookup scope.
            self.bases[name] = (None if parent or node.keywords or node.decorator_list
                                else [_dotted(base) for base in node.bases])
            bindings = _bindings(node)
            for stmt in node.body:
                if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    if not any(_dotted(d) == "property" for d in stmt.decorator_list):
                        bindings[stmt.name] -= 1
            self.shadows[name] = sorted(key for key, count in bindings.items() if count)
        else:
            bindings = _bindings(node)
            self.instances = _instances(node, bindings)
            # Link a call to its immediate function body, excluding decorators, defaults
            # and nested helpers. Positions also distinguish one-line definitions.
            supported = parent is None or (len(self.scope) == 2 and isinstance(parent, ast.ClassDef))
            if supported and (self.include_helpers or node.name.startswith("test_")):
                first = node.body[0]
                self.body_scope = len(self.symbols) - 1, (first.lineno, first.col_offset)
            self.shadowed.append(bindings)
            params = node.args.posonlyargs + node.args.args
            if (isinstance(parent, ast.ClassDef) and params and params[0].arg in ("self", "cls")
                    and bindings[params[0].arg] == 1
                    and not any(_dotted(d) == "staticmethod" for d in node.decorator_list)):
                self.receiver = (params[0].arg, name.rpartition(".")[0])
        self.generic_visit(node)
        if function:
            self.shadowed.pop()
        self.receiver, self.instances, self.body_scope = previous
        self.scope.pop()

    visit_FunctionDef = visit_AsyncFunctionDef = visit_ClassDef = definition

    def visit_Call(self, node):
        name = _dotted(node.func)
        basis = None
        if isinstance(node.func, ast.Attribute) and not self.in_expression_scope:
            obj = node.func.value
            if isinstance(obj, ast.Call):
                owner = _dotted(obj.func)
                if owner == "super":
                    if (self.receiver and not obj.args and not obj.keywords
                            and "super" not in self.module_bindings
                            and not any("super" in scope for scope in self.shadowed)):
                        name = f"{self.receiver[1]}.{node.func.attr}"
                        basis = "super"
                elif owner:
                    name = f"{owner}.{node.func.attr}"
                    basis = "inline_constructor"
            elif isinstance(obj, ast.Name) and obj.id in self.instances:
                owner, evidence, after = self.instances[obj.id]
                if (node.lineno, node.col_offset) >= after:
                    name = f"{owner}.{node.func.attr}"
                    basis = evidence
        if name:
            first, _, rest = name.partition(".")
            if self.receiver and first == self.receiver[0] and rest and not self.in_expression_scope:
                name = f"{self.receiver[1]}.{rest}"
                if "." not in rest and basis is None:
                    basis = first
            elif any(first in names for names in self.shadowed):
                name = None
        if name:
            self.name_chars += len(name)
            if self.name_chars > 512 * 1024:
                raise ValueError("Call index exceeds budget")
            if self.body_scope and not self.in_expression_scope:
                symbol, first = self.body_scope
                if (node.lineno, node.col_offset) >= first:
                    self.body_calls.append((len(self.calls), symbol))
            self.calls.append((name, node.lineno, node.end_lineno, basis))
        self.generic_visit(node)


def index(source, *, include_tests=False, include_helpers=False):
    tree = ast.parse(source)
    result = Index(include_helpers=include_helpers)
    result.visit(tree)
    for stmt in tree.body:
        if not isinstance(stmt, (ast.ImportFrom, ast.Import)):
            continue
        for alias in stmt.names:
            if alias.name == "*":
                continue
            name = alias.asname or alias.name
            if isinstance(stmt, ast.ImportFrom):
                binding = (stmt.level, stmt.module or "", alias.name)
            else:
                binding = (0, alias.name, None)
            if name in result.imports and result.imports[name] != binding:
                binding = None
            result.imports[name] = binding
    # A module assignment can replace an imported function or a local
    # definition. Suppress that lookup on all paths instead of guessing order.
    for stmt in tree.body:
        if isinstance(stmt, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
            for target in targets:
                for node in ast.walk(target):
                    if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                        result.imports[node.id] = None
    data = dict(symbols=result.symbols, classes=result.classes, calls=result.calls, imports=result.imports,
                bases=result.bases, shadows=result.shadows, statements=sorted(result.statements))
    if include_tests:
        data["body_calls"] = result.body_calls
    return data


if __name__ == "__main__":
    try:
        data = index(sys.stdin.buffer.read().decode("utf-8"), include_tests="--include-tests" in sys.argv,
                     include_helpers="--include-helpers" in sys.argv)
        output = json.dumps(data)
        if len(output) > 512 * 1024:
            sys.exit(2)
        print(output)
    except (SyntaxError, ValueError, RecursionError, MemoryError, OverflowError):
        sys.exit(1)
