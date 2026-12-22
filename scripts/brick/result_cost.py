"""Measure exactly what the agent sees after the client verifies the five-row response."""

import argparse
import json
from pathlib import Path

from catalogue import shipped
from client import checked
from trials import FIXTURES, LOG
from vocabulary import DATA, TOKENS, compact, digest, fingerprint, invoke

RESULTS = DATA / "result-cost.json"
COMMAND = "read last 2 from app.log also search FAIL in app.log also hash app.log"
SELECTED = (
    "read last 2 from app.log then keep text also search FAIL in app.log then keep text "
    "also hash app.log then keep sha256"
)
TIERS = "1/master/development/BrickResults"
EXPECTED = [
    [{"text": "WARN db 210"}, {"text": "FAIL api 502"}],
    [{"text": "FAIL api 504"}, {"text": "FAIL api 502"}],
    [{"sha256": FIXTURES["editedLog"]}],
]


def project(groups):
    """For this fixed question only, retain text in the first two groups and the final digest."""
    return [
        [{name: row[name]} for row in group]
        for name, group in zip(("text", "text", "sha256"), groups, strict=True)
    ]


def query(shell, cwd):
    checked(
        shell.submit(
            "save text to app.log from input",
            cwd=cwd,
            input=LOG.replace("ERROR", "FAIL").replace("503", "504"),
        )
    )
    result = {}
    for key, query_text in (("full", COMMAND), ("selected", SELECTED)):
        first = checked(shell.submit(query_text, cwd=cwd))
        assert first["complete"]
        groups = shell.groups(first)
        result[key] = [group["items"] for group in groups]
    validate(result)
    return result


def validate(rows):
    assert project(rows["full"]) == rows["selected"] == EXPECTED
    a, b, c = rows["full"]
    assert [r["line"] for r in a] == [3, 4] and [r["line"] for r in b] == [2, 4]
    assert all(r["column"] == 1 and r["matched"] == "FAIL" and r["path"] == c[0]["path"] for r in b)
    assert c[0]["path"].endswith("/app.log")


def capture(exchange, path):
    from guest_client import connect
    from verify_vm import check_sources

    source = check_sources(exchange)
    with connect(exchange) as shell:
        checked(shell.submit(f"create tier {TIERS} then change tier {TIERS}"))
        rows = query(shell, TIERS)
    with path.open("x", encoding="utf8") as handle:
        json.dump({"build": fingerprint(source["files"]), "rows": rows}, handle)
    print("Verified the five values in the original and projected guest responses.")


def inputs(data):
    validate(data["rows"])
    assert data["rows"]["full"][2][0]["path"] == TIERS + "/app.log"
    assert len(shipped().parse(COMMAND)) == 3 and len(shipped().parse(SELECTED)) == 6
    return {"short": COMMAND, "long": SELECTED, **{k: compact(v) for k, v in data["rows"].items()}}


def measure(capture_path, model, executable):
    record = json.loads(capture_path.read_text("utf8"))
    prior = json.loads(TOKENS.read_text("utf8"))
    assert digest(executable) == prior["runtime_sha256"] and digest(model) == prior["model_sha256"]
    source = inputs(record)
    record.update(
        inputs=fingerprint(source),
        model_sha256=prior["model_sha256"],
        runtime_sha256=prior["runtime_sha256"],
        tokens={k: len(invoke(executable, model, s, single=True)) for k, s in source.items()},
    )
    RESULTS.write_text(json.dumps(record, indent=2) + "\n", encoding="utf8", newline="\n")
    print("Tokens", record["tokens"])


def table():
    data = json.loads(RESULTS.read_text("utf8"))
    assert data["build"] == fingerprint(json.loads((DATA / "verified.json").read_text("utf8"))["files"])
    prior = json.loads(TOKENS.read_text("utf8"))
    for key in ("model_sha256", "runtime_sha256"):
        assert data[key] == prior[key]
    source, tokens = inputs(data), data["tokens"]
    assert fingerprint(source) == data["inputs"]
    assert tokens.keys() == source.keys() and all(type(n) is int and n > 0 for n in tokens.values())
    rows = [
        "### The cost of returning five values",
        "",
        "On an independent guest fixture, the client checked every group and the successful receipt. It then prepared three compact JSON arrays inside one outer array for a model. The last two variants return exactly the same four lines and SHA-256 value. They omit file names, line positions and revision details. Keep those fields when a later step needs to cite or edit the source.",
        "",
        "| What reaches the model | Input tokens | Result bytes | Result tokens | Combined tokens |",
        "|---|---:|---:|---:|---:|",
    ]
    for title, before, after in (
        ("Short command, all row fields", "short", "full"),
        ("Longer command, Brick selects fields", "long", "selected"),
        ("Short command, client selects fields", "short", "selected"),
    ):
        size = len(source[after].encode("utf8"))
        rows.append(
            f"| {title} | {tokens[before]} | {size} | {tokens[after]} | {tokens[before] + tokens[after]} |"
        )
    return rows + [
        "",
        "```text",
        COMMAND,
        SELECTED,
        "```",
        "",
        "The third option reduces model context while still sending the complete rows to the client. All three omit transport, receipts, tool definitions and chat formatting from the token count. Input and result are tokenised separately. No model ran. These numbers depend on the exact paths and revision strings. [Captured rows](evidence/v2/result-cost.json) · [Client and measurement](../../scripts/brick/result_cost.py)",
        "",
    ]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--capture", type=Path, nargs=2, metavar=("EXCHANGE", "OUT"))
    mode.add_argument("--measure", type=Path, nargs=3, metavar=("CAPTURE", "MODEL", "TOKENIZER"))
    args = parser.parse_args()
    if not __debug__:
        parser.error("Enable assertions.")
    if args.capture:
        capture(*args.capture)
    else:
        measure(*args.measure)
