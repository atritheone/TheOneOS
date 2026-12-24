"""Static Python context for Lintel. Never import or execute inspected modules."""

import ast
import base64
import builtins
import difflib
from collections import OrderedDict, defaultdict, deque
from fnmatch import fnmatchcase

import windows_brick as brick
from windows_brick import Fault, result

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
    """Request-local bytes. Independent MCP branches run serially."""
    limit = 8 * 1024 * 1024

    def __init__(self, index, batch=False):
        self.index = index
        self.entries = OrderedDict()
        self.size = 0
        self.batch = batch
        self.last_scan = None

    def scan(self, ctx, name, args, provider):
        """Share one exhausted, verified scan between adjacent projections."""
        key = name, brick.encode(sorted((k, v) for k, v in args.items() if k not in brick.SEARCH_PROJECTIONS))
        if self.last_scan and self.last_scan[0] == key:
            _, rows, code, schema, data, versions = self.last_scan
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
        if path in self.entries:
            self.size -= len(self.entries.pop(path)[1])
        while self.entries and (self.size + len(raw) > self.limit or len(self.entries) >= 256):
            self.size -= len(self.entries.popitem(last=False)[1][1])
        self.entries[path] = ctx.versions[path], raw
        self.size += len(raw)

    def get(self, ctx, path):
        if path not in self.entries:
            return None
        ctx.tick()
        stamp, raw = self.entries[path]
        ctx.record(path, stamp)
        ctx.recheck({path: stamp})
        self.entries.move_to_end(path)
        return raw


class Module:
    def __init__(self, path, raw, tree):
        self.tree = tree
        self.path = path
        self.lines = raw.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n").split("\n")
        self.defs = sorted(brick.declarations(self.tree), key=lambda d: d[2])
        self.names = defaultdict(list)
        self.imports = defaultdict(list)
        self.constants = defaultdict(list)
        for decl in self.defs:
            self.names[decl[0]].append(decl)
        for node in self.tree.body:
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                for alias in node.names:
                    key = alias.asname or alias.name.split(".")[0]
                    self.imports[key].append((node, alias))
            if isinstance(node, (ast.Assign, ast.AnnAssign)):
                for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                    if isinstance(target, ast.Name):
                        self.constants[target.id].append(node)
        # Conservative cache weight for the source, AST nodes and name tables.
        self.weight = len(raw) * 6 + 640 * sum(1 for _ in ast.walk(self.tree))

    def select(self, symbol):
        return [d for d in self.defs if symbol in (d[0], d[3].name)]


class Index:
    """A content-verified LRU. Every lookup still opens the authorized path."""
    def __init__(self):
        self.entries = OrderedDict()
        self.size = 0

    def resolve(self, ctx, path, raw):
        digest = brick.digest(raw)
        cached = self.entries.get(path)
        if cached and cached.digest == digest:
            self.entries.move_to_end(path)
            return cached
        if cached:
            self.size -= self.entries.pop(path).weight
        tree = ast.parse(raw, filename=ctx.display(path))
        module = Module(path, raw, tree)
        module.digest = digest
        ctx.tick()
        limit = 16 * 1024 * 1024
        if module.weight <= limit:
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
        from .render import cost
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
