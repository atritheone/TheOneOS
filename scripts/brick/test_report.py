"""Cross-check the measured outcomes and the strict release criteria."""

import hashlib
import unittest

from report import (
    DATA,
    check_measurements,
    check_recovery,
    performance_targets,
    read_json,
    read_lines,
    sampler_table,
    verify_runs,
)


class ReportTests(unittest.TestCase):
    @staticmethod
    def samples():
        return check_measurements(read_lines(DATA / "timings.jsonl"))

    def test_strict_thresholds_and_split_responses(self):
        samples = self.samples()
        values = samples["release", "tail"]
        values["pipe_ms"] = [9] * 95 + [11] * 5
        self.assertTrue(performance_targets(samples)[0].endswith("| 9.00 | Met |"))
        values["pipe_ms"][0] = 10
        self.assertTrue(performance_targets(samples)[0].endswith("| 10.00 | Missed |"))
        values["pipe_ms"][0] = None
        self.assertTrue(performance_targets(samples)[0].endswith("| Incomplete |"))
        values["pipe_ms"][0] = 9
        values["ok"][-1] = False
        self.assertTrue(performance_targets(samples)[0].endswith("| Incomplete |"))

    def test_every_extended_suite_is_required(self):
        runs = read_json(DATA / "runs.json")
        first = read_json(DATA / "verified.json")
        other = read_json(DATA / "verified-repeat.json")
        verify_runs(runs, first, other)
        runs["matched-fast"]["passed_suites"].pop()
        first["passed_suites"].pop()
        with self.assertRaises(AssertionError):
            verify_runs(runs, first, other)

    def test_sampling_comparison_requires_same_inputs(self):
        verified = read_json(DATA / "verified.json")
        earlier = read_json(DATA / "sampler.json")
        samples = self.samples()
        self.assertEqual(len(sampler_table(verified, samples, earlier)), 7)
        tasks = earlier["before"]["passes"][1]["task"]
        tasks[0] = "tail" if tasks[0] != "tail" else "location"
        with self.assertRaises(AssertionError):
            sampler_table(verified, samples, earlier)
        earlier = read_json(DATA / "sampler.json")
        earlier["before"]["files"]["brick/brick.py"] = "0" * 64
        with self.assertRaises(AssertionError):
            sampler_table(verified, samples, earlier)

    def test_pilot_receipts_and_observed_effects(self):
        from guest_pilot import EXPECTED, OUT
        from vocabulary import fingerprint

        pilot = read_json(OUT)
        self.assertEqual(pilot["sources"], fingerprint(read_json(OUT.parent / "verified.json")["files"]))
        self.assertEqual(pilot["before"], dict.fromkeys(("FieldNotes", "CancelledNotes", "marker"), False))
        self.assertEqual(pilot["after"], {**pilot["before"], "FieldNotes": True})
        self.assertEqual(len(pilot["scripted"]), 35)
        for i, row in enumerate(pilot["scripted"]):
            self.assertEqual(row[-1]["status"], EXPECTED.get(i, "ok"))
        self.assertTrue(pilot["scripted"][33][0]["tool_ok"])
        self.assertEqual(pilot["scripted"][33][-1]["status"], "error")

    def test_recovery_requires_interrupted_publication(self):
        verified = read_json(DATA / "verified.json")
        result = read_json(DATA / "recovery.json")
        check_recovery(result, verified)
        if (DATA / "recovery-repeat.json").exists():
            check_recovery(read_json(DATA / "recovery-repeat.json"), verified)
        if (DATA / "recovery-boot.json").exists():
            boot = read_json(DATA / "recovery-boot.json")
            raw = (DATA / "recovery.json").read_bytes().replace(b"\r\n", b"\n")
            self.assertTrue(boot["same_guest_retry"])
            self.assertEqual(boot["recovery_result_sha256"], hashlib.sha256(raw).hexdigest())
            self.assertTrue(boot["first_restart"] and boot["second_restart"])
        for changed in ({"published": 0, "untouched": 110}, {"pending_after": 1}, {"replay": "ok"}):
            with self.subTest(changed=changed), self.assertRaises(AssertionError):
                check_recovery({**result, **changed}, verified)
