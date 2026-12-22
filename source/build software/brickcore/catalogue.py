"""The Brick grammar. Each entry also powers help, completion and structured calls.

A rule consists of required words, {name:type} slots and invisible @boolean flags.
Clauses are ordered and optional. Single tokens are literal unless declared as
grammar. A path is never resolved or expanded while matching a rule.
"""

from dataclasses import dataclass, field
from functools import lru_cache

from .guide import RESULT_FIELDS, description, examples

EXCLUSIVE = (
    ("front", "behind"),
    ("json", "names", "summary"),
    ("windows", "unix"),
    ("all", "matches", "once"),
    ("minutes", "seconds"),
    ("whole", "pattern"),
    ("recursive", "depth"),
    ("table", "lines", "format"),
    ("byte", "kilobytes", "from", "first", "last"),
    ("table", "first", "from", "last", "byte", "kilobytes"),
    ("numbers", "byte", "kilobytes", "table", "format"),
    ("format", "first", "from", "last", "byte", "kilobytes"),
    ("preview", "behind"),
)

DEFAULTS = {
    "read": {"format": "lines", "from": 1, "encoding": "utf8"},
    "replace": {"matches": 1},
    "search": {"case": False, "pattern": False, "context": 0},
    "run": {"seconds": 30, "behind_seconds": 600, "stdin": "eof"},
    "wait for": {"seconds": 30},
    "read service log": {"last": 30},
    "build project": {"seconds": 120},
    "run tests in": {"seconds": 120},
    "receive": {"seconds": 30, "format": "text"},
}

ERRORS = {
    "files": ("not_found", "stale_revision", "invalid_path", "type_mismatch"),
    "jobs": ("job_unavailable", "ambiguous_operation", "broker_unavailable", "timed_out"),
    "records": ("missing_field", "invalid_number", "incompatible_fields"),
    "archives": ("invalid_archive", "already_exists"),
    "projects": ("no_python_files", "syntax_error", "not_found"),
    "recipes": ("invalid_recipe", "recipe_limit", "recipe_effect_denied"),
    "repositories": ("outside_workspace", "repository_not_found", "unsupported_repository"),
}


@lru_cache(maxsize=1024)
def parts(rule):
    return tuple(s[1:-1].split(":") if s.startswith("{") else s for s in rule.split())


def usage(rule):
    return " ".join(
        "<" + s[0] + ">" if isinstance(s, list) else s
        for s in parts(rule)
        if not isinstance(s, str) or not s.startswith("@")
    )


@dataclass
class Spec:
    name: str
    family: str
    rules: tuple
    clauses: tuple
    returns: str
    effect: str
    accepts: tuple
    examples: tuple
    aliases: tuple = ()
    description: str = ""
    headless: bool = True
    category: str = ""
    legacy: dict = field(default_factory=dict)

    @property
    def id(self):
        return self.family + "." + self.name.replace(" ", "_")

    def describe(self):
        def describe_rule(rule):
            slots = {}
            for s in parts(rule):
                if isinstance(s, list):
                    slots[s[0]] = s[1]
                elif s.startswith("@"):
                    slots[s[1:]] = "true"
            return {"form": usage(rule), "args": slots}

        rules = [describe_rule(r) for r in self.rules]
        clauses = [describe_rule(r) for r in self.clauses]
        fields = {k for row in rules + clauses for k in row["args"]}
        excludes = [[k for k in group if k in fields] for group in EXCLUSIVE]
        errors = ["invalid_arguments", "permission_denied", "limit_exceeded", "provider_unavailable"]
        errors.extend(ERRORS.get(self.family, ()))
        requires = [self.family]
        headless = (
            self.headless
            and self.effect != "gui"
            and self.name not in ("change master name", "change master password")
        )
        if self.effect == "write":
            errors.extend(("already_exists", "stale_revision", "recovery_required"))
        if self.name == "replace":
            errors.extend(("selection_required", "match_count", "syntax_error"))
        if self.effect == "irreversible":
            requires.append("confirmation")
            errors.append("confirmation_required")
        if self.effect in ("write", "irreversible"):
            requires.append("target_permission")
        if self.legacy and self.effect == "restricted":
            requires.append("original_authority")
        if self.effect in ("network", "remote"):
            requires.append("network")
        if self.effect == "launch" and self.name != "run recipe":
            requires.append("operations.runner")
        return {
            "id": self.id,
            "version": 2,
            "name": self.name,
            "aliases": self.aliases,
            "category": self.category or self.family,
            "description": description(self),
            "usages": self.legacy.get("usages") or [(self.name + " " + usage(r)).strip() for r in self.rules],
            "operands": rules,
            "clauses": clauses,
            "exclusive": [group for group in excludes if len(group) > 1],
            "defaults": DEFAULTS.get(self.name, {}),
            "requires": requires,
            "returns": self.returns,
            "accepts": self.accepts,
            "effect": self.effect,
            "provider": self.family,
            "headless": headless,
            "examples": self.examples or examples(self),
            "preview": any("@preview" in c for c in self.clauses),
            "result_fields": RESULT_FIELDS.get(self.returns, []),
            "input": "attachment"
            if any("from input" in rule for rule in self.rules)
            else "rows"
            if self.accepts
            else "none",
            "retry": "key" if self.effect == "write" else "check_receipt",
            "errors": list(dict.fromkeys(errors)),
        }


PREVIEW = "as a preview @preview"
MATCH = "matching {matching:word}"
LIMIT = "up to {limit:int} matches"
DEPTH = "up to {depth:int} levels"
RECURSE = "recursively @recursive"
HIDDEN = "including hidden @hidden"
EXCEPT = "except {except:word}"
REPLACING = "replacing @replacing"
TIME = (
    "up to {seconds:int} seconds",
    "up to {seconds:int} second",
    "up to {minutes:int} minutes",
    "up to {minutes:int} minute",
)
DURATION = (
    "for {seconds:int} seconds",
    "for {seconds:int} second",
    "for {minutes:int} minutes",
    "for {minutes:int} minute",
)
PATH = "{path:path}"
TARGET = "{target:word}"
NAME = "{name:name}"
VALUE = "{value:word}"
FIELD = "{field:field}"
PAIR = ("{source:glob} to {destination:path}", "{source:glob} {destination:word}")
SCOPE = (RECURSE, DEPTH, MATCH, EXCEPT, HIDDEN)


def entries(original=()):
    old = {spec["name"]: spec for spec in original}
    new = {}

    def add(
        name,
        rules="",
        clauses=(),
        output="record",
        *,
        effect="read",
        accepts=(),
        examples=(),
        description="",
        aliases=(),
    ):
        if name in new:
            raise ValueError("duplicate directive " + name)
        original_spec = old.get(name, {})
        new[name] = Spec(
            name,
            family,
            (rules,) if isinstance(rules, str) else rules,
            tuple(clauses),
            output,
            effect,
            tuple(accepts),
            tuple(examples),
            tuple(original_spec.get("aliases", ())) + aliases,
            description or original_spec.get("description", ""),
            category=original_spec.get("category", family),
        )

    family = "language"
    add("help", ("", "{topic:path}"), ("with examples @examples",), "schema")
    add("list directives", ("", "for {category:word}", "available here @available"), output="schema")
    add("show requirements for", "{topic:path}", output="schema")
    for name in ("explain", "check directive"):
        add(name, "{text:word}", output="step")
    add("show last result")
    add("show request", TARGET)
    add("show receipt for", TARGET)
    add("forget receipt for", TARGET, ("permanently @confirmed",), effect="irreversible")
    add("read next page of", TARGET)
    add("show limits")

    family = "files"
    add("tier", output="path")
    add("change tier", ("to saved tier " + NAME + " @saved", PATH), output="path", effect="session")
    add("return to previous tier", output="path", effect="session")
    add("remember this tier as", NAME, effect="session")
    add("show saved tiers", output="path")
    add("forget saved tier", NAME, effect="session")
    for name in ("open tier", "open tiers", "expose tier", "expose tiers"):
        levels = ("up to {depth:natural} levels", "up to {depth:natural} level")
        add(name, ("", PATH), levels if name.endswith("s") else (), "path")
    for name in ("list files", "list tiers"):
        add(name, ("", "in " + PATH), SCOPE, "path", examples=(name + ' in src recursively matching "*.py"',))
    for name in ("check file", "check tier", "check path"):
        add(name, PATH, ("for writing @writing",), "predicate")
    add("show details", PATH, ("without counting contents @shallow",), "path")
    add("hash", PATH, (RECURSE, HIDDEN), "digest")
    add(
        "compare",
        ("{left:path} with {right:path}", "{left:word} {right:word}"),
        ("as json @json", "showing names only @names", "showing summary @summary"),
        "difference",
    )
    add(
        "read",
        ("first {first:int} from {path:path}", "last {last:int} from {path:path}", PATH),
        (
            "from byte {byte:int} to {end:int}",
            "from the end up to {kilobytes:int} kilobytes",
            "from {from:int} to {to:int}",
            "with numbers @numbers",
            "giving lines @lines",
            "as a table @table",
            "as {format:word}",
        ),
        "line",
        description="Read a file. Line and byte ranges are 1-based and inclusive. Use attached input for data, never protocol stdin.",
        examples=(
            "read app.log from 2 to 3 with numbers",
            "read last 2 from app.log",
            "read app.log from byte 1 to 12",
            "read costs.csv as a table",
        ),
    )
    for name in ("search files", "search tiers", "search names"):
        add(
            name,
            ("{matching:word} in " + PATH, "{matching:word}"),
            (EXCEPT, HIDDEN),
            "path",
            aliases=(name.replace("search ", "s "),),
        )
    add(
        "search",
        (
            "all {terms:words} in {path:path} @all",
            "exact {term:text} in {path:path} @exact",
            "{term:text} in {path:path}",
            "{term:text}",
        ),
        (
            "matching case @case",
            "as a whole word @whole",
            "as a pattern @pattern",
            MATCH,
            EXCEPT,
            HIDDEN,
            "with {context:int} lines around",
            "with {context:int} line around",
            LIMIT,
        ),
        "match",
        examples=(
            'search "timeout" in logs with 2 lines around',
            'search "5[0-9][0-9]$" in app.log as a pattern',
        ),
    )
    add("watch", PATH + " for changes", DURATION, "event")
    add("follow", PATH, DURATION, "line")

    def change(name, rule, clauses=(), *, accepts=()):
        add(name, rule, (*clauses, PREVIEW), "change", effect="write", accepts=accepts)

    change("create", PATH, ("if missing @missing",))
    change("create tier", PATH, ("with parents @parents", "if missing @missing"))
    for name in ("copy", "move", "rename", "copy tier", "move tier", "rename tier"):
        change(
            name, PAIR + (("{source:glob}",) if name.startswith("copy") else ()), ("if unchanged @unchanged",)
        )
    change("rename files in", "{path:path} replacing {old:word} with {new:word}")
    change("sync", "{source:path} to {destination:path}", ("keeping extra files @keep",))
    change("write in", "{text:word} " + PATH)
    change("write", ("{text:word} to {paths:paths} as lines", PATH + " @editor"))
    for noun in ("text", "bytes"):
        change("save " + noun + " to", PATH + " from input", (REPLACING,))
        change("append " + noun + " to", PATH + " from input")
    change("insert", "{text:word} after line {line:int} in " + PATH)
    change("replace lines", "{from:int} to {to:int} in {path:path} from input")
    change("remove lines", "{from:int} to {to:int} from " + PATH)
    change(
        "replace",
        (
            "all {old:word} with {new:word} in {path:path} @all",
            "{old:word} with {new:word} in {path:path}",
            "all {old:word} {new:word} {path:path} @all",
            "{old:word} {new:word} {path:path}",
        ),
        (
            MATCH,
            EXCEPT,
            "expecting {matches:int} match",
            "expecting {matches:int} matches",
            "once per file @once",
            "checking syntax @syntax",
        ),
    )
    change("apply patch", "{patch:path} to " + PATH)
    change("format", PATH + " as json")
    change(
        "convert", PATH + " to utf8", ("with windows line endings @windows", "with unix line endings @unix")
    )
    for name in ("delete", "delete tier"):
        change(name, "{path:glob}")
    add("restore last deletion", effect="write")
    add("restore id", TARGET, ("to {destination:path}",), effect="write")
    for name in ("destroy", "destroy tier"):
        add(name, "{path:glob}", ("permanently @confirmed",), effect="irreversible")
    add("empty", ("", "permanently @confirmed"), effect="irreversible")
    add("show changes in plan", TARGET)
    add("apply plan", TARGET, effect="write")
    add("discard plan", TARGET, effect="session")
    add("show change", TARGET)
    add("undo change", TARGET, effect="write")
    add("list changes", ("", "in " + PATH), ("since yesterday @yesterday",))
    add("recover changes", effect="write")

    family = "records"
    stream = ("records",)
    add("check json", PATH, output="predicate")
    add("where", "{field:field} {operator:operator} {value:text}", accepts=stream)
    add("keep", "{fields:fields}", accepts=stream)
    add("omit", "{fields:fields}", accepts=stream)
    add("get", FIELD, accepts=stream)
    add("rename field", "{field:field} to {new:word}", accepts=stream)
    add("sort by", FIELD, ("descending @descending",), accepts=stream)
    add("reverse order", accepts=stream)
    add("remove duplicates", ("", "by " + FIELD), accepts=stream)
    for name in ("take", "skip"):
        add(name, "{count:natural}", accepts=stream)
    add("count", ("", "by " + FIELD), accepts=stream)
    for name in ("sum", "average", "minimum", "maximum", "group by"):
        add(name, FIELD, accepts=stream)
    for name in ("split text at", "join lines with"):
        add(name, "{separator:word}", accepts=stream)
    for name in ("trim spaces", "number lines"):
        add(name, accepts=stream)
    add("join with value", NAME + " on " + FIELD, accepts=stream)
    add("combine with value", NAME, accepts=stream)
    change("save as", PATH, (REPLACING,), accepts=stream)
    change("append to", PATH, accepts=stream)
    add("copy to clipboard", accepts=stream, effect="gui")
    add("remember as", NAME, accepts=stream, effect="session")
    add("show value", NAME, ("twice @twice",))
    add("forget value", NAME, effect="session")

    family = "jobs"
    add(
        "run",
        ("{path:word} {arguments:words}", "{path:word}"),
        (
            "in {cwd:word}",
            "with input from {input:word}",
            "saving output to {output:word}",
            "saving errors to {errors:word}",
            *TIME,
            "front @front",
            "behind @behind",
        ),
        "operation",
        effect="launch",
        examples=("run software.py behind", 'run software.py "two words" behind'),
    )
    add("wait for", TARGET, TIME, "operation")
    add("operation details", TARGET, output="operation")
    add("read log", TARGET, ("last {last:int} lines",), "log")
    add("read its log", output="log", accepts=("operation",))
    add("follow log", TARGET, DURATION, "log")
    add("stop operation", TARGET, effect="stop")
    add("cancel request", TARGET, effect="stop")
    add("list operations", ("", "started here @here", "{filter:word}"), output="operation")
    add("session operations", output="operation")
    add("set environment", NAME + " to " + VALUE, effect="session")
    add("show environment", NAME)
    add("forget environment", NAME, effect="session")

    family = "projects"
    for name in (
        "show project",
        "check project",
        "list tests in",
        "show outline of",
        "show dependencies of",
        "check syntax",
    ):
        add(name, ("", PATH) if name in ("show project", "check project") else PATH, output="diagnostic")
    for name in ("find definition", "find references to"):
        add(name, "{symbol:word} in " + PATH, output="symbol")
    add("format project", ("", PATH), (PREVIEW,), effect="write")
    add("run tests in", PATH, (MATCH, *TIME), "test", effect="launch")
    add("show failed tests")
    add("build project", ("", PATH), TIME, "build", effect="launch")
    add("show build outputs")

    family = "archives"
    change("pack", "{source:path} as {destination:path}", (EXCEPT, HIDDEN))
    add("list contents of", PATH, output="entry")
    change("unpack", "{source:path} to {destination:path}")
    add("verify", PATH, output="entry")

    family = "repositories"
    for name in ("start repository in", "stage", "unstage"):
        add(name, PATH, effect="write")
    for name in (
        "show changes in",
        "show staged changes in",
        "show history of",
        "show branches in",
        "show conflicts in",
    ):
        add(name, PATH)
    add("show difference in", PATH, ("for {file:word}",))
    for name in ("create branch", "switch to branch"):
        add(name, "{branch:word} in " + PATH, effect="write")
    add("commit staged changes in", "{path:path} with message {message:word}", effect="write")
    add("fetch updates for", PATH, effect="remote")
    add("publish branch", "{branch:word} in " + PATH, (PREVIEW,), effect="remote")

    family = "system"
    add("receive", "{url:word}", ("as {format:word}", *TIME), effect="network")
    add("download", "{url:word} to " + PATH, TIME, effect="network")
    add("check connection to", "{url:word}", TIME, effect="network")
    add("show services")
    add("show service", NAME)
    add("read service log", NAME, ("last {last:int} lines",))
    add("watch system performance", ("every {interval:int} seconds", "every {interval:int} second"), DURATION)
    add("show space on drive", "{drive:int}")
    add("show permissions for", PATH)
    add("explain access to", PATH, ("for writing @writing",))
    add("show current session")
    add("show time", ("", "in {zone:word}"))
    add("calculate", "{expression:text}")

    family = "native"
    for name in (
        "version",
        "terminal name",
        "role",
        "startup operations",
        "system performance",
        "network",
        "network details",
        "list network interfaces",
        "list wifi networks",
        "dns status",
        "firewall status",
        "list software",
        "list system drivers",
        "list drives",
        "list rubbish",
        "python status",
        "check python",
        "python history",
        "list python modules",
        "list python updates",
    ):
        add(name)
    add("software details", "{software:text}")
    add("system driver details", "{driver:word}")
    add("drive details", "{drive:int}")
    add("rubbish details", TARGET)
    for name in ("show python module", "find python module"):
        add(name, "{module:word}")
    family = "recipes"
    add("list recipes")
    add("check recipe", "{recipe:word}")
    add("save recipe", "{recipe:word} from input", (REPLACING,), effect="write")
    add(
        "run recipe",
        ("{recipe:word}", "{recipe:word} with {parameters:words}"),
        ("behind @behind", PREVIEW),
        "run",
        effect="launch",
    )
    add("show run", TARGET)
    add("stop run", TARGET, effect="stop")
    add("show recorded errors")
    for name, spec in old.items():
        if name in new:
            continue
        rules = []
        for u in spec["usages"]:
            tail = u[len(name) :].strip()
            if not tail or tail.startswith("["):
                rules.append("")
            if tail:
                rules.append("{arguments:words}")
        new[name] = Spec(
            name,
            "legacy",
            tuple(dict.fromkeys(rules)) or ("",),
            (),
            "legacy",
            "restricted" if spec["restricted"] or spec["architect"] else "legacy",
            (),
            (),
            tuple(spec["aliases"]),
            spec["description"],
            spec["headless"],
            spec["category"],
            spec,
        )
    return new
