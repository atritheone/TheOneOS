"""Replay GODDESS requests on the desktop without booting the VM."""

import argparse
import hashlib
import json
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid


ROOT = Path(__file__).resolve().parents[2]
BUILD = ROOT / 'source' / 'build software'
sys.path.insert(0, str(BUILD))
from GODDESS import pilot


class Transport(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / 'message.json'

    def test_utf8_and_exact_literals(self):
        message = {'version': 1, 'literal': '1/GoddessPilot/Café'}
        pilot.publish(self.path, message, 1024)
        self.assertEqual(pilot.read_message(self.path, 1024), message)
        self.assertEqual(pilot.plain_text('AI\x1b[99m\u202e'), 'AI[99m')

    def test_invalid_messages(self):
        for data in (b'{', b'{"version":2}', b'\xff', b' ' * 1025):
            with self.subTest(data=data[:30]):
                self.path.write_bytes(data)
                with self.assertRaises(ValueError):
                    pilot.read_message(self.path, 1024)

    def test_cancellation_and_timeout_clean_up_requests(self):
        request = {'version': 1, 'run': uuid.uuid4().hex, 'id': uuid.uuid4().hex}
        cancelled = threading.Event()
        self.assertIsNone(pilot.request_reply(self.directory.name, request, cancelled, timeout=0.02))
        cancelled.set()
        self.assertIsNone(pilot.request_reply(self.directory.name, request, cancelled))
        self.assertEqual(list(Path(self.directory.name).iterdir()), [])

    def test_reject_cross_run_reply(self):
        identity = uuid.uuid4().hex
        request = {'version': 1, 'run': uuid.uuid4().hex, 'id': identity}
        pilot.publish(Path(self.directory.name) / f'reply-{identity}.json', dict(request, run='wrong'), 1024)
        with self.assertRaisesRegex(ValueError, 'identity'):
            pilot.request_reply(self.directory.name, request, threading.Event())

    def test_tier_voice_preserves_literals_and_hides_unasked_prediction(self):
        snapshot = {'current': '1/My Files', 'candidate': '1/My Files/back', 'outcome': 'child'}
        self.assertEqual(pilot.tier_reply(snapshot, include_paths=True), 'YOU\'RE IN "1/My Files".')
        self.assertEqual(
            pilot.tier_reply(snapshot, True, include_paths=True),
            'YOU\'RE IN "1/My Files". THERE\'S A REAL TIER NAMED BACK HERE, '
            'SO "ct back" WOULD TAKE YOU TO "1/My Files/back".',
        )

    def test_tier_voice_reports_missing_state_without_making_up_a_path(self):
        snapshot = {'current': None, 'candidate': None, 'outcome': 'unknown'}
        self.assertEqual(pilot.tier_reply(snapshot, include_paths=True), "I CAN'T SEE YOUR CURRENT TIER RIGHT NOW.")
        self.assertIn("I CAN'T TELL", pilot.tier_reply(snapshot, True, include_paths=True))

    def test_identity_reference_is_available_for_a_combined_question(self):
        question = 'Who are you, and what does Angel do?'
        self.assertIn(pilot.IDENTITY_REFERENCE, pilot.persona_for(question))
        self.assertNotIn('Who are you', pilot.reference_query(question))
        self.assertIn('what does Angel do?', pilot.reference_query(question))
        self.assertEqual(pilot.persona_for('What does Angel do?'), pilot.PERSONA)
        self.assertEqual(pilot.reference_query('Please introduce yourself. Are you a woman, and what pronouns do you use?'), '')


def cases():
    here = '1/master/development/GoddessPilot/Child'
    yield 'all_branches', 'What exactly does ct back do in Brick, including its exceptions?', None
    for outcome, candidate in (('child', here + '/back'), ('previous', '1/Origin'),
                               ('no_previous', None), ('unknown', None)):
        yield outcome, 'What tier am I in, and what would ct back do here?', {
            'current': here, 'candidate': candidate, 'outcome': outcome,
        }
    yield 'current', 'What tier am I in?', {'current': here, 'outcome': 'child', 'candidate': here + '/back'}
    yield 'angel', 'What does Angel do in The One OS?', None
    yield 'expanse', 'What is Expanse in The One OS?', None


def grade(case, answer):
    words = answer.lower().translate(str.maketrans('', '', "`'\""))
    if case == 'unknown':
        return any(term in words for term in ('cant tell', 'cannot', 'does not confirm', 'unavailable'))
    if case == 'child':
        return 'named back' in words and any(term in words for term in ('enter', 'into', 'take you to'))
    if case == 'current':
        return 'current tier' in words and 'ct back' not in words
    criteria = {
        'all_branches': ('previous tier', 'named back', 'no previous tier'),
        'previous': ('previous',),
        'no_previous': ('no previous',),
        'angel': ('boot',), 'expanse': ('desktop', 'taskbar'),
    }
    return all(term in words for term in criteria.get(case, ()))


def replay(output, benchmark):
    results = []
    digest = hashlib.sha256((BUILD / 'brick/brick.py').read_bytes()).hexdigest()
    for mode in ('stock', 'model'):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            run = uuid.uuid4().hex
            marker = directory / 'pilot.json'
            pilot.publish(marker, {'version': 1, 'run': run}, 1024)
            with output.with_suffix(f'.{mode}.log').open('w', encoding='utf-8') as log:
                process = subprocess.Popen([sys.executable, '-u', ROOT / 'scripts/vm/goddess worker.py', directory,
                                            '--mode', mode, '--idle-seconds', '0.7' if benchmark and mode == 'model' else '90'],
                                           stdout=log, stderr=subprocess.STDOUT)
                try:
                    requests = list(cases()) + [('mismatch', 'Explain ct back in this Brick version.', None)]
                    if benchmark and mode == 'model':
                        requests += [('warm', 'What does Angel do?', None)] * 30
                        requests += [('cold', 'What does Angel do?', None)] * 5
                    for case, question, snapshot in requests:
                        if case == 'cold':
                            time.sleep(1.2)
                        payload = {'version': 1, 'run': run, 'id': uuid.uuid4().hex, 'question': question,
                                   'snapshot': snapshot, 'brick_sha256': 'missing' if case == 'mismatch' else digest}
                        start = time.monotonic()
                        reply = pilot.request_reply(directory, payload, threading.Event(), timeout=120)
                        expected = 'reference_mismatch' if case == 'mismatch' else 'ok'
                        if reply is None or reply['status'] != expected:
                            raise RuntimeError(f'{mode} {case} reply failed. See {log.name}.')
                        results.append({'mode': mode, 'case': case, 'seconds': round(time.monotonic() - start, 3),
                                        'keyword_match': grade(case, reply['answer']), 'reply': reply})
                        output.write_text(json.dumps(results, indent=2), encoding='utf-8')
                    warm = sorted(row['seconds'] for row in results if row['mode'] == mode and row['case'] == 'warm')
                    if warm:
                        print(f'Model warm median {statistics.median(warm):.3f}s, p95 {warm[28]:.3f}s', flush=True)
                finally:
                    marker.unlink(missing_ok=True)
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.terminate()
                        process.wait(timeout=5)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--replay', type=Path)
    parser.add_argument('--benchmark', action='store_true')
    args = parser.parse_args()
    if args.replay:
        replay(args.replay, args.benchmark)
    else:
        unittest.main(argv=[sys.argv[0]])
