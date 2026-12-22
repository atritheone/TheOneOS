"""Validate the user guide, examples and machine-facing command catalogue."""

import json
import re
import sys
import tempfile
import unittest
from urllib.parse import unquote

import command_cost
import reference
import result_cost
import tool_schema
from catalogue import BUILD, ROOT, shipped
from trials import FAIL, LOG, TASKS, requests_for

sys.path.insert(0, str(BUILD))
from brickcore.language import OPERATORS
from brickcore.protocol import Engine

DOCS = ROOT / "docs/brick"


class GuideTests(unittest.TestCase):
    def test_guide_examples(self):
        language = shipped()
        count = 0
        for manual in ("README", "implementation"):
            body = (DOCS / (manual + ".md")).read_text("utf8")
            for kind, block in re.findall(r"\x60{3}(text|jsonl|python)\n(.*?)\x60{3}", body, re.DOTALL):
                if kind == "python":
                    compile(block, manual, "exec")
                    continue
                if block.startswith("recipe "):
                    with tempfile.TemporaryDirectory() as root:
                        shell = Engine(root=root, language=language)
                        r = shell.run('save recipe "check sources" from input', input=block)
                        self.assertEqual(r["status"], "ok", r)
                        shell.run('create tier project then write in "print(1)" project/ok.py')
                        self.assertEqual(
                            shell.run('run recipe "check sources" with folder project')["status"], "ok"
                        )
                    continue
                for line in block.splitlines():
                    if not line:
                        continue
                    with self.subTest(example=line):
                        if kind == "jsonl":
                            data = json.loads(line)
                            if data["op"] == "call":
                                language.call(data["call"])
                            if data["op"] == "submit":
                                language.parse(data["text"])
                        else:
                            steps = language.parse(line)
                            language.call({"steps": [s.typed() for s in steps]})
                        count += 1
        self.assertGreater(count, 45)

    def test_reference(self):
        for file, content in zip(reference.paths(DOCS), reference.render()):
            self.assertTrue(file.read_text("utf8") == content, file)

    def test_comparison_calls(self):
        page = command_cost.render()
        self.assertEqual((DOCS / "comparison.md").read_text("utf8"), page)
        calls = re.findall(r"\x60{3}json\n(.*?)\x60{3}", page, re.DOTALL)
        self.assertEqual(len(calls), len(TASKS))
        grammar = shipped()
        for task, raw in zip(TASKS, calls, strict=True):
            with self.subTest(task=task["id"]):
                (english,) = requests_for(task, matched=True)
                steps = grammar.call(json.loads(raw))
                self.assertEqual([s.typed() for s in steps], [s.typed() for s in grammar.parse(english)])

    def test_interactive_comparison(self):
        page = (DOCS / "media/brick-shell-trials.html").read_text("utf8")
        data = re.search(r'id="brick-trial-data">(.*?)</script>', page, re.DOTALL)
        self.assertIsNotNone(data)
        commands, _, costs, _, _ = command_cost.load()
        records = (DOCS / "evidence/default/trials.jsonl").read_text("utf8").splitlines()
        for task, raw, row in zip(TASKS, records, json.loads(data.group(1)), strict=True):
            result = json.loads(raw)["english"]
            key = task["id"]
            with self.subTest(task=key):
                self.assertTrue(result["verified"])
                self.assertEqual(row["id"], key)
                self.assertEqual(row["title"], task["goal"])
                self.assertEqual(row["before"], task["brick"])
                self.assertEqual(row["grade"], task["grade"])
                self.assertEqual(row["code"], result["code"])
                self.assertEqual(row["refusal"], key in FAIL)
                self.assertEqual(row["values"], [result["requests"][0], *commands[key][2:]])
                self.assertEqual(row["steps"], [len(result["steps"]), *task["steps"][1:]])
                self.assertEqual(row["tokens"], [costs[key][i] for i in (0, 2, 3)])
                self.assertEqual(row.get("input"), LOG if key == "04" else None)

    def test_returning_only_requested_fields(self):
        from test_client import pipes

        cwd = result_cost.TIERS
        with pipes() as (_, client):
            created = client.submit(f"create tier {cwd} with parents then change tier {cwd}")
            self.assertEqual(created["status"], "ok")
            rows = result_cost.query(client, cwd)
        sources = result_cost.inputs({"rows": rows})
        self.assertLess(len(sources["selected"]), len(sources["full"]))
        self.assertEqual(json.loads(sources["selected"]), result_cost.EXPECTED)
        self.assertNotIn("revision", sources["selected"])
        self.assertIn("revision", sources["full"])

    def test_selection(self):
        doc = json.loads(tool_schema.CATALOGUE.read_text("utf8"))
        self.assertEqual(doc["catalogue"], shipped().digest)
        self.assertEqual(doc["links"], list(shipped().links))
        self.assertEqual(tool_schema.OPERATORS, OPERATORS)
        for ids, expected in (
            ([], "distinct"),
            (["files.read"] * 2, "distinct"),
            (["unknown"], "Unknown"),
            (["records.take"], "chain"),
        ):
            with self.assertRaisesRegex(ValueError, expected):
                tool_schema.select(doc, ids, digest=shipped().digest)
        with self.assertRaisesRegex(ValueError, "Mismatched"):
            tool_schema.select(doc, ["files.read"], digest="old")
        for spec in doc["directives"]:
            self.assertIn(
                "steps",
                tool_schema.select(doc, [spec["id"]], digest=doc["catalogue"], chain=True)["properties"],
            )

    def test_schemas(self):
        try:
            from jsonschema import Draft202012Validator as Validator
        except ImportError:
            self.skipTest("Optional JSON Schema validator. Also exercised in Ubuntu.")
        lang = shipped()
        doc = json.loads(tool_schema.CATALOGUE.read_text("utf8"))
        registry = {s["id"]: Validator(tool_schema.step_schema(s, chain=True)) for s in doc["directives"]}
        for identifier, validator in registry.items():
            Validator.check_schema(validator.schema)
            self.assertFalse(validator.is_valid({"id": identifier, "args": {"unregistered": True}}))
        examples = [sample for d in doc["directives"] for sample in d["examples"]]
        examples.extend(s for task in TASKS for s in requests_for(task))
        for text in examples:
            for step in lang.parse(text):
                with self.subTest(example=text):
                    registry[step.spec.id].validate(step.typed())
        reader = Validator(tool_schema.select(doc, ["files.read"], digest=lang.digest))
        for args in (
            {"path": "test", "from": 1},
            {"path": "test", "byte": 1, "end": 2, "numbers": True},
            {"path": "test", "from": 0, "to": 1},
            {"path": "test", "last": 2, "first": 1},
        ):
            self.assertFalse(reader.is_valid({"id": "files.read", "args": args}))
        flow = tool_schema.select(
            doc, ["files.search", "records.keep", "records.save_as"], digest=lang.digest, chain=True
        )
        Validator(flow).validate({"steps": [s.typed() for s in lang.parse(TASKS[21]["proposed"])]})
        grouped = Validator(
            tool_schema.select(
                doc, ["files.read", "files.hash", "files.create"], digest=lang.digest, chain=True
            )
        )
        grouped.validate({"steps": [s.typed() for s in lang.parse("read x also hash x")]})
        invalid = {
            "steps": [
                {"id": "files.create", "args": {"path": "marker"}},
                {"id": "files.hash", "args": {"path": "x"}, "link": "also"},
            ]
        }
        self.assertFalse(grouped.is_valid(invalid))

    def test_local_links(self):
        pages = list(DOCS.rglob("*.md")) + [ROOT / "scripts/brick/README.md"]
        anchors = {}
        for page in pages:
            body = page.read_text("utf8")
            names = set(re.findall('<a id="([^"]+)"', body))
            for heading in re.findall(r"^#+ (.+)$", body, re.MULTILINE):
                names.add(re.sub(r"[^\w\- ]", "", heading.lower()).replace(" ", "-"))
            anchors[page.resolve()] = names
        for path in pages:
            for locator in re.findall(r"\]\(([^)]+)\)", path.read_text("utf8")):
                relative, _, fragment = unquote(locator).partition("#")
                if "://" in relative:
                    continue
                target = (path.parent / relative if relative else path).resolve()
                with self.subTest(page=path.name, link=locator):
                    self.assertTrue(target.exists(), locator)
                    if fragment and target in anchors:
                        self.assertIn(fragment, anchors[target])
