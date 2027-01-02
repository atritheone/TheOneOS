"""BPL 2 execution, result capture and cooperative cleanup."""
import json
import sys
from copy import copy
from contextlib import contextmanager
from datetime import datetime, timedelta
from decimal import Decimal

import windows_brick as brick
from windows_brick import Fault
from .bpl import Script, path_value
from .bpl_compiler import Compiler, convert
from .bpl_ui import UI
from .bpl_values import Secret, scalar, truth


def checked(value, kind, name):
    types = {"boolean": (bool,), "number": (int, Decimal), "list": (list, tuple),
             "record": (dict,), "text": (str,), "instant": (datetime,), "duration": (timedelta,)}
    if kind != "any" and type(value) not in types[kind]:
        raise Fault("type_mismatch", f"{name} requires {kind}.")
    return value


class Transfer(Exception):
    def __init__(self, op, value=None):
        self.op, self.value = op, value


class Procedure(Compiler, Script):
    def __init__(self, ctx, path, engine, options):
        super().__init__(ctx, path, engine)
        self.path = path
        self.options = set(options)
        self.breakpoints = {int(key.partition("=")[2]) for key in options if key.startswith("break=")}
        self.library = False
        self.modules = {}
        for prefix in ("answers=", "budget=", "approve-plan="):
            if sum(key.startswith(prefix) for key in options) > 1:
                raise Fault("duplicate_option")
        for option in options:
            if option.startswith("budget="):
                self.remaining = min(100000, int(option.split("=")[1]))
        self.env = {name: data for name, (_, data) in self.values.items()}
        self.functions, self.specs = {}, {}
        self.calls = []
        self.capture_remaining = brick.LIMITS["output"]
        self.debug_depth = None
        self.problem = None
        self.plan = None
        self.preview = "plan" in options
        self.plans = {}
        self.ui = None

    def load_libraries(self, parents=()):
        from hashlib import sha256
        from .bpl import MAX_SOURCE, procedure
        parents = (*parents, self.path.name.casefold())
        for name, definition in self.functions.items():
            if not definition.library:
                if self.library:
                    definition.module = self
                continue
            filename, expected = definition.library
            key = filename.casefold()
            self.line = definition.line
            if key in parents:
                raise Fault("library_cycle", filename)
            if key not in self.modules:
                if len(self.modules) >= 16 or len(parents) > 16:
                    raise Fault("library_limit")
                path = self.ctx.resolve(self.ctx.display(self.path.parent / filename), links=False)
                if path.parent != self.path.parent or path.is_symlink():
                    raise Fault("invalid_library")
                raw = self.ctx.read(path, MAX_SOURCE)
                if sha256(raw).hexdigest() != expected:
                    raise Fault("library_changed", filename)
                lib = procedure(self.ctx, path, raw, self.engine)
                if not isinstance(lib, Procedure):
                    raise Fault("version_required")
                lib.library = True
                body = lib.compile(raw, [], True)
                if lib.specs or lib.stdin or any(item.op not in ("procedure", "import") for item in body):
                    raise Fault("invalid_library")
                self.modules[key] = (expected, lib)
                lib.modules = self.modules
                lib.load_libraries(parents)
            digest, lib = self.modules[key]
            target = lib.functions.get(name)
            if (digest != expected or target is None or target.library or
                    (target.args, target.types, target.returns) != (definition.args, definition.types, definition.returns)):
                raise Fault("invalid_export", name)
            definition.body, definition.module = target.body, lib

    def describe(self):
        print(json.dumps(dict(version=2, parameters=self.specs, procedures={k: v.args for k,v in self.functions.items()},
                              signatures={k: dict(parameters=dict(zip(v.args, v.types)), returns=v.returns)
                                          for k, v in self.functions.items()},
                              features=["progress", "capture", "attempt", "prompts", "plans", "procedures",
                                        "imports", "await", "exchange", "match", "debug"],
                              options=["--" + name for name in self.specs])))

    def answers(self):
        for name, spec in self.specs.items():
            self.line = spec["line"]
            if name in self.env:
                continue
            choices = spec["choices"]
            if spec["kind"] in ("boolean", "switch"):
                choices = ["false", "true"]
            while True:
                value = self.ui.ask(spec["prompt"], choices, spec["default"], kind=spec["kind"])
                try:
                    self.env[name] = convert(self.ctx, name, spec, value, False)
                    break
                except Fault:
                    if not self.ui.interactive:
                        raise
                    self.ui.message("warning", "Choose a valid " + spec["kind"] + " for " + name)
        for name, spec in self.specs.items():
            if self.env[name]:
                for key in ("requires", "excludes"):
                    if key in spec and bool(self.env[spec[key]]) != (key == "requires"):
                        raise Fault("parameter_conflict", f"{name} {key} {spec[key]}", line=spec["line"])

    def run(self, program):
        self.ui = UI(self.options)
        self.prompted = [k for k in self.specs if k not in self.env]
        state = "fail"
        self.ctx.procedure_ui = self.ui
        try:
            self.answers()
            code = 0
            try:
                self.block(program)
            except Transfer as transfer:
                if transfer.op != "exit":
                    raise Fault("unexpected_transfer")
                code = transfer.value
            if self.ui.active and not code:
                raise Fault("unfinished_activity", next(iter(self.ui.active)))
            return code
        except (KeyboardInterrupt, EOFError):
            state = "cancel"
            raise Fault("cancelled", status="cancelled") from None
        except Fault as error:
            if error.status == "cancelled":
                state = "cancel"
            elif self.ui.window:
                self.ui.message("error", f"{error.code} - {error}")
            raise
        finally:
            for plan in self.plans.values():
                plan.close()
            self.ctx.procedure_ui = None
            self.ui.close(state)

    def dispatch(self, node):
        from contextlib import nullcontext
        name = node.args[0].steps[0].name
        measure = name in ("hash", "copy", "copy tier", "download", "receive", "unpack")
        with self.ui.measured(self.ctx, name.title()) if measure and self.ui.active else nullcontext():
            return self.command_result(node)

    def command_result(self, node):
        line, bind = node.args
        bound = copy(line)
        bound.text = ""
        bound.steps = bind(self.env)
        if [(s.name,s.link) for s in bound.steps] != [(s.name,s.link) for s in line.steps]:
            raise Fault("invalid_expansion")
        if self.plan is not None:
            raise Fault("invalid_plan_step")
        if self.preview and any(s.spec.effect != "read" for s in bound.steps):
            step = bound.steps[0]
            if (len(bound.steps) == 1 and step.spec.effect == "write" and
                    step.name in ("copy", "copy tier", "move", "rename", "save text", "create tier", "delete")
                    and any("@preview" in clause for clause in step.spec.clauses)):
                bound.steps = [brick.replace_step(step, args={**step.args, "preview": True})]
                reply = self.submit(bound)
                if reply["status"] != "ok":
                    raise Fault(reply["code"], status=reply["status"])
                for receipt in reply["steps"]:
                    preview = self.ctx.plans.pop(receipt.get("plan"), None)
                    if preview:
                        for item in preview.describe():
                            self.ui.message("plan", f"{item['action']:10} {item['path']}")
                    else:
                        self.ui.message("plan", step.name + "  " + receipt["code"])
            else:
                self.ui.message("plan", "Skipped " + ", ".join(s.name for s in bound.steps))
            if node.op == "capture":
                raise Fault("unresolved_dependency", node.name)
            return
        if node.request:
            bound.data = brick.encode(dict(version=1, input=node.request(self.env)))
            if len(bound.data) > brick.LIMITS["input"]:
                raise Fault("input_too_large")
        reply = self.submit(bound)
        self.ui.clear()
        if node.op == "if" and reply["status"] == "ok":
            return reply["steps"][-1]["value"]
        steps = reply["steps"]
        last = steps[-1] if steps else {}
        code = last.get("exit")
        quiet = node.op == "capture" or (
            last.get("directive") in {"change tier", "wait", "remember as", "set environment"}
            or bound.steps[-1].spec.effect == "write")
        accepted = reply["code"] == "nonzero_exit" and code in node.exits and reply["status"] == "failed"
        if reply["status"] != "ok" and not accepted:
            detail = f"Program exited with code {code}." if code else reply.get("message", "")
            fields = dict(exit=code) if code else {}
            if not quiet and "events" not in self.options:
                self.ctx.host.console.display(reply)
            raise Fault(reply["code"], detail, status=reply["status"], **fields)
        if not quiet:
            if "events" in self.options and reply["schema"] == "native.v1":
                quiet = True
            else:
                failure = self.ctx.host.console.display(reply)
                if failure:
                    raise Fault("output_failed", exit=failure)
                return
        rows = []
        page = reply
        while True:
            if node.op == "capture":
                self.capture_remaining -= sum(brick.row_size(row) for row in page["items"])
                if self.capture_remaining < 0:
                    raise Fault("limit_exceeded", "Capture budget exceeded. Use a streaming reduction.")
            rows.extend(page["items"])
            if not page.get("next"):
                break
            page = self.engine.run(op="page", cursor=page["next"])
            if page["status"] != "ok":
                raise Fault(page["code"], status=page["status"])
        if not page.get("complete", True) or last.get("truncated"):
            raise Fault("incomplete_output")
        changes = [step["change"] for step in steps if "change" in step]
        result = dict(rows=rows, changes=changes, code=reply["code"], status=reply["status"],
                      schema=reply["schema"], exit=code, operation=last.get("operation"))
        if reply["schema"] == "native.v1":
            import base64
            for stream in ("stdout", "stderr"):
                binary = any(stream+"_base64" in row for row in rows)
                if binary:
                    data = b"".join(base64.b64decode(row[stream+"_base64"]) if stream+"_base64" in row
                                    else row.get(stream, "").encode(row.get(stream+"_encoding", "utf8")) for row in rows)
                    result[stream+"_base64"] = base64.b64encode(data).decode("ascii")
                else:
                    result[stream] = "".join(row.get(stream, "") for row in rows)
            if node.op != "capture":
                if result.get("stderr"):
                    self.ui.message("warning", result["stderr"])
                if "stdout_base64" in result:
                    sys.stdout.buffer.write(base64.b64decode(result["stdout_base64"]))
                else:
                    sys.stdout.buffer.write(result["stdout"].encode("utf8"))
                sys.stdout.flush()
        if node.request:
            raw = result.get("stdout", "")
            if not raw or len(raw) > brick.LIMITS["values"]:
                raise Fault("invalid_helper_output")
            response = brick.parse_json(raw)
            if (not isinstance(response, dict) or response.get("version") != 1
                    or not isinstance(response.get("rows"), list)
                    or not all(isinstance(row, dict) for row in response["rows"])):
                raise Fault("invalid_helper_output")
            result = dict(schema="helper.v1", rows=response["rows"], exit=code, status=reply["status"])
        if node.op == "capture":
            self.env[node.name] = result
        for change in changes:
            self.ui.message("verbose", "Change " + str(change))

    @contextmanager
    def scope(self, **variables):
        previous = set(self.env)
        self.env.update(variables)
        try:
            yield
        finally:
            for name in set(self.env) - previous:
                del self.env[name]

    def block(self, body, **variables):
        with self.scope(**variables):
            for node in body:
                self.line = node.line
                if node.line in self.breakpoints:
                    self.options.add("debug")
                    self.debug_depth = None
                if node.op not in ("command", "capture"):
                    self.charge()
                if "trace" in self.options or "debug" in self.options:
                    self.ui.message("debug", f"{self.path.name}:{node.line}  {node.op} {node.name}")
                    if "debug" in self.options and (self.debug_depth is None or len(self.calls) <= self.debug_depth):
                        self.debug()
                try:
                    self.execute_node(node)
                except Fault as error:
                    error.fields.setdefault("line", node.line)
                    error.fields.setdefault("file", str(self.path))
                    error.fields.setdefault("calls", list(self.calls))
                    raise
                except (ValueError, TypeError, KeyError, IndexError, ArithmeticError, OSError) as error:
                    raise Fault("invalid_value", type(error).__name__, line=node.line) from None

    def debug(self):
        while True:
            choice = self.ui.ask("Step", ["into", "over", "out", "locals", "continue", "stop"])
            if choice == "locals":
                for key, value in self.env.items():
                    self.ui.message("debug", key + "  " + ("[private]" if isinstance(value, Secret)
                                                           else type(value).__name__))
                continue
            if choice == "continue":
                self.options.discard("debug")
            elif choice == "stop":
                raise Fault("cancelled", status="cancelled")
            self.debug_depth = None if choice == "into" else len(self.calls) - (choice == "out")
            return

    def guarded(self, node):
        try:
            try:
                self.block(node.body)
            except Fault as error:
                if not node.handler or error.status != "failed" or error.code in ("iteration_limit", "limit_exceeded"):
                    raise
                problem = dict(code=error.code, message=str(error), status=error.status,
                               line=error.fields.get("line"), exit=error.fields.get("exit"),
                               file=error.fields.get("file", str(self.path)), calls=error.fields.get("calls", list(self.calls)))
                previous, self.problem = self.problem, error
                try:
                    self.block(node.alternative, **{node.handler: problem})
                finally:
                    self.problem = previous
        finally:
            primary = sys.exception()
            try:
                self.block(node.cleanup)
            except (Fault, Transfer) as secondary:
                if primary is None or isinstance(primary, Transfer):
                    raise
                self.ui.message("error", "Cleanup failed - " + str(secondary))

    def loop(self, node):
        op = node.op
        if op == "repeat":
            count = node.args[0](self.env)
            if type(count) is not int or count < 0 or count > self.remaining:
                raise Fault("iteration_limit")
            rows = range(count)
        elif op == "each":
            source, saved = node.args
            rows = self.ctx.values.get(saved) if saved else source(self.env)
            if not isinstance(rows, (list, tuple)):
                raise Fault("list_required", saved or node.name)
        else:
            rows = range(self.remaining+1)
        for row in rows:
            self.line = node.line
            if op in ("while", "until") and truth(node.args[0](self.env)) == (op == "until"):
                break
            self.charge()
            if op == "each" and saved:
                row = path_value(self.ctx, self.ctx.resolve(row["path"])) if "path" in row else brick.single(row)
            try:
                self.block(node.body, **({node.name: row} if op == "each" else {}))
            except Transfer as transfer:
                if transfer.op == "break":
                    break
                if transfer.op != "continue":
                    raise

    def install(self, node):
        from .bpl_install import Plan
        if node.op == "plan":
            if self.plan or node.name in self.plans:
                raise Fault("invalid_plan")
            self.plan = self.plans[node.name] = Plan(self, node)
            try:
                self.block(node.body)
            finally:
                self.plan = None
        elif node.op == "package":
            if not self.plan:
                raise Fault("plan_required")
            self.plan.add(*(scalar(fn(self.env)) for fn in node.args))
        else:
            plan = self.plans.get(node.name)
            if not plan:
                raise Fault("unknown_plan")
            if node.op == "review":
                while (decision := plan.review()) == "back":
                    plan.close()
                    del self.plans[node.name]
                    for key in self.prompted:
                        self.env.pop(key, None)
                    self.answers()
                    self.install(plan.node)
                    plan = self.plans[node.name]
                    plan.verify()
                self.env[node.args[0]] = decision
            elif node.op == "verify":
                plan.verify()
            elif node.op == "apply":
                plan.apply()
            elif node.op == "close":
                plan.close()
            else:
                raise Fault("invalid_statement")

    def wait_jobs(self, mode, jobs, seconds):
        import time
        operations = self.ctx.host.windows.host.jobs
        handles = [self.env[job]["operation"] for job in jobs]
        if any(handle not in operations for handle in handles):
            raise Fault("operation_required", "Capture a managed program run behind.")
        workers = [operations[handle] for handle in handles]
        deadline = time.monotonic() + seconds
        results = {}
        try:
            while True:
                self.ui.tick()
                for i, worker in enumerate(workers):
                    if i in results or not worker.done.is_set():
                        continue
                    status = worker.report(details=True)
                    if status["status"] != "ok":
                        raise Fault(status["code"], status=status["status"], exit=status["data"]["exit"] or 1)
                    results[i] = status["items"][0]
                    if mode == "any":
                        for pending in workers:
                            if not pending.done.is_set():
                                pending.stop("cancelled")
                        return [results[i]]
                if len(results) == len(workers):
                    return [results[i] for i in range(len(workers))]
                if time.monotonic() >= deadline:
                    raise Fault("timed_out", status="timed_out")
                time.sleep(.04)
        except BaseException:
            for worker in workers:
                if not worker.done.is_set():
                    worker.stop("cancelled")
            raise

    def execute_node(self, node):
        op, name, args, env = node.op, node.name, node.args, self.env
        if op in ("command", "capture"):
            self.dispatch(node)
        elif op in ("if", "match"):
            subject = self.dispatch(node) if name else args[0](env)
            if op == "if" and truth(subject):
                self.block(node.body)
                return
            for test, body in node.cases:
                if (truth(test(env)) if op == "if" else subject == test(env)):
                    self.block(body)
                    return
            self.block(node.alternative)
        elif op in ("repeat", "each", "while", "until"):
            self.loop(node)
        elif op == "attempt":
            self.guarded(node)
        elif op == "await":
            env[name] = self.wait_jobs(*args)
        elif op == "rethrow":
            if not self.problem:
                raise Fault("no_active_error")
            raise self.problem
        elif op in ("break", "continue"):
            raise Transfer(op)
        elif op in ("exit", "return"):
            value = args[0](env)
            if op == "exit" and (type(value) is not int or not 0 <= value <= 255):
                raise Fault("invalid_exit")
            raise Transfer(op, value)
        elif op == "fail":
            raise Fault("procedure_failed", scalar(args[0](env)))
        elif op == "cancel":
            raise Fault("cancelled", status="cancelled")
        elif op in ("let", "set"):
            value = args[0](env)
            if op == "set" and type(value) is not type(env[name]):
                raise Fault("type_mismatch", name)
            env[name] = value
        elif op == "message":
            self.ui.message(name, scalar(args[0](env)))
        elif op == "write":
            from .screen import safe
            self.ui.clear()
            value = scalar(args[0](env))
            print(safe(value) if sys.stdout.isatty() else value, flush=True)
        elif op == "progress":
            action, title, amount, parent = args
            self.ui.progress(action, name, scalar(title(env)), amount(env) if amount else None, parent)
        elif op in ("ask", "choose", "confirm"):
            title, choices, default, private = args
            options = [scalar(choice(env)) for choice in choices]
            preset = scalar(default(env)) if default else None
            if op == "confirm":
                options = ["no", "yes"]
                if preset in ("true", "false"):
                    preset = "yes" if preset == "true" else "no"
            if options and preset is not None and preset not in options:
                raise Fault("invalid_default")
            value = self.ui.ask(scalar(title(env)), options, preset, private)
            env[name] = Secret(value) if private else value == "yes" if op == "confirm" else value
        elif op in ("procedure", "import"):
            return
        elif op == "call":
            function, argv = args
            if len(self.calls) >= 16:
                raise Fault("recursion_limit")
            params = {key: checked(arg(env), kind, key)
                      for key, kind, arg in zip(function.args, function.types, argv)}
            saved_path = self.path
            self.calls.append(function.name)
            if function.module:
                self.env = dict(function.module.env)
                self.path = function.module.path
            else:
                self.env = dict(env)
            try:
                self.block(function.body, **params)
                env[name] = checked(None, function.returns, function.name)
            except Transfer as transfer:
                if transfer.op != "return":
                    raise
                env[name] = checked(transfer.value, function.returns, function.name)
            finally:
                self.path = saved_path
                self.env = env
                self.calls.pop()
        else:
            self.install(node)
