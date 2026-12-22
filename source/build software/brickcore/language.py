"""Pure, quote-preserving parser. Text, recipes and calls end in the same Step."""

import hashlib
import json
import re
from dataclasses import dataclass
from functools import cached_property, lru_cache

from .catalogue import EXCLUSIVE, entries, parts, usage
from .guide import legacy_accepts


class Fault(Exception):
    def __init__(self, code, message="", *, status="failed", **fields):
        self.code, self.status, self.fields = code, status, fields
        super().__init__(message or code.replace("_", " "))


@dataclass(frozen=True)
class Token:
    text: str
    start: int
    end: int
    quoted: bool = False
    parameter: tuple = ()

    @property
    def key(self):
        return None if self.quoted else self.text.casefold()


@dataclass(frozen=True)
class Step:
    spec: object
    args: dict
    link: str
    span: tuple
    spelling: str

    @property
    def name(self):
        return self.spec.name

    def typed(self):
        return {"id": self.spec.id, "args": self.args, "link": self.link}


def tokens(text, partial=False):
    if not isinstance(text, str) or "\0" in text or len(text) > 8192:
        raise Fault("invalid_text")
    i, n = 0, len(text)
    while i < n:
        start = i
        c = text[i]
        if c in ";\n":
            yield Token(";", i, i + 1)
            i += 1
        elif c.isspace():
            i += 1
        elif c in "'\"":
            data = []
            i += 1
            while i < n:
                if text[i] == c:
                    if i + 1 == n or text[i + 1] != c:
                        i += 1
                        break
                    i += 1
                data.append(text[i])
                i += 1
            else:
                if not partial:
                    raise Fault("invalid_quotation", "Close the quoted value.", span=[start, n])
            if i < n and not text[i].isspace() and text[i] != ";":
                raise Fault("invalid_quotation", "Separate quoted values with spaces.", span=[start, i + 1])
            yield Token("".join(data), start, i, True)
        else:
            while i < n and not text[i].isspace() and text[i] != ";":
                i += 1
            word = text[start:i]
            if any(op in word for op in ("&&", "|", '"', "\x60")) or word in ("&", ">", ">>", "<"):
                raise Fault(
                    "unsupported_operator", "Use then to chain steps or quote a literal.", span=[start, i]
                )
            yield Token(word, start, i)


OPERATORS = (
    "is not",
    "starts with",
    "ends with",
    "is below",
    "is after",
    "is before",
    "is",
    "contains",
    "matches",
    "exceeds",
)
VECTORS = {"words", "fields", "paths"}
VARIABLE = VECTORS | {"path", "glob", "text", "field"}
IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}\Z")


def validate(kind, value):
    if kind in ("int", "natural"):
        return type(value) is int and int(kind == "int") <= value <= 2**31 - 1
    if kind == "true":
        return value is True
    if kind in VECTORS:
        return (
            isinstance(value, list)
            and 0 < len(value) <= 128
            and all(validate("word" if kind == "words" else "path", x) for x in value)
        )
    if not isinstance(value, str) or "\0" in value or len(value) > 8192:
        return False
    if kind == "name":
        return IDENTIFIER.fullmatch(value) is not None
    if kind == "operator":
        return value in OPERATORS
    return bool(value) or kind == "word"


def value_of(kind, words):
    if kind == "words":
        return [w.text for w in words]
    if kind in ("paths", "fields"):
        fields, part = [], []
        for w in words:
            if w.key == "and":
                fields.append(" ".join(part))
                part = []
            else:
                part.append(w.text)
        return fields + [" ".join(part)]
    text = " ".join(w.text for w in words)
    if kind in ("int", "natural"):
        return int(text) if not words[0].quoted and re.fullmatch(r"[0-9]{1,10}", text) else None
    if kind == "operator":
        return text.casefold() if all(not x.quoted for x in words) else None
    return text


@lru_cache(maxsize=512)
def file_words(rules, clauses):
    """Keep an unfinished connector out of a path, including in a shorter legacy form."""
    return frozenset(
        token
        for rule in rules
        for token in parts(rule)
        if isinstance(token, str) and token in ("to", "from", "with", "in", "as")
    ) | frozenset(parts(c)[0] for c in clauses if c and isinstance(parts(c)[0], str))


def match(rule, words, reserved=(), *, whole_source=False):
    """Bounded backtracking only at a declared connective. Never ask the disk."""
    pattern = parts(rule)
    answers = []
    budget = 1024

    def walk(index, offset, fields):
        nonlocal budget
        budget -= 1
        if budget < 0:
            raise Fault("ambiguous_arguments", "Quote operands containing connector words.")
        if index == len(pattern):
            if offset == len(words):
                answers.append(fields)
            return
        p = pattern[index]
        if isinstance(p, str):
            if p.startswith("@"):
                walk(index + 1, offset, {**fields, p[1:]: True})
            elif offset < len(words) and p == words[offset].key:
                walk(index + 1, offset + 1, fields)
            return
        if offset >= len(words):
            return
        key, kind = p
        if kind == "glob" and key == "source" and "to" not in pattern and not whole_source:
            # The legacy positional forms require a single source token,
            # with the same quote-sensitive expansion as the longer form.
            ends = (offset + 1,)
        elif kind in VARIABLE:
            nxt = pattern[index + 1] if index + 1 < len(pattern) else ""
            if not nxt or isinstance(nxt, str) and nxt.startswith("@"):
                ends = (len(words),)
            else:
                ends = (
                    j for j in range(offset + 1, len(words)) if isinstance(nxt, list) or words[j].key == nxt
                )
        elif kind == "operator":
            ends = range(min(offset + 2, len(words)), offset, -1)
        else:
            ends = (offset + 1,)
        for end in ends:
            chunk = words[offset:end]
            if (
                reserved
                and (
                    kind in ("glob", "path", "paths")
                    and key != "topic"
                    or kind == "word"
                    and key in ("left", "right", "source", "destination", "path")
                    or kind == "words"
                    and key == "arguments"
                )
                and any(word.key in reserved for word in chunk)
            ):
                continue
            extra = {}
            if len(chunk) == 1 and chunk[0].parameter:
                parameter, declared = chunk[0].parameter
                if kind in ("path", "glob") and declared in ("tier", "file"):
                    val = "target"
                elif kind in ("int", "natural") and declared == "number":
                    val = 2**31 - 1 if key in ("to", "end") else 1
                elif kind in ("word", "text") and declared in ("text", "number"):
                    val = "literal"
                else:
                    continue
                extra["@parameter:" + key] = (parameter, kind)
            else:
                if len(chunk) > 1 and any(w.parameter for w in chunk):
                    continue
                val = value_of(kind, chunk)
            if not validate(kind, val):
                continue
            if kind == "glob" and any(not w.quoted and any(c in w.text for c in "*?[") for w in chunk):
                extra["wildcard"] = True
            if kind == "path" and key == "path" and len(chunk) == 1 and chunk[0].key == "each":
                extra["each"] = True
            if kind in ("path", "glob") and len(chunk) == 2 and chunk[0].key == "value":
                extra["reference"] = key
                val = chunk[1].text
            if kind == "field" and len(chunk) == 1 and chunk[0].quoted:
                extra["literal"] = True
            if kind == "fields":
                literals = [w.text for w in chunk if w.quoted and w.text in val]
                if literals:
                    extra["literal_fields"] = literals
            if kind == "text" and key == "value" and len(chunk) == 1 and chunk[0].quoted:
                extra["quoted_value"] = True
            if key in ("target", "path") and chunk[0].key == "it" and len(chunk) == 1:
                extra["it"] = True
            walk(index + 1, end, {**fields, key: val, **extra})
            if len(answers) > 1:
                raise Fault("ambiguous_arguments", "Quote each operand containing connector words.")
            if kind == "operator" and answers:
                break

    walk(0, 0, {})
    return answers[0] if answers else None


def shape(rule):
    result = {}
    for p in parts(rule):
        if isinstance(p, list):
            result[p[0]] = p[1]
        elif p.startswith("@"):
            result[p[1:]] = "true"
    return result


def bind(spec, args):
    if not isinstance(args, dict):
        raise Fault("invalid_arguments")
    if spec.legacy and "arguments" in args and not validate("words", args["arguments"]):
        raise Fault("invalid_arguments")
    if spec.legacy and not legacy_accepts(spec.legacy, args.get("arguments", [])):
        raise Fault("invalid_arguments", spec.legacy["usages"][0])
    for rule in spec.rules:
        required = shape(rule)
        if not required.keys() <= args.keys():
            continue
        slots = dict(required)
        for clause in spec.clauses:
            extra = shape(clause)
            if extra.keys() <= args.keys():
                slots.update(extra)
        if spec.name == "copy" and required.get("destination") == "word":
            slots["positional"] = "true"
        if "glob" in slots.values():
            slots["wildcard"] = "true"
        if "path" in slots.values() or "glob" in slots.values():
            slots["reference"] = "name"
        if "field" in slots.values():
            slots["literal"] = "true"
        if "fields" in slots.values():
            slots["literal_fields"] = "fields"
        if slots.get("value") == "text":
            slots["quoted_value"] = "true"
        if "path" in slots:
            slots["each"] = "true"
        if "path" in slots or "target" in slots:
            slots["it"] = "true"
        if all(k in slots and validate(slots[k], v) for k, v in args.items()):
            if "reference" in args and (
                args["reference"] not in required or required[args["reference"]] not in ("path", "glob")
            ):
                continue
            break
    else:
        raise Fault("invalid_arguments", "Check the arguments for " + spec.name + ".")
    for keys in EXCLUSIVE:
        if sum(k in args for k in keys) > 1:
            raise Fault("conflicting_clauses")
    if args.get("from", 0) > args.get("to", 2**31) or args.get("byte", 0) > args.get("end", 2**31):
        raise Fault("invalid_range")
    if "format" in args and args["format"].casefold() not in (
        "text",
        "bytes",
        "json",
        "records",
        "jsonl",
        "csv",
        "tsv",
        "toml",
    ):
        raise Fault("invalid_format")
    if any(k in args for k in ("kilobytes", "byte")) and any(
        k in args for k in ("numbers", "lines", "table")
    ):
        raise Fault("conflicting_clauses")
    if "fields" in args and (
        len(set(args["fields"])) != len(args["fields"])
        or not set(args.get("literal_fields", ())) <= set(args["fields"])
    ):
        raise Fault("invalid_field")
    if args.get("each") and (spec.name != "read" or args.get("path") != "each"):
        raise Fault("incompatible_input")
    if args.get("it") and (args.get("target") != "it" or spec.family != "jobs"):
        raise Fault("incompatible_input")
    if args.get("context", 0) > 100 or args.get("depth", 0) > 128:
        raise Fault("limit_exceeded")
    if spec.name in ("watch", "follow", "watch system performance") and not (
        "seconds" in args or "minutes" in args
    ):
        raise Fault("duration_required")
    if spec.name in ("run", "replace", "copy", "move", "rename") and any(
        args.get(k) == "" for k in ("old", "path", "source", "destination")
    ):
        raise Fault("invalid_arguments")
    if spec.name == "run" and args.get("behind") and ("output" in args or "errors" in args):
        raise Fault("conflicting_clauses", "Use a foreground run to save captured output.")
    if spec.name == "save recipe" and not args.get("recipe"):
        raise Fault("invalid_recipe_name")
    if spec.name == "split text at" and not args.get("separator"):
        raise Fault("invalid_arguments", "The separator cannot be empty.")
    return args


def parse_args(spec, rest):
    args, upper = {}, len(spec.clauses)
    while rest and spec.clauses:
        options = []
        for index, clause in enumerate(spec.clauses):
            length = sum(not isinstance(p, str) or not p.startswith("@") for p in parts(clause))
            if length <= len(rest):
                value = match(clause, rest[-length:])
                if value is not None:
                    options.append((length, -index, value))
        if not options:
            break
        length, negative, value = max(options)
        if -negative >= upper or value.keys() & args.keys():
            raise Fault("conflicting_clauses", "Check clause order and repetitions.")
        upper = -negative
        args.update(value)
        rest = rest[:-length]
    reserved = file_words(spec.rules, spec.clauses)
    for rule in spec.rules:
        fields = match(rule, rest, reserved, whole_source=spec.name == "copy" and rule == "{source:glob}")
        if fields is None:
            continue
        if fields.keys() & args.keys():
            raise Fault("conflicting_clauses")
        if spec.name == "replace" and "with" not in rule and any(w.key == "with" for w in rest):
            raise Fault("invalid_arguments", "Use replace old with new in path.")
        values = {**fields, **args}
        # Keep parsing independent of the filesystem. Only an unquoted
        # positional pair is ambiguous with a single existing filename.
        if (
            spec.name == "copy"
            and len(rest) == 2
            and "destination" in fields
            and not fields.get("wildcard")
            and all(not w.quoted and not w.parameter for w in rest)
        ):
            values["positional"] = True
        references = {k[11:]: values.pop(k) for k in tuple(values) if k.startswith("@parameter:")}
        bound = bind(spec, values)
        # Only the recipe compiler can supply parameter tokens. Ordinary
        # typed callers cannot submit an internal slot through bind().
        if references:
            bound["_parameters"] = references
        return bound
    if any(word.key in reserved for word in rest):
        raise Fault(
            "invalid_arguments",
            "Complete the clause or quote the whole path. Try " + spec.name + " " + usage(spec.rules[0]),
        )
    raise Fault("invalid_arguments", "Try " + spec.name + " " + usage(spec.rules[0]))


LINKS = ("then", "also", "otherwise", ";")


class Language:
    links = LINKS

    def __init__(self, original=(), services=()):
        self.specs = entries(original)
        self.services = {}
        if services:
            from .providers import register

            self.services = register(self, services)
        self.by_id, self.by_name, self.trie = {}, {}, {}
        for spec in self.specs.values():
            if spec.id in self.by_id:
                raise ValueError("duplicate directive ID")
            self.by_id[spec.id] = spec
            for name in (spec.name, *spec.aliases):
                key = name.casefold()
                if key in self.by_name:
                    raise ValueError("duplicate name " + key)
                self.by_name[key] = spec
                node = self.trie
                for word in key.split():
                    node = node.setdefault(word, {})
                node[""] = spec

        for service in self.services.values():
            for spec in service.directives:
                for example in spec.examples:
                    if self.parse(example)[-1].spec is not spec:
                        raise ValueError("service example resolves to a different directive")

    @cached_property
    def digest(self):
        entries = [s.describe() for s in self.specs.values()]
        entries.append({"links": LINKS})
        if self.services:
            entries.append({"services": {k: v.version for k, v in self.services.items()}})
        return hashlib.sha256(json.dumps(entries, sort_keys=True).encode()).hexdigest()

    def head(self, words):
        node, answer = self.trie, (None, 0)
        for i, word in enumerate(words):
            if not word.key or word.key not in node:
                break
            node = node[word.key]
            if "" in node:
                answer = node[""], i + 1
        return answer

    def complete(self, text):
        words = list(tokens(text, partial=True))
        last = max((i for i, w in enumerate(words) if w.key in LINKS), default=-1)
        prefix = text[words[last].end if last >= 0 else 0 :].casefold().lstrip()
        if prefix.startswith(("help ", "show requirements for ")):
            head = "help " if prefix.startswith("help ") else "show requirements for "
            return [head + k for k in self.by_name if k.startswith(prefix[len(head) :])]
        proposals = [k for k in self.by_name if k.startswith(prefix)]
        words = words[last + 1 :]
        spec, length = self.head(words)
        if spec and len(words) > length:
            # Try a representative suffix with the real binder. This omits
            # repeats, out-of-order clauses and contradictory options.
            for clause in spec.clauses:
                sample = " ".join(
                    p if isinstance(p, str) else "1" if p[1] in ("int", "natural") else "text"
                    for p in parts(clause)
                    if not isinstance(p, str) or not p.startswith("@")
                )
                suffix = list(tokens(sample))
                for used in range(min(len(suffix) - 1, len(words) - length - 1), -1, -1):
                    if used and (
                        any(w.quoted for w in words[-used:])
                        or not sample.startswith(" ".join(w.key for w in words[-used:]))
                    ):
                        continue
                    rest = words[length : len(words) - used]
                    try:
                        parse_args(spec, rest)
                        parse_args(spec, rest + suffix)
                    except Fault:
                        continue
                    proposals.append(usage(clause))
                    break
        return list(dict.fromkeys(proposals))

    def parse(self, text, *, parameters=None):
        result, words, link = [], [], "start"
        for token in [*tokens(text), Token(";", len(text), len(text))]:
            if token.key not in LINKS:
                words.append(token)
                if len(words) > 256:
                    raise Fault("limit_exceeded")
                continue
            if not words:
                if token.key != ";" or link in ("then", "also", "otherwise"):
                    raise Fault("missing_step", span=[token.start, token.end])
                continue
            spec, n = self.head(words)
            span = (words[0].start, words[-1].end)
            if not spec:
                raise Fault("unknown_directive", span=span)
            try:
                rest = words[n:]
                if parameters:
                    rest = parameter_tokens(rest, parameters)
                args = parse_args(spec, rest)
            except Fault as error:
                error.fields.setdefault("span", span)
                raise
            result.append(Step(spec, args, link, span, text[span[0] : words[n - 1].end]))
            link, words = token.key, []
        return self.check(result)

    def call(self, data):
        steps = []
        calls = data.get("steps") if isinstance(data, dict) and set(data) == {"steps"} else [data]
        if not isinstance(calls, list):
            raise Fault("invalid_call")
        for index, item in enumerate(calls):
            if (
                not isinstance(item, dict)
                or set(item) - {"id", "args", "link"}
                or not isinstance(item.get("id"), str)
            ):
                raise Fault("invalid_call")
            spec = self.by_id.get(item["id"])
            if not spec:
                raise Fault("unknown_directive")
            args = bind(spec, item.get("args", {}))
            link = item.get("link", "then" if index else "start")
            steps.append(Step(spec, args, link, (), spec.name))
        return self.check(steps)

    @staticmethod
    def check(steps):
        if not steps or len(steps) > 64:
            raise Fault("invalid_chain")
        previous = None
        together = any(step.link == "also" for step in steps)
        for step in steps:
            if together and (step.link in ("otherwise", ";") or step.spec.effect != "read"):
                raise Fault(
                    "independent_reads_only",
                    "Use also between read-only chains. Use then for a dependent change.",
                    span=step.span,
                )
            if step.link not in (("start",) if previous is None else LINKS):
                raise Fault("invalid_chain", span=step.span)
            if step.link == "otherwise" and previous.link == "otherwise":
                raise Fault("invalid_chain", span=step.span)
            need = step.spec.accepts
            if step.args.get("it"):
                need = ("operation",)
            if step.args.get("each"):
                need = ("path",)
            if need:
                if step.link != "then":
                    raise Fault("input_required", span=step.span)
                kind = previous.spec.returns
                if not (kind in need or "records" in need and kind not in ("change", "legacy")):
                    raise Fault("incompatible_input", span=step.span)
            previous = step
        return steps


def parameter_tokens(words, parameters):
    """Bind a declared recipe input to one slot. Never parse its run-time value."""
    output = []
    index = 0
    while index < len(words):
        word = words[index]
        if (
            word.key == "value"
            and index + 1 < len(words)
            and not words[index + 1].quoted
            and words[index + 1].text in parameters
        ):
            name = words[index + 1].text
            output.append(Token(name, word.start, words[index + 1].end, True, (name, parameters[name])))
            index += 2
        else:
            output.append(word)
            index += 1
    return output
