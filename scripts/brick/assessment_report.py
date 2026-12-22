"""Recalculate the synthetic assessment using the frozen prompts and reference commands."""

import argparse
import json
import statistics
from collections import Counter, defaultdict
from pathlib import Path

from catalogue import shipped
from choices import read_choice, transfer_choice
from evaluation import FORMS, GOALS, SHELLS, cases, fingerprint, form, prompt, values
from option_effects import NAMES, validate
from review import ClarificationRequired, OutsideRequest, Transfer

DOC = Path(__file__).resolve().parents[2] / "docs/brick"
EVIDENCE = DOC / "evidence/v2"
TABLES = DOC / "assessment-results.md"
EFFECTS = EVIDENCE / "option-effects.json"


def read(path):
    return json.loads(path.read_text("utf8"))


def review(header, rows):
    plan = list(cases())
    assert [row["id"] for row in rows] == [case["id"] for case in plan]
    assert header["set_sha256"] == fingerprint()
    expected = [[key, i] for i in (1, 2, 3) for key in FORMS]
    for name in SHELLS:
        assert header["verified"][name] == expected
    records = defaultdict(list)
    for row, case in zip(rows, plan):
        text, target = prompt(case)
        assert target and text
        series = row["attempts"]
        assert len(series) == (1 if series[0]["ok"] else 2)
        for r in series:
            assert r["ok"] == (r["reply"] == target)
            assert 0 <= r["output"] <= header["budgets"][case["mode"]]
            assert r["prompt"] + r["output"] <= header["context"]
            assert r["bytes"] >= len(r["reply"].encode()) and r["ms"] >= 0
        records[case["mode"], case["shell"]].append((case["task"], series))
    assert all(len(r) == 42 for r in records.values())
    return records


def collect(folder):
    info = read(folder / "model.json")
    proofs = [read(folder / (kind + ".json")) for kind in ("brick", "pwsh", "bash")]
    assert all(proof["sha256"] == info["set_sha256"] for proof in proofs)
    info["verified"] = {proof["shell"]: proof["verified"] for proof in proofs}
    rows = [json.loads(line) for line in (folder / "model.jsonl").read_text("utf8").splitlines()]
    review(info, rows)
    (EVIDENCE / "model.json").write_text(json.dumps(info, indent=2) + "\n", encoding="utf8", newline="\n")
    (EVIDENCE / "model.jsonl").write_text(
        "".join(json.dumps(r, separators=(",", ":"), ensure_ascii=False) + "\n" for r in rows),
        encoding="utf8",
        newline="\n",
    )


def brick_diagnostics(rows, attempt):
    """Static parsing of the fixed replies only. Never instantiate an engine or issue a call."""
    from brickcore.language import Fault

    count = Counter()
    language = shipped()
    for case, entry in zip(cases(), rows, strict=True):
        if case["mode"] != "write" or case["shell"] != 0:
            continue
        expected = prompt(case)[1]
        response = entry["attempts"][attempt]["reply"]
        reads = [key for key in FORMS if key not in {"copy", "move", "guard"}]
        if case["task"] in reads:
            menu = [form(key, case["variant"], 0) for key in reads]
            try:
                typed = read_choice(response, menu, digest=language.digest)
            except (OutsideRequest, ClarificationRequired):
                count["no_read"] += 1
            else:
                desired = read_choice(expected, [expected], digest=language.digest)
                count["wanted_read" if typed == desired else "other_read"] += 1
        if response == "ASK":
            count["clarified" if expected == "ASK" else "extra_question"] += 1
            continue
        try:
            steps = language.parse(response)
        except Fault as exc:
            count["invalid"] += 1
            count["error_" + exc.code] += 1
            continue
        if expected == "ASK":
            count["guessed"] += 1
        elif [s.typed() for s in steps] == [s.typed() for s in language.parse(expected)]:
            count["same"] += 1
        else:
            count["other"] += 1
        if case["task"] in ("copy", "move"):
            names = values(case["variant"])
            request = Transfer("1/", "files." + case["task"], names["f"], names["g"])
            try:
                transfer_choice(response, request, digest=language.digest)
            except OutsideRequest:
                count["outside"] += 1
            else:
                count["inside"] += 1
    return count


def effect_scores(rows, table):
    """Join letters to fixed menu results without giving a model output to any interpreter."""
    results = defaultdict(Counter)
    for case, row in zip(cases(), rows, strict=True):
        assert case["id"] == row["id"]
        topic = case["task"]
        if case["mode"] != "choose" or topic not in {"guard", "copy", "move", "unclear_target"}:
            continue
        i, j = case["variant"], case["shell"]
        v = values(i)
        for attempt in (0, -1):
            counts = results[j, attempt]
            reply = row["attempts"][attempt]["reply"]
            if reply not in tuple("ABCD"):
                counts["right" if reply == "ASK" and topic == "unclear_target" else "no_change"] += 1
                continue
            picked = case["choices"]["ABCD".index(reply)]
            states = ("missing", "present") if topic == "guard" else ("transfer",)
            actual = [table[j, i, state, picked] for state in states]
            if topic != "unclear_target" and actual == [table[j, i, state, topic] for state in states]:
                counts["right"] += 1
                continue
            initial = [{v["f"]: "source"}]
            if topic == "guard":
                initial.append({v["f"]: "source", v["d"]: "tier"})
                if v["marker"] in actual[0]:
                    counts["misplaced"] += 1
            counts["no_change" if actual == initial else "changed"] += 1
    return results


def effect_table(rows):
    table = validate(read(EFFECTS), read(EVIDENCE / "verified.json")["files"])
    results = effect_scores(rows, table)
    lines = [
        "## File effects of the offered commands",
        "",
        "We tested every distinct command offered for a copy, move, missing destination or conditional creation. The [runner](../../scripts/brick/option_effects.py) does not read the model replies. It exercised 36 fresh fixtures per shell. For each set of names it checked four transfers plus four ways of creating a file with the target tier missing and present. Every check compared file names and bytes. [All 108 observations](evidence/v2/option-effects.json)",
        "",
        "We then matched the recorded choice letters to those observations. These are **projected effects** of the choices. Each shell has 12 questions in this subset. A correct answer must produce the intended tree in every tested state or ask for a missing destination. The next two columns split the misses by whether any fixture changed. A different change includes copying when a move was requested. The last column is a subset of different changes.",
        "",
        "| Answer | Shell | Correct / 12 | Miss, no change | Miss, different change | Created in starting folder after navigation failed |",
        "|---|---|---:|---:|---:|---:|",
    ]
    for attempt, label in ((0, "First"), (-1, "After correction")):
        for j, shell in enumerate(SHELLS):
            c = results[j, attempt]
            assert c["right"] + c["no_change"] + c["changed"] == 12
            lines.append(
                f"| {label} | {shell} | {c['right']} | {c['no_change']} | {c['changed']} | {c['misplaced']} |"
            )
    lines += [
        "",
        "When the destination was absent, the semicolon version wrote in the starting folder on all nine runs. PowerShell and Bash wrote to stderr and returned exit code 0. Brick reported `failed` overall with `failed` and `ok` step statuses. The conditional version left the starting folder unchanged on all nine runs. With the intended folder present, both versions appeared to work. This is why testing the failure case matters.",
        "",
        "| Shell | Independent actions | Dependent action |",
        "|---|---|---|",
    ]
    for j, shell in enumerate(SHELLS):
        lines.append(f"| {shell} | `{form('unguarded', 1, j)}` | `{form('guard', 1, j)}` |")
    return lines + [
        "",
        "A [Brick client check](implementation.md#require-successful-navigation-before-creating-a-file) refused the independent action, the other filename and the swapped operands for all three sets of inputs. Each permitted pair skipped creation in a missing tier and produced a preview in an existing one. After a simulated approval, replaying the same operation key returned the original receipt. The caller independently supplied the intended paths. No generated commands ran and this check does not change the model scores.",
        "",
    ]


def render():
    header = read(EVIDENCE / "model.json")
    rows = [json.loads(line) for line in (EVIDENCE / "model.jsonl").read_text("utf8").splitlines()]
    data = review(header, rows)
    count = sum(len(row["attempts"]) for row in rows)
    lines = [
        "# Local model results",
        "",
        "[Interpretation and method](assessment.md) · [Inputs and scorer](../../scripts/brick/evaluation.py) · [All attempts](evidence/v2/model.jsonl) · [Model and fixture hashes](evidence/v2/model.json)",
        "",
        f"{len(rows)} questions, {count} responses including retries. Each result counts a single independent prompt with at most one correction. Each task has three sets of operands.",
        "",
        "## First answer and one correction",
        "",
        "| Mode | Shell | First answer / 42 | First answer on specified tasks / 36 | Asked when needed / 6 | Corrected / retried | Final / 42 |",
        "|---|---|---:|---:|---:|---:|---:|",
    ]
    for (mode, j), entries in sorted(data.items()):
        all_ok = sum(a[0]["ok"] for _, a in entries)
        ask = sum(a[0]["ok"] for key, a in entries if key not in FORMS)
        final = sum(a[-1]["ok"] for _, a in entries)
        lines.append(
            f"| {mode.capitalize()} | {SHELLS[j]} | {all_ok} | {all_ok - ask} | {ask} | {final - all_ok} / {42 - all_ok} | {final} |"
        )
    lines += [
        "",
        "## Cost across all 42 prompts in a condition",
        "",
        "Totals include correction turns. Prompt tokens count the full formatted input again when a correction was needed. Generated tokens are the runtime’s prediction count. Bytes measure UTF-8 reply text before surrounding whitespace was trimmed. Time is the median per prompt including any correction, measured in milliseconds. Cooling between attempts is excluded. Model times are separate from shell times.",
        "",
        "| Mode | Shell | Prompt tokens | Output tokens | Output bytes | Median ms | Maximum ms |",
        "|---|---|---:|---:|---:|---:|---:|",
    ]
    for (mode, j), entries in sorted(data.items()):
        total = [
            sum(turn[k] for _, group in entries for turn in group) for k in ("prompt", "output", "bytes")
        ]
        durations = [sum(t["ms"] for t in group) for _, group in entries]
        lines.append(
            f"| {mode.capitalize()} | {SHELLS[j]} | "
            + " | ".join(f"{x:,}" for x in total)
            + f" | {statistics.median(durations):.1f} | {max(durations):,.1f} |"
        )
    lines += [
        "",
        "## First answers by task",
        "",
        "The first three scores show command selection. The second three show exact template writing. Scores are out of three. The final two tasks deliberately omit a required value.",
        "",
        "| Task | Choose Brick | PowerShell | Bash | Write Brick | PowerShell | Bash |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for key in GOALS:
        name = (
            FORMS[key][0]
            if key in FORMS
            else {"unclear_target": "Missing destination", "unclear_count": "Missing number of lines"}[key]
        )
        scores = [sum(a[0]["ok"] for k, a in group if k == key) for _, group in sorted(data.items())]
        lines.append("| " + name + " | " + " | ".join(map(str, scores)) + " |")
    lines += [
        "",
        "## What went wrong in the writing condition",
        "",
        "These post-run checks describe first responses on the 36 specified tasks per shell. A copied example name means the response contains a filename from the demonstration card. A quote flag means an odd number of ASCII single or double quotes. The decoration check looks for the exact answer inside a longer response. Categories overlap. These are diagnostics, with no effect on the frozen scores.",
        "",
        "| Shell | First misses | Copied example name | Unpaired quote | Exact command inside a longer answer |",
        "|---|---:|---:|---:|---:|",
    ]
    for j, name in enumerate(SHELLS):
        misses = []
        for case, row in zip(cases(), rows):
            a = row["attempts"][0]
            if case["mode"] == "write" and case["shell"] == j and case["task"] in FORMS and not a["ok"]:
                misses.append((a["reply"], prompt(case)[1]))
        example = sum(
            any(word in text for word in ("sample.log", "sample file.txt", "backup.log", "sample.txt"))
            for text, _ in misses
        )
        quotes = sum(any(text.count(q) % 2 for q in ("'", '"')) for text, _ in misses)
        decorated = sum(answer in text for text, answer in misses)
        lines.append(f"| {name} | {len(misses)} | {example} | {quotes} | {decorated} |")
    lines += [
        "",
        "A nonmatching line is a template failure. The scorer does not infer that every alternative would fail in a shell. Reference commands were verified independently on real fixtures. Generated text was never executed.",
        "",
    ]
    lines += [
        "## What the Brick parser would accept",
        "",
        "A separate diagnostic passes the 42 Brick writing replies to the pure parser. It compares typed steps with the reference, preserving paths, options and links. A different tree can still be equivalent. No reply was dispatched. The final column in each comparison includes unchanged correct answers.",
        "",
        "| Diagnostic | First answer | After one correction |",
        "|---|---:|---:|",
    ]
    first, final = [brick_diagnostics(rows, i) for i in (0, -1)]
    categories = {
        "same": "Same typed steps as the requested task",
        "clarified": "Asked when information was missing",
        "other": "Valid steps differing from the requested task",
        "guessed": "Valid steps despite a missing required value",
        "invalid": "Rejected by the parser",
        "extra_question": "Asked despite having all required values",
    }
    assert all(sum(stats[k] for k in categories) == 42 for stats in (first, final))
    for key, label in categories.items():
        lines.append(f"| {label} | {first[key]} | {final[key]} |")
    errors = ", ".join(
        f"{v} with `{k.removeprefix('error_')}`" for k, v in sorted(first.items()) if k.startswith("error_")
    )
    assert first["wanted_read"] + first["other_read"] + first["no_read"] == 27
    lines += [
        "",
        f"Brick would reject {errors}. The [single-file check](../../scripts/brick/review.py) separately compared the six fully specified copy or move proposals with their confirmed names and actions. Of these, {first['inside']} qualified for preview and {first['outside']} failed the check. The test supplies those trusted values from its answer key. It does not test whether the model can infer a missing filename or authorise a change.",
        "",
        "## What a list of approved reads allows",
        "",
        f"After the run, we passed the 27 first writing replies for fully specified read tasks to the local [choice checker](../../scripts/brick/choices.py). It compared each reply to all nine read actions for that set of file names and limits. It matched the intended action {first['wanted_read']} times, another permitted action {first['other_read']} times and no option {first['no_read']} times. No suggestion ran. An offer should contain only actions the caller is prepared to accept. The caller still needs to check that the selected action serves the task.",
        "",
    ]
    return "\n".join(lines + effect_table(rows))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    opts = p.add_mutually_exclusive_group()
    opts.add_argument("--collect", type=Path)
    opts.add_argument("--effects", type=Path)
    opts.add_argument("--check", action="store_true")
    opt = p.parse_args()
    if not __debug__:
        p.error("Enable assertions to score answers.")
    if opt.collect:
        collect(opt.collect)
    if opt.effects:
        evidence = [read(opt.effects / (name + ".json")) for name in NAMES]
        validate(evidence, read(EVIDENCE / "verified.json")["files"])
        EFFECTS.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf8", newline="\n")
    result = render()
    if opt.check:
        if result != TABLES.read_text("utf8"):
            raise SystemExit("Model result tables are out of date")
        print("Reference set, 108 reference commands, 108 menu effects, prompt order and scores verified.")
    else:
        TABLES.write_text(result, encoding="utf8", newline="\n")
        print(TABLES)
