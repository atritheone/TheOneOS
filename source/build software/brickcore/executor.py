"""Deterministic dispatch. A step produces data and a receipt before rendering."""

import time
from itertools import pairwise

from .context import LIMITS, Fault, encode, failure, result
from .streams import Stream, UpstreamError, can_pipe, settle


def elapsed(start):
    return round((time.perf_counter() - start) * 1000, 3)


def explain(ctx, name, a):
    language = ctx.language
    if name == "show limits":
        return result([LIMITS])
    if name in ("check directive", "explain"):
        steps = language.parse(a["text"])
        rows = []
        for step in steps:
            row = dict(
                step.typed(),
                span=step.span,
                name=step.name,
                effect=step.spec.effect,
                accepts=step.spec.accepts,
                returns=step.spec.returns,
            )
            if step.name == "set environment":
                row["args"] = {"name": step.args["name"], "value": "<redacted>"}
            rows.append(row)
        return result(rows, "valid")
    if name in ("show request", "show last result"):
        saved = ctx.last if name == "show last result" else ctx.receipts.get(a["target"])
        if saved is None:
            raise Fault("unknown_request")
        return result([saved], "receipt")
    if name in ("show receipt for", "forget receipt for"):
        from .protocol import receipt

        return receipt(ctx, a["target"], forget=name == "forget receipt for")
    if name == "read next page of":
        raise Fault("page_request_required")
    if name == "help" and "topic" not in a:
        groups = {}
        for s in language.specs.values():
            groups[s.category] = groups.get(s.category, 0) + 1
        return result([{"category": k, "directives": v} for k, v in groups.items()], "categories")
    if name in ("help", "show requirements for"):
        topic = a["topic"].casefold()
        spec = language.by_name.get(topic)
        if spec:
            schema = spec.describe()
            schema.update(
                limits=LIMITS,
                available=available(ctx, spec),
                quotation="Quote literals with single or double quotes. Double the matching quote inside a literal.",
            )
            if spec.name == "run":
                schema["runner"] = {
                    "roots": ["1/master/", "1/software/", "mounted volumes"],
                    "arguments": 6,
                    "argument_bytes": 256,
                    "stdin": "attached file or EOF",
                }
            return result([schema], "help")
        a = {"category": topic}
    category = a.get("category", "").casefold()
    rows = [
        {
            "id": s.id,
            "name": s.name,
            "effect": s.effect,
            "returns": s.returns,
            "category": s.category,
            "available": available(ctx, s),
            "aliases": s.aliases,
        }
        for s in language.specs.values()
        if (not category or category in (s.category, s.family))
        and (not a.get("available") or available(ctx, s))
    ]
    if category and not rows:
        raise Fault("unknown_category")
    return result(rows, "catalogue", digest=language.digest)


def available(ctx, spec):
    if getattr(ctx, "adapter", None) and not ctx.adapter.supports(spec, ctx):
        return False
    if not ctx.gui and (not spec.headless or spec.effect == "gui"):
        return False
    key = "remote" if spec.effect == "remote" else spec.family
    if key in ctx.language.services:
        return bool(ctx.language.services[key].available(spec.id))
    if (
        spec.effect == "remote"
        or not ctx.gui
        and spec.name in ("change master password", "change master name")
    ):
        return False
    return bool(ctx.host) or spec.family not in ("legacy", "native")


def dispatch(ctx, step, incoming):
    name, a = step.name, step.args
    if "reference" in a:
        k = a["reference"]
        if a[k] not in ctx.variables:
            raise Fault("unknown_value")
        a = {**a, k: ctx.variables[a[k]]}
    family = step.spec.family
    if getattr(ctx, "adapter", None):
        outcome = ctx.adapter.provide(ctx, step, a, incoming)
        if outcome is not NotImplemented:
            return outcome
    service_key = "remote" if step.spec.effect == "remote" else family
    if service_key in ctx.language.services:
        from .providers import call

        return call(ctx, ctx.language.services[service_key], step, incoming)
    if family == "language":
        return explain(ctx, name, a)
    if family == "legacy":
        if not ctx.host:
            raise Fault("provider_unavailable")
        return ctx.legacy(name, a.get("arguments", []))
    if family == "files" and name in ("show changes in plan", "discard plan", "show change", "list changes"):
        from .journal import control

        return control(ctx, name, a)
    if family in ("files", "records") and step.spec.effect in ("write", "irreversible"):
        from . import changes as provider
    elif family == "files":
        from . import files as provider
    elif family == "records":
        from . import records as provider
    elif family == "jobs":
        from . import jobs as provider
    elif family == "projects":
        from . import projects as provider
    elif family == "native":
        from . import native as provider
    elif family == "system":
        from . import system as provider
    elif family == "archives":
        from . import archives as provider
    elif family == "repositories":
        from . import repositories as provider
    elif family == "recipes":
        from . import recipes as provider
    else:
        raise Fault("provider_unavailable", provider=family)
    return provider.perform(ctx, name, a, incoming)


def validate(ctx, steps):
    for step in steps:
        if getattr(ctx, "adapter", None) and not ctx.adapter.supports(step.spec, ctx):
            raise Fault("provider_unavailable", ctx.adapter.reason(step.spec), span=step.span)
        if "reference" in step.args and step.args[step.args["reference"]] not in ctx.variables:
            raise Fault("unknown_value", span=step.span)
        if step.name == "read next page of" and len(steps) > 1:
            raise Fault("page_request_required", span=step.span)
        if step.name == "cancel request" and len(steps) > 1:
            raise Fault("control_frame_required", span=step.span)
        if (step.spec.effect == "remote" or step.spec.family in ctx.language.services) and not available(
            ctx, step.spec
        ):
            raise Fault(
                "provider_unavailable",
                provider="remote" if step.spec.effect == "remote" else step.spec.family,
                span=step.span,
            )
        if not ctx.gui and (not step.spec.headless or step.spec.effect == "gui" or step.args.get("editor")):
            raise Fault("graphical_only", span=step.span)
        if step.name in ("change master name", "change master password") and not ctx.gui:
            raise Fault("interactive_input_required", span=step.span)
        if (
            step.name
            in (
                "append text to",
                "append bytes to",
                "save text to",
                "save bytes to",
                "replace lines",
                "save recipe",
            )
            and ctx.input is None
        ):
            raise Fault("input_required", span=step.span)
        if step.args.get("seconds", 0) > LIMITS["seconds"] or step.args.get("minutes", 0) > 10:
            raise Fault("limit_exceeded", span=step.span)
        if step.spec.effect == "irreversible" and not step.args.get("confirmed"):
            raise Fault("confirmation_required", status="needs_approval", span=step.span)
        if step.name == "search" and step.args.get("pattern"):
            from .files import pattern

            for term in step.args.get("terms", [step.args.get("term")]):
                pattern(term)


def collect(ctx, outcome, started, maximum=None):
    items, size, first = [], 0, None
    stream = iter(outcome.items)
    try:
        while maximum is None or len(items) < maximum:
            item = next(stream, None)
            if item is None:
                break
            if first is None:
                first = elapsed(started)
            if len(items) >= LIMITS["rows"]:
                raise Fault("limit_exceeded", limit="rows")
            size += len(encode(item))
            if size > LIMITS["output"]:
                raise Fault("limit_exceeded", limit="output")
            if not len(items) % 128:
                ctx.tick()
            items.append(item)
    finally:
        if hasattr(stream, "close"):
            stream.close()
    outcome.items = items
    if first is not None:
        outcome.data["first_item_ms"] = first
    if ctx.links:
        outcome.data["links"] = dict(ctx.links)
    return outcome


def sequence(ctx, steps, *, validated=False):
    """Execute independent sequences and conditional branches, retaining every outcome."""
    if not validated:
        validate(ctx, steps)
    if any(step.link == "also" for step in steps):
        return together(ctx, steps)
    return chain(ctx, steps)


def together(ctx, steps):
    """Return each independent read with its own row range and typed outcome."""
    bounds = [0, *(i for i, step in enumerate(steps) if step.link == "also"), len(steps)]
    items, groups, receipts, versions = [], [], [], {}
    size = 0
    status, code = "ok", "collected"
    for start, end in pairwise(bounds):
        response = chain(ctx, steps[start:end])
        if status == "ok" and response["status"] != "ok":
            status, code = response["status"], response["code"]
        for step in response["steps"]:
            step["step"] += start
            receipts.append(step)
        rows = response["items"]
        size += len(encode(rows))
        if size > LIMITS["output"] or len(items) + len(rows) > LIMITS["rows"]:
            raise Fault("limit_exceeded", limit="collected_results")
        groups.append(
            {
                "first_step": start + 1,
                "last_step": end,
                "offset": len(items),
                "rows": len(rows),
                "schema": response["schema"],
                "status": response["status"],
                "code": response["code"],
            }
        )
        items.extend(rows)
        for path, key in ctx.versions.items():
            if versions.setdefault(path, key) != key:
                raise Fault("stale_revision", path=ctx.display(path))
    ctx.versions = versions
    ctx.recheck(versions)
    return {
        "status": status,
        "code": code,
        "steps": receipts,
        "groups": groups,
        "items": items,
        "schema": "collection.v1",
        "cwd": ctx.display(),
        "complete": True,
        "next": None,
        "bytes_read": ctx.bytes,
        "entries": ctx.entries,
    }


def chain(ctx, steps):
    previous = None
    reasons = []
    receipts = []
    streams = []
    output = result()
    for index, step in enumerate(steps):
        base = {"step": index + 1, "directive": step.name, "id": step.spec.id, "span": list(step.span)}
        if step.link in ("start", ";", "also"):
            previous = None
            ctx.versions.clear()
            ctx.links.clear()
        if step.link == "otherwise":
            if previous is None or not (
                previous.status == "failed" or previous.status == "ok" and not previous.predicate
            ):
                receipts.append(dict(base, status="skipped", code="fallback_unused"))
                continue
            if previous.status == "failed":
                reasons.pop()
                receipts[-1]["handled"] = True
            previous = None
            ctx.versions.clear()
        if step.link == "then" and (not previous or previous.status != "ok" or not previous.predicate):
            receipts.append(dict(base, status="skipped", code="dependency_failed"))
            previous = None
            continue
        start = time.perf_counter()
        incoming = previous.items if previous is not None else ()
        ctx.incoming_schema = previous.schema if previous is not None else None
        ctx.bound = dict(ctx.versions)
        next_step = steps[index + 1] if index + 1 < len(steps) else None
        ctx.path_fields = None
        if step.spec.returns == "path" and can_pipe(step, next_step):
            if next_step.name == "count":
                ctx.path_fields = {next_step.args["field"]} if "field" in next_step.args else set()
            elif next_step.name == "keep":
                ctx.path_fields = set(next_step.args["fields"])
        ctx.demand = (
            next_step.args["count"]
            if next_step
            and next_step.link == "then"
            and next_step.name == "take"
            and step.spec.effect == "read"
            else None
        )
        try:
            ctx.tick()
            if ctx.bound and step.spec.effect in ("write", "launch", "irreversible"):
                ctx.recheck(ctx.bound)
            outcome = dispatch(ctx, step, incoming)
            if not isinstance(outcome, type(output)):
                raise Fault("missing_result")
            if can_pipe(step, next_step) and outcome.status == "ok":
                # The next reader pulls rows on demand. A side effect always
                # follows a fully validated, collected boundary.
                pipe = Stream(ctx, outcome, base, start, incoming)
                streams.append(pipe)
                receipts.append(base)
                outcome.items = pipe
                previous = outcome
                continue
            outcome = collect(ctx, outcome, start, ctx.demand)
            if ctx.demand is not None:
                outcome.data["demand"] = ctx.demand
            if step.spec.effect == "read" and step.name not in ("watch", "follow"):
                ctx.recheck(ctx.versions)
        except UpstreamError:
            outcome = None
        except Exception as error:  # noqa: BLE001 - isolate the provider at the request boundary
            outcome = failure(error)
            if isinstance(error, ImportError):
                outcome = result(
                    code="provider_unavailable",
                    status="failed",
                    provider=step.spec.family,
                    message=str(error),
                )
        upstream = settle(streams)
        if upstream is not None:
            reasons.append(upstream)
            receipts.append(dict(base, status="skipped", code="dependency_failed"))
            output, previous = result(), None
            continue
        if outcome.status != "ok":
            reasons.append(outcome)
        if outcome.schema == "record":
            outcome.schema = step.spec.returns
        receipt = {
            **base,
            **outcome.data,
            "status": outcome.status,
            "code": outcome.code,
            "rows": len(outcome.items),
            "input_rows": len(incoming),
            "elapsed_ms": elapsed(start),
        }
        if step.spec.returns == "predicate":
            receipt["value"] = outcome.predicate
        receipts.append(receipt)
        output, previous = outcome, outcome
    final = reasons[0] if reasons else output
    return {
        "status": final.status,
        "code": final.code,
        "steps": receipts,
        "items": output.items,
        "schema": output.schema + ".v1",
        "cwd": ctx.display(),
        "complete": True,
        "next": None,
        "bytes_read": ctx.bytes,
        "entries": ctx.entries,
    }
