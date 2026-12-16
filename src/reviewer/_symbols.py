"""Parse one source blob in a short-lived isolated interpreter. Never import it."""
import ast
import json
import sys


class Index(ast.NodeVisitor):
    def __init__(self):
        self.scope = []
        self.name_chars = 0
        self.symbols = []
        self.calls = []
        self.imports = {}

    def definition(self, node):
        self.scope.append(node.name)
        start = min([node.lineno] + [d.lineno for d in node.decorator_list])
        name = ".".join(self.scope)
        self.name_chars += len(name)
        if self.name_chars > 512 * 1024:
            raise ValueError("Symbol index exceeds budget")
        self.symbols.append((name, start, node.end_lineno))
        self.generic_visit(node)
        self.scope.pop()

    visit_FunctionDef = visit_AsyncFunctionDef = visit_ClassDef = definition

    def visit_Call(self, node):
        target = node.func
        if isinstance(target, ast.Name):
            name = target.id
        elif isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name):
            name = f"{target.value.id}.{target.attr}"
        else:
            name = None
        if name:
            self.calls.append((name, node.lineno, node.end_lineno))
        self.generic_visit(node)


def index(source):
    tree = ast.parse(source)
    result = Index()
    result.visit(tree)
    for stmt in tree.body:
        if isinstance(stmt, ast.ImportFrom):
            for alias in stmt.names:
                name = alias.asname or alias.name
                result.imports[name] = (stmt.level, stmt.module or "", alias.name)
        elif isinstance(stmt, ast.Import):
            for alias in stmt.names:
                if alias.asname or "." not in alias.name:
                    result.imports[alias.asname or alias.name] = (0, alias.name, None)
    return dict(symbols=result.symbols, calls=result.calls, imports=result.imports)


if __name__ == "__main__":
    try:
        data = index(sys.stdin.buffer.read().decode("utf-8"))
        output = json.dumps(data)
        if len(output) > 512 * 1024:
            sys.exit(2)
        print(output)
    except (SyntaxError, ValueError, RecursionError, MemoryError, OverflowError):
        sys.exit(1)
