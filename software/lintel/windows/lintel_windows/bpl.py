"""Windows Brick scripts. Compile control flow locally and submit ordinary Brick steps."""

import os
import re
import sys
from copy import copy
from dataclasses import dataclass, field
from pathlib import Path

import windows_brick as brick
from windows_brick import Fault
from .execution import Launch, command, identity, uses_input
from .screen import safe

MAX_SOURCE = 1024 * 1024
MAX_STEPS = 4096
MAX_DEPTH = 16
NAME = r"[A-Za-z_][A-Za-z_0-9]*"
TYPES = ("text", "number", "file", "tier", "path")

HELP = """Lintel  ·  Brick scripts (.bpl)

  lintel greet.bpl 'Ada'                  Run with positional arguments
  lintel --file greet.bpl --who 'Ada'     Choose a file and pass a named argument
  lintel --check greet.bpl                Check every branch without executing
  check syntax greet.bpl                  Check from Brick or the Lintel plugin
  run greet.bpl with 'Ada'                Run from Brick or the Lintel plugin

Save the following as greet.bpl in UTF-8

  # This is a comment.
  accept who as text default 'World'
  accept copies as number default 1
  repeat value copies times
      emit value who
  end

Use one Brick directive or chain per line. Quote literal operands with single
quotes, doubling an apostrophe inside them. Indentation is optional. A declared
value supplies one operand, including in a program's argument list. Names are
case-sensitive. Use -- before positional arguments beginning with --. Use --file
for filenames that start with a directive. Emit writes text without a newline.

Numbers are signed decimal integers. File and tier parameters must exist. Use
path for a new destination. Paths resolve at entry, starting in the caller's tier.
Use change tier value script_tier to work beside the script. Its own path is
value script_file. File, tier and path arguments on Windows volumes expand to
absolute Windows paths.

This second example creates notes.txt if missing, then hashes the tier's files.

  accept source as tier default '.'
  change tier value source
  if check file 'notes.txt'
      read 'notes.txt' first 5 lines
  otherwise
      input
Hello from Brick.
      end input
      save text to 'notes.txt' from input
  end
  list files then remember as files
  for each item in value files
      hash value item
  end
  exit 0

Use a read-only predicate after if. An input block supplies literal lines with
LF endings to the next command. Without a block one command can read redirected
stdin. For each takes a path or a single field from each remembered row.

Only run trusted scripts. Each run gets a fresh session. Normal Brick permissions
and undo records apply. Use lintel --exec=native build.bpl if the script needs
Windows programs outside your grants. Checking skips file and program lookups.
The first unhandled failure stops execution. Completed changes remain. Exit takes
0 to 255, default 0. Program failures retain their exit code. Script errors use
1 for failure, 2 for syntax or arguments, 3 for denial, 4 for timeout, 5 for
cancellation and 6 for required approval. Script limits are 1 MiB, 16 block levels,
4096 steps and loop iterations combined, and 8 nested script invocations.

BPL 2  ·  Start with require bpl 2 to enable this grammar.

  require bpl 2
  accept source as tier default '.'
  message heading 'Inspecting files'
  capture inventory from list files in value source
  let total be count of value inventory.rows
  progress start scan 'Checking files' total value total
  for each row item in value inventory.rows
      capture result from hash value item.path
      progress advance scan 1 value item.name
  end
  progress finish scan 'Done'
  write value total

Use let NAME be EXPRESSION, set NAME to EXPRESSION, value NAME.field[0],
if, otherwise if, match/case, repeat, while, until, break and continue.
Use plus, minus, times, divided by, modulo, equals, differs from, >, <,
and, or, not. Separate operands and parentheses with spaces.

  accept offline as switch
  accept flavor as choice 'Core' or 'Full' prompt 'Components' default 'Core'
  ask name 'Name'
  choose mode 'Mode' from 'Quick' or 'Full' default 'Quick'
  confirm ok 'Continue?' default false
  attempt
      capture job accepting exits 7 from run tool with '--test'
      write value job.exit
  on failure as problem
      message error value problem.message
      rethrow
  always
      message info 'Finished'
  end

Use message heading|info|success|warning|error|verbose|debug for people.
Write adds a newline. Emit returns exact data. Omit a progress total for
unknown work. Use progress set ID N, progress finish ID and parent ID.

Before --file use --describe, --events (JSON Lines on stderr), --plain,
--quiet, --no-progress, --unattended, --answers=FILE, --desktop, --trace,
--debug, --break=LINE, --verbose or --budget=N (up to 100000 steps). Use --plan to
review a trusted installation, --remove for removal and --approve-plan=ID
to approve only a matching package plan. Only --check is syntax-only.
Copy the installed app/examples tier to a working tier before running its
procedures. The application tier itself is protected."""


def guide(ctx):
    enabled = not hasattr(ctx, "workspace") and ctx.host.windows.host.resolver.mode != "off"
    return brick.result([dict(
        name="bpl", aliases=[], available=True, clauses=[],
        description="Write one Brick directive or chain per UTF-8 line. See lintel --help bpl for a complete example.",
        usages=[
            "Start with require bpl 2 for messages, progress, prompts, capture, procedures and installation plans.",
            "Declare accept NAME as text|number|file|tier|path [default VALUE] first. Use value NAME for one operand.",
            "Use if PREDICATE, otherwise, repeat N times or for each NAME in value ROWS. Close each block with end.",
            "Use input through end input before a command that takes input. Exit N sets the exit code.",
            "Scripts start in the current tier. Use change tier value script_tier to work beside the file.",
            "Check syntax never executes a script. " + ("Run only trusted scripts." if enabled else
                                                       "Script execution is disabled on this connection."),
        ],
        examples=["check syntax build.bpl", "run build.bpl with 'release'"] if enabled else ["check syntax build.bpl"]
    )], "help")


def prepare(ctx, target, cwd, args, env, mode):
    """Use the installed host, never a PATH lookup or Windows file association."""
    if hasattr(ctx, "workspace"):
        raise Fault("script_host_required", "Running a Brick script requires a host-managed connection.",
                    status="denied")
    path = ctx.resolve(target)
    if path.suffix.casefold() != ".bpl" or not path.is_file():
        raise Fault("script_not_found", "Choose an existing .bpl file.")
    limit = os.getenv("LINTEL_WINDOWS_ROOT")
    if limit and not path.is_relative_to(Path(limit).resolve(strict=True)):
        raise Fault("outside_workspace", status="denied")
    exe = Path(__file__).resolve().parents[2] / "bin" / "lintel.exe"
    letter = ctx.host.DRIVES[1]["letter"]
    mount = ("--usb", letter + ":") if letter else ("--local",)
    aliases = "--aliases" if getattr(ctx, "aliases", None) else "--no-aliases"
    argv = (*mount, aliases, "--exec=" + mode, "--cd", ctx.display(cwd),
            "--file", ctx.display(path), *brick.program_arguments(ctx, args))
    # Do not allow a per-job environment overlay to replace the parent's grants or limits.
    for key in ("LINTEL_WINDOWS_TOOLS", "LINTEL_WINDOWS_ROOT"):
        if key in os.environ:
            env[key] = os.environ[key]
        else:
            env.pop(key, None)
    stamp = identity(path)
    env["LINTEL_BPL_EXPECTED"] = ",".join(map(str, stamp))
    env["LINTEL_BPL_STACK"] = getattr(ctx, "script_stack", "")
    return Launch(path, cwd, identity(cwd)[:2], exe, argv, command(exe, argv), env,
                  ((path, stamp), (exe, identity(exe))))


def path_value(ctx, path):
    # The system tier can be a virtual overlay. Windows volumes also have
    # absolute paths that native programs can consume as ordinary arguments.
    return ctx.display(path) if ctx.drive(path) == 1 else path.as_posix()


def bind_arguments(ctx, declarations, args, check):
    """Read argv as data. Do not let a script argument select a Lintel mode."""
    supplied = {}
    positional = iter(declarations)
    words = iter(args)
    options = True
    for word in words:
        if options and word == "--":
            options = False
            continue
        if options and word.startswith("--"):
            name, equal, value = word[2:].partition("=")
            if name not in declarations:
                raise Fault("unknown_parameter", f"Unknown parameter --{name}. Use -- before literal arguments.")
            if not equal:
                value = next(words, None)
                if value is None:
                    raise Fault("parameter_required", f"Supply a value for --{name}.")
        else:
            name = next((key for key in positional if key not in supplied), None)
            if name is None:
                raise Fault("invalid_arguments", "Too many script arguments.")
            value = word
        if name in supplied:
            raise Fault("duplicate_parameter", f"Supply {name} only once.")
        supplied[name] = value

    values = {}
    for name, (line, kind, default) in declarations.items():
        value = supplied.get(name, default)
        if value is None:
            if not check or args:
                raise Fault("parameter_required", f"Supply {name} as {kind}.", line=line)
            value = "1" if kind == "number" else name
        if kind == "number" and not re.fullmatch(r"-?[0-9]{1,15}", value):
            raise Fault("invalid_parameter", f"{name} must be a decimal integer of up to 15 digits.", line=line)
        if not check and kind in ("file", "tier", "path"):
            try:
                path = ctx.resolve(value)
                if kind == "file" and not path.is_file() or kind == "tier" and not path.is_dir():
                    raise Fault("invalid_parameter", f"{name} must be an existing {kind}.")
                value = path_value(ctx, path)
            except Fault as error:
                error.fields["line"] = line
                raise
        values[name] = (kind, value)
    return values


def operands(language, text, values):
    """Keep directive names such as show value distinct from script parameters."""
    words = list(brick.tokens(text, comparisons=True))
    first = 0
    for index in range(len(words) + 1):
        if index < len(words) and words[index].key not in brick.LINKS:
            continue
        clause = words[first:index]
        first = index + 1
        spec, head = language.head(clause)
        args = brick.parameter_tokens(clause[head:], values)
        for i, word in enumerate(args):
            if word.parameter:
                yield word
            elif (spec and spec.name in ("run", "pipe to") and word.key == "value"
                  and i + 1 < len(args) and not args[i + 1].quoted and re.fullmatch(NAME, args[i + 1].text)):
                raise Fault("unknown_value", f"Declare {args[i + 1].text} or quote 'value' to pass it literally.",
                            span=(word.start, args[i + 1].end))


def expand(language, text, values):
    """Only whole, unquoted value NAME tokens can be replaced. Never expand inside data."""
    if "value" not in text.casefold():
        return text
    parts, start, size = [], 0, len(text)
    for word in operands(language, text, values):
        kind, value = values[word.text]
        if len(value) > brick.LIMITS["text_characters"]:
            raise Fault("argument_limit", f"{word.text} is too long for a Brick operand.")
        literal = value if kind == "number" else brick.quote(value)
        size += len(literal) - (word.end - word.start)
        if size > brick.LIMITS["text_characters"]:
            raise Fault("argument_limit", "The expanded directive is too long. Use an input block or a file.")
        parts.extend((text[start:word.start], literal))
        start = word.end
    parts.append(text[start:])
    return "".join(parts)


@dataclass
class Statement:
    line: int
    op: str
    text: str = ""
    steps: list = field(default_factory=list)
    data: bytes | None = None
    body: list = field(default_factory=list)
    alternative: list = field(default_factory=list)
    name: str = ""
    source: str = ""
    count: int = 0


class Script:
    def __init__(self, ctx, path, engine=None):
        self.engine = engine
        self.ctx = ctx
        self.line = 0
        self.remaining = MAX_STEPS
        self.stdin = None
        self.values = {"script_tier": ("tier", self.ctx.display(path.parent)),
                       "script_file": ("file", self.ctx.display(path))}

    def compile(self, raw, args, check):
        try:
            source = raw.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
        except UnicodeDecodeError as exc:
            raise Fault("invalid_encoding", "Save the script in UTF-8.", line=raw.count(b"\n", 0, exc.start) + 1)
        if "\0" in source:
            raise Fault("invalid_text", "NUL is not allowed.", line=source.count("\n", 0, source.index("\0")) + 1)
        lines = iter(enumerate(source.split("\n"), 1))
        declarations = {}
        statements = []
        for self.line, raw in lines:
            text = raw.strip()
            if not text or text.startswith("#"):
                continue
            if re.match(r"accept(?:\s|$)", text, re.I):
                if statements:
                    raise Fault("invalid_parameter", "Put accept declarations before the first command.")
                words = list(brick.tokens(text))
                if (len(words) not in (4, 6) or words[1].quoted or not re.fullmatch(NAME, words[1].text)
                        or words[2].key != "as" or words[3].key not in TYPES
                        or len(words) == 6 and words[4].key != "default"):
                    raise Fault("invalid_parameter", "Use accept NAME as text|number|file|tier|path [default VALUE].")
                name = words[1].text
                if name in declarations or name in self.values:
                    raise Fault("duplicate_parameter", f"{name} is already defined.")
                declarations[name] = (self.line, words[3].key, words[5].text if len(words) == 6 else None)
                continue
            if len(statements) >= MAX_STEPS:
                raise Fault("limit_exceeded", "Too many script lines.")
            if text.casefold() == "input":
                block = []
                for _, content in lines:
                    if content.strip().casefold() == "end input":
                        break
                    block.append(content + "\n")
                else:
                    raise Fault("unterminated_input", "Close the literal block with end input.")
                statements.append(Statement(self.line, "input", data="".join(block).encode("utf-8")))
            else:
                statements.append(Statement(self.line, "step", text))
        self.line = 0
        self.values.update(bind_arguments(self.ctx, declarations, args, check))
        return self.blocks(statements)

    def number(self, token, maximum):
        if match := re.fullmatch(rf"value\s+({NAME})", token, re.I):
            name = match[1]
            if name not in self.values or self.values[name][0] != "number":
                raise Fault("invalid_parameter", f"Declare {name} as number.")
            token = self.values[name][1]
        if not re.fullmatch(r"[0-9]{1,15}", token) or int(token) > maximum:
            raise Fault("invalid_number", f"Choose a number from 0 to {maximum}.")
        return int(token)

    def blocks(self, statements):
        output = target = []
        stack = []
        expanded = 0
        pending = None
        for node in statements:
            self.line = node.line
            text = node.text
            key = text.casefold()
            if pending and (node.op == "input" or key in ("end", "otherwise") or
                            re.match(r"(?:if|repeat|for\s+each|exit)(?:\s|$)", key)):
                raise Fault("invalid_input", "Follow input with one command that reads it.", line=pending.line)
            if node.op == "input":
                pending = node
                continue
            if key in ("end", "otherwise"):
                if not stack:
                    raise Fault("unexpected_block", f"Unexpected {key}.")
                parent, previous = stack[-1]
                if key == "otherwise":
                    if parent.op != "if" or target is parent.alternative:
                        raise Fault("unexpected_block", "Use otherwise once inside an if block.")
                    target = parent.alternative
                else:
                    stack.pop()
                    if parent.op == "each":
                        del self.values[parent.name]
                    target = previous
                continue
            target.append(node)
            if match := re.fullmatch(r"exit(?:\s+(.+))?", text, re.I):
                node.op, node.count = "exit", self.number(match[1] or "0", 255)
                continue
            if match := re.fullmatch(r"repeat\s+(.+)\s+times", text, re.I):
                node.op, node.count = "repeat", self.number(match[1], MAX_STEPS)
            elif match := re.fullmatch(rf"for\s+each\s+({NAME})\s+in\s+value\s+({NAME})", text, re.I):
                node.op, node.name, node.source = "each", match[1], match[2]
                if node.name in self.values:
                    raise Fault("duplicate_variable", f"{node.name} is already defined.")
                self.values[node.name] = ("text", node.name)
            else:
                if match := re.fullmatch(r"if\s+(.+)", text, re.I):
                    node.op, node.text = "if", match[1]
                elif re.match(r"(?:if|repeat|for\s+each|end|otherwise)(?:\s|$)", key):
                    raise Fault("invalid_block", "Use if PREDICATE, repeat N times or for each NAME in value NAME.")
                command = expand(self.ctx.language, node.text, self.values)
                expanded += len(command.encode("utf-8"))
                if expanded > brick.LIMITS["values"]:
                    raise Fault("argument_limit", "The expanded script is too large.")
                node.steps = self.ctx.language.parse(command)
                if not node.steps:
                    raise Fault("missing_step")
                if node.op == "if" and (len(node.steps) != 1 or node.steps[0].spec.effect != "read"
                                        or node.steps[0].spec.returns != "predicate"):
                    raise Fault("predicate_required", "Use a single read-only condition such as if check file FILE.")
                self.attach(node, pending)
                pending = None
                if command == node.text or not any(parent.op == "each" for parent, _ in stack):
                    node.text = ""
                if node.op == "step":
                    continue
            if len(stack) >= MAX_DEPTH:
                raise Fault("nesting_limit", f"Use at most {MAX_DEPTH} nested blocks.")
            stack.append((node, target))
            target = node.body
        if pending:
            raise Fault("invalid_input", "Missing command after end input.", line=pending.line)
        if stack:
            raise Fault("expected_end", "Close this block with end.", line=stack[-1][0].line)
        return output

    def attach(self, node, pending):
        consumers = sum(uses_input(step) for step in node.steps)
        if consumers > 1 or pending and not consumers:
            raise Fault("invalid_input", "Supply input to exactly one command.")
        if pending:
            node.data = pending.data
        elif consumers:
            if self.stdin is not None:
                raise Fault("invalid_input", "Only one command can consume stdin. Supply an input block here.")
            self.stdin = node
        # Validate even a skipped branch. Reading stdin and resolving the
        # command's live files/programs belong to execution, never to --check.
        try:
            self.ctx.input = b"" if consumers else None
            brick.validate(self.ctx, node.steps)
        finally:
            self.ctx.input = None

    def charge(self, count=1):
        self.remaining -= count
        if self.remaining < 0:
            raise Fault("iteration_limit", f"Exceeded {MAX_STEPS} steps and loop iterations.")

    def submit(self, node):
        language = self.ctx.language
        steps = language.parse(expand(language, node.text, self.values)) if node.text else node.steps
        self.charge(len(steps))
        if node.data is None:
            reply = self.engine.run(_parsed=(steps, 0))
        else:
            from .mcp import text_input

            with text_input(self.ctx, node.data) as fields:
                reply = self.engine.run(_parsed=(steps, 0), **fields)
        return reply

    def execute(self, node):
        reply = self.submit(node)
        if node.op == "if" and reply["status"] == "ok":
            return reply["steps"][-1]["value"]
        code = self.ctx.host.console.display(reply)
        if code or reply["status"] != "ok":
            detail = f"Program exited with code {code}." if reply["code"] == "nonzero_exit" else ""
            raise Fault(reply["code"], detail, status=reply["status"], exit=code or 1)

    def run(self, block):
        for node in block:
            self.line = node.line
            if node.op == "step":
                self.execute(node)
                if self.ctx.host.exit:
                    return 0
            elif node.op == "if":
                code = self.run(node.body if self.execute(node) else node.alternative)
                if code is not None:
                    return code
            elif node.op == "exit":
                return node.count
            elif node.op == "repeat":
                for _ in range(node.count):
                    self.line = node.line
                    self.charge()
                    code = self.run(node.body)
                    if code is not None:
                        return code
            else:
                rows = self.ctx.values.get(node.source)
                if rows is None:
                    raise Fault("unknown_value", f"Remember a selection as {node.source} first.")
                for row in rows:
                    self.line = node.line
                    self.charge()
                    value = path_value(self.ctx, self.ctx.resolve(row["path"])) if "path" in row else brick.single(row)
                    self.values[node.name] = ("text", str(value))
                    code = self.run(node.body)
                    if code is not None:
                        return code
                self.values.pop(node.name, None)


def procedure(ctx, path, raw, engine=None, options=()):
    source = raw.decode("utf-8-sig", errors="replace").replace("\r", "\n")
    first = next((s.strip() for s in source.split("\n") if s.strip() and not s.lstrip().startswith("#")), "")
    if re.match(r"require\s+bpl\b", first, re.I):
        if not re.fullmatch(r"require\s+bpl\s+2", first, re.I):
            raise Fault("unsupported_bpl_version", "Use require bpl 2.")
        from .bpl_runtime import Procedure
        return Procedure(ctx, path, engine, options)
    if options:
        raise Fault("version_required", "These options require BPL 2.")
    return Script(ctx, path, engine)


def check_syntax(ctx, filename):
    path = ctx.resolve(filename)
    raw = ctx.read(path, MAX_SOURCE)
    # Check the same headless grammar as a fresh script session, without
    # touching input, tier or remembered values on the calling connection.
    local = copy(ctx)
    local.gui = False
    local.variables = {}
    diagnostics = []
    lines = raw.decode("utf-8-sig", errors="replace").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    for _ in range(8):
        script = None
        try:
            script = procedure(local, path, raw)
            script.compile(raw, [], True)
            break
        except Fault as error:
            line = error.fields.get("line", script.line if script else 1) or 1
            text = lines[line - 1]
            column = len(text) - len(text.lstrip()) + 1
            if "span" in error.fields:
                prefix = re.match(r"if\s+", text.lstrip(), re.I)
                column += (prefix.end() if prefix else 0) + error.fields["span"][0]
            diagnostics.append(dict(path=ctx.display(path), line=line, column=column, code="syntax_error",
                                    message=f"{error.code} - {error}"))
            # Recover only from independent, single-line grammar errors.
            if (script is None or type(script) is Script or error.code not in ("unknown_directive", "invalid_progress")
                    or not text or re.match(r"(?:if|repeat|while|until|match|procedure|for)\b", text.strip(), re.I)):
                break
            lines[line - 1] = ""
            raw = "\n".join(lines).encode()
    return brick.result(diagnostics, "syntax_error" if diagnostics else "checked",
                        status="failed" if diagnostics else "ok",
                        checked=1, failures=len(diagnostics), resolution="syntax")


def run_file(engine, filename, args, *, check, options=()):
    script = None
    executing = False
    try:
        ctx = engine.ctx
        path = ctx.resolve(filename)
        if path.suffix.casefold() != ".bpl" or not path.is_file():
            raise Fault("script_not_found", "Choose an existing .bpl file.")
        expected = os.environ.pop("LINTEL_BPL_EXPECTED", None)
        stack = os.environ.pop("LINTEL_BPL_STACK", "").split()
        stamp = identity(path)
        key = f"{stamp[0]}:{stamp[1]}"
        if key in stack or len(stack) >= 8:
            raise Fault("script_recursion", "Remove the cycle or use at most eight nested scripts.")
        ctx.script_stack = " ".join([*stack, key])
        raw = ctx.read(path, MAX_SOURCE)
        ctx.verify()
        if stamp != identity(path) or expected is not None and expected != ",".join(map(str, stamp)):
            raise Fault("script_changed", "The script changed before it could run.", status="denied")
        script = procedure(ctx, path, raw, engine, options)
        program = script.compile(raw, args, check or "describe" in options)
        if "describe" in options:
            script.describe()
            return 0
        if check:
            print(safe(filename) + " - OK")
            return 0
        if script.stdin is not None:
            script.line = script.stdin.line
            if sys.stdin.isatty():
                raise Fault("input_required", "Supply an input block or redirect stdin.")
            script.stdin.data = sys.stdin.buffer.read(brick.LIMITS["input"] + 1)
            if len(script.stdin.data) > brick.LIMITS["input"]:
                raise Fault("input_too_large")
        executing = True
        return script.run(program) or 0
    except Fault as error:
        line = error.fields.get("line", script.line if script else 0)
        source = error.fields.get("file")
        if source and script is not None and source != str(script.path):
            filename = Path(source).name
        location = f"{filename}:{line}" if line else filename
        detail = "" if str(error) == error.code.replace("_", " ") else f" - {error}"
        message = safe(f"{location} - {error.code}{detail}")
        if "events" in options:
            import json
            ui = getattr(script, "ui", None)
            fields = dict(code=error.code, message=message, line=line, status=error.status)
            if ui:
                ui.event("error", **fields)
            else:
                print(json.dumps(dict(version=1, run=os.urandom(6).hex(), seq=1, kind="error", **fields)),
                      file=sys.stderr)
        else:
            print(message, file=sys.stderr)
        default = {"denied": 3, "timed_out": 4, "cancelled": 5, "needs_approval": 6}.get(error.status)
        return error.fields.get("exit", default or (1 if executing else 2))
