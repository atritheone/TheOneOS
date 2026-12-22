"""Versioned, data-only recipe documents with bounded execution and isolated runs."""

import json
import re
import threading
from dataclasses import replace

from .context import Fault, digest, failure, ident, result
from .executor import sequence
from .journal import locked, persist, state_dir
from .language import bind

MAX_STEPS = 512
NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9 _-]{0,79}\Z")
STOP = {"end", "otherwise", "on failure", "always"}
EFFECTS = {"read", "session", "write"}


def require_name(name):
    if not NAME.fullmatch(name) or name != name.strip():
        raise Fault("invalid_recipe_name")
    return name


def compile_recipe(language, name, source):
    """Parse every line (including unchosen branches) before running a step."""
    if not isinstance(source, str) or len(source.encode()) > 65536:
        raise Fault("invalid_recipe")
    raw = source.splitlines()
    lines = [(i + 1, s.strip()) for i, s in enumerate(raw) if s.strip()]
    if not lines or lines[0][1] != "recipe " + require_name(name) or len(lines) > MAX_STEPS:
        raise Fault("invalid_recipe", "Start with recipe followed by its name.")
    position, params = 1, {}
    while position < len(lines) and lines[position][1].startswith("accept "):
        number, line = lines[position]
        match = re.fullmatch(r"accept ([a-zA-Z_]\w*) as (tier|file|text|number)", line)
        if not match or match[1] in params:
            raise Fault("invalid_parameter", line=number)
        params[match[1]] = match[2]
        position += 1

    locals_in_scope = set()

    def step(text, number, parallel):
        try:
            steps = language.parse(text, parameters=params)
        except Fault as e:
            e.fields["line"] = number
            raise
        for value in steps:
            slot = value.args.get("reference")
            if slot and value.args[slot] not in locals_in_scope:
                raise Fault("unknown_value", line=number)
            if (
                value.spec.family in language.services
                or value.spec.effect not in EFFECTS
                or value.spec.family in ("legacy", "native", "recipes", "jobs", "language")
                and value.name != "show recorded errors"
                or value.spec.effect == "write"
                and (
                    value.name in ("apply plan", "recover changes", "undo change")
                    or not any("@preview" in clause for clause in value.spec.clauses)
                )
            ):
                raise Fault("recipe_effect_denied", line=number, status="denied")
            if parallel and value.spec.effect != "read":
                raise Fault("parallel_write_denied", line=number)
        return steps

    def block(depth=0, parallel=False):
        nonlocal position
        if depth > 8:
            raise Fault("nesting_limit")
        nodes = []
        while position < len(lines):
            n, line = lines[position]
            if line in STOP:
                break
            position += 1
            node = {"line": n}
            if line.startswith(("if ", "for each ", "repeat ")):
                repeat = re.fullmatch(r"repeat ([1-9][0-9]{0,2}) times", line)
                each = re.fullmatch(r"for each (\w+) in value (\w+)(?: up to ([1-4]) at once)?", line)
                if repeat:
                    node.update(op="repeat", count=int(repeat[1]))
                elif each:
                    if parallel and each[3]:
                        raise Fault("parallel_nesting", line=n)
                    if each[1] in params or each[1] in locals_in_scope:
                        raise Fault("duplicate_variable", line=n)
                    locals_in_scope.add(each[1])
                    node.update(op="each", variable=each[1], source=each[2], at_once=int(each[3] or 1))
                elif line.startswith("if "):
                    condition = step(line[3:], n, True)
                    if len(condition) != 1 or condition[0].spec.returns != "predicate":
                        raise Fault("predicate_required", line=n)
                    node.update(op="if", steps=condition)
                else:
                    raise Fault("invalid_block", line=n)
                node["body"] = guarded(depth + 1, parallel or node.get("at_once", 1) > 1)
                if each:
                    locals_in_scope.remove(each[1])
                if position < len(lines) and lines[position][1] == "otherwise" and node["op"] == "if":
                    position += 1
                    node["else"] = guarded(depth + 1, parallel)
                end(n)
            elif line == "record the error":
                node.update(op="record")
            elif line == "return" or line.startswith("return value "):
                node.update(op="return", value=line[13:])
            elif line == "input":
                first = n
                while position < len(lines) and lines[position][1] != "end input":
                    position += 1
                if position == len(lines):
                    raise Fault("unterminated_input", line=first)
                node.update(op="input", value="\n".join(raw[first : lines[position][0] - 1]) + "\n")
                position += 1
            else:
                node.update(op="step", steps=step(line, n, parallel))
            nodes.append(node)
        return nodes

    def guarded(depth, parallel):
        nonlocal position
        body = {"main": block(depth, parallel)}
        for label in ("on failure", "always"):
            if position < len(lines) and lines[position][1] == label:
                position += 1
                body[label] = block(depth, parallel)
        return body

    def end(line):
        nonlocal position
        if position >= len(lines) or lines[position][1] != "end":
            raise Fault("expected_end", line=line)
        position += 1

    instructions = guarded(0, False)
    end(1)
    if position != len(lines):
        raise Fault("unexpected_line", line=lines[position][0])
    return params, instructions


def child(parent):
    ctx = type(parent)(root=parent.root, host=parent.host, language=parent.language)
    if ctx.principal != parent.principal:
        raise Fault("session_expired", status="denied")
    ctx.cwd, ctx.workspace = parent.cwd, getattr(parent, "workspace", parent.cwd)
    ctx.stop, ctx.deadline = parent.stop, parent.deadline
    ctx.variables, ctx.values = dict(parent.variables), dict(parent.values)
    ctx.value_schemas = dict(parent.value_schemas)
    return ctx


def parameters(ctx, params, arguments):
    if len(arguments) != len(params) * 2:
        raise Fault("parameter_required")
    values = dict(zip(arguments[::2], arguments[1::2]))
    if values.keys() != params.keys():
        raise Fault("parameter_required")
    for key, kind in params.items():
        value = values[key]
        if kind in ("tier", "file"):
            path = ctx.resolve(value)
            if not (path.is_dir() if kind == "tier" else path.is_file()):
                raise Fault("invalid_parameter", parameter=key)
            values[key] = ctx.display(path)
        elif kind == "number" and not re.fullmatch(r"-?[0-9]{1,15}", value):
            raise Fault("invalid_parameter", parameter=key)
    ctx.variables = values


def bind_parameters(body, values):
    """Validate actual values in all branches before a recipe can change a file."""
    for block in body.values():
        for node in block:
            for index, step in enumerate(node.get("steps", [])):
                if "_parameters" not in step.args:
                    continue
                args = dict(step.args)
                for slot, (name, kind) in args.pop("_parameters").items():
                    args[slot] = int(values[name]) if kind in ("int", "natural") else values[name]
                try:
                    node["steps"][index] = replace(step, args=bind(step.spec, args))
                except Fault as error:
                    error.fields["line"] = node["line"]
                    raise
            for child_key in ("body", "else"):
                if child_key in node:
                    bind_parameters(node[child_key], values)


class Return(Exception):
    pass


class Run:
    def __init__(self, ctx, preview, allowance=MAX_STEPS):
        self.ctx, self.preview = ctx, preview
        self.limit = allowance
        self.log, self.output, self.plans = [], [], []
        self.active_error = None

    def charge(self, n=1):
        self.ctx.tick()
        self.limit -= n
        if self.limit < 0:
            raise Fault("recipe_limit")

    def execute(self, node):
        steps = node["steps"]
        self.charge(len(steps))
        if self.preview:
            steps = [
                replace(s, args={**s.args, "preview": True}) if s.spec.effect == "write" else s for s in steps
            ]
        reply = sequence(self.ctx, steps)
        self.output = reply["items"]
        self.log.append(
            {
                "line": node["line"],
                "status": reply["status"],
                "code": reply["code"],
                "steps": [
                    {"name": r["directive"], "code": r["code"], "change": r.get("change")}
                    for r in reply["steps"]
                ],
            }
        )
        if reply["status"] != "ok":
            raise Fault(
                reply["code"], status=reply["status"], line=node["line"], diagnostics=reply["items"][:10]
            )
        if self.preview:
            for item in reply["steps"]:
                if "plan" in item:
                    self.plans.extend(self.ctx.plans[item["plan"]].describe(True))
        return reply["steps"][-1].get("value", True)

    def each(self, node):
        values = self.ctx.values.get(node["source"])
        if values is None:
            raise Fault("unknown_value")
        if len(values) > 128:
            raise Fault("iteration_limit")

        def field(row):
            if "path" not in row or row.get("kind") not in ("file", "tier"):
                raise Fault("path_required")
            return row["path"]

        if node["at_once"] == 1:
            for row in values:
                self.ctx.variables[node["variable"]] = field(row)
                self.guarded(node["body"])
            return
        from concurrent.futures import ThreadPoolExecutor

        def run(row):
            ctx = child(self.ctx)
            ctx.cancel = self.ctx.cancel
            ctx.variables[node["variable"]] = field(row)
            nested = Run(ctx, self.preview, max(1, self.limit // max(1, len(values))))
            nested.guarded(node["body"])
            return nested

        with ThreadPoolExecutor(max_workers=node["at_once"]) as pool:
            for nested in pool.map(run, values):
                self.charge(len(nested.log))
                self.ctx.tick(nested.ctx.bytes, nested.ctx.entries)
                self.ctx.errors.extend(nested.ctx.errors)
                self.output = nested.output
                self.log.extend(nested.log)

    def block(self, nodes):
        for node in nodes:
            op = node["op"]
            self.charge()
            if op == "step":
                self.execute(node)
            elif op == "if":
                selected = "body" if self.execute(node) else "else"
                if selected in node:
                    self.guarded(node[selected])
            elif op == "repeat":
                for _ in range(node["count"]):
                    self.charge()
                    self.guarded(node["body"])
            elif op == "each":
                self.each(node)
            elif op == "input":
                self.ctx.input = node["value"]
            elif op == "record":
                if not self.active_error:
                    raise Fault("no_active_error")
                self.ctx.errors.append(self.active_error)
            elif op == "return":
                if node["value"]:
                    if node["value"] not in self.ctx.values:
                        raise Fault("unknown_value")
                    self.output = list(self.ctx.values[node["value"]])
                raise Return()

    def guarded(self, body):
        try:
            self.block(body["main"])
        except Fault as error:
            if error.status != "failed" or "on failure" not in body:
                raise
            self.active_error = {"code": error.code, **error.fields}
            try:
                self.block(body["on failure"])
            finally:
                self.active_error = None
        finally:
            if "always" in body:
                self.block(body["always"])

    def perform(self, body):
        try:
            self.guarded(body)
        except Return:
            pass
        except Exception as error:  # noqa: BLE001 - isolate the provider at the request boundary
            out = failure(error)
            out.data.update(executed=len(self.log), errors=self.ctx.errors)
            return out
        return result(
            self.plans if self.preview else self.output,
            "recorded_errors" if self.ctx.errors else "preview" if self.preview else "finished",
            status="failed" if self.ctx.errors else "ok",
            executed=len(self.log),
            errors=self.ctx.errors,
        )


def recipe_path(ctx, name):
    key = digest(require_name(name).encode())
    return state_dir(ctx) / ("recipe-" + key + ".json")


def read_recipe(ctx, path):
    if path.is_symlink() or path.stat().st_size > 256 * 1024:
        raise Fault("invalid_recipe")
    doc = json.loads(path.read_bytes())
    if (
        doc["language"] != 2
        or path != recipe_path(ctx, doc["name"])
        or doc["revision"] != digest(doc["source"].encode())
    ):
        raise Fault("invalid_recipe")
    return doc


def perform(ctx, name, a, incoming):
    if name == "show recorded errors":
        return result(ctx.errors, "errors")
    if name in ("show run", "stop run"):
        key = a["target"]
        entry = ctx.runs.get(key)
        if not entry:
            raise Fault("unknown_run")
        if name == "stop run":
            entry["runner"].ctx.cancel.set()
            if entry.get("thread"):
                entry["thread"].join(timeout=2)
        if "result" not in entry:
            return result([{"id": key, "state": "running"}], "running", run=key)
        return entry["result"]
    if name == "list recipes":
        rows = []
        for path in sorted(state_dir(ctx).glob("recipe-*.json")):
            doc = read_recipe(ctx, path)
            rows.append({k: doc[k] for k in ("language", "name", "revision")})
        return result(rows, "recipes")
    key = a["recipe"]
    path = recipe_path(ctx, key)
    if name == "save recipe":
        source = ctx.input.decode() if isinstance(ctx.input, bytes) else ctx.input
        compile_recipe(ctx.language, key, source)
        revision = digest(source.encode())
        with locked(ctx):
            if path.exists() and not a.get("replacing"):
                raise Fault("already_exists")
            if len(list(ctx.state.glob("recipe-*.json"))) >= 128 and not path.exists():
                raise Fault("recipe_limit")
            persist(path, {"name": key, "language": 2, "source": source, "revision": revision})
        return result(code="recipe_saved", revision=revision)
    doc = read_recipe(ctx, path)
    params, body = compile_recipe(ctx.language, key, doc["source"])
    if name == "check recipe":
        return result(
            [{"name": key, "version": 2, "parameters": params, "revision": doc["revision"]}], "valid"
        )
    if a.get("preview") and a.get("behind"):
        raise Fault("conflicting_clauses")
    if len(ctx.runs) >= 32:
        for existing in list(ctx.runs):
            if "result" in ctx.runs[existing]:
                del ctx.runs[existing]
                break
        else:
            raise Fault("run_limit")
    if sum("result" not in entry for entry in ctx.runs.values()) >= 4:
        raise Fault("run_limit")
    task = child(ctx)
    parameters(task, params, a.get("parameters", []))
    bind_parameters(body, task.variables)
    runner = Run(task, a.get("preview"))
    run_id = ident("J")
    entry = {"runner": runner}
    ctx.runs[run_id] = entry

    def execute():
        reply = runner.perform(body)
        reply.data.update(run=run_id, revision=doc["revision"])
        entry["result"] = reply

    if a.get("behind"):
        entry["thread"] = threading.Thread(target=execute, daemon=True)
        entry["thread"].start()
        return result([{"id": run_id, "state": "accepted"}], "launched", run=run_id)
    task.cancel = ctx.cancel
    execute()
    return entry["result"]
