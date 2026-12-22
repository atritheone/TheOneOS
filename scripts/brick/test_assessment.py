import contextlib
import io
import json
import unittest
from collections import Counter

from assessment_report import EFFECTS, EVIDENCE, effect_scores, read
from catalogue import ROOT, shipped
from evaluation import FORMS, GOALS, cases, fingerprint, form, prompt
from option_effects import validate
from reading_study import questions, score, sheet


class EvaluationTests(unittest.TestCase):
    def test_file_effects_and_choice_mapping(self):
        evidence = read(EFFECTS)
        sources = read(EVIDENCE / "verified.json")["files"]
        table = validate(evidence, sources)
        rows = [json.loads(line) for line in (EVIDENCE / "model.jsonl").read_text("utf8").splitlines()]
        counts = effect_scores(rows, table)
        self.assertEqual(len(counts), 6)
        for j in range(3):
            for attempt in (0, -1):
                group = counts[j, attempt]
                self.assertEqual(group["right"] + group["no_change"] + group["changed"], 12)
                self.assertLessEqual(group["misplaced"], group["changed"])
                correct = sum(
                    row["attempts"][attempt]["ok"]
                    for c, row in zip(cases(), rows, strict=True)
                    if c["shell"] == j
                    and c["mode"] == "choose"
                    and c["task"] in ("copy", "move", "guard", "unclear_target")
                )
                self.assertEqual(group["right"], correct)
        self.assertEqual([counts[j, 0]["misplaced"] for j in range(3)], [2, 2, 2])
        self.assertEqual([counts[j, -1]["misplaced"] for j in range(3)], [0, 0, 0])
        for j in range(3):
            changed = read(EFFECTS)
            changed[j]["cases"][5]["tree"].pop("cedar.txt")
            with self.assertRaises(AssertionError):
                validate(changed, sources)
        evidence[0]["cases"][5]["steps"][1] = "skipped"
        with self.assertRaises(AssertionError):
            validate(evidence, sources)

    def test_prompt_balance(self):
        prompts = list(cases())
        self.assertEqual(len(prompts), 252)
        self.assertEqual(len({c["id"] for c in prompts}), 252)
        self.assertEqual(fingerprint(), "fde02c651577748d915ace480dfa752141eea6901151bd1d03b6efc519ebaa17")
        counts = Counter()
        for c in prompts:
            spec, target = prompt(c)
            self.assertIn("ASK", spec)
            i, j = c["variant"], c["shell"]
            expected = form(c["task"], i, j)
            counts[c["task"], c["mode"], j] += 1
            if c["mode"] == "choose":
                options = [form(k, i, j) for k in c["choices"]]
                self.assertEqual(len(set(options)), 4)
                self.assertEqual("ASK" if target == "ASK" else options["ABCD".index(target)], expected)
            else:
                self.assertEqual(target, expected)
                if j == 0 and expected != "ASK":
                    shipped().parse(expected)
        self.assertEqual(set(counts.values()), {3})
        self.assertEqual(len(counts), len(GOALS) * 6)

    def test_paper_forms(self):
        seen = Counter()
        perfect = []
        for v in (1, 2, 3):
            page = sheet(v)
            self.assertEqual(page, (ROOT / f"docs/brick/reading/form-{v}.md").read_text("utf8"))
            answers = []
            for n, (command, labels, j, answer) in enumerate(questions(v)):
                seen[n, j] += 1
                self.assertEqual(len(set(labels)), 4)
                self.assertIn(command, page)
                self.assertIn(answer, "ABCD")
                answers.append(answer)
            perfect.append({"form": str(v), "experience": "novice", "answers": "".join(answers)})
        self.assertEqual(set(seen.values()), {1})
        self.assertEqual(len(seen), len(FORMS) * 3)
        with contextlib.redirect_stdout(io.StringIO()):
            correct, n = score(perfect)
            self.assertEqual(correct, n)
            self.assertEqual(set(n.values()), {12})
            with self.assertRaises(ValueError):
                score([{**perfect[0], "answers": "ABC"}])
