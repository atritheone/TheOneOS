"""Data-only codecs and composable, schema-preserving operations on rows."""

import base64
import csv
import heapq
import io
import json
import re
from datetime import datetime
from decimal import Decimal, DecimalException, Inexact, localcontext
from itertools import islice

from .context import LIMITS, Fault, result
from .files import pattern


def unique(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise Fault("duplicate_key", field=key)
        out[key] = value
    return out


def invalid_number(value):
    raise Fault("invalid_number", "Non-finite numbers are unsupported.")


def parse_json(text):
    try:
        return json.loads(text, object_pairs_hook=unique, parse_constant=invalid_number, parse_float=Decimal)
    except json.JSONDecodeError as error:
        raise Fault("invalid_json", error.msg, line=error.lineno, column=error.colno) from None
    except (ValueError, RecursionError):
        raise Fault("invalid_json") from None


def json_equal(left, right):
    """JSON has distinct boolean and number types. Numeric spelling is immaterial."""
    if isinstance(left, bool) or isinstance(right, bool):
        return left is right
    if isinstance(left, dict):
        return (
            isinstance(right, dict)
            and left.keys() == right.keys()
            and all(json_equal(value, right[key]) for key, value in left.items())
        )
    if isinstance(left, list):
        return (
            isinstance(right, list)
            and len(left) == len(right)
            and all(json_equal(x, y) for x, y in zip(left, right))
        )
    return left == right


def json_text(value, pretty=False):
    """Represent decimal numbers without converting to binary floating point."""
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (list, tuple, dict)):
        obj = isinstance(value, dict)
        parts = (
            [
                (json.dumps(k, ensure_ascii=False) + (": " if pretty else ":") + json_text(v, pretty))
                for k, v in value.items()
            ]
            if obj
            else [json_text(v, pretty) for v in value]
        )
        body = ",".join(parts)
        if pretty and parts:
            body = "\n  " + ",\n".join(parts).replace("\n", "\n  ") + "\n"
        return ("{" + body + "}") if obj else ("[" + body + "]")
    return json.dumps(value, ensure_ascii=False, allow_nan=False, default=str)


def parse_data(data, fmt, path):
    text = data.decode("utf-8" if fmt == "text" else "utf-8-sig")
    if fmt == "text":
        yield {"text": text}
    elif fmt in ("csv", "tsv", "table"):
        delimiter = "\t" if fmt == "tsv" or fmt == "table" and path and path.suffix.lower() == ".tsv" else ","
        reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
        try:
            header = next(reader, [])
            if not header or "" in header or len(header) != len(set(header)):
                raise Fault("invalid_header", line=1)
            for fields in reader:
                if len(fields) != len(header):
                    raise Fault("invalid_row", line=reader.line_num)
                yield dict(zip(header, fields))
        except csv.Error as error:
            raise Fault("invalid_csv", str(error), line=reader.line_num) from None
    elif fmt in ("records", "jsonl"):
        for line, raw in enumerate(io.StringIO(text), 1):
            try:
                row = parse_json(raw)
            except Fault as error:
                error.fields["line"] = line
                raise
            if not isinstance(row, dict):
                raise Fault("record_required", line=line)
            yield row
    elif fmt in ("json", "toml"):
        if fmt == "toml":
            import tomllib

            value = tomllib.loads(text, parse_float=Decimal)
        else:
            value = parse_json(text)
        for entry in value if isinstance(value, list) else (value,):
            yield entry if isinstance(entry, dict) else {"value": entry}
    else:
        raise Fault("invalid_format")


def single(row):
    if not isinstance(row, dict):
        return row
    if len(row) == 1:
        return next(iter(row.values()))
    if "text" in row:
        return row["text"]
    raise Fault("projection_required", "Select a single field first.")


def serialize(rows, suffix, *, schema=None, existing=b""):
    """Keep explicit text/byte streams exact. Infer a record codec only for tables."""
    if schema == "bytes":
        return existing + b"".join(base64.b64decode(r["base64"], validate=True) for r in rows)
    if schema == "text":
        return existing + "".join(r["text"] for r in rows).encode()
    ext = suffix.casefold()
    if ext == ".json":
        if existing:
            old = parse_json(existing.decode("utf-8-sig"))
            if not isinstance(old, list):
                raise Fault("array_required")
            rows = old + list(rows)
            existing = b""
        data = json_text(rows) + "\n"
    elif ext in (".jsonl", ".ndjson"):
        if existing:
            for _ in parse_data(existing, "records", None):
                pass
            if not existing.endswith(b"\n"):
                existing += b"\n"
        data = "".join(json_text(row) + "\n" for row in rows)
    elif ext in (".csv", ".tsv"):
        stream = io.StringIO(newline="")
        delimiter = "\t" if ext == ".tsv" else ","
        writer = csv.writer(stream, delimiter=delimiter, lineterminator="\n")
        if rows:
            if existing:
                for _ in parse_data(existing, ext[1:], None):
                    pass
                header = next(
                    csv.reader(io.StringIO(existing.decode("utf-8-sig"), newline=""), delimiter=delimiter)
                )
                if not existing.endswith(b"\n"):
                    existing += b"\n"
            else:
                header = list(rows[0])
                if not header or "" in header:
                    raise Fault("invalid_header")
                writer.writerow(header)
            keys = set(header)
            for row in rows:
                if row.keys() != keys:
                    raise Fault("inconsistent_fields")
                writer.writerow([row[key] for key in header])
        data = stream.getvalue()
    else:
        data = "".join(str(single(row)) + "\n" for row in rows)
    return existing + data.encode()


def lookup(row, field, literal=False):
    if field == "first word" and not literal and "text" in row:
        words = row["text"].split(None, 1)
        return words[0] if words else ""
    value = row
    for key in [field] if literal else field.split("."):
        if isinstance(value, dict) and key in value:
            value = value[key]
        elif isinstance(value, list) and key.isdecimal() and int(key) < len(value):
            value = value[int(key)]
        else:
            raise Fault("missing_field", field=field)
    return value


def numeric(value, row=None):
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
        raise Fault("invalid_number", row=row)
    try:
        number = Decimal(str(value))
        if not number.is_finite() or abs(number.adjusted()) > 500 or len(number.as_tuple().digits) > 512:
            raise Fault("invalid_number", row=row)
        return number
    except DecimalException:
        raise Fault("invalid_number", row=row) from None


def measure(text):
    m = re.fullmatch(
        r"([+-]?\d+(?:\.\d+)?)\s*(bytes?|kilobytes?|megabytes?|gigabytes?|seconds?|minutes?|hours?)?",
        text,
        re.IGNORECASE,
    )
    if not m:
        return numeric(text)
    unit = (m[2] or "byte").casefold().rstrip("s")
    # Decimal multiplication otherwise inherits the default precision of 28.
    with localcontext() as decimal:
        decimal.prec = 544
        decimal.traps[Inexact] = True
        return (
            numeric(m[1])
            * {
                "byte": 1,
                "kilobyte": 1024,
                "megabyte": 1024**2,
                "gigabyte": 1024**3,
                "second": 1,
                "minute": 60,
                "hour": 3600,
            }[unit]
        )


def satisfies(row, a):
    field, op, other = a["field"], a["operator"], a["value"]
    try:
        value = lookup(row, field, a.get("literal"))
    except Fault:
        if op in ("is", "is not") and other == "missing" and not a.get("quoted_value"):
            return op == "is"
        raise
    if op in ("is", "is not"):
        if other == "missing" and not a.get("quoted_value"):
            return op == "is not"
        if isinstance(value, bool) or value is None:
            equal = other.casefold() == json.dumps(value)
        elif isinstance(value, (int, float, Decimal)):
            equal = numeric(value) == measure(other)
        else:
            equal = value == other
        return equal if op == "is" else not equal
    if op in ("exceeds", "is below"):
        number, threshold = numeric(value), measure(other)
        return number > threshold if op == "exceeds" else number < threshold
    if not isinstance(value, str):
        raise Fault("incompatible_input")
    if op in ("is after", "is before"):
        x, y = datetime.fromisoformat(value), datetime.fromisoformat(other)
        if not x.tzinfo or not y.tzinfo:
            raise Fault("timezone_required")
        return x > y if op == "is after" else x < y
    if op == "starts with":
        return value.startswith(other)
    if op == "ends with":
        return value.endswith(other)
    if op == "contains":
        return other in value
    if op == "matches":
        return pattern(other, True).search(value) is not None
    raise Fault("invalid_operator")


def key(value):
    return (type(value).__name__, json_text(value))


def perform(ctx, name, a, incoming):
    field = a.get("field")
    value = lambda row: lookup(row, field, a.get("literal"))
    if name == "check json":
        parse_json(ctx.read(ctx.resolve(a["path"])).decode("utf-8-sig"))
        return result([{"valid": True}], "valid")
    if name == "remember as":
        ctx.keep(a["name"], incoming)
        return result(incoming, "remembered", value=a["name"], schema=ctx.incoming_schema)
    if name in ("show value", "forget value", "join with value", "combine with value"):
        saved = ctx.values.get(a["name"])
        if saved is None:
            raise Fault("unknown_value")
        if name == "show value":
            return result(
                saved * (2 if a.get("twice") else 1),
                "value",
                schema=ctx.value_schemas.get(a["name"]) or "record",
            )
        if name == "forget value":
            del ctx.values[a["name"]]
            ctx.value_schemas.pop(a["name"], None)
            return result(code="forgotten")
        if name == "combine with value":
            return result((*incoming, *saved))
        index = {}
        for row in saved:
            k = key(value(row))
            if k in index:
                raise Fault("duplicate_join_key", field=field)
            index[k] = row
        rows = []
        for row in incoming:
            other = index.get(key(value(row)))
            if other is not None:
                if (other.keys() & row.keys()) - {field}:
                    raise Fault("duplicate_field")
                rows.append({**row, **other})
        return result(rows, "joined")
    if name in ("count", "group by"):
        if not field:
            return result([{"count": sum(1 for _ in incoming)}])
        if field == "count" or field == "items" and name == "group by":
            raise Fault("duplicate_field", "Rename this field before grouping.", field=field)
        groups = {}
        for row in incoming:
            v = value(row)
            group = groups.setdefault(key(v), {field: v, "count": 0})
            group["count"] += 1
            if name == "group by":
                group.setdefault("items", []).append(row)
        return result(groups.values(), "grouped")
    if name in ("sum", "average", "minimum", "maximum"):
        with localcontext() as decimal:
            decimal.prec = 2048
            decimal.traps[Inexact] = True
            answer, seen = 0, 0
            for seen, row in enumerate(incoming, 1):
                cell = numeric(value(row), seen)
                if name in ("sum", "average"):
                    answer += cell
                elif seen == 1 or (cell < answer if name == "minimum" else cell > answer):
                    answer = cell
            if not seen and name != "sum":
                return result([{name: None}], "empty")
            if name == "average":
                try:
                    answer /= seen
                except Inexact:
                    return result([{"numerator": str(answer), "denominator": seen}], "exact_ratio")
            return result([{name: int(answer) if answer == int(answer) else answer}], "aggregated")
    if name == "sort by":
        try:
            if getattr(ctx, "demand", None) is not None:
                rank = heapq.nlargest if a.get("descending") else heapq.nsmallest
                return result(
                    rank(ctx.demand, (row for row in incoming), key=value), "sorted", top=ctx.demand
                )
            return result(sorted(incoming, key=value, reverse=a.get("descending", False)), "sorted")
        except TypeError:
            raise Fault("incompatible_fields", field=field) from None
    if name == "reverse order":
        return result(reversed(incoming))
    if name == "take":
        return result(islice(incoming, a["count"]))
    if name == "skip":
        return result(islice(incoming, a["count"], None))
    if name == "join lines with":
        if len(a["separator"].encode()) * len(incoming) > LIMITS["output"]:
            raise Fault("limit_exceeded")
        return result([{"text": a["separator"].join(str(single(r)) for r in incoming)}])
    if name == "copy to clipboard":
        if not ctx.gui or not ctx.host:
            raise Fault("graphical_only")
        ctx.host.exset(serialize(incoming, ".txt").decode())
        return result(code="copied")

    def transformed():
        seen = set()
        for i, row in enumerate(incoming, 1):
            if name == "where":
                if satisfies(row, a):
                    yield row
            elif name == "get":
                selected = value(row)
                yield selected if isinstance(selected, dict) else {field: selected}
            elif name == "keep":
                yield {f: lookup(row, f, f in a.get("literal_fields", ())) for f in a["fields"]}
            elif name == "omit":
                omitted = set(a["fields"])
                if not omitted <= row.keys():
                    raise Fault("missing_field")
                yield {k: v for k, v in row.items() if k not in omitted}
            elif name == "rename field":
                if field not in row or a["new"] in row:
                    raise Fault("invalid_field")
                yield {a["new"] if k == field else k: v for k, v in row.items()}
            elif name == "remove duplicates":
                v = value(row) if field else row.get("text", row)
                marker = key(v)
                if marker not in seen:
                    seen.add(marker)
                    yield row
            elif name == "number lines":
                if "number" in row:
                    raise Fault("duplicate_field", "Rename the existing number field first.", field="number")
                yield {**row, "number": i}
            elif name == "trim spaces":
                yield {**row, "text": str(single(row)).strip()}
            elif name == "split text at":
                for part in str(single(row)).split(a["separator"]):
                    yield {**row, "text": part}
            else:
                raise Fault("provider_unavailable")

    return result(transformed(), "transformed")
