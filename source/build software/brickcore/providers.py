"""Trusted, explicitly registered service adapters. Nothing loads from a tier or a request."""

import re
from collections.abc import Callable
from dataclasses import dataclass

from .catalogue import Spec, parts
from .context import Fault, Result, digest, encode, inside


@dataclass(frozen=True)
class Service:
    """Composition-root contract. Only the OS launcher may supply these instances.

    An authorised service owns the effect, enforces permissions on its own side,
    and returns a Result. It never receives a shell string or a callable from data.
    """

    name: str
    version: int
    directives: tuple
    available: Callable
    authorize: Callable
    invoke: Callable


def register(language, services):
    reserved = {s.family for s in language.specs.values()}
    names = {n for s in language.specs.values() for n in (s.name, *s.aliases)}
    installed = {}
    for service in services:
        if (
            not isinstance(service, Service)
            or not re.fullmatch("[a-z][a-z0-9_]{0,40}", service.name)
            or service.name in reserved
            or service.name in installed
            or type(service.version) is not int
            or service.version < 1
            or (not service.directives) != (service.name == "remote")
        ):
            raise ValueError("invalid provider")
        for spec in service.directives:
            if (
                not isinstance(spec, Spec)
                or spec.family != service.name
                or spec.aliases
                or spec.legacy
                or spec.effect not in ("read", "external")
                or not spec.description
                or not spec.examples
                or not spec.rules
                or not re.fullmatch(r"[a-z]+(?: [a-z]+)*", spec.name)
                or any(k in spec.name.split() for k in ("then", "also", "otherwise"))
                or not re.fullmatch(r"[a-z][a-z0-9_]{0,40}", spec.returns)
            ):
                raise ValueError("invalid service schema")
            if any(
                n == spec.name or n.startswith(spec.name + " ") or spec.name.startswith(n + " ")
                for n in names
            ):
                raise ValueError("service directive would change an existing parse")
            for rule in (*spec.rules, *spec.clauses):
                for p in parts(rule):
                    if isinstance(p, list) and (
                        len(p) != 2 or p[1] not in ("name", "int", "natural", "word", "text", "field")
                    ):
                        raise ValueError("unsupported service argument")
            names.add(spec.name)
            language.specs[spec.name] = spec
        installed[service.name] = service
    return installed


def remote_target(ctx, step):
    """Bind an installed remote service to the inspected local repository and ref."""
    from .repositories import Repository, branch

    path = ctx.resolve(step.args["path"], links=False)
    if not inside(path, ctx.cwd):
        raise Fault("outside_workspace", status="denied")
    repo = Repository(ctx, path, step.name)
    label = branch(step.args["branch"]) if "branch" in step.args else repo.current
    commit = repo.ref(label)
    if step.name == "publish branch" and not commit:
        raise Fault("unknown_branch")
    return {
        "path": ctx.display(repo.root),
        "branch": label,
        "commit": commit,
        "preview": step.args.get("preview", False),
    }


def call(ctx, service, step, incoming):
    """Use a typed request and opaque, one-use service grant. Never keep the grant in a receipt."""
    ctx.verify()
    ctx.tick()
    frame = {
        "provider": service.name,
        "version": service.version,
        "id": step.spec.id,
        "args": dict(step.args),
        "session": ctx.session,
        "user": ctx.principal[0],
        "cwd": ctx.display(),
        "request": ctx.id,
        "effect": step.spec.effect,
        "deadline": ctx.deadline,
        "input": list(incoming) if step.spec.accepts else [],
    }
    if step.spec.effect == "remote":
        frame["args"] = remote_target(ctx, step)
    versions = dict(ctx.versions)
    signature = digest(encode(frame))
    grant = service.authorize(frame, signature)
    if not grant:
        raise Fault(
            "service_approval_required",
            status="needs_approval" if step.spec.effect in ("external", "remote") else "denied",
        )
    ctx.tick()
    ctx.verify()
    ctx.recheck(versions)
    if digest(encode(frame)) != signature:
        raise Fault("stale_approval", status="denied")
    receipt = service.invoke(frame, signature, grant, ctx.cancel)
    if not isinstance(receipt, Result) or receipt.status not in (
        "ok",
        "failed",
        "timed_out",
        "denied",
        "partial",
        "cancelled",
        "needs_approval",
    ):
        raise Fault("invalid_provider_result")
    return receipt
