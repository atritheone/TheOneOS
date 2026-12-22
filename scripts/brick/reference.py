"""Build the human index and machine-readable schema from the actual registry."""

import argparse
import json
from pathlib import Path

from catalogue import ROOT, shipped

HEADINGS = {
    "language": "Help, grammar and receipts",
    "files": "Tiers, files and changes",
    "records": "Rows, fields and values",
    "jobs": "Operations and environment",
    "projects": "Python projects",
    "archives": "Archives",
    "repositories": "Local repositories and optional transport",
    "system": "System services, time and network",
    "native": "The One OS",
    "recipes": "Recipes",
    "legacy": "System service handlers",
}


def paths(folder):
    return folder / "reference.md", folder / "catalogue.json"


def inline(word):
    return "\x60" + word.replace("|", "\\|") + "\x60"


def render():
    from brickcore.context import LIMITS

    lang = shipped()
    specs = [s.describe() for s in lang.specs.values()]
    machine = {
        "language": 2,
        "catalogue": lang.digest,
        "links": lang.links,
        "limits": LIMITS,
        "directives": specs,
    }
    assert {s["provider"] for s in specs} == set(HEADINGS)
    lines = [
        "# Brick directive reference",
        "",
        (
            "[Start here](README.md) · [Protocol and operation](implementation.md) · "
            "[Full machine-readable grammar](catalogue.json)"
        ),
        "",
        (
            f"**{len(specs)} directives and {len(lang.by_name) - len(specs)} aliases**. "
            "Each example is parsed by the same registry as the shell. Replace sample paths and IDs with your own. "
            "Examples show syntax. They can change data, run software or control the operating system."
        ),
        "",
        "Ask for "
        + inline("help replace")
        + " to see legal endings in order. The JSON catalogue also gives the stable ID, typed arguments, "
        "mutual exclusions, limits, error codes and input requirements. Use "
        + inline("list directives available here")
        + " to check the current session.",
        "",
        "Use "
        + inline("then")
        + " to pass a successful result forward. Join independent read-only chains with "
        + inline("also")
        + " to receive all their results. For example, "
        + inline("read last 2 from app.log also search FAIL in app.log also hash app.log")
        + ".",
        "",
        (
            "The last column gives the effect and default result type. A selected format or projection may change "
            "the result type. A GUI action requires a graphical session. Some handlers still call the original "
            "Brick service with its own permission checks. An installed remote service is required to fetch or publish."
        ),
        "",
        "## Contents",
        "",
    ]
    for group, heading in HEADINGS.items():
        count = sum(s["provider"] == group for s in specs)
        lines.append(f"* [{heading}](#{group}) · {count}")
    for group, heading in HEADINGS.items():
        lines.extend(
            [
                "",
                f'<a id="{group}"></a>',
                "",
                "## " + heading,
                "",
                "| Directive and aliases | Example | Effect and result |",
                "|---|---|---|",
            ]
        )
        for spec in sorted([s for s in specs if s["provider"] == group], key=lambda s: s["name"]):
            sample = spec["examples"][0]
            steps = lang.parse(sample)
            assert steps[-1].spec.id == spec["id"]
            assert lang.call({"steps": [s.typed() for s in steps]})[-1].spec.id == spec["id"]
            name = inline(spec["name"])
            if spec["aliases"]:
                name += "<br>" + ", ".join(inline(a) for a in spec["aliases"])
            desc = spec["description"].replace("|", "\\|").strip()
            desc = desc[0].upper() + desc[1:] if desc else ""
            detail = inline(sample) + "<br>" + desc
            availability = " · GUI" if not spec["headless"] else ""
            if spec["preview"]:
                availability += " · preview"
            lines.append(f"| {name} | {detail} | {spec['effect']} · {spec['returns']}{availability} |")
    lines += ["", "Regenerate both files with " + inline("python -B scripts/brick/reference.py") + ".", ""]
    return "\n".join(lines), json.dumps(machine, ensure_ascii=False, indent=2) + "\n"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--folder", type=Path, default=ROOT / "docs/brick")
    args = parser.parse_args()
    for path, text in zip(paths(args.folder), render()):
        if args.check:
            if path.read_text("utf8") != text:
                raise SystemExit(f"Out of date {path}")
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(text.encode())
        print(path.name, len(text.encode()), "bytes")


if __name__ == "__main__":
    main()
