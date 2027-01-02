"""BPL 2 compiler. Build a closed instruction tree before reading answers or running steps."""
import re
from dataclasses import dataclass, field

import windows_brick as brick
from windows_brick import Fault
from .bpl import NAME, TYPES, MAX_DEPTH, MAX_STEPS, Statement, bind_arguments, operands
from .bpl_values import Expression, scalar

BLOCKS = {"if", "repeat", "each", "while", "until", "attempt", "procedure", "plan", "match"}
LEVELS = {"heading", "info", "warning", "error", "success", "verbose", "debug"}


@dataclass
class Instruction:
    line: int
    op: str
    name: str = ""
    args: tuple = ()
    body: list = field(default_factory=list)
    alternative: list = field(default_factory=list)
    cleanup: list = field(default_factory=list)
    handler: str = ""
    exits: tuple = ()
    library: tuple = ()
    request: object = None
    cases: list = field(default_factory=list)
    types: tuple = ()
    returns: str = "any"
    module: object = None


def signature(node, words):
    kinds = {"text", "number", "boolean", "list", "record", "instant", "duration", "any"}
    names, types = [], []
    if len(words) >= 2 and words[-2].key == "returning":
        node.returns = words[-1].key
        words = words[:-2]
    if node.returns not in kinds or words and (words[0].key != "with" or len(words) == 1):
        raise Fault("invalid_signature")
    i = 1
    while i < len(words):
        name = identifier(words[i].text)
        if words[i].quoted or name in names:
            raise Fault("invalid_signature", name)
        names.append(name)
        i += 1
        kind = "any"
        if i < len(words) and words[i].key == "as":
            if i + 1 >= len(words) or words[i+1].key not in kinds:
                raise Fault("invalid_signature", name)
            kind = words[i+1].key
            i += 2
        types.append(kind)
    node.args, node.types = tuple(names), tuple(types)
    return node


def identifier(name):
    if not re.fullmatch(NAME, name):
        raise Fault("invalid_name", name)
    return name


def declare(names, name, kind="local"):
    identifier(name)
    if name in names:
        raise Fault("duplicate_variable", name)
    names[name] = kind


def declaration(words, line):
    if len(words) < 4 or words[2].key != "as" or words[1].quoted:
        raise Fault("invalid_parameter")
    name, kind = identifier(words[1].text), words[3].key
    if kind not in (*TYPES, "switch", "boolean", "choice", "selection", "list"):
        raise Fault("invalid_parameter", name)
    spec = dict(line=line, kind=kind, choices=[], default=None)
    i = 4
    if kind in ("choice", "selection"):
        while i < len(words) and words[i].quoted:
            spec["choices"].append(words[i].text)
            i += 1
            if i == len(words) or words[i].key != "or":
                break
            i += 1
        if (len(set(spec["choices"])) < 2 or len(set(spec["choices"])) != len(spec["choices"])
                or len(spec["choices"]) > 64 or "" in spec["choices"]):
            raise Fault("invalid_choices")
    while i < len(words):
        key = words[i].key
        if key not in ("default", "prompt", "minimum", "maximum", "excludes", "requires") or i+1 >= len(words):
            raise Fault("invalid_parameter", name)
        if spec.get(key) is not None or kind == "switch" and key == "default":
            raise Fault("invalid_parameter", name)
        value = words[i+1].text
        if key in ("minimum", "maximum"):
            if kind != "number" or not re.fullmatch(r"-?\d{1,15}", value):
                raise Fault("invalid_range")
            value = int(value)
        spec[key] = value
        i += 2
    if spec.get("minimum", -10**15) > spec.get("maximum", 10**15):
        raise Fault("invalid_range")
    return name, spec


def convert(ctx, name, spec, value, check):
    kind = spec["kind"]
    if kind in ("path", "file", "tier") and not value.strip():
        raise Fault("invalid_parameter", name, line=spec["line"])
    if kind in TYPES:
        data = bind_arguments(ctx, {name: (spec["line"], kind, value)}, [], check)[name][1]
        if kind != "number":
            return data
        if spec.get("minimum", -10**15) <= int(data) <= spec.get("maximum", 10**15):
            return int(data)
    elif kind in ("switch", "boolean") and value.casefold() in ("true", "false"):
        return value.casefold() == "true"
    elif kind == "choice" and value in spec["choices"]:
        return value
    elif kind == "selection":
        selected = value if isinstance(value, list) else [value]
        if selected and len(selected) == len(set(selected)) and set(selected) <= set(spec["choices"]):
            return [item for item in spec["choices"] if item in selected]
    elif kind == "list":
        return value if isinstance(value, list) else [value]
    raise Fault("invalid_parameter", name, line=spec["line"])


def arguments(ctx, specs, args, check, defaults):
    supplied = {}
    positional = iter(k for k, v in specs.items() if v["kind"] != "switch")
    options = True
    words = iter(args)
    for word in words:
        if options and word == "--":
            options = False
            continue
        if options and word.startswith("--"):
            name, equal, data = word[2:].partition("=")
            if name not in specs:
                raise Fault("unknown_parameter", name)
            if not equal:
                data = "true" if specs[name]["kind"] == "switch" else next(words, None)
                if data is None:
                    raise Fault("parameter_required", name)
        else:
            name, data = next((k for k in positional if k not in supplied), None), word
            if name is None:
                raise Fault("invalid_arguments")
        if specs[name]["kind"] in ("list", "selection"):
            supplied.setdefault(name, []).append(data)
        elif name in supplied:
            raise Fault("duplicate_parameter", name)
        else:
            supplied[name] = data
    result = {}
    for name, spec in specs.items():
        if spec["default"] is not None:
            convert(ctx, name, spec, spec["default"], True)
        for key in ("excludes", "requires"):
            if key in spec and spec[key] not in specs:
                raise Fault("unknown_parameter", spec[key])
        if name not in supplied and "prompt" in spec:
            if name not in defaults:
                continue
        data = supplied.get(name, spec["default"])
        if name in defaults and name not in supplied:
            value = defaults[name]
            if spec["kind"] in ("list", "selection") and isinstance(value, list):
                data = [scalar(item) for item in value]
            else:
                data = scalar(value)
        if data is None and spec["kind"] == "switch":
            data = "false"
        if data is None:
            if check and not args:
                continue
            raise Fault("parameter_required", name, line=spec["line"])
        result[name] = convert(ctx, name, spec, data, check)
    return result


class Compiler:
    def compile(self, raw, args, check):
        try:
            source = raw.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
        except UnicodeError:
            raise Fault("invalid_encoding") from None
        if "\0" in source:
            raise Fault("invalid_text")
        names = dict.fromkeys(self.env, "parameter")
        lines = iter(enumerate(source.split("\n"), 1))
        for _, line in lines:
            if line.strip() and not line.lstrip().startswith("#"):
                break
        statements = []
        for self.line, line in lines:
            text = line.strip()
            if not text or text.startswith("#"):
                continue
            if len(statements) + len(self.specs) >= MAX_STEPS:
                raise Fault("limit_exceeded")
            if re.match(r"accept\b", text, re.I):
                if statements:
                    raise Fault("invalid_parameter", "Put parameters first.")
                name, spec = declaration(list(brick.tokens(text)), self.line)
                declare(names, name, "parameter")
                self.specs[name] = spec
                continue
            if text.lower() == "input":
                data = []
                for _, content in lines:
                    if content.strip().lower() == "end input":
                        break
                    data.append(content + "\n")
                else:
                    raise Fault("unterminated_input")
                statements.append(Statement(self.line, "input", data="".join(data).encode()))
            else:
                statements.append(Statement(self.line, "step", text))
        defaults = {}
        if not check:
            for option in self.options:
                if option.startswith("answers="):
                    path = self.ctx.resolve(option.partition("=")[2])
                    try:
                        defaults = brick.parse_json(self.ctx.read(path, 131072).decode("utf-8-sig"))
                    except (ValueError, RecursionError):
                        raise Fault("invalid_answers") from None
                    if not isinstance(defaults, dict) or not defaults.keys() <= self.specs.keys():
                        raise Fault("invalid_answers")
        self.env.update(arguments(self.ctx, self.specs, args, check, defaults))
        self.names = names
        result = self.blocks(statements)
        if not check:
            self.load_libraries()
        return result

    def blocks(self, statements):
        result = body = []
        stack = []
        pending = None
        activities = {}
        remembered = set()
        for line in statements:
            self.line = line.line
            if line.op == "input":
                if pending:
                    raise Fault("invalid_input")
                pending = line
                continue
            text = line.text
            key = text.lower()
            handler = re.fullmatch(rf"on failure(?: as ({NAME}))?", text, re.I)
            if stack and not pending:
                parent, outer, names = stack[-1]
                if parent.op == "match" and key.startswith("case "):
                    if body is parent.alternative:
                        raise Fault("unexpected_block")
                    self.names = names.copy()
                    body = []
                    parent.cases.append((Expression(list(brick.tokens(text))[1:], names).complete(), body))
                    continue
                if parent.op == "if" and key.startswith("otherwise if "):
                    if body is parent.alternative:
                        raise Fault("unexpected_block")
                    self.names = names.copy()
                    body = []
                    parent.cases.append((Expression(list(brick.tokens(text))[2:], names).complete(), body))
                    continue
            if handler or key in ("otherwise", "always", "end"):
                if pending or not stack:
                    raise Fault("unexpected_block")
                parent, outer, names = stack[-1]
                self.names = names.copy()
                if key == "end":
                    stack.pop()
                    self.names, body = names, outer
                    continue
                if key == "otherwise" and parent.op in ("match", "if") and body is not parent.alternative:
                    body = parent.alternative
                elif handler and parent.op == "attempt" and body is parent.body:
                    parent.handler = handler[1] or "problem"
                    declare(self.names, parent.handler, "error")
                    body = parent.alternative
                elif key == "always" and parent.op == "attempt" and body is not parent.cleanup:
                    body = parent.cleanup
                else:
                    raise Fault("unexpected_block")
                continue
            node = self.statement(line, pending, stack)
            if stack and stack[-1][0].op == "match" and body is stack[-1][0].body:
                raise Fault("case_required")
            if node.op == "each" and node.args[1] and node.args[1] not in remembered:
                raise Fault("unknown_value", node.args[1])
            remembered.update(s.args["name"] for s in line.steps if s.name == "remember as")
            if node.op == "progress" and not stack and activities is not None:
                action, _, _, parent_id = node.args
                if action == "start":
                    if node.name in activities or parent_id and parent_id not in activities:
                        raise Fault("invalid_activity", node.name)
                    activities[node.name] = parent_id
                elif node.name not in activities:
                    raise Fault("unknown_activity", node.name)
                elif action in ("finish", "fail", "cancel"):
                    if action == "finish" and node.name in activities.values():
                        raise Fault("active_children")
                    remove = {node.name}
                    for child, owner in activities.items():
                        if owner in remove:
                            remove.add(child)
                    for child in remove:
                        del activities[child]
            elif node.op == "call" or stack and node.op == "progress":
                activities = None
            if any(s.op == "plan" for s, _, _ in stack) and node.op not in ("package", "if", "each", "let"):
                raise Fault("invalid_plan_step", "Use package declarations and pure expressions in a plan.")
            pending = None
            body.append(node)
            if node.op in BLOCKS:
                if len(stack) >= MAX_DEPTH:
                    raise Fault("nesting_limit")
                stack.append((node, body, self.names))
                body = node.body
                self.names = self.names.copy()
                if node.op == "each":
                    declare(self.names, node.name, "loop")
                if node.op == "procedure":
                    for arg, kind in zip(node.args, node.types):
                        declare(self.names, arg, "numeric_argument" if kind == "number" else "parameter")
        if stack:
            raise Fault("expected_end", line=stack[-1][0].line)
        if pending:
            raise Fault("invalid_input", line=pending.line)
        return result

    def command(self, line, text, pending, predicate=False):
        from .bpl_values import lookup
        # Freeze the token boundaries once. A binding can only replace one operand.
        language = self.ctx.language
        tokens = list(brick.tokens(text, comparisons=True))
        if any(t.key == "value" and (i == 0 or tokens[i-1].key in brick.LINKS)
               for i, t in enumerate(tokens)):
            raise Fault("literal_directive_required")
        refs = {}
        for token in tokens:
            if not token.quoted and re.fullmatch(NAME+r"(?:\.\w+|\[-?\d{1,9}\])*", token.text):
                root = re.match(NAME, token.text)[0]
                refs[token.text] = root
        slots = {ref.start: ref for ref in operands(language, text, refs)}
        for ref in slots.values():
            if refs[ref.text] not in self.names:
                raise Fault("unknown_value", ref.text, span=(ref.start, ref.end))

        def bind(values):
            stream, skip, size = [], 0, len(text)
            for token in tokens:
                if token.start < skip:
                    continue
                ref = slots.get(token.start)
                if ref is None:
                    stream.append(token)
                    continue
                name = ref.text
                if values is None:
                    spec = self.specs.get(name, {})
                    numeric = spec.get("kind") == "number" or self.names.get(name) in ("number", "numeric_argument")
                    value = 1 if numeric else "sample"
                else:
                    value = lookup(values, name)
                literal = scalar(value)
                size += len(literal) - (ref.end - ref.start)
                if size > brick.LIMITS["text_characters"] or "\0" in literal:
                    raise Fault("argument_limit", name)
                stream.append(brick.Token(literal, ref.start, ref.end, type(value) is not int))
                skip = ref.end
            return language.parse_tokens(text, stream)
        line.steps = bind(None)
        if not line.steps:
            raise Fault("missing_step")
        if predicate and (len(line.steps) != 1 or line.steps[0].spec.effect != "read" or
                          line.steps[0].spec.returns != "predicate"):
            raise Fault("predicate_required")
        self.attach(line, pending)
        return line, bind

    def statement(self, line, pending, stack):
        text = line.text
        words = list(brick.tokens(text))
        key = words[0].key
        names = self.names

        def expr(tokens):
            return Expression(tokens, names).complete()

        def node(op, name="", *args):
            return Instruction(line.line, op, name, args)

        def match(pattern):
            return re.fullmatch(pattern, text, re.I)

        if pending and key not in ("capture",) and key in BLOCKS | {"for", "let", "set", "exit", "progress", "message"}:
            raise Fault("invalid_input")
        if m := match(rf"exchange ({NAME}) using value ([A-Za-z_][\w.\[\]]*) via (run .+)"):
            if pending:
                raise Fault("invalid_input")
            payload = expr(words[3:5])
            command = self.command(line, m[3], Statement(line.line, "input", data=b""))
            if (len(line.steps) != 1 or line.steps[0].name != "run" or
                    not line.steps[0].args.get("attached") or
                    line.steps[0].args.keys() & {"behind", "detached", "interactive", "base64", "front"}):
                raise Fault("invalid_helper", "Use one foreground run with input.")
            declare(names, m[1], "capture")
            result = node("capture", m[1], *command)
            result.request = payload
            return result
        if m := match(rf"capture ({NAME})(?: accepting exits (\d{{1,10}}(?:,\d{{1,10}})*))? from (.+)"):
            command = self.command(line, m[3], pending)
            declare(names, m[1], "capture")
            result = node("capture", m[1], *command)
            if m[2]:
                if len(line.steps) != 1 or line.steps[0].name != "run":
                    raise Fault("program_required")
                result.exits = tuple(map(int, m[2].split(",")))
            return result
        if pending:
            return node("command", "", *self.command(line, text, pending))
        if m := match(rf"(let|set) ({NAME}) (?:be|to) (.+)"):
            op, name = m[1].lower(), m[2]
            fn = expr(words[3:])
            if op == "let":
                declare(names, name, "number" if re.fullmatch(r"-?\d+", m[3]) else "local")
            elif names.get(name) not in ("number", "local"):
                raise Fault("immutable_value", name)
            return node(op, name, fn)
        if key == "if" and len(words) > 1:
            if words[1].key in ("value", "not", "true", "false", "(", "count", "instant", "duration", "lower", "upper"):
                return node("if", "", expr(words[1:]))
            return node("if", "predicate", *self.command(line, text[words[1].start:], None, True))
        if key == "repeat" and words[-1].key == "times":
            return node("repeat", "", expr(words[1:-1]))
        if key in ("while", "until", "match"):
            return node(key, "", expr(words[1:]))
        if m := match(rf"for each (row )?({NAME}) in value (.+)"):
            if m[1] or m[3] in names:
                return node("each", m[2], expr(words[5 if m[1] else 4:]), None)
            return node("each", m[2], None, identifier(m[3]))
        if key in ("break", "continue") and len(words) == 1:
            if not any(s.op in ("repeat", "each", "while", "until") for s, _, _ in stack):
                raise Fault("loop_required")
            return node(key)
        if key in ("attempt", "cancel", "rethrow") and len(words) == 1:
            if key == "rethrow" and "error" not in names.values():
                raise Fault("no_active_error")
            return node(key)
        if m := match(rf"await (all|any) ({NAME}(?: and {NAME})*) within (\d{{1,3}}) seconds into ({NAME})"):
            jobs = re.split(r" and ", m[2], flags=re.I)
            if len(set(jobs)) != len(jobs) or not 1 <= int(m[3]) <= 600 or len(jobs) > 64:
                raise Fault("invalid_arguments")
            if any(names.get(job) != "capture" for job in jobs):
                raise Fault("operation_required")
            declare(names, m[4])
            return node("await", m[4], m[1].lower(), jobs, int(m[3]))
        if key in ("exit", "fail", "write", "return"):
            if key == "return" and not any(s.op == "procedure" for s, _, _ in stack):
                raise Fault("procedure_required")
            return node(key, "", expr(words[1:]) if len(words)>1 else lambda values: 0)
        if key == "message" and len(words)>2 and words[1].key in LEVELS:
            return node(key, words[1].key, expr(words[2:]))
        if key == "progress" and len(words)>=3:
            action, name = words[1].key, identifier(words[2].text)
            parser = Expression(words[3:], names)
            amount = parent = None
            title = lambda values: ""
            if action == "start":
                title = parser.atom()
                if parser.i < len(parser.words) and parser.words[parser.i].key == "total":
                    parser.take()
                    amount = parser.atom()
                if parser.i < len(parser.words):
                    parser.take("parent")
                    parent = identifier(parser.take().text)
            elif action in ("advance", "set", "finish", "fail", "cancel"):
                if action in ("advance", "set"):
                    amount = parser.atom()
                if parser.i < len(parser.words):
                    title = parser.complete()
            else:
                raise Fault("invalid_progress")
            if parser.i != len(parser.words):
                raise Fault("invalid_progress")
            return node(key, name, action, title, amount, parent)
        if key in ("ask", "confirm", "choose") and len(words)>=3:
            name = identifier(words[1].text)
            parser = Expression(words[2:], names)
            title = parser.atom()
            choices = []
            private = False
            default = None
            if key == "choose":
                parser.take("from")
                while True:
                    choices.append(parser.atom())
                    if parser.i == len(parser.words) or parser.words[parser.i].key != "or":
                        break
                    parser.take()
            if parser.i < len(parser.words):
                if key == "ask" and parser.words[parser.i].key == "private":
                    parser.take()
                    private = True
                else:
                    parser.take("default")
                    default = parser.complete()
            if parser.i != len(parser.words):
                raise Fault("invalid_prompt")
            declare(names, name, "answer")
            return node(key, name, title, choices, default, private)
        if m := match(rf"use procedure ({NAME}) from '([A-Za-z0-9_ -]+\.bpl)' at ([0-9a-f]{{64}})(?: .+)?"):
            if stack or m[1] in self.functions:
                raise Fault("invalid_import")
            definition = signature(node("import", m[1]), words[7:])
            definition.library = (m[2], m[3].lower())
            self.functions[m[1]] = definition
            return definition
        if m := match(rf"procedure ({NAME})(?: .+)?"):
            if stack or m[1] in self.functions:
                raise Fault("invalid_procedure")
            definition = signature(node("procedure", m[1]), words[2:])
            self.functions[m[1]] = definition
            return definition
        if m := match(rf"call ({NAME})(?: with (.+))? into ({NAME})"):
            target = self.functions.get(m[1])
            if not target:
                raise Fault("unknown_procedure", m[1])
            parser = Expression(words[3:-2], names)
            argv = [parser.atom() for _ in target.args]
            if parser.i != len(parser.words):
                raise Fault("invalid_arguments")
            declare(names, m[3])
            return node("call", m[3], target, argv)
        if m := match(rf"plan ({NAME})"):
            declare(names, m[1], "plan")
            return node("plan", m[1])
        if m := match(r"install package (.+) into (.+)"):
            if not any(s.op == "plan" for s, _, _ in stack):
                raise Fault("plan_required")
            return node("package", "", expr(list(brick.tokens(m[1]))), expr(list(brick.tokens(m[2]))))
        if m := match(rf"review plan ({NAME}) as ({NAME})"):
            if names.get(m[1]) != "plan":
                raise Fault("unknown_plan")
            declare(names, m[2], "answer")
            return node("review", m[1], m[2])
        if m := match(rf"(apply reviewed|verify|close) plan ({NAME})"):
            if names.get(m[2]) != "plan":
                raise Fault("unknown_plan")
            return node(m[1].split()[0].lower(), m[2])
        return node("command", "", *self.command(line, text, pending))
