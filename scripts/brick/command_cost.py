"""Measure the actual shell inputs using the installed model's offline tokenizer."""

import argparse
import json
from itertools import pairwise
from pathlib import Path

from catalogue import shipped
from result_cost import table as result_table
from tool_schema import select
from trials import EVIDENCE, FAIL, LOG, TASKS, requests_for
from vocabulary import DATA, TOKENS, compact, digest, fingerprint, invoke

DOC = EVIDENCE.parent / "comparison.md"
NAMES = ("english", "call", "powershell", "bash")
TITLE = ("Brick 2", "Brick typed", "PowerShell", "Bash")
SEP = "<eos>"
SECTIONS = {
    "Location, creation and exact edits": range(1, 15),
    "Search, records and file sets": range(15, 29),
    "Python, guards and installed tools": range(29, 40),
    "Ranges, comparisons and edge cases": range(40, 57),
}


def inputs():
    """Exclude the envelope from all commands. Count attached bytes independently."""
    lang = shipped()
    values = {}
    for case in TASKS:
        n = case["id"]
        (text,) = requests_for(case)
        call = {"steps": [s.typed() for s in lang.parse(text)]}
        assert [s.typed() for s in lang.call(call)] == call["steps"]
        values[n] = [text, compact(call), case["powershell"], case["bash"]]
    values["attachment"] = [LOG]
    catalogue = json.loads((DATA / "catalogue.json").read_text("utf8"))
    # Token counts refer to the registry captured during the comparison.
    assert catalogue["catalogue"] == json.loads((DATA / "verified.json").read_text("utf8"))["catalogue"]
    ids = ["files.read", "files.hash"]
    tools = select(catalogue, ids, digest=catalogue["catalogue"])
    cards = [s["examples"][0] for s in catalogue["directives"] if s["id"] in ids]
    assert len(cards) == 2
    values["two_examples"] = ["\n".join(cards)]
    values["two_schemas"] = [compact(tools)]
    values["registry"] = [compact(catalogue)]
    return values


def measure(model, executable):
    """Separate samples using an isolated control token. Cross-check with literal input."""
    source = inputs()
    prompts = [p for row in source.values() for p in row]
    if any(not p or SEP in p for p in prompts):
        raise ValueError("Unexpected control token in input")
    model_info = json.loads((DATA / "model.json").read_text("utf8"))
    signature = digest(model)
    if model_info["files"].get(model.name) != signature:
        raise ValueError("The command and assessment tokenizers must use the same model")
    (boundary,) = invoke(executable, model, SEP)
    ids = invoke(executable, model, SEP + SEP.join(prompts) + SEP)
    cuts = [i for i, key in enumerate(ids) if key == boundary]
    assert cuts[0] == 0 and cuts[-1] == len(ids) - 1 and len(cuts) == len(prompts) + 1
    rows = [ids[a + 1 : b] for a, b in pairwise(cuts)]
    assert all(rows)
    # Include a quoted path, a typed chain, both host languages, vertical bars,
    # literal LF endings and an example pair. No special-token parsing here.
    checks = [
        8,
        21 * 4 + 1,
        3 * 4 + 2,
        3 * 4 + 3,
        51 * 4,
        len(prompts) - 4,
        len(prompts) - 3,
        len(prompts) - 2,
        len(prompts) - 1,
    ]
    for i in checks:
        assert rows[i] == invoke(executable, model, prompts[i], single=True), prompts[i]
    answers = iter(rows)
    record = {
        "model": model.name,
        "model_sha256": signature,
        "runtime": executable.name,
        "runtime_sha256": digest(executable),
        "inputs_sha256": fingerprint(source),
        "separator": SEP,
        "literal_checks": checks,
        "columns": list(NAMES),
        "tokens": {k: [len(next(answers)) for _ in values] for k, values in source.items()},
    }
    assert not next(answers, None)
    TOKENS.write_text(json.dumps(record, indent=2) + "\n", encoding="utf8", newline="\n")


def load():
    source = inputs()
    record = json.loads(TOKENS.read_text("utf8"))
    model = json.loads((DATA / "model.json").read_text("utf8"))
    assert model["files"][record["model"]] == record["model_sha256"]
    assert record["inputs_sha256"] == fingerprint(source)
    assert record["columns"] == list(NAMES)
    tokens = record["tokens"]
    assert tokens.keys() == source.keys()
    for key, texts in source.items():
        assert len(texts) == len(tokens[key])
        assert all(type(n) is int and n > 0 for n in tokens[key])
    trials = [json.loads(line) for line in (DATA / "trials.jsonl").read_text("utf8").splitlines()]
    assert len(trials) == len(TASKS) == 56
    costs = {}
    for entry, task in zip(trials, TASKS, strict=True):
        n = entry["id"]
        assert n == task["id"]
        assert entry["english"]["requests"] == [source[n][0]]
        assert entry["english"]["verified"] and entry["typed"]["verified"]
        attach = tokens["attachment"][0] if n == "04" else 0
        assert entry["english"]["attachment_bytes"] == (len(LOG.encode("utf8")) if attach else 0)
        costs[n] = [cost + (attach if i < 2 else 0) for i, cost in enumerate(tokens[n])]
    return source, trials, costs, tokens, model["context"]


def inline(text):
    width = "``" if "`" in text else "`"
    return width + text.replace("|", r"\|") + width


def fmt(n):
    return f"{n:,}"


def render():
    source, trials, costs, tokens, context = load()
    body = [
        "# One task, three shells",
        "",
        "[Quick start](README.md) · [Release report](release.md) · [Timings](measurements.md) · [Local model experiment](assessment.md)",
        "",
        "These are the 56 matched Brick 2 requests and the original commands run on PowerShell 7 for Windows and Bash in Ubuntu WSL. The examples share state. Run only in the [disposable fixtures](../../scripts/brick/README.md). Some operations change files or launch programs. All six intended refusals passed. Bash’s T34 printed a proposed copy and did not meet the preview requirement.",
        "",
        "## Command cost for an AI",
        "",
        "The table counts **tokens in the command inputs** using the local Gemma 4 E4B vocabulary. Each submission is counted independently without a chat template, start token, transport wrapper, prompt, help, response, retry or cache. T04 includes the attached text. The same 56 tasks can be sent to Brick as English or as typed calls. The typed column uses the compact JSON value of `call` with explicit steps and links, including the first `start`.",
        "",
        "| Workload | Brick English | Brick typed | PowerShell | Bash |",
        "|---|---:|---:|---:|---:|",
    ]
    for title, skip in (("All 56 attempts", set()), ("55 common successes", {"34"})):
        sums = [sum(col) for col in zip(*(v for k, v in costs.items() if k not in skip))]
        body.append(f"| {title} | " + " | ".join(fmt(x) for x in sums) + " |")
    body += ["", "| English Brick input against | Fewer tokens | Same | More |", "|---|---:|---:|---:|"]
    for index in (1, 2, 3):
        differences = [v[0] - v[index] for v in costs.values()]
        body.append(
            f"| {TITLE[index]} | {sum(n < 0 for n in differences)} | {differences.count(0)} | {sum(n > 0 for n in differences)} |"
        )
    body += [
        "",
        "A common use for the typed interface is to let the caller build the JSON after the model has selected an action and supplied its operands. In that arrangement the model need not generate the repeated keys or links. Raw token counts cannot predict correct tool choice or the total cost of a completed task.",
        "",
        "### How much reference material fits",
        "",
        f"The local model experiment allowed {fmt(context)} context tokens. A compact copy of the entire [catalogue](evidence/v2/catalogue.json) costs {fmt(tokens['registry'][0])} tokens. Two selected JSON Schemas together for `files.read` and `files.hash` cost {fmt(tokens['two_schemas'][0])} tokens. Their two introductory examples cost {fmt(tokens['two_examples'][0])}. Examples are shorter and omit validation rules. Keep the full catalogue in the client and give the model the relevant choices.",
        "",
        "The [counts](evidence/v2/tokens.json) record the model, tokenizer and exact input fingerprints. The [measurement script](../../scripts/brick/command_cost.py) uses the installed offline tokenizer. It checks separated inputs against nine individual tokenisations, including a literal LF block. This pass uses vocabulary lookup only and generates no model replies.",
        "",
        *result_table(),
        "## Look up a task",
        "",
        "Stages count written directives or utility invocations. The two Brick forms use the same stages. Each task’s link opens the original result, including any Brick 1 workaround. The terminal code comes from the [new checked run](evidence/v2/trials.jsonl).",
        "",
    ]
    for group, series in SECTIONS.items():
        body.extend(["**" + group + "**", ""])
        for i in series:
            n = f"{i:02}"
            body.append(f"* [T{n} · {TASKS[i - 1]['goal']}](#t{n})")
        body.append("")
    for i, (trial, case) in enumerate(zip(trials, TASKS, strict=True), 1):
        n = case["id"]
        english = trial["english"]
        steps = [len(english["steps"]), *case["steps"][1:]]
        counts = costs[n]
        body += [
            f"## T{n}",
            "",
            "**" + case["goal"] + "**",
            "",
            "| Shell | Stages | Tokens | Input |",
            "|---|---:|---:|---|",
        ]
        for index, count in zip((0, 2, 3), steps, strict=True):
            body.append(f"| {TITLE[index]} | {count} | {counts[index]} | {inline(source[n][index])} |")
        status = "Expected refusal" if n in FAIL else "Brick result"
        body += [
            "",
            f"{status} {inline(english['code'])} · [Original T{n}](trials.md#t{n})",
            "",
        ]
        if n == "04":
            body += [
                f"Both Brick forms include this separate input, with a final LF. It costs {tokens['attachment'][0]} tokens.",
                "",
                "```text",
                LOG.rstrip("\n"),
                "```",
                "",
            ]
        if n == "34":
            body.extend(
                [
                    "The Bash command only prints the paths. Brick and PowerShell ask the copy operation itself for a preview.",
                    "",
                ]
            )
        body.extend(
            [
                f"<details><summary>Equivalent Brick call · {counts[1]} tokens</summary>",
                "",
                "```json",
                source[n][1],
                "```",
                "",
                "</details>",
                "",
            ]
        )
    return "\n".join(body)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--measure", nargs=2, type=Path, metavar=("MODEL", "TOKENIZER"))
    mode.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if not __debug__:
        parser.error("Enable assertions.")
    if args.measure:
        measure(*(p.resolve(strict=True) for p in args.measure))
    result = render()
    if args.check:
        assert DOC.read_text("utf8") == result
        print("Checked 56 commands in four forms and the local tokenizer fingerprints.")
    else:
        DOC.write_text(result, encoding="utf8", newline="\n")
        print("Wrote", DOC)
