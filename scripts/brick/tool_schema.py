"""Generate a narrow JSON Schema for an explicitly selected Brick call surface.

This is a generation aid. Brick checks the complete grammar, chain types,
availability, permissions, target revisions and effects at dispatch.
"""

import argparse
import json
from itertools import combinations
from pathlib import Path

CATALOGUE = Path(__file__).resolve().parents[2] / "docs/brick/catalogue.json"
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


def slot(name, kind):
    if kind == "true":
        return {"const": True}
    if kind in ("int", "natural"):
        return {
            "type": "integer",
            "minimum": int(kind == "int"),
            "maximum": {"context": 100, "depth": 128}.get(name, 2**31 - 1),
        }
    if kind in ("words", "paths", "fields"):
        schema = {
            "type": "array",
            "minItems": 1,
            "maxItems": 128,
            "items": slot("", "word" if kind == "words" else "path"),
        }
        if name == "fields":
            schema["uniqueItems"] = True
        return schema
    if kind == "name":
        return {"type": "string", "pattern": "^[A-Za-z_][A-Za-z0-9_]{0,63}$"}
    if kind == "operator":
        return {"enum": list(OPERATORS)}
    if name == "format":
        return {"enum": ["text", "bytes", "json", "records", "jsonl", "csv", "tsv", "toml"]}
    if kind not in ("word", "field", "glob", "path", "text"):
        raise ValueError(f"Unsupported slot type {kind}")
    return {"type": "string", "minLength": int(kind != "word"), "maxLength": 8192, "pattern": "^[^\\u0000]*$"}


def argument_schema(spec, required):
    fields = dict(required)
    dependencies = {}
    for clause in spec["clauses"]:
        args = clause["args"]
        fields.update(args)
        if len(args) > 1:
            for key in args:
                dependencies[key] = sorted(set(args) - {key})
    props = {k: slot(k, v) for k, v in fields.items()}
    if spec["name"] == "copy" and required.get("destination") == "word":
        props["positional"] = {"const": True}
    if "glob" in fields.values():
        props["wildcard"] = {"const": True}
    refs = [k for k, v in required.items() if v in ("glob", "path")]
    if refs:
        props["reference"] = {"enum": refs}
    if "field" in fields.values():
        props["literal"] = {"const": True}
    if "fields" in fields.values():
        props["literal_fields"] = slot("literal_fields", "fields")
    if fields.get("value") == "text":
        props["quoted_value"] = {"const": True}
    if spec["name"] == "read" and "path" in fields:
        props["each"] = {"const": True}
        dependencies["each"] = ["path"]
    if spec["provider"] == "jobs" and "target" in fields:
        props["it"] = {"const": True}
    result = {"type": "object", "properties": props, "additionalProperties": False}
    if required:
        result["required"] = list(required)
    if dependencies:
        result["dependentRequired"] = dependencies
    exclude = list(spec["exclusive"])
    if spec["name"] == "run":
        exclude.extend([["output", "behind"], ["errors", "behind"]])
    if spec["name"] == "read":
        exclude.extend([["lines", "byte"], ["lines", "kilobytes"]])
    pairs = {pair for group in exclude for pair in combinations(sorted(set(group) & props.keys()), 2)}
    if pairs:
        result["not"] = {"anyOf": [{"required": list(pair)} for pair in sorted(pairs)]}
    for flag, arg in (("each", "path"), ("it", "target")):
        if flag in props:
            result.setdefault("dependentSchemas", {})[flag] = {"properties": {arg: {"const": flag}}}
    return result


def step_schema(spec, *, chain):
    variants = []
    for rule in spec["operands"]:
        form = argument_schema(spec, rule["args"])
        if form not in variants:
            variants.append(form)
    props = {"id": {"const": spec["id"]}, "args": variants[0] if len(variants) == 1 else {"anyOf": variants}}
    if chain:
        links = ["start", "then", "otherwise", ";"]
        if spec["effect"] == "read":
            links.append("also")
        props["link"] = {"enum": links}
    return {
        "type": "object",
        "description": spec["description"],
        "properties": props,
        "required": ["id", "args"],
        "additionalProperties": False,
    }


def select(catalogue, ids, *, digest, chain=False):
    """Build only the caller-selected actions from the negotiated catalogue."""
    if not digest or digest != catalogue["catalogue"] or catalogue["language"] != 2:
        raise ValueError("Mismatched Brick catalogue")
    names = list(ids)
    if not names or len(set(names)) != len(names):
        raise ValueError("Select one or more distinct directive IDs")
    by_id = {s["id"]: s for s in catalogue["directives"]}
    if set(names) - by_id.keys():
        raise ValueError("Unknown directive ID")
    specs = [by_id[k] for k in names]
    if not chain and any(s["accepts"] for s in specs):
        raise ValueError("A consumer needs a chain")
    forms = [step_schema(s, chain=chain) for s in specs]
    body = forms[0] if len(forms) == 1 else {"oneOf": forms}
    if chain:
        body = {
            "type": "object",
            "required": ["steps"],
            "additionalProperties": False,
            "properties": {
                "steps": {
                    "type": "array",
                    "items": body,
                    "minItems": 1,
                    "maxItems": catalogue["limits"]["steps"],
                }
            },
        }
        # A collection can only contain read-only pipelines. The server
        # independently validates the type and position of each step.
        if any(s["effect"] == "read" for s in specs):
            body["properties"]["steps"].update(
                {
                    "if": {"contains": {"required": ["link"], "properties": {"link": {"const": "also"}}}},
                    "then": {
                        "items": {
                            "properties": {
                                "link": {"enum": ["start", "then", "also"]},
                                "id": {"enum": [s["id"] for s in specs if s["effect"] == "read"]},
                            }
                        }
                    },
                }
            )
    return {"$schema": "https://json-schema.org/draft/2020-12/schema", **body}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("id", nargs="+")
    p.add_argument("--chain", action="store_true")
    p.add_argument("--catalogue", type=Path, default=CATALOGUE)
    args = p.parse_args()
    document = json.loads(args.catalogue.read_text("utf8"))
    print(
        json.dumps(
            select(document, args.id, chain=args.chain, digest=document["catalogue"]),
            ensure_ascii=False,
            separators=(",", ":"),
        )
    )
