"""Bridge the pilot's one-directive vector to the ordinary Brick call API.

Each element is one literal operand or a required connector in a registered
rule. A value can never introduce a second step, expand a wildcard, turn on
an optional modifier or request an external effect.
"""

from dataclasses import dataclass

from .catalogue import parts
from .context import Fault, stamp
from .language import bind

LEGACY_READ = {
    "version",
    "time",
    "role",
    "terminal name",
    "python status",
    "list python modules",
    "list software",
    "list drives",
    "network",
    "network details",
    "dns status",
    "firewall status",
}


def quote(value):
    return '"' + value.replace('"', '""') + '"'


def vector(language, name, args):
    spec = language.by_name.get(name)
    if (
        not spec
        or spec.family in language.services
        or (spec.name not in LEGACY_READ and spec.effect not in ("read", "write"))
    ):
        raise Fault("approval_unavailable")
    if spec.effect == "write" and not any("@preview" in s for s in spec.clauses):
        raise Fault("preview_required")
    for rule in spec.rules:
        operands = iter(args)
        values, words = {}, [spec.name]
        for part in parts(rule):
            if isinstance(part, str) and part.startswith("@"):
                values[part[1:]] = True
                continue
            value = next(operands, None)
            if value is None:
                break
            if isinstance(part, str):
                if value.casefold() != part:
                    break
                words.append(part)
            else:
                key, typ = part
                if typ in ("int", "natural"):
                    if not value.isascii() or not value.isdecimal() or len(value) > 10:
                        break
                    words.append(value)
                    value = int(value)
                elif typ in ("words", "paths", "fields", "operator"):
                    break
                else:
                    words.append(quote(value))
                values[key] = value
        else:
            if next(operands, None) is not None or values.get("editor"):
                continue
            call = {"id": spec.id, "args": bind(spec, values)}
            language.call(call)
            return spec, call, " ".join(words)
    raise Fault("invalid_arguments")


@dataclass
class Proposal:
    command: str
    call: dict
    owner: tuple
    paths: dict
    plan: object = None
    used: bool = False

    def approve(self, engine):
        ctx = engine.ctx
        if self.used or self.owner != (ctx.session, ctx.principal, ctx.cwd, ctx.language.digest):
            raise Fault("stale_approval", status="denied")
        self.used = True
        ctx.verify()
        ctx.recheck(self.paths)
        if self.plan:
            ctx.plans[self.plan.id] = self.plan
        try:
            return engine.run(op="call", call=self.call)
        finally:
            if self.plan:
                ctx.plans.pop(self.plan.id, None)


def propose(engine, name, args):
    ctx = engine.ctx
    ctx.verify()
    spec, call, command = vector(ctx.language, name, args)
    owner = ctx.session, ctx.principal, ctx.cwd, ctx.language.digest
    if spec.effect == "write":
        preview = {"id": spec.id, "args": {**call["args"], "preview": True}}
        receipt = engine.run(op="call", call=preview)
        if receipt["status"] != "ok" or receipt["code"] != "preview":
            raise Fault("preview_unavailable")
        key = receipt["steps"][0]["plan"]
        plan = ctx.plans.pop(key)
        return Proposal(command, {"id": "files.apply_plan", "args": {"target": key}}, owner, {}, plan)
    paths = {}
    for key in ("path", "left", "right", "source"):
        if key in call["args"]:
            path = ctx.resolve(call["args"][key])
            paths[path] = stamp(path)
    return Proposal(command, call, owner, paths)
