"""Focused Python search results. Never import or run the project."""

import ast
import re
from collections import Counter
from itertools import groupby

import windows_brick as brick

from .render import cost


def owners(module, numbers):
    """Pair ordered line numbers with their innermost source declaration."""
    pending = iter(module.defs)
    following = next(pending, None)
    stack = []
    for line in numbers:
        while following and following[2] <= line:
            stack.append(following)
            following = next(pending, None)
        while stack and stack[-1][3].end_lineno < line:
            stack.pop()
        yield line, stack[-1] if stack else None


class Excerpts:
    """All matching lines are mandatory. Only supplemental source is budgeted."""

    def __init__(self, ctx, matches):
        self.ctx = ctx
        self.rows = {}
        self.extra = max(0, 160 - matches)
        self.remaining = 1600
        self.deferred = 0
        self.callers = Counter()
        self.imports = set()
        self.methods = set()

    def include(self, module, lines, role):
        label = self.ctx.display(module.path)
        fresh = [i for i in lines if (label, i) not in self.rows
                 and (role == "match" or module.lines[i - 1].strip())]
        if role != "match" and fresh:
            # Bound work even for very large declarations or generated files.
            if (len(fresh) > self.extra
                    or sum(len(module.lines[i - 1]) for i in fresh) > 12000):
                self.deferred += 1
                return
            size = sum(4 + cost(module.lines[i - 1]) for i in fresh)
            if size > self.remaining:
                self.deferred += 1
                return
            self.remaining -= size
            self.extra -= len(fresh)
        for line, decl in owners(module, fresh):
            self.rows[label, line] = dict(path=label, line=line, owner=decl[0] if decl else "<module>",
                                          role=role, text=module.lines[line - 1])

    def calls(self, module, lines, trace):
        """Keep short, multiline calls readable without adding matches to reducers."""
        starts = {n for n in lines if "(" in module.lines[n - 1] and ")" not in module.lines[n - 1]}
        if not starts:
            return
        label = self.ctx.display(module.path)
        for node in ast.walk(module.tree):
            if not isinstance(node, ast.Call) or node.lineno not in starts:
                continue
            line, end = node.lineno, node.end_lineno
            if not 0 < end - line <= 8 or any((label, n) in self.rows for n in range(line + 1, end + 1)):
                continue
            if trace:
                self.include(module, range(line + 1, end + 1), "context")
            else:
                tail = module.lines[line:end]
                if sum(map(len, tail)) <= 1024:
                    self.rows[label, line]["continuation"] = tail
            starts.remove(line)
            if not starts:
                break

    def conditions(self, module, lines):
        """Keep short guard bodies and any immediately preceding early exit."""
        if not lines:
            return
        branch = set()
        constants = set()
        previous = None
        for node in ast.walk(module.tree):
            if not isinstance(node, (ast.If, ast.While)):
                continue
            start, end = node.lineno, node.body[-1].end_lineno
            if not lines.isdisjoint(range(start, node.test.end_lineno + 1)):
                if end - start > 6:
                    end = node.body[0].end_lineno
                if end - start <= 6:
                    branch.update(range(start, end + 1))
                    tests = [node.test]
                    if (previous and previous.col_offset == node.col_offset
                            and 0 < start - previous.end_lineno <= 2):
                        branch.update(range(previous.lineno, previous.end_lineno + 1))
                        tests.append(previous.test)
                    for test in tests:
                        constants.update(n.id for n in ast.walk(test) if isinstance(n, ast.Name) and n.id.isupper())
            if (isinstance(node, ast.If) and not node.orelse and node.end_lineno - node.lineno <= 6
                    and isinstance(node.body[-1], (ast.Return, ast.Raise, ast.Continue, ast.Break))):
                previous = node
        self.include(module, sorted(branch), "context")
        definitions(self, module, constants & module.constants.keys())


def statement_lines(module, lines):
    """Keep a matched statement and its guard together in long routines."""
    for node in ast.walk(module.tree):
        if isinstance(node, (ast.If, ast.While)):
            start, end = node.lineno, node.test.end_lineno
            # An elif has its own condition. Only consider this branch.
            stop = node.body[-1].end_lineno
            if end - start <= 6 and any(start <= n <= stop for n in lines):
                yield from range(start, end + 1)
                if stop - end <= 8 and any(start <= n <= end for n in lines):
                    yield from range(end + 1, stop + 1)
        elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.Return, ast.Raise, ast.Expr)):
            start, end = node.lineno, node.end_lineno
            limit = 6 if isinstance(node, ast.Expr) else 16
            if 0 < end - start <= limit and not lines.isdisjoint(range(start, end + 1)):
                yield from range(start, end + 1)


def dependencies(excerpts, module, lines, anchors):
    """Follow names actually used in the selected source, not every import."""
    helpers = set()
    for node in ast.walk(module.tree):
        if getattr(node, "lineno", None) not in lines:
            continue
        if isinstance(node, ast.Call):
            fn = node.func
            if isinstance(fn, ast.Name) and node.lineno in anchors:
                helpers.add(fn.id)
            elif isinstance(fn, ast.Attribute):
                excerpts.methods.add(fn.attr)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id.isupper():
            helpers.add(node.id)
    # Local definitions take precedence over unrelated same-name functions.
    # Never import a source file or follow a reference outside the search.
    local = helpers & (module.names.keys() | module.constants.keys())
    definitions(excerpts, module, local)
    for name in helpers - local:
        for node, alias in module.imports.get(name, ()):
            if isinstance(node, ast.ImportFrom) and node.module:
                excerpts.imports.add((node.module.rsplit(".", 1)[-1], alias.name))


def definitions(excerpts, module, helpers):
    for name in sorted(helpers):
        for _, kind, start, node in module.names.get(name, ()):
            if kind == "class":
                excerpts.include(module, range(start, min(node.end_lineno, start + 3) + 1), "related")
                for child in node.body:
                    if (isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
                            and (child.name in excerpts.methods or child.name == "__init__")):
                        end = min(child.end_lineno, child.lineno + 20)
                        excerpts.include(module, range(child.lineno, end + 1), "related")
            else:
                end = node.end_lineno if node.end_lineno - start <= 12 else start
                excerpts.include(module, range(start, end + 1), "related")
        for node in module.constants.get(name, ()):
            # Include local constants used to compose this value.
            constants = [node]
            for ref in ast.walk(node):
                if isinstance(ref, ast.Name) and isinstance(ref.ctx, ast.Load):
                    constants.extend(module.constants.get(ref.id, ()))
            for value in constants:
                end = min(value.end_lineno, value.lineno + 8)
                excerpts.include(module, range(value.lineno, end + 1), "related")


def scope(ctx, args):
    root = ctx.resolve(args["path"])
    if root.is_dir():
        for path, *_ in brick.walk(ctx, root, args, recursive=True, kind="file"):
            if path.suffix.lower() == ".py":
                yield path
    elif root.suffix.lower() == ".py":
        yield root


def related(ctx, index, args, excerpts):
    """Look for one lexical hop, within the same path and file filters."""
    needles = tuple(n.encode() for n in excerpts.callers)
    for path in scope(ctx, args):
        ctx.tick()
        helpers = {name for stem, name in excerpts.imports if path.stem == stem}
        if not needles and not helpers:
            continue
        # Avoid parsing unrelated modules. Always open through the checked
        # reader, even if the AST or the request's source bytes were cached.
        raw = ctx.read(path)
        if not helpers and not any(n in raw for n in needles):
            continue
        try:
            module = index.resolve(ctx, path, raw)
        except (SyntaxError, ValueError):
            excerpts.deferred += 1
            continue
        calls = set()
        if excerpts.callers:
            for node in ast.walk(module.tree):
                if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                        and node.func.id in excerpts.callers):
                    calls.add(node.lineno)
                    excerpts.callers[node.func.id] += 1
        label = ctx.display(path)
        unseen = sorted(line for line in calls if (label, line) not in excerpts.rows)
        excerpts.include(module, unseen, "caller")
        included = [line for line in unseen if (label, line) in excerpts.rows]
        for line, decl in owners(module, included):
            if (decl and decl[3].end_lineno - decl[2] <= 12
                    and module.lines[line - 1].lstrip().startswith("return ")):
                excerpts.include(module, range(decl[2], decl[3].end_lineno + 1), "context")
        excerpts.calls(module, included, True)
        definitions(excerpts, module, helpers)


def expand(excerpts, module, lines, term, wide, definition, fragment):
    near = set()
    references = set()
    windows = set()
    anchors = set(lines)
    # A literal can occur in many unrelated routines. Follow dependencies
    # of the matching statements, not of every nearby statement as well.
    value = term.upper() in module.constants or bool(re.fullmatch(r"[+-]?\d+(?:\.\d+)?", term))
    sites = list(owners(module, lines))
    frequency = Counter(d[2] for _, d in sites if d)
    for line, decl in sites:
        start, end = (decl[2], decl[3].end_lineno) if decl else (1, len(module.lines))
        exact = decl and decl[3].name.casefold() == term
        if definition and not exact:
            # The search already includes every spelling of the name. Don't
            # expand each caller's own dependencies or its unrelated body.
            references.add(line)
            continue
        if decl and decl[1] != "method" and "." not in decl[0] and (not exact or fragment):
            excerpts.callers.setdefault(decl[3].name, 0)
        # Short declarations are more useful whole. Fall back to windows for
        # broad terms and long functions. The match itself is always retained.
        named = decl and len(term) >= 4 and term in decl[3].name.casefold()
        limit = 16
        if exact:
            limit = 96
        elif named:
            limit = 32
        elif not value and frequency[start] > 1:
            limit = min(48, 16 + 8 * frequency[start])
        if decl and (not wide or exact or named) and end - start <= limit:
            near.update(range(start, end + 1))
            # Tracing a class already shows its methods. Following every
            # helper used by every method can swamp the class itself.
            if exact and decl[1] != "class":
                anchors.update(range(start, end + 1))
            continue
        if (value and not decl) or module.lines[line - 1].lstrip().startswith(("global ", "nonlocal ")):
            continue
        radius = 1 if wide else 2 if value else 3
        near.update(range(max(start, line - radius), min(end, line + radius) + 1))
        windows.add(line)
    if windows and not wide:
        near.update(statement_lines(module, windows))
    excerpts.include(module, sorted(near), "context")
    if not wide:
        excerpts.conditions(module, references)
    if near and (not wide or definition):
        dependencies(excerpts, module, near, anchors)


def suggestions(ctx, index, args):
    """On a missed composite identifier, suggest sites without inventing hits."""
    term = args.get("term", "")
    if (args.keys() - {"term", "path", "trace", "sites", "matching", "hidden", "except"}
            or len(term) > 96 or not re.fullmatch(r"[\w ]+", term)):
        return []
    parts = re.split(r"[_ ]+", term.casefold())
    if not 2 <= len(parts) <= 4 or not all(parts):
        return []
    terms = {t for t in parts if len(t) >= 3}
    # With just one distinctive component, require an exact declaration
    # in the file. A short prefix alone is not evidence for a suggestion.
    single = next(iter(terms)) if len(terms) == 1 else None
    if not terms or single and (not args.get("trace") or len(single) < 5):
        return []
    spellings, hints = [], []
    for path in scope(ctx, args):
        ctx.tick()
        raw = ctx.read(path)
        stem = path.stem.casefold()
        text = raw.decode("utf-8-sig").casefold()
        if not all(t in stem or t in text for t in terms):
            continue
        try:
            module = index.resolve(ctx, path, raw)
        except (SyntaxError, ValueError):
            continue
        if single and not any(d[3].name.casefold() == single for d in module.defs):
            continue
        candidates = (i for i, s in enumerate(module.lines, 1)
                      if len(s) <= 180 and any(t in s.casefold() for t in terms))
        for n, decl in owners(module, candidates):
            owner = decl[0] if decl else "<module>"
            line = module.lines[n - 1]
            words = re.findall(r"\w+", line.casefold())
            same_name = single in words if single else any(all(t in word for t in terms) for word in words)
            if same_name:
                spellings.append(dict(path=ctx.display(path), line=n, owner=owner, text=line))
                if len(spellings) == 12:
                    return spellings
            elif (not single and args.get("trace") and not spellings and len(hints) < 12
                  and all(t in (stem + " " + owner + " " + line).casefold() for t in terms)):
                hints.append(dict(path=ctx.display(path), line=n, owner=owner, text=line))
    return spellings or hints


def evidence(ctx, index, args):
    options = {"matching": "*.py", **args}
    matches = brick.collect(ctx, brick.search_files(ctx, options), ctx.started)
    if matches.status != "ok":
        return matches
    excerpts = Excerpts(ctx, len(matches.items))
    trace = args.get("trace") and not matches.data.get("limited")
    if not matches.items and ctx.search_hints and not matches.data.get("limited"):
        hints = suggestions(ctx, index, options)
        if hints:
            matches.data["suggestions"] = hints
    wide = len(matches.items) > 12
    literal = term = args.get("term", "").casefold()
    # A search such as "run(" or "def run" still targets run's body. Keep
    # the original literal for hits and find calls whose spelling differs.
    if trace and not args.get("pattern"):
        name = re.fullmatch(r"(?:(?:async\s+)?def\s+|class\s+)?(\w+)\s*(?:\(\s*\)?)?", literal.strip())
        if name and name[1].isidentifier():
            term = name[1]
    definition = trace and term.isidentifier() and any(
        (m := re.match(r"\s*(?:async\s+def|def|class)\s+(\w+)", r["text"])) and m[1].casefold() == term
        for r in matches.items
    )
    for label, rows in groupby(matches.items, lambda r: r["path"]):
        path = ctx.resolve(label)
        if path.suffix.lower() != ".py":
            raise brick.Fault("python_source_required", path=label)
        module = index.load(ctx, path)
        lines = []
        for row in rows:
            # Literal searches split on LF. Do not attach the wrong AST
            # owner if a file also uses bare CR as a line separator.
            if module.lines[row["line"] - 1] != row["text"]:
                raise brick.Fault("invalid_line_endings", path=label)
            lines.append(row["line"])
        excerpts.include(module, lines, "match")
        if trace:
            expand(excerpts, module, lines, term, wide, definition, term != literal)
        if not matches.data.get("limited"):
            excerpts.calls(module, lines, trace)
    if trace and (not wide or definition) and (excerpts.callers or excerpts.imports):
        if len(excerpts.callers) + len(excerpts.imports) <= 32:
            related(ctx, index, options, excerpts)
            if excerpts.callers and not excerpts.deferred:
                matches.data["bare_calls"] = dict(excerpts.callers)
        else:
            excerpts.deferred += 1
    if excerpts.deferred:
        matches.data["deferred"] = excerpts.deferred
    rows = [excerpts.rows[key] for key in sorted(excerpts.rows)]
    return brick.result(rows, "trace" if args.get("trace") else "sites", schema="context", **matches.data)
