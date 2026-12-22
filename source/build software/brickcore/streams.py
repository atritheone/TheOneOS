"""Pull records through contiguous read-only steps. Writers never see a partial stream."""

import time

from .context import LIMITS, Fault, encode, failure

# Consumers in this set accept a single pass over their input without indexing it.
CONSUMERS = frozenset(
    (
        "where",
        "keep",
        "omit",
        "get",
        "rename field",
        "remove duplicates",
        "number lines",
        "trim spaces",
        "split text at",
        "take",
        "skip",
        "count",
        "sum",
        "average",
        "minimum",
        "maximum",
        "group by",
        "sort by",
    )
)
SOURCES = (
    frozenset(
        (
            "read",
            "search",
            "list files",
            "list tiers",
            "search files",
            "search names",
            "search tiers",
            "open tier",
            "open tiers",
            "expose tier",
            "expose tiers",
        )
    )
    | CONSUMERS
)


def can_pipe(step, following):
    return (
        following
        and step.name in SOURCES
        and following.link == "then"
        and following.name in CONSUMERS
        and step.spec.effect == "read"
    )


class UpstreamError(Exception):
    """The failure belongs to an earlier step. Remaining consumers are skipped."""


class Stream:
    def __init__(self, ctx, answer, receipt, start, incoming):
        self.ctx = ctx
        self.answer, self.receipt = answer, receipt
        self.start, self.incoming = start, incoming
        self.source = iter(answer.items)
        self.rows, self.size = 0, 0
        self.done = self.broken = False
        self.first = None

    def __len__(self):
        # The receipt uses the actual consumption count only after reading ends.
        return self.rows

    def __iter__(self):
        return self

    def __next__(self):
        try:
            row = next(self.source)
            if not self.rows % 128:
                self.ctx.tick()
            if not self.rows:
                self.first = round(1000 * (time.perf_counter() - self.start), 3)
            self.size += len(encode(row))
            self.rows += 1
            if self.rows > LIMITS["rows"] or self.size > LIMITS["total"]:
                raise Fault("limit_exceeded", limit="stream")
            return row
        except StopIteration:
            self.done = True
            if self.answer.status != "ok":
                self.broken = True
                raise UpstreamError() from None
            raise
        except UpstreamError:
            raise
        except Exception as error:
            self.answer = failure(error)
            self.broken = True
            raise UpstreamError() from error

    def finish(self, skipped):
        if hasattr(self.source, "close"):
            self.source.close()
        if skipped:
            self.receipt.update(status="skipped", code="dependency_failed")
            return
        self.receipt.update(self.answer.data)
        self.receipt.update(
            status=self.answer.status,
            code=self.answer.code,
            input_rows=len(self.incoming),
            rows=self.rows,
            streamed=True,
            exhausted=self.done,
            elapsed_ms=round(1000 * (time.perf_counter() - self.start), 3),
        )
        if self.first is not None:
            self.receipt["first_item_ms"] = self.first


def settle(streams):
    failure = None
    for producer in streams:
        producer.finish(failure is not None)
        if producer.broken or producer.answer.status != "ok":
            failure = failure or producer.answer
    streams.clear()
    return failure
