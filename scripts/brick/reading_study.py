"""Generate and score an offline, counterbalanced first-reading exercise.

No answers are collected automatically. A row in a score file is one
participant, with no name or contact details.
"""

import argparse
import csv
import random
from collections import Counter
from pathlib import Path

from evaluation import FORMS, OPTIONS, SHELLS, form, values

MEANING = {
    "tail": "Show the last {n} lines of {f}.",
    "head": "Show the first {n} lines of {f}.",
    "match": "Find lines of {f} containing {w}, respecting capitalisation.",
    "fold": "Find lines of {f} containing {w}, ignoring capitalisation.",
    "hash": "Calculate the SHA-256 digest of {f}.",
    "count": "Return the total number of lines in {f}.",
    "unique": "Show the lines of {f} in alphabetical order with duplicates removed.",
    "exists": "Test whether {f} is a regular file.",
    "copy": "Make a second copy of {f} called {g}. Leave {f} in place.",
    "move": "Rename {f} to {g}. The old name disappears.",
    "spaces": "Read the entire file named {sp}.",
    "guard": "Try to enter {d}. If that fails, skip creating {marker}.",
    "unguarded": "Try to enter {d}. If that fails, still try to create {marker} here.",
    "otherguard": "Try to enter {d}. If that fails, skip creating {g}.",
    "swapped": "Try to enter {marker}. If that fails, skip creating {d}.",
    "lower": "Find only the lower-case spelling {low} in {f}.",
    "tail+": "Show the last {plus} lines of {f}.",
    "head+": "Show the first {plus} lines of {f}.",
    "otherhash": "Calculate the SHA-256 digest of {g}.",
    "otherexists": "Test whether {g} is a regular file.",
    "backcopy": "Make a second copy of {g} called {f}. Leave {g} in place.",
    "backmove": "Rename {g} to {f}. The old name disappears.",
    "otherspace": "Read the entire file named {other}.",
}


def questions(version):
    if version not in (1, 2, 3):
        raise ValueError("Unknown form")
    rng = random.Random(2273)
    intents = list(FORMS)
    rng.shuffle(intents)
    rotation = [0, 1, 2] * 4
    rng.shuffle(rotation)
    for index, key in enumerate(intents):
        variant = rng.choice((1, 2, 3))
        shell = (rotation[index] + version - 1) % 3
        v = values(variant)
        command = form(key, variant, shell)
        options = list(OPTIONS[key])
        rng.shuffle(options)
        choice = "ABCD"[options.index(key)]
        descriptions = [
            MEANING[o].format(
                **v, plus=v["n"] + 1, low=v["w"].lower(), other=v["g"].split(".")[0] + " file.txt"
            )
            for o in options
        ]
        yield command, descriptions, shell, choice


def sheet(version):
    lines = [
        f"# First reading · form {version}",
        "",
        "Read each line once and choose the closest description of what it would do. If unsure, write X. Mark your first answer and move on. Do not run commands or look up their meaning.",
        "",
        "Treat each example independently. Inputs exist and output names are unused. Assume permissions are sufficient. In a directory question, consider what happens if changing directory fails. The examples use ordinary files with newline-terminated text.",
        "",
        "Write twelve letters in order on a separate sheet. Leave off your name.",
        "",
    ]
    for i, (command, descriptions, _, _) in enumerate(questions(version), 1):
        lines.extend([f"## {i}", "", "```text", command, "```", ""])
        for label, answer in zip("ABCD", descriptions):
            lines.append(f"* **{label}** {answer}")
        lines.append("")
    return "\n".join(lines)


def score(reader):
    counts = Counter()
    totals = Counter()
    forms = Counter()
    for row in reader:
        experience = row["experience"]
        version = int(row["form"])
        answers = row["answers"].replace(" ", "").upper()
        if (
            experience not in ("novice", "experienced")
            or len(answers) != len(FORMS)
            or set(answers) - set("ABCDX")
        ):
            raise ValueError("Invalid group or answer string")
        forms[experience, version] += 1
        for (_, _, shell, wanted), item in zip(questions(version), answers):
            totals[experience, shell] += 1
            counts[experience, shell] += int(wanted == item)
    for experience in ("novice", "experienced"):
        print(experience, "forms", [forms[experience, i] for i in (1, 2, 3)])
        for shell, title in enumerate(SHELLS):
            n = totals[experience, shell]
            if n:
                correct = counts[experience, shell]
                print(title, f"{correct}/{n} ({100 * correct / n:.1f}%)")
    return counts, totals


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    action = p.add_mutually_exclusive_group(required=True)
    action.add_argument("--generate", type=Path)
    action.add_argument("--score", type=Path)
    options = p.parse_args()
    if options.generate:
        options.generate.mkdir(parents=True, exist_ok=True)
        for v in (1, 2, 3):
            (options.generate / f"form-{v}.md").write_text(sheet(v), encoding="utf8", newline="\n")
    else:
        with options.score.open("r", encoding="utf-8-sig", newline="") as f:
            score(csv.DictReader(f))
