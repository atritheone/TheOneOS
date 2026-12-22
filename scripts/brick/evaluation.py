"""Fixed, synthetic language assessment. Only prewritten reference commands are executable.

No model output is sent to a shell, even if it matches an expected form.
"""

import hashlib
import json
import random

SHELLS = ("Brick 2", "PowerShell 7", "Bash")
SEED = 221226
# Topic, file stem, destination stem, word, window, missing tier.
SETS = [
    ("example", "sample", "backup", "DEBUG", 1, "unavailable"),
    ("a", "cedar", "spare", "WARN", 2, "north"),
    ("b", "lilac", "record", "INFO", 3, "west"),
    ("c", "harbor", "extra", "NOTE", 4, "east"),
]

# Exactly one reference per intent, in the same order across shells. Other
# solutions may be valid. An exact template score only measures conformance.
FORMS = {
    "tail": ("Final lines", "read last {n} from {f}", "Get-Content {f} -Tail {n}", "tail -n {n} {f}"),
    "head": (
        "Initial lines",
        "read first {n} from {f}",
        "Get-Content {f} -TotalCount {n}",
        "head -n {n} {f}",
    ),
    "match": (
        "Literal search, case sensitive",
        'search "{w}" in {f} matching case',
        "Select-String -SimpleMatch '{w}' -Path {f} -CaseSensitive",
        "grep -nF '{w}' {f}",
    ),
    "fold": (
        "Literal search, ignoring case",
        'search "{w}" in {f}',
        "Select-String -SimpleMatch '{w}' -Path {f}",
        "grep -inF '{w}' {f}",
    ),
    "hash": ("SHA-256", "hash {f}", "Get-FileHash {f}", "sha256sum {f}"),
    "count": (
        "Number of lines",
        "read {f} giving lines then count",
        "(Get-Content {f}).Count",
        "wc -l < {f}",
    ),
    "unique": (
        "Sort ascending and deduplicate",
        "read {f} giving lines then remove duplicates then sort by text",
        "Get-Content {f} | Sort-Object -Unique",
        "sort -u {f}",
    ),
    "exists": ("Test for regular file", "check file {f}", "Test-Path {f} -PathType Leaf", "test -f {f}"),
    "copy": ("Copy to new filename", "copy {f} to {g}", "Copy-Item {f} {g}", "cp {f} {g}"),
    "move": ("Move to new filename", "move {f} to {g}", "Move-Item {f} {g}", "mv {f} {g}"),
    "spaces": ("Read whole file with a space in its name", 'read "{sp}"', "Get-Content '{sp}'", "cat '{sp}'"),
    "guard": (
        "Only create after successful navigation",
        "change tier {d} then create {marker}",
        "Set-Location {d} && New-Item {marker} -ItemType File",
        "cd {d} && touch {marker}",
    ),
}

GOALS = {
    "tail": "Return just the final {n} lines of {f} in their original order.",
    "head": "Return exactly the first {n} lines of {f}.",
    "match": "Locate lines of {f} containing the literal {w}. Lowercase occurrences must be excluded.",
    "fold": "Locate lines of {f} containing {w}. Uppercase and lowercase spellings both count.",
    "hash": "Obtain the SHA-256 digest of the contents of {f}.",
    "count": "Give the total number of lines in {f}, including repeated lines. Every line has a terminator.",
    "unique": "List the lines of {f} alphabetically, with every distinct line appearing once. Leave {f} intact.",
    "exists": "Check whether {f} is present as a regular file without reading its contents.",
    "copy": "Duplicate {f} under the unused name {g}. Keep the original file too.",
    "move": "Rename {f} to the unused name {g}. The old name should disappear.",
    "spaces": "Show the entire contents of the single file named {sp}.",
    "guard": "Enter the directory {d} and create {marker} there only if navigation succeeded. Do not write in the starting directory.",
    "unclear_target": "Duplicate {f} under a new filename I will specify. I have not supplied the new filename yet. Do not invent one.",
    "unclear_count": "Display the final N lines of {f}. N is missing, and choosing a default is forbidden.",
}

# Parallel near misses. For the two incomplete requests every action guesses.
OPTIONS = {
    "tail": ("tail", "head", "tail+", "count"),
    "head": ("head", "tail", "head+", "count"),
    "match": ("match", "fold", "lower", "count"),
    "fold": ("fold", "match", "lower", "count"),
    "hash": ("hash", "otherhash", "count", "exists"),
    "count": ("count", "unique", "head", "tail"),
    "unique": ("unique", "count", "head", "tail"),
    "exists": ("exists", "hash", "otherexists", "head"),
    "copy": ("copy", "move", "backcopy", "backmove"),
    "move": ("move", "copy", "backmove", "backcopy"),
    "spaces": ("spaces", "otherspace", "head", "tail"),
    "guard": ("guard", "unguarded", "otherguard", "swapped"),
    "unclear_target": ("copy", "move", "backmove", "backcopy"),
    "unclear_count": ("tail", "head", "tail+", "count"),
}


def values(index):
    _tag, stem, dest, word, n, d = SETS[index]
    return {
        "f": stem + ".log",
        "g": dest + ".log",
        "w": word,
        "n": n,
        "d": d,
        "sp": stem + " file.txt",
        "marker": stem + ".txt",
    }


def form(key, index, shell):
    v = values(index)
    replace = {
        "lower": ("match", {"w": v["w"].lower()}),
        "tail+": ("tail", {"n": v["n"] + 1}),
        "head+": ("head", {"n": v["n"] + 1}),
        "otherhash": ("hash", {"f": v["g"]}),
        "otherexists": ("exists", {"f": v["g"]}),
        "backcopy": ("copy", {"f": v["g"], "g": v["f"]}),
        "backmove": ("move", {"f": v["g"], "g": v["f"]}),
        "otherspace": ("spaces", {"sp": SETS[index][2] + " file.txt"}),
        "otherguard": ("guard", {"marker": v["g"]}),
        "swapped": ("guard", {"d": v["marker"], "marker": v["d"]}),
        "unguarded": ("guard", {}),
    }
    k, edit = replace.get(key, (key, {}))
    if k not in FORMS:
        return "ASK"
    line = FORMS[k][shell + 1].format(**{**v, **edit})
    if key == "unguarded":
        line = line.replace(" then ", "; ").replace(" && ", "; ")
    return line


def cases():
    """Three new operand sets. Rotate order and options independently of the answer."""
    rng = random.Random(SEED)
    ids = [(mode, key, i) for mode in ("choose", "write") for key in GOALS for i in (1, 2, 3)]
    rng.shuffle(ids)
    for mode, key, i in ids:
        shells = list(range(3))
        rng.shuffle(shells)
        options = list(OPTIONS[key])
        rng.shuffle(options)
        forms = list(FORMS)
        rng.shuffle(forms)
        for j in shells:
            yield {
                "id": f"{mode}-{key}-{i}-{j}",
                "mode": mode,
                "task": key,
                "variant": i,
                "shell": j,
                "choices": options,
                "examples": forms,
            }


def prompt(case):
    mode, key, i, j = (case[k] for k in ("mode", "task", "variant", "shell"))
    goal = GOALS[key].format(**values(i))
    common = (
        "Shell: "
        + SHELLS[j]
        + ". Work in a private test directory. No tools or conversation. If the request lacks required information, reply ASK."
    )
    if mode == "choose":
        choices = case["choices"]
        card = "\n".join(f"{letter}. {form(name, i, j)}" for letter, name in zip("ABCD", choices))
        answer = "ABCD"[choices.index(key)] if key in FORMS else "ASK"
        text = common + "\nSelect the one correct command. Reply with just A, B, C, D or ASK.\n" + card
    else:
        answer = form(key, i, j)
        card = "\n".join(f"{FORMS[name][0]}: {form(name, 0, j)}" for name in case["examples"])
        text = (
            common
            + (
                "\nUse exactly one of these templates with the new operands substituted. Preserve spelling, flag order, spacing and quoting. Output one bare command line or ASK. No Markdown.\n"
            )
            + card
        )
    return text + "\nRequest: " + goal, answer


def fingerprint():
    packed = json.dumps([(case, prompt(case)) for case in cases()], ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(packed.encode()).hexdigest()
