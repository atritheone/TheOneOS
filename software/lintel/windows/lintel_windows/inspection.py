"""Static Python analysis and bounded, per-connection snapshots of read results."""

import ast
import base64
import builtins
import copy
import difflib
import json
import re
import threading
import time
from collections import Counter, OrderedDict, defaultdict, deque
from fnmatch import fnmatchcase
from functools import cached_property
from itertools import groupby

import windows_brick as brick
from windows_brick import Fault, encode, result
from .output import cost

BEHAVIOR = {"show calls made by", "show conditions in", "show return statements of",
            "show error handling in", "show assignments to", "show uses of"}


def signature(qualified, node):
    if isinstance(node, ast.ClassDef):
        bases = [ast.unparse(n) for n in (*node.bases, *node.keywords)]
        return "class " + qualified + ("(" + ", ".join(bases) + ")" if bases else "")
    prefix = "async " if isinstance(node, ast.AsyncFunctionDef) else ""
    suffix = " -> " + ast.unparse(node.returns) if node.returns else ""
    return prefix + qualified + "(" + ast.unparse(node.args) + ")" + suffix


def expressions(node):
    """Yield dependencies, without traversing bodies of nested declarations."""
    pending = [node]
    while pending:
        item = pending.pop()
        if item is not node and isinstance(item, brick.DECLARATIONS):
            continue
        yield item
        pending.extend(reversed(list(ast.iter_child_nodes(item))))


class SourcePool:
    """Bounded request-local bytes shared by independent read branches."""
    limit = 8 * 1024 * 1024

    def __init__(self, index, batch=False):
        self.index = index
        self.entries = OrderedDict()
        self.lock = threading.Lock()
        self.size = 0
        self.batch = batch
        self.last_scan = None

    def scan(self, ctx, name, args, provider):
        """Share one exhausted, verified scan between adjacent projections."""
        key = name, brick.encode(sorted((k, v) for k, v in args.items() if k not in brick.SEARCH_PROJECTIONS))
        cached = self.last_scan
        if cached and cached[0] == key:
            _, rows, code, schema, data, versions = cached
            ctx.tick()
            ctx.recheck(versions)
            for path, stamp in versions.items():
                ctx.record(path, stamp)
            return result(list(rows), code, schema=schema, **data)
        self.last_scan = None
        answer = provider()
        if answer.status != "ok":
            return answer
        stream, schema = answer.items, answer.schema

        def capture():
            rows, size = [], 0
            for row in stream:
                if rows is not None:
                    size += len(brick.encode(row))
                    if size > 2 * 1024 * 1024 or len(rows) >= 8192:
                        rows = None
                    else:
                        rows.append(row)
                yield row
            if (rows is not None and answer.status == "ok" and not ctx.links
                    and not answer.data.get("limited") and not answer.data.get("skipped")):
                self.last_scan = key, rows, answer.code, schema, dict(answer.data), dict(ctx.versions)

        answer.items = capture()
        return answer

    def put(self, ctx, path, raw):
        if len(raw) > self.limit:
            return
        with self.lock:
            if path in self.entries:
                self.size -= len(self.entries.pop(path)[1])
            while self.entries and (self.size + len(raw) > self.limit or len(self.entries) >= 256):
                self.size -= len(self.entries.popitem(last=False)[1][1])
            self.entries[path] = ctx.versions[path], raw
            self.size += len(raw)

    def get(self, ctx, path):
        with self.lock:
            if path not in self.entries:
                return None
            stamp, raw = self.entries[path]
            self.entries.move_to_end(path)
        ctx.tick()
        ctx.record(path, stamp)
        ctx.recheck({path: stamp})
        return raw


class Module:
    def __init__(self, path, raw, tree):
        self.tree = tree
        self.path = path
        self.lines = raw.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n").split("\n")
        self.imports = defaultdict(list)
        self.constants = defaultdict(list)
        for node in self.tree.body:
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                for alias in node.names:
                    key = alias.asname or alias.name.split(".")[0]
                    self.imports[key].append((node, alias))
            if isinstance(node, (ast.Assign, ast.AnnAssign)):
                for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                    if isinstance(target, ast.Name):
                        self.constants[target.id].append(node)
        # Index in the same breadth-first walk used for cache accounting.
        # Keep AST nodes, never rendered rows or previously authorised paths.
        outline, definitions, imports = [], [], []
        references = defaultdict(list)
        count = 0
        for node in ast.walk(tree):
            count += 1
            if isinstance(node, brick.DECLARATIONS):
                outline.append(node)
                definitions.append(node)
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                imports.append(node)
            elif isinstance(node, ast.Name):
                if isinstance(node.ctx, ast.Store):
                    definitions.append(node)
                elif isinstance(node.ctx, ast.Load):
                    references[node.id].append(node)
            elif isinstance(node, ast.Attribute):
                references[node.attr].append(node)
        tree._brick_nodes = {"show outline of": outline, "find definition": definitions,
                             "show dependencies of": imports}
        tree._brick_references = dict(references)
        self.weight = len(raw) * 6 + 672 * count + 160 * len(references)

    @cached_property
    def defs(self):
        return sorted(brick.declarations(self.tree), key=lambda d: d[2])

    @cached_property
    def names(self):
        names = defaultdict(list)
        for decl in self.defs:
            names[decl[0]].append(decl)
        return names

    def select(self, symbol):
        return [d for d in self.defs if symbol in (d[0], d[3].name)]


class Index:
    """A content-verified LRU. Every lookup still opens the authorized path."""
    def __init__(self):
        self.entries = OrderedDict()
        self.size = 0
        self.lock = threading.Lock()

    def resolve(self, ctx, path, raw):
        digest = brick.digest(raw)
        with self.lock:
            cached = self.entries.get(path)
            if cached and cached.digest == digest:
                self.entries.move_to_end(path)
                if ctx.metrics is not None:
                    ctx.metrics["module_hits"] = ctx.metrics.get("module_hits", 0) + 1
                return cached
        # Parse outside the lock. Readers can continue to use immutable
        # modules for other sources or revisions while this one is built.
        tree = ast.parse(raw, filename=ctx.display(path))
        module = Module(path, raw, tree)
        module.digest = digest
        ctx.tick()
        limit = 16 * 1024 * 1024
        with self.lock:
            old = self.entries.pop(path, None)
            if old:
                self.size -= old.weight
            if module.weight > limit:
                return module
            while self.entries and (len(self.entries) >= 512 or self.size + module.weight > limit):
                self.size -= self.entries.popitem(last=False)[1].weight
            self.entries[path] = module
            self.size += module.weight
        return module

    def parse(self, ctx, path, raw):
        try:
            return self.resolve(ctx, path, raw).tree
        except UnicodeDecodeError:
            # Plain AST consumers also support Python encoding declarations.
            return ast.parse(raw, filename=ctx.display(path))

    def load(self, ctx, path):
        try:
            return self.resolve(ctx, path, ctx.read(path))
        except (SyntaxError, ValueError) as exc:
            raise Fault("syntax_error", str(exc), path=ctx.display(path), line=getattr(exc, "lineno", None)) from None


def named(node, field):
    if isinstance(node, ast.Name):
        return node.id == field
    if isinstance(node, ast.Attribute):
        return node.attr == field or "." in field and ast.unparse(node) == field
    if isinstance(node, (ast.Tuple, ast.List)):
        return any(named(child, field) for child in node.elts)
    if isinstance(node, ast.Starred):
        return named(node.value, field)
    return False


def spans(name, node, field, lines):
    if name == "show conditions in":
        if isinstance(node, (ast.If, ast.While)):
            # Include a closing parenthesis and colon on a separate line.
            end = node.test.end_lineno
            for line in range(end + 1, node.body[0].lineno + 1):
                if lines[line - 1].lstrip().startswith((")", ":")):
                    end = line
            yield node.lineno, end
        elif isinstance(node, ast.Assert):
            yield node.lineno, node.test.end_lineno
        elif isinstance(node, ast.IfExp):
            yield node.test.lineno, node.test.end_lineno
        elif isinstance(node, ast.comprehension):
            for test in node.ifs:
                yield test.lineno, test.end_lineno
        elif isinstance(node, ast.Match):
            yield node.lineno, node.subject.end_lineno
        elif isinstance(node, ast.match_case):
            yield node.pattern.lineno, (node.guard or node.pattern).end_lineno
    elif name == "show error handling in":
        if isinstance(node, (ast.Try, ast.TryStar)):
            yield node.lineno, node.lineno
            for body, keyword in ((node.orelse, "else"), (node.finalbody, "finally")):
                if body:
                    for line in range(body[0].lineno, node.lineno, -1):
                        if lines[line - 1].lstrip().startswith(keyword):
                            yield line, body[-1].end_lineno
                            break
        elif isinstance(node, ast.ExceptHandler):
            yield node.lineno, node.end_lineno
        elif isinstance(node, ast.Raise):
            yield node.lineno, node.end_lineno
    elif name == "show assignments to":
        if isinstance(node, ast.Assign) and any(named(t, field) for t in node.targets):
            yield node.lineno, node.end_lineno
        elif isinstance(node, (ast.AnnAssign, ast.AugAssign, ast.NamedExpr)) and named(node.target, field):
            yield node.lineno, node.end_lineno
    elif name == "show uses of":
        if (isinstance(node, (ast.Name, ast.Attribute)) and isinstance(node.ctx, ast.Load)
                and named(node, field)):
            yield node.lineno, node.end_lineno
        elif isinstance(node, ast.AugAssign) and named(node.target, field):
            yield node.target.lineno, node.target.end_lineno
    elif ((name == "show calls made by" and isinstance(node, ast.Call))
          or (name == "show return statements of" and isinstance(node, ast.Return))):
        yield node.lineno, node.end_lineno


def body_nodes(root):
    pending = list(root.body)
    while pending:
        node = pending.pop()
        if isinstance(node, (*brick.DECLARATIONS, ast.Lambda)):
            continue
        yield node
        pending.extend(ast.iter_child_nodes(node))


def behavior(ctx, index, name, args):
    """Static source lines only. A scoped query excludes nested declarations."""
    path = ctx.resolve(args["path"])
    if path.suffix.casefold() != ".py":
        raise Fault("python_source_required", path=ctx.display(path))
    module = index.load(ctx, path)
    if symbol := args.get("symbol"):
        found = module.select(symbol)
        if not found:
            raise Fault("definition_not_found", symbol=symbol)
        if len(found) > 1:
            return result([dict(path=ctx.display(path), name=q, line=n) for q, _, n, _ in found],
                          "ambiguous_definition", status="failed")
        root = found[0][3]
        nodes = body_nodes(root)
    else:
        nodes = ast.walk(module.tree)
    ranges = []
    for node in nodes:
        ctx.tick()
        ranges.extend(spans(name, node, args.get("field"), module.lines))
    rows, end, seen = [], 0, set()
    for start, stop in sorted(ranges):
        if stop > end:
            if len(rows) + stop - max(start, end + 1) + 1 > brick.LIMITS["rows"]:
                raise Fault("limit_exceeded", limit="rows")
            rows.extend(source(ctx, module, max(start, end + 1), stop, seen))
            end = stop
    return result(rows, "behavior", schema="context")


def imported(ctx, load, module, node, alias, suffix):
    """Look only in the local source tree. No sys.path, external packages or imports."""
    base = module.path.parent
    if isinstance(node, ast.ImportFrom):
        parts = (node.module or "").split(".") if node.module else []
        for _ in range(max(0, node.level - 1)):
            base = base.parent
        member = alias.name + suffix
        if not parts and suffix:
            parts, member = [alias.name], suffix[1:]
    else:
        parts = alias.name.split(".")
        member = suffix.lstrip(".")
        if not alias.asname and len(parts) > 1:
            member = member.removeprefix(".".join(parts[1:]) + ".")
    if not parts or not member:
        return None, member
    root = getattr(ctx, "workspace", ctx.cwd)
    roots = [base] if getattr(node, "level", 0) else [base, root]
    for parent in dict.fromkeys(roots):
        stem = parent.joinpath(*parts)
        if not brick.inside(stem, root):
            continue
        for path in (stem.with_suffix(".py"), stem / "__init__.py"):
            try:
                candidate = ctx.resolve(ctx.display(path), links=False)
                if ctx.record(candidate):
                    return load(candidate), member
            except (FileNotFoundError, NotADirectoryError):
                continue
            except Fault as exc:
                if exc.code != "not_found":
                    raise
    return None, member


def note(ctx, module, line, text):
    return dict(path=ctx.display(module.path), line=line, note=text)


def source(ctx, module, start, end, seen):
    label = ctx.display(module.path)
    for line in range(start, end + 1):
        if (label, line) not in seen:
            seen.add((label, line))
            yield dict(path=label, line=line, text=module.lines[line - 1])


def uses(module, decl):
    qualified, kind, _, node = decl
    local = {n.arg for n in expressions(node) if isinstance(n, ast.arg)}
    local.update(n.id for n in expressions(node) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store))
    local.update(n.name for n in expressions(node) if isinstance(n, ast.ExceptHandler) and n.name)
    for n in expressions(node):
        if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name):
            base = n.value.id
            if base in ("self", "cls") and kind == "method":
                yield qualified.rpartition(".")[0] + "." + n.attr, ""
            elif base in module.imports and base not in local:
                yield base, "." + n.attr
        elif isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and n.id not in local:
            if n.id in module.names or n.id in module.constants or n.id in module.imports or not hasattr(builtins, n.id):
                yield n.id, ""


def related(ctx, load, module, decl, depth, options):
    """Each edge is a lexical candidate, never a claim about runtime dispatch."""
    owner = decl[0]
    for name, suffix in dict.fromkeys(uses(module, decl)):
        ctx.tick()
        target, member = module, name
        imports = module.imports.get(name, ())
        if len(imports) + len(module.names.get(name, ())) + len(module.constants.get(name, ())) > 1:
            yield note(ctx, module, decl[2], f"{owner} ambiguous {name}"), None
            continue
        if imports:
            node, alias = imports[0]
            yield note(ctx, module, node.lineno, f"{owner} uses {ast.unparse(node)}"), None
            if not depth:
                continue
            target, member = imported(ctx, load, module, node, alias, suffix)
            if target is None:
                if suffix or isinstance(node, ast.ImportFrom):
                    yield note(ctx, module, node.lineno, f"{owner} unresolved {name}{suffix}"), None
                continue
        if not depth:
            continue
        choices = target.names.get(member, ())
        constants = target.constants.get(member, ())
        if len(choices) + len(constants) > 1:
            yield note(ctx, target, 1, f"{owner} ambiguous {member}"), None
        elif choices:
            child = choices[0]
            yield note(ctx, target, child[2], f"{owner} uses " + signature(member, child[3])), (target, child)
        elif constants:
            node = constants[0]
            value = ast.unparse(node) if options.get("constants") else member
            yield note(ctx, target, node.lineno, f"{owner} uses {value}"), None
        else:
            yield note(ctx, module, decl[2], f"{owner} unresolved {name}{suffix}"), None


def inspect(ctx, index, name, args):
    depth = args.get("depth", 1)
    if not 0 <= depth <= 3:
        raise Fault("invalid_range", "Use depth 0 to 3.")
    root = ctx.resolve(args["path"])
    paths = brick.sources(ctx, root)
    if not paths:
        raise Fault("no_python_files")
    # Retain selected modules only. Scanning a tier must not pin every AST.
    selected = {}

    def load(path):
        if path not in selected:
            selected[path] = index.load(ctx, path)
        return selected[path]

    if name != "read context for":
        rows = []
        symbol = args.get("symbol")
        pattern = symbol if symbol and ("*" in symbol or "?" in symbol) else None
        for path in paths:
            module = index.load(ctx, path)
            scopes = module.select(symbol) if symbol and not pattern else None
            for qualified, kind, start, node in module.defs:
                # A pattern selects individual declarations. An exact class
                # name still includes the members inside its original scope.
                if pattern and not fnmatchcase(qualified if "." in pattern else node.name, pattern):
                    continue
                if scopes is not None and not any(s[2] <= start <= s[3].end_lineno for s in scopes):
                    continue
                if name == "show public definitions in" and any(part.startswith("_") for part in qualified.split(".")):
                    continue
                rows.append(note(ctx, module, start, signature(qualified, node)))
        if symbol and not pattern and not rows:
            raise Fault("definition_not_found")
        return result(rows, "signatures", schema="context")

    words = args["symbols"]
    if len(words) % 2 != 1 or any(w != "and" for w in words[1::2]):
        raise Fault("invalid_arguments", "Separate symbols with and.")
    wanted = list(dict.fromkeys(words[::2]))
    candidates = defaultdict(list)
    for path in paths:
        module = index.load(ctx, path)
        ctx.tick()
        for symbol in wanted:
            candidates[symbol].extend((path, d[0], d[2]) for d in module.select(symbol))
            if len(candidates[symbol]) > brick.LIMITS["selection"]:
                raise Fault("limit_exceeded", limit="selection")
    queue = deque()
    rows, seen, extras = [], set(), []
    for symbol in wanted:
        found = candidates[symbol]
        if not found:
            raise Fault("definition_not_found", symbol=symbol)
        if len(found) != 1:
            return result([dict(path=ctx.display(p), name=q, line=n) for p, q, n in found],
                          "ambiguous_definition", status="failed")
        path, qualified, start = found[0]
        module = load(path)
        decl = next((d for d in module.names[qualified] if d[2] == start), None)
        if not decl:
            raise Fault("stale_revision", path=ctx.display(path))
        rows.extend(source(ctx, module, start, decl[3].end_lineno, seen))
        queue.append((module, decl, depth))
        owner = qualified.rpartition(".")[0]
        for parent in module.names.get(owner, ()):
            extras.append([note(ctx, module, parent[2], "owner " + signature(owner, parent[3]))])

    expanded, dependencies = set(), {}
    while queue:
        module, decl, remaining = queue.popleft()
        key = module.path, decl[2]
        if key in expanded:
            continue
        expanded.add(key)
        for row, edge in related(ctx, load, module, decl, remaining, args):
            # A shared dependency has one signature and a list of referring owners.
            owner, link, label = row["note"].partition(" uses ")
            identity = (row["path"], row["line"], label)
            if link and identity in dependencies:
                owners, previous = dependencies[identity]
                if owner not in owners:
                    owners.append(owner)
                    previous["note"] = ", ".join(owners) + link + label
            else:
                if link:
                    dependencies[identity] = ([owner], row)
                extras.append([row])
            if edge:
                target, child = edge
                if args.get("implementations"):
                    extras.append(list(source(ctx, target, child[2], child[3].end_lineno, seen)))
                if remaining > 1:
                    queue.append((target, child, remaining - 1))
    for option, directive in (("callers", "find callers of"), ("references", "find references to")):
        if not args.get(option):
            continue
        for symbol in wanted:
            found = brick.inspect(ctx, directive, {"symbol": symbol.split(".")[-1]}, paths)
            if found.status != "ok":
                return found
            for r in found.items:
                label = option[:-1] + " of " + symbol
                if "caller" in r:
                    label += " in " + r["caller"]
                extras.append([dict(path=r["path"], line=r["line"], note=label + " byte " + str(r["byte_column"]))])

    budget = args.get("budget")
    if budget:
        budget -= sum(cost(r["text"]) + 1 for r in rows)
    delivered, deferred = set(), 0
    for group in extras:
        unique = [r for r in group if brick.encode(r) not in delivered]
        if budget is not None:
            size = sum(cost(r.get("text", r.get("note"))) + 4 for r in unique)
            if size > budget:
                deferred += bool(unique)
                continue
            budget -= size
        delivered.update(map(brick.encode, unique))
        rows.extend(unique)
    meta = {"deferred": deferred} if deferred else {}
    return result(rows, "context", schema="context", **meta)


def matches(ctx, index, name, args):
    capture = ctx.inspections.capture if ctx.inspections.hits is not None and args.get("implementations") else None
    if name == "search":
        selection = brick.project_search(ctx, dict(args, enclosing=True), capture)
    else:
        selection = brick.perform_projects(ctx, name, args, ())
    if selection.status != "ok":
        return selection
    matches = brick.collect(ctx, selection, ctx.started)
    if matches.status != "ok":
        return matches
    seen, rows, current = set(), [], None
    for match in matches.items:
        if capture and name == "find callers of":
            capture(match)
        if current != match["path"]:
            current = match["path"]
            module = index.load(ctx, ctx.resolve(current))
        line = match["line"]
        owner = next((d for d in reversed(module.defs) if d[2] <= line <= d[3].end_lineno), None)
        if owner and args.get("signatures"):
            if (current, owner[2]) not in seen:
                rows.append(note(ctx, module, owner[2], signature(owner[0], owner[3])))
                seen.add((current, owner[2]))
        else:
            start, end = (owner[2], owner[3].end_lineno) if owner else (line, match["end_line"])
            rows.extend(source(ctx, module, start, end, seen))
    return result(rows, "selections", schema="context", **matches.data)


def verify(ctx, name, args):
    """Verify journal evidence first, including stale and missing files."""
    key = args["target"]
    affected = name == "show affected definitions for change"
    rows = []
    doc = brick.read_record(ctx, key)
    for entry, change in zip(doc["entries"], brick.change_differences(ctx, key), strict=True):
        label = change["path"]
        row = dict(path=label, state=change["state"], verified=True)
        if not affected and not args.get("syntax"):
            rows.append(row)
            continue
        if not label.casefold().endswith(".py") or change.get("kind") == "tier":
            rows.append(dict(row, syntax="unsupported"))
            continue
        raw = b"" if row["state"] == "removed" else ctx.read(ctx.resolve(label, links=False))
        if brick.fingerprint(None if row["state"] == "removed" else raw) != entry["after"]:
            raise Fault("stale_revision", path=label)
        if not affected:
            if row["state"] == "removed":
                rows.append(dict(row, syntax="removed"))
            else:
                try:
                    compile(raw, label, "exec", dont_inherit=True)
                except (ValueError, SyntaxError) as exc:
                    raise Fault("syntax_error", str(exc), path=label) from None
                rows.append(dict(row, syntax="valid"))
            continue
        if change.get("diff_omitted"):
            rows.append(dict(row, diff_omitted=True))
            continue
        before = base64.b64decode(entry["original"]) if entry["before"] else b""
        ops = difflib.SequenceMatcher(None, before.splitlines(), raw.splitlines()).get_opcodes()
        count = len(rows)
        for side, data, i in (("before", before, 1), ("after", raw, 3)):
            try:
                tree = ast.parse(data, filename=label)
            except (ValueError, SyntaxError) as exc:
                raise Fault("syntax_error", str(exc), path=label, side=side) from None
            for qualified, _, start, node in brick.declarations(tree):
                if any(op[0] != "equal" and op[i] < op[i+1] and op[i] < node.end_lineno and op[i+1] >= start
                       for op in ops):
                    rows.append(dict(path=label, side=side, name=qualified, line=start, end_line=node.end_lineno))
        if len(rows) == count:
            rows.append(dict(row, scope="module"))
    return result(rows, "verified")


# Trace evidence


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


def related_evidence(ctx, index, args, excerpts):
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
            related_evidence(ctx, index, options, excerpts)
            if excerpts.callers and not excerpts.deferred:
                matches.data["bare_calls"] = dict(excerpts.callers)
        else:
            excerpts.deferred += 1
    if excerpts.deferred:
        matches.data["deferred"] = excerpts.deferred
    rows = [excerpts.rows[key] for key in sorted(excerpts.rows)]
    return brick.result(rows, "trace" if args.get("trace") else "sites", schema="context", **matches.data)


# Per-connection inspection cache


SOURCES = {
    "read", "list files", "list tiers", "search", "search files", "search names", "search tiers",
    "show outline of", "show dependencies of", "find references to", "find definition", "find callers of",
    "read definition", "read method", "read class", "read context for", "show signatures of",
    "show public definitions in", "hash", "check syntax", *BEHAVIOR,
}
COMPARE = {
    **{"read changes to " + k: "read " + k for k in ("definition", "method", "class")},
    **{"show changes to " + k + " of": "show " + k + " of" for k in ("outline", "dependencies")},
}
HELP = {
    "combined": ["in FILE show signatures and dependencies", "in PATH show largest 10 files and total size",
                 "list files in DIR recursively matching *.py then summarize count and total size and largest 3",
                 "inspect NAME in FILE including callers and conditions",
                 "inspect NAME in FILE including calls and error handling",
                 "show calls and return statements of NAME in FILE",
                 "search TERM in PATH giving locations and enclosing definitions",
                 "search TERM in PATH giving matches and counts by file",
                 "find callers of NAME in PATH giving signatures and counts",
                 "find references to NAME in PATH grouped by file",
                 "read FILE as csv then summarize total price and count where price exceeds 30",
                 "verify change ID checking syntax and showing affected definitions",
                 "show differences and affected definitions for change ID"],
    "behavior": ["show calls made by NAME in FILE", "show conditions in NAME in FILE",
                 "show return statements of NAME in FILE", "show error handling in NAME in FILE",
                 "show assignments to FIELD in FILE", "show uses of FIELD in NAME in FILE"],
    "code": ["trace TERM in DIR", "search TERM in DIR giving sites", "search TERM in DIR giving counts by file",
             "inspect NAME in FILE including callers", "show signatures of *name* in PATH", "help behavior",
             "read definition NAME in FILE giving updates",
             "search TERM in PATH giving implementations", "find callers of NAME in PATH giving definitions"],
    "reuse": ["read definition NAME in FILE if changed", "from last result then count",
              "read FILE as csv then remember as X without output", "check value X", "refresh value X"],
    "edit": ['replace "OLD" with "NEW" in FILE expecting 1 match showing differences',
             'replace "OLD" with "NEW" in FILE.py at line 10 checking syntax showing differences',
             'replace "OLD" with "NEW" in FILE.py checking syntax showing differences', "check syntax FILE",
             "show differences for change ID", "verify change ID checking syntax", "undo change ID"],
    "changes": ["read changes to definition NAME in FILE", "search TERM in PATH giving changes",
                "verify change ID checking syntax", "show affected definitions for change ID"],
    "analysis": ["list files then count", "read FILE as csv then summarize count and total price",
                 "read FILE as csv then summarize by region giving count where status is open and price exceeds 30",
                 "from X if current then sum price"],
}


def difference(old, new, schema, label):
    if schema == "line.v1":
        before, after = (''.join(r["text"] + "\n" for r in rows).encode() for rows in (old, new))
        row = brick.text_difference(label, before, after)
        row.update(previous_line=old[0]["line"], line=new[0]["line"],
                   state="moved" if before == after else "changed")
        return [row]
    # Compare multisets, retaining duplicates and the order of both sides.
    changes = []
    for kind, source, other in (("removed", old, new), ("added", new, old)):
        available = Counter(map(encode, other))
        for row in source:
            key = encode(row)
            if available[key]:
                available[key] -= 1
            else:
                changes.append({"state": kind, "row": row})
    return changes or [{"state": "reordered", "rows": new}]


def complete(response):
    return response["status"] == "ok" and all(
        s["status"] == "ok" and not s.get("skipped") and not s.get("limited")
        and s.get("exhausted") is not False for s in response["steps"]
    )


class Inspections:
    def __init__(self):
        self.history = OrderedDict()
        self.sources = {}
        self.failed = set()
        self.index = Index()
        self.last = None
        self.size = 0
        self.defer = False
        self.pending = None
        self.hits = None
        self.positions = None
        self.by_source = {}

    def capture(self, row):
        """Keep positions for implementation searches only while rendering the request."""
        if self.hits is not None:
            if len(self.hits) >= 1024:
                self.hits = None
            else:
                self.hits.append({k: row[k] for k in ("path", "line", "column", "end_column", "byte_column")
                                  if k in row})

    def previous_lines(self, current, rows):
        """Compare only delivered, same-revision lines at their exact locations."""
        versions = current["versions"]
        wanted = {(r["path"], r["line"]): r["text"] for r in rows if "text" in r}
        seen = set()
        candidates = set()
        bounds = {}
        for path, line in wanted:
            lo, hi = bounds.get(path, (line, line))
            bounds[path] = min(lo, line), max(hi, line)
        for label, (lo, hi) in bounds.items():
            for uid, (start, end) in self.by_source.get((label, versions.get(label)), {}).items():
                if start <= hi and lo <= end:
                    candidates.add(uid)
        for uid in reversed(self.history):
            if uid not in candidates:
                continue
            saved = self.history[uid]
            prior = saved["versions"]
            for r in source_rows(json.loads(saved["rows"]), saved.get("path")):
                path = r["path"]
                key = path, r["line"]
                if (path in versions and prior.get(path) == versions[path] and "text" in r
                        and wanted.get(key) == r["text"]):
                    seen.add(key)
            if len(seen) == len(wanted):
                break
        return seen

    def commit(self, uid, saved):
        if self.defer:
            self.pending = uid, saved
            return
        if isinstance(saved, list):
            for number, branch in enumerate(saved):
                self.commit((uid, number), branch)
            self.last = None
            return
        self.last = uid
        size = len(saved["rows"])
        while self.history and (len(self.history) >= 128 or self.size + size > 8 * 1024 * 1024):
            old, entry = self.history.popitem(last=False)
            self.size -= len(entry["rows"])
            for key in entry.get("versions", {}).items():
                self.by_source[key].pop(old, None)
                if not self.by_source[key]:
                    del self.by_source[key]
        if not saved["rows"]:
            saved = dict(saved, versions={})
        for key in saved.get("versions", {}).items():
            self.by_source.setdefault(key, {})[uid] = saved["ranges"][key[0]]
        self.history[uid] = dict(saved, time=time.monotonic())
        self.history[uid].pop("hits", None)
        self.size += size

    def delivered(self, cursor, success):
        pending, self.pending = self.pending, None
        if not success and cursor:
            cursor["inspection"] = None
        if success and pending:
            self.commit(*pending)

    def bind(self, ctx, name, chain, receipt):
        # Only replay deterministic producers. Never replay consumers of the saved rows.
        if chain and chain[0].name in SOURCES and all(
                s.spec.effect == "read" and s.link in ("start", "then")
                and not {"reference", "each", "conditional", "delta", "updates"} & s.args.keys()
                and (s is chain[0] or s.spec.family == "records" and "value" not in s.name and s.name != "from")
                for s in chain):
            evidence = {k: receipt[k] for k in ("path", "revision", "snapshot") if k in receipt}
            self.sources[name] = (ctx.display(), copy.deepcopy(chain), evidence)
            self.failed.discard(name)

    def prepare(self, ctx, steps, response):
        """Compute deltas before paging. Publication waits for the last page."""
        self.last = None
        first = steps[0]
        original = COMPARE.get(first.name, first.name)
        if (not complete(response) or any(s.get("deferred") for s in response["steps"])
                or any("complete_lines" in step.args for step in steps)):
            return None
        if "groups" in response:
            # A batch is addressable as a receipt, not a single typed stream.
            # Publish independent query baselines together after its final page.
            saved = []
            for group in response["groups"]:
                i, end = group["first_step"] - 1, group["last_step"]
                if end != i + 1 or steps[i].name not in SOURCES:
                    continue
                start = group["offset"]
                branch = dict(group, steps=response["steps"][i:end], cwd=response["cwd"],
                              items=response["items"][start:start + group["rows"]])
                entry = self.prepare(ctx, steps[i:end], branch)
                if entry:
                    entry["first_step"] = i + 1
                    saved.append(entry)
            return saved
        if original not in SOURCES:
            return None
        for i, step in enumerate(steps):
            if step.name == "remember as":
                self.bind(ctx, step.args["name"], steps[:i], response["steps"][0])
                return None
        if any(s.spec.effect != "read" or s.link not in ("start", "then", "also") for s in steps):
            return None
        args = {k: v for k, v in first.args.items() if k not in ("conditional", "delta", "updates")}
        delta = first.name in COMPARE or first.args.get("delta")
        updates = first.args.get("updates")
        conditional = first.args.get("conditional") and first.name != "read"
        if response["code"] == "not_modified":
            return None
        scope = (response["cwd"], original, sorted(args.items()), response["schema"],
                 response["steps"][0].get("path"))
        key = brick.digest(encode(scope)) if len(steps) == 1 else None
        prior = None
        if delta or conditional or updates:
            prior = max((v for v in self.history.values() if v["key"] == key),
                        key=lambda v: v["time"], default=None)
            if prior and not prior["rows"]:
                prior = None
        raw = encode(response["items"])
        saved = dict(key=key, rows=raw, schema=response["schema"])
        if self.positions and first.span in self.positions:
            saved["hits"] = self.positions[first.span]
        large = len(raw) > 256 * 1024
        if large:
            if delta:
                raise Fault("snapshot_too_large", "Narrow the selection or request the complete result.")
            # Publish an unavailable marker only when the large read finishes.
            # An older, smaller baseline must not survive as the latest version.
            if not key:
                return None
            saved["rows"] = b""
        elif prior and prior["rows"] == raw:
            response.update(items=[], code="not_modified")
            response["steps"][0].update(code="not_modified", rows=0)
        elif delta or (updates and prior):
            if not prior:
                raise Fault("snapshot_unavailable", "Read the same selection first.")
            rows = difference(json.loads(prior["rows"]), response["items"], response["schema"], args.get("path", "."))
            candidate = dict(response, items=rows, code="differences", schema="difference.v1",
                             steps=[dict(response["steps"][0], code="differences", rows=len(rows))])
            if not updates or (not any(r.get("diff_omitted") for r in rows)
                               and delivery_cost(candidate) < delivery_cost(response)):
                response.update(candidate)
        elif prior and response["schema"] == "line.v1":
            old, new = json.loads(prior["rows"]), response["items"]
            if [r["text"] for r in old] == [r["text"] for r in new] and new:
                response.update(items=[dict(state="moved", path=args["path"], line=new[0]["line"],
                                            end_line=new[-1]["line"])], code="relocated", schema="difference.v1")
                response["steps"][0].update(code="relocated", rows=1)
        if (self.defer and len(steps) == 1 and response["items"]
                and response["schema"] in ("line.v1", "context.v1", "match.v1")
                and response["code"] in ("read", "context", "selections", "behavior", "searched", "trace", "sites")):
            path = response["steps"][0].get("path")
            labels = {r.get("path", path) for r in response["items"] if "text" in r}
            if labels and None not in labels and len(labels) <= 256:
                versions = {}
                names = {label.rsplit("/", 1)[-1] for label in labels}
                for file, stamp in ctx.versions.items():
                    if stamp and file.name in names and (label := ctx.display(file)) in labels:
                        versions[label] = stamp
                        if len(versions) == len(labels):
                            break
                if versions:
                    ranges = {}
                    for row in response["items"]:
                        if "text" in row:
                            label = row.get("path", path)
                            line = row["line"]
                            lo, hi = ranges.get(label, (line, line))
                            tail = row.get("after", row.get("continuation", ()))
                            ranges[label] = (min(lo, line - len(row.get("before", ()))),
                                             max(hi, line + len(tail)))
                    saved.update(versions=versions, path=path, ranges=ranges)
        return saved

    def value(self, ctx, name, a):
        if name == "from" and not a.get("current"):
            uid = self.last if a.get("last") else a["target"]
            saved = self.history.get(uid)
            if saved is None or not saved["rows"]:
                raise Fault("snapshot_unavailable")
            self.history.move_to_end(uid)
            return result(json.loads(saved["rows"]), "snapshot", schema=saved["schema"].removesuffix(".v1"),
                          snapshot=uid, age_seconds=int(time.monotonic() - saved["time"]))
        key = a["name"]
        if key not in ctx.values:
            raise Fault("unknown_value")
        if key not in self.sources:
            raise Fault("source_unavailable")
        cwd, steps, evidence = self.sources[key]
        if cwd != ctx.display():
            raise Fault("cwd_mismatch")
        # Isolate chain-local dispatch state, but charge all I/O to the parent request.
        local = copy.copy(ctx)
        local.versions, local.links, local.row_event = {}, {}, None
        try:
            fresh = brick.chain(local, steps)
        finally:
            ctx.bytes, ctx.entries = local.bytes, local.entries
        if not complete(fresh) or any(s.get("deferred") for s in fresh["steps"]):
            raise Fault("refresh_failed", outcome=fresh["code"], steps=fresh["steps"])
        ctx.recheck(local.versions)
        for path, stamp in local.versions.items():
            ctx.record(path, stamp)
        current = encode(ctx.values[key]) == encode(fresh["items"])
        if name == "check value":
            self.failed.discard(key)
            return result([dict(current=current)], "checked", saved_source=evidence)
        if name == "refresh value":
            ctx.incoming_schema = fresh["schema"].removesuffix(".v1")
            ctx.keep(key, fresh["items"])
            self.bind(ctx, key, steps, fresh["steps"][0])
            return result([dict(saved=key, rows=len(fresh["items"]))], "refreshed")
        if not current:
            raise Fault("stale_value", "Use refresh value " + key)
        return result(ctx.values[key], "current", schema=ctx.value_schemas[key])

    def provide(self, ctx, step, a, incoming):
        name = step.name
        if name == "forget value":
            self.sources.pop(a["name"], None)
            self.failed.discard(a["name"])
        if name in ("show value", "join with value", "combine with value") and a["name"] in self.failed:
            key = a["name"]
            raise Fault("previous_value_retained", f"Use check value {key} or refresh value {key} before reuse.")
        if name == "help" and a.get("topic") in HELP:
            return result([{"example": s} for s in HELP[a["topic"]]], "examples")
        if name in ("check value", "refresh value", "from"):
            try:
                return self.value(ctx, name, a)
            except Fault as exc:
                if name == "refresh value" and a["name"] in self.sources:
                    key = a["name"]
                    self.failed.add(key)
                    exc.fields.update(retained=key, saved_source=self.sources[key][2],
                                      hint=f"Previous value retained. Use check value {key} or refresh value {key}.")
                raise
        if name in COMPARE:
            return brick.perform_projects(ctx, COMPARE[name], a, incoming)
        if name in BEHAVIOR:
            return behavior(ctx, self.index, name, a)
        if name in ("read context for", "show signatures of", "show public definitions in"):
            return inspect(ctx, self.index, name, a)
        if name == "search" and (a.get("trace") or a.get("sites")):
            return evidence(ctx, self.index, a)
        if name in ("search", "find callers of") and (a.get("implementations") or a.get("signatures")):
            self.hits = [] if self.positions is not None and a.get("implementations") else None
            try:
                answer = matches(ctx, self.index, name, a)
                if self.hits and len(encode(self.hits)) <= 128 * 1024:
                    self.positions[step.span] = self.hits
                return answer
            finally:
                self.hits = None
        if name in ("verify change", "show affected definitions for change"):
            return verify(ctx, name, a)
        return NotImplemented


def source_rows(rows, path):
    """Expand search windows without duplicating overlapping source lines."""
    seen = set()
    for row in rows:
        if "before" in row or "continuation" in row:
            before = row.get("before", ())
            text = [*before, row["text"], *row.get("after", row.get("continuation", ()))]
            for n, line in enumerate(text, row["line"] - len(before)):
                key = row["path"], n
                if key not in seen:
                    seen.add(key)
                    yield dict(path=row["path"], line=n, text=line)
        elif "name" in row:
            yield dict(path=path, line=row["line"], text=row["text"])
        else:
            yield row


def delivery_cost(response):
    """Compare equivalent updates using the same representations as MCP auto."""
    from .output import project
    from .output import render

    view = project(response)
    return cost((render(response, view) or encode(view)).decode())
