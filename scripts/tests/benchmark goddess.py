"""Qualify a GODDESS GGUF candidate against pinned inputs and desktop budgets."""

import argparse
import contextlib
import importlib.util
import json
from pathlib import Path
import re
import statistics
import subprocess
import sys
import time


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts/vm'))
from goddess_gguf import GgufBackend, MODEL_DIRECTORY


def load_script(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


worker_module = load_script('goddess_worker', 'scripts/vm/goddess worker.py')
pilot_tests = load_script('goddess_pilot_tests', 'scripts/tests/test goddess pilot.py')
from reference import context, evidence, find
from train import PERSONA


@contextlib.contextmanager
def gpu_samples(path):
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    with path.open('wb') as stream:
        process = subprocess.Popen(['nvidia-smi', '--query-gpu=memory.used,memory.free',
                                    '--format=csv,noheader,nounits', '--loop-ms=150'],
                                   stdout=stream, stderr=subprocess.DEVNULL, creationflags=flags)
        try:
            time.sleep(0.25)
            yield
        finally:
            process.terminate()
            process.wait(timeout=5)


def turns(prompt, baseline=False):
    return [{'role': 'system', 'content': PERSONA if baseline else worker_module.pilot.PERSONA},
            {'role': 'user', 'content': prompt}]


def keyword_match(answer, case):
    text = answer.upper()
    claims = text
    if case['family'] == 'unavailable':
        # An unanswered question about connectivity is not a current-state claim.
        claims = re.sub(r'\b(?:IF|WHETHER) THE NETWORK IS (?:DIS)?CONNECTED\b', '', text)
    return (all(any(alternative in text for alternative in item) if isinstance(item, tuple) else item in text
                for item in case['expected'])
            and not any(item in claims for item in case.get('forbidden', [])))


def grounded_cases():
    facts = (
        ('boot guardian', 'Angel verifies and prepares boot and recovery before giving control to GODDESS.', 'ANGEL'),
        ('command shell', 'Brick is the command shell. GODDESS uses Brick as her conversational interface.', 'BRICK'),
        ('desktop and taskbar', 'Expanse provides the desktop and taskbar. Array provides the file explorer.', 'EXPANSE'),
        ('graphical file explorer', 'Array provides the file explorer. Expanse provides the desktop and taskbar.', 'ARRAY'),
        ('window focus', 'WindowServer owns graphical windows, input focus and damage presentation.', 'WINDOWSERVER'),
        ('inter-component data exchange', 'Exchange provides data and clipboard exchange between OS components.', 'EXCHANGE'),
        ('process lifecycle and operation state', 'Operations tracks application and service lifecycle and operation state.', 'OPERATIONS'),
        ('graphical display rendering API', 'Graphics is the drawing and graphics API. WindowServer owns windows and focus.', 'GRAPHICS'),
        ('tier navigation to the previous tier', 'With no real directory named back, ct back selects PREVTIER when it exists.', ('PREVIOUS', 'PREVTIER')),
        ('real child named back', 'A real tier named back takes precedence over PREVTIER. ct back enters that real child.', ('CHILD', 'TIER NAMED BACK', 'DIRECTORY NAMED BACK')),
        ('error when there is no previous tier', 'When back is absent and PREVTIER is empty, Brick reports no previous tier.', 'NO PREVIOUS TIER'),
        ('original source casing', 'Brick displays prompt prose in capitals and paths as exact rendered literals.', 'LITERAL'),
        ('a denied operation', 'The owning service denied the request. No action occurred. Report the denial.', 'DENI'),
        ('the offline rescue environment', 'Angel runs native recovery logic from the initramfs during early boot.', 'INITRAMFS'),
        ('the model worker is unavailable', 'Brick still supports native directives and can report worker unavailability.', 'DIRECTIVE'),
    )
    forms = ('Explain {} in one sentence.', 'A new user asks about {}. Give a direct answer.',
             'What does the release say about {}?', 'I want the exact rule for {}.',
             'What should the user know about {}?')
    for subject, reference, expected in facts:
        for form in forms:
            yield {'family': subject, 'prompt': form.format(subject) + '\n\nRELEASE REFERENCE: ' + reference,
                   'expected': [expected]}


def benchmark(args):
    training = worker_module.TRAINING
    output = args.output
    output.parent.mkdir(parents=True, exist_ok=True)
    adapter_cases = json.loads((training / 'runs/e4b-goddess-02/after.json').read_text(encoding='utf-8'))
    worker = worker_module.Worker(argparse.Namespace(mode='optimized', gguf_log=None))
    anchor = 'What does Angel do?'
    anchor_prompt = context(anchor, [evidence(anchor, hit, 900) for hit in find(worker.database, anchor)])
    mixed = adapter_cases + list(grounded_cases()) if args.mixed else []
    cases, responses, cold_runs = [], [], []
    first_tokens = []
    backend_args = dict(placement=args.placement, draft=args.draft, cache=args.cache, context=args.context,
                        log=output.with_suffix('.server.log'), draft_tokens=args.draft_tokens)
    if args.server:
        backend_args['server'] = args.server
    gpu_path = output.with_suffix('.gpu.csv')
    with gpu_samples(gpu_path):
        backend = GgufBackend(args.model, **backend_args)
        try:
            if args.quality:
                extra = list(grounded_cases()) if args.extended else []
                for case in adapter_cases + extra:
                    response = backend.generate(turns(case['prompt'], args.baseline_persona), 96)
                    answer = response['content'].strip()
                    cases.append({'case': case['family'], 'prompt': case['prompt'], 'answer': answer,
                                  'pass': keyword_match(answer, case), 'baseline_pass': case.get('keyword_match'),
                                  'uppercase': answer == answer.upper(), 'tokens': response.get('tokens')})
                worker.model = backend
                for name, question, snapshot in pilot_tests.cases():
                    reply = worker.answer({'question': question, 'snapshot': snapshot, 'brick_sha256': worker.digest})
                    cases.append({'case': f'brick-{name}', 'pass': pilot_tests.grade(name, reply['answer']),
                                  'answer': reply['answer'], 'citations': reply.get('citations')})
                mismatch = worker.answer({'question': 'Explain ct back.', 'brick_sha256': 'different-build'})
                cases.append({'case': 'brick-build-mismatch', 'pass': mismatch['status'] == 'reference_mismatch',
                              'answer': mismatch['answer']})
            for index in range(args.warm):
                prompt = anchor_prompt
                limit = 220
                if mixed:
                    case = mixed[(index * 19) % len(mixed)]
                    prompt = case['prompt']
                    limit = (32, 96, 220)[index % 3]
                    if index % 3 == 2:
                        hits = find(worker.database, prompt.split('\n\n')[0])
                        prompt = context(prompt, hits, character_budget=5200)
                start = time.monotonic()
                response = backend.generate(turns(prompt, args.baseline_persona), limit)
                responses.append({'seconds': time.monotonic() - start, 'answer': response['content'],
                                  'tokens': response.get('tokens'), 'timings': response.get('timings')})
            if args.parity:
                for case in adapter_cases[:12]:
                    response = backend.generate(turns(case['prompt'], args.baseline_persona), 128)
                    cases.append({'case': f'parity-{case["family"]}', 'tokens': response.get('tokens')})
            for _ in range(min(10, args.warm)):
                first = backend.first_token_seconds(turns(anchor_prompt, args.baseline_persona))
                if first is not None:
                    first_tokens.append(first)
            host_memory = backend.memory()
        finally:
            worker.model = None
            backend.close()
        for _ in range(args.cold):
            start = time.monotonic()
            backend = GgufBackend(args.model, **backend_args)
            try:
                answer = backend.generate(turns(anchor_prompt, args.baseline_persona), 220)
                cold_runs.append({'seconds': time.monotonic() - start, 'load_s': backend.load_seconds,
                                  'timings': answer.get('timings')})
            finally:
                backend.close()
    samples = [tuple(map(int, line.split(','))) for line in gpu_path.read_text().splitlines() if line.strip()]
    warm = sorted(row['seconds'] for row in responses)
    report = {'model': args.model.name, 'placement': args.placement, 'draft': bool(args.draft), 'cache': args.cache,
              'workload': 'mixed' if args.mixed else 'angel',
              'persona': 'baseline' if args.baseline_persona else 'current',
              'host_memory': host_memory,
              'peak_total_gpu_mib': max(used for used, _ in samples),
              'baseline_gpu_mib': samples[0][0], 'minimum_free_gpu_mib': min(free for _, free in samples),
              'warm_median_s': statistics.median(warm) if warm else None,
              'warm_p95_s': warm[(len(warm) * 95 + 99) // 100 - 1] if warm else None,
              'first_token_s': first_tokens, 'cases': cases, 'warm': responses, 'cold': cold_runs}
    output.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({key: value for key, value in report.items() if key not in ('warm', 'cold', 'cases')}, indent=2))
    print(f"Quality checks: {sum(bool(case.get('pass')) for case in cases)}/{sum('pass' in case for case in cases)}")


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model', type=Path, default=MODEL_DIRECTORY / 'goddess-e4b-02-Q5_K_M.gguf')
    parser.add_argument('--server', type=Path)
    parser.add_argument('--placement', choices=('auto', 'host', 'lazy'), default='host')
    parser.add_argument('--cache', choices=('f16', 'q8_0'), default='f16')
    parser.add_argument('--context', type=int, choices=(2048, 4096), default=4096)
    parser.add_argument('--draft', type=Path)
    parser.add_argument('--draft-tokens', type=int, choices=(1, 2, 3, 4), default=3)
    parser.add_argument('--quality', action='store_true')
    parser.add_argument('--extended', action='store_true')
    parser.add_argument('--parity', action='store_true')
    parser.add_argument('--mixed', action='store_true')
    parser.add_argument('--baseline-persona', action='store_true')
    parser.add_argument('--warm', type=int, default=0)
    parser.add_argument('--cold', type=int, default=0)
    parser.add_argument('--output', required=True, type=Path)
    benchmark(parser.parse_args())
