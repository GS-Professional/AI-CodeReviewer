"""Parse one source blob in a short-lived isolated interpreter. Never import it."""
import ast
import json
import sys

DEFINITIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


def _bindings(node):
    """Conservatively identify names that may shadow module-level callees."""
    names = set()
    stack = list(ast.iter_child_nodes(node))
    while stack:
        child = stack.pop()
        if isinstance(child, DEFINITIONS):
            names.add(child.name)
            continue
        if isinstance(child, ast.Lambda):
            continue
        if isinstance(child, ast.arg):
            names.add(child.arg)
        elif isinstance(child, ast.Name) and isinstance(child.ctx, ast.Store):
            names.add(child.id)
        elif isinstance(child, ast.alias):
            names.add(child.asname or child.name.split(".")[0])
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


class Index(ast.NodeVisitor):
    def __init__(self):
        self.scope = []
        self.name_chars = 0
        self.symbols = []
        self.calls = []
        self.imports = {}
        self.statements = set()
        self.shadowed = []
        self.receiver = None

    def visit(self, node):
        if isinstance(node, ast.stmt) and not isinstance(node, DEFINITIONS):
            self.statements.add(node.lineno)
        return super().visit(node)

    def definition(self, node):
        parent = self.scope[-1] if self.scope else None
        self.scope.append(node)
        start = min([node.lineno] + [d.lineno for d in node.decorator_list])
        name = ".".join(item.name for item in self.scope)
        self.name_chars += len(name)
        if self.name_chars > 512 * 1024:
            raise ValueError("Symbol index exceeds budget")
        self.symbols.append((name, start, node.end_lineno))
        previous = self.receiver
        self.receiver = None
        function = not isinstance(node, ast.ClassDef)
        if function:
            self.shadowed.append(_bindings(node))
            params = node.args.posonlyargs + node.args.args
            if isinstance(parent, ast.ClassDef) and params and params[0].arg in ("self", "cls"):
                self.receiver = (params[0].arg, name.rpartition(".")[0])
        self.generic_visit(node)
        if function:
            self.shadowed.pop()
        self.receiver = previous
        self.scope.pop()

    visit_FunctionDef = visit_AsyncFunctionDef = visit_ClassDef = definition

    def visit_Call(self, node):
        name = _dotted(node.func)
        if name:
            first, _, rest = name.partition(".")
            if self.receiver and first == self.receiver[0] and rest:
                name = f"{self.receiver[1]}.{rest}"
            elif any(first in names for names in self.shadowed):
                name = None
        if name:
            self.name_chars += len(name)
            if self.name_chars > 512 * 1024:
                raise ValueError("Call index exceeds budget")
            self.calls.append((name, node.lineno, node.end_lineno))
        self.generic_visit(node)


def index(source):
    tree = ast.parse(source)
    result = Index()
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
    return dict(symbols=result.symbols, calls=result.calls, imports=result.imports,
                statements=sorted(result.statements))


if __name__ == "__main__":
    try:
        data = index(sys.stdin.buffer.read().decode("utf-8"))
        output = json.dumps(data)
        if len(output) > 512 * 1024:
            sys.exit(2)
        print(output)
    except (SyntaxError, ValueError, RecursionError, MemoryError, OverflowError):
        sys.exit(1)
