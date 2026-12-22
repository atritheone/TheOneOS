"""Inspectable Python projects. Discovery and syntax checking never import project code."""

import ast
import math
import time

from .context import Fault, result, seconds, stamp
from .files import walk
from .journal import Change


def sources(ctx, root, matching="*.py", *, hidden=False):
    if root.is_file():
        if root.suffix.casefold() != ".py":
            raise Fault("python_source_required")
        return [root]
    return [
        p
        for p, *_ in walk(ctx, root, {"matching": matching, "hidden": hidden}, recursive=True, kind="file")
        if p.suffix.casefold() == ".py"
    ]


def inspect(ctx, name, a, paths):
    definitions = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
    diagnostics, rows = [], []
    symbol = a.get("symbol")
    for path in paths:
        ctx.tick()
        location = ctx.display(path)
        raw = ctx.read(path)
        try:
            if name in ("check syntax", "check project"):
                compile(raw, str(path), "exec", dont_inherit=True)
                continue
            tree = ast.parse(raw, filename=location)
        except (SyntaxError, ValueError) as error:
            diagnostics.append(
                {
                    "path": location,
                    "line": getattr(error, "lineno", None),
                    "column": getattr(error, "offset", None),
                    "code": "syntax_error",
                    "message": getattr(error, "msg", str(error)),
                }
            )
            continue
        for node in ast.walk(tree):
            label, kind = None, None
            if name in ("show outline of", "find definition"):
                if isinstance(node, definitions):
                    label, kind = node.name, "class" if isinstance(node, ast.ClassDef) else "function"
                elif (
                    name == "find definition"
                    and isinstance(node, ast.Name)
                    and isinstance(node.ctx, ast.Store)
                ):
                    label, kind = node.id, "assignment"
            elif name == "find references to":
                if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
                    label, kind = node.id, "name"
                elif isinstance(node, ast.Attribute):
                    label, kind = node.attr, "attribute"
            elif name == "show dependencies of":
                if isinstance(node, ast.Import):
                    rows.extend(
                        {"path": location, "name": entry.name, "line": node.lineno, "kind": "import"}
                        for entry in node.names
                    )
                if isinstance(node, ast.ImportFrom):
                    label, kind = "." * node.level + (node.module or ""), "from"
            if label and (not symbol or symbol == label):
                rows.append(
                    {
                        "path": location,
                        "name": label,
                        "line": node.lineno,
                        "byte_column": node.col_offset + 1,
                        "end_line": node.end_lineno,
                        "kind": kind,
                    }
                )
    rows.sort(key=lambda r: (r["path"], r["line"]))
    return result(
        diagnostics + rows,
        "syntax_error" if diagnostics else "checked",
        status="failed" if diagnostics else "ok",
        checked=len(paths),
        failures=len(diagnostics),
        resolution="lexical" if symbol else "syntax",
    )


def format_project(ctx, paths, preview):
    tx = Change(ctx, "format project")
    for path in paths:
        before = ctx.read(path)
        endings = b"\r\n" if b"\r\n" in before else b"\n"
        after = endings.join(s.rstrip(b" \t") for s in before.splitlines()) + (endings if before else b"")
        try:
            if ast.dump(ast.parse(before)) != ast.dump(ast.parse(after)):
                raise Fault("format_would_change_program", path=ctx.display(path))
        except SyntaxError as e:
            raise Fault(
                "syntax_error", e.msg, path=ctx.display(path), line=e.lineno, column=e.offset
            ) from None
        tx.put(path, after, replace=True)
    return tx.finish(preview)


def run_programs(ctx, root, paths, duration):
    from .jobs import run

    if not ctx.host:
        raise Fault("provider_unavailable", provider="runner")
    if not paths:
        raise Fault("no_tests")
    if len(paths) > 32:
        raise Fault("selection_too_large")
    end = time.monotonic() + duration
    known = {p: ctx.record(p) for p in paths}
    rows = []
    for path in paths:
        ctx.tick()
        remaining = math.ceil(end - time.monotonic())
        if remaining <= 0:
            raise Fault("timed_out", status="timed_out")
        ctx.recheck({path: known[path]})
        output = run(ctx, {"path": ctx.display(path), "cwd": ctx.display(root), "seconds": remaining})
        rows.append(
            {
                "path": ctx.display(path),
                "status": output.status,
                "job": output.data.get("job"),
                "exit": output.data.get("exit"),
                "output": output.items,
            }
        )
    ctx.versions.clear()
    return rows


def perform(ctx, name, a, incoming):
    if name == "show failed tests":
        return result(ctx.failures, "failures")
    if name == "show build outputs":
        return result(ctx.outputs, "outputs")
    root = ctx.resolve(a.get("path", "."))
    if not stamp(root):
        raise Fault("not_found", path=ctx.display(root))
    if name == "build project":
        program = root / "build.py"
        if not program.is_file():
            raise Fault("provider_unavailable", "This project has no build.py entry point.")
        existing = {p: stamp(p) for p, *_ in walk(ctx, root, {}, recursive=True, kind="file")}
        rows = run_programs(ctx, root, [program], seconds(a, 120))
        ctx.outputs = [
            {"path": ctx.display(p), "size": info.st_size}
            for p, _, _, info in walk(ctx, root, {}, recursive=True, kind="file")
            if stamp(p) != existing.get(p)
        ]
        return result(rows, "build", status=rows[0]["status"])
    if name in ("run tests in", "list tests in"):
        matching = a.get("matching", "*.py")
        if not any(ch in matching for ch in "*?["):
            matching = "*" + matching + "*"
        paths = [
            p
            for p in sources(ctx, root, matching)
            if p.name.startswith("test") or p.name.endswith("_test.py")
        ]
        if name == "list tests in":
            return result([{"path": ctx.display(p), "name": p.name, "runner": "python"} for p in paths])
        rows = run_programs(ctx, root, paths, seconds(a, 120))
        ctx.failures = [r for r in rows if r["status"] != "ok"]
        return result(
            rows,
            "tests_failed" if ctx.failures else "tests_passed",
            status="failed" if ctx.failures else "ok",
        )
    revealed = name == "check syntax" and (
        getattr(ctx, "revealed", False) or getattr(ctx.host, "SHOWHIDDEN", False)
    )
    paths = sources(ctx, root, matching=None if name == "check syntax" else "*.py", hidden=revealed)
    if name == "show project":
        return result(
            [
                {
                    "path": ctx.display(root),
                    "language": "python" if paths else None,
                    "sources": len(paths),
                    "build": "build.py" if (root / "build.py").is_file() else None,
                }
            ]
        )
    if not paths:
        raise Fault("no_python_files")
    if name == "format project":
        return format_project(ctx, paths, a.get("preview"))
    return inspect(ctx, name, a, paths)
