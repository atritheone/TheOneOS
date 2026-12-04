"""Run the local GODDESS test worker over a disposable VM exchange folder."""

import argparse
import ast
import atexit
import gc
import hashlib
import json
import os
from pathlib import Path
import queue
import sqlite3
import re
import sys
import threading
import time


ROOT = Path(__file__).resolve().parents[2]
TRAINING = ROOT / 'development' / 'GODDESS' / 'training'
sys.path.insert(0, str(ROOT / 'source' / 'build software'))
sys.path.insert(0, str(TRAINING))
from GODDESS import pilot

def validate(request, run, identity):
    if request.get('run') != run or request.get('id') != identity:
        raise ValueError('Request identity mismatch')
    question = request.get('question')
    if not isinstance(question, str) or not 0 < len(question) <= 2000:
        raise ValueError('Invalid question')
    snapshot = request.get('snapshot')
    if snapshot is not None:
        if not isinstance(snapshot, dict) or snapshot.get('outcome') not in pilot.TIER_OUTCOMES:
            raise ValueError('Invalid tier snapshot')
        for key in ('current', 'candidate'):
            value = snapshot.get(key)
            if value is not None and (not isinstance(value, str) or len(value) > 2048):
                raise ValueError('Invalid tier location')


class Worker:
    def __init__(self, args):
        self.args = args
        self.model = None
        self.last_use = time.monotonic()
        self.last_pressure_check = 0.0
        self.digest = None
        if args.mode != 'stub':
            from reference import build, git
            from train import DIRECTIVES

            brick = ROOT / DIRECTIVES
            self.brick_path = DIRECTIVES
            self.digest = hashlib.sha256(brick.read_bytes()).hexdigest()
            source = brick.read_text(encoding='utf-8-sig')
            self.tier_references = {
                node.name: {'path': DIRECTIVES, 'first': node.lineno, 'last': node.end_lineno,
                            'text': ast.get_source_segment(source, node), 'kind': 'directive handler'}
                for node in ast.parse(source).body
                if isinstance(node, ast.FunctionDef) and node.name in ('tier', 'backtier')
            }
            revision = git('rev-parse', 'HEAD').decode().strip()
            self.database = TRAINING / f'vm-reference-{revision[:12]}-{self.digest[:12]}.sqlite'
            if not self.database.exists():
                build(self.database, revision, brick_overlay=brick)
            with sqlite3.connect(self.database.as_uri() + '?mode=ro', uri=True) as connection:
                if connection.execute('SELECT revision, brick_sha256 FROM manifest').fetchone() != (revision, self.digest):
                    raise RuntimeError('VM reference identity mismatch')

    def unload(self):
        if self.model is None:
            return
        if self.args.mode == 'optimized':
            self.model.close()
            self.model = None
            return
        import torch

        self.model = None
        gc.collect()
        torch.cuda.empty_cache()
        print(f'IDLE GPU ALLOCATED {torch.cuda.memory_allocated()}', flush=True)

    def service_idle(self):
        now = time.monotonic()
        if now - self.last_use >= self.args.idle_seconds:
            self.unload()
        if self.model is not None and self.args.mode == 'optimized' and now - self.last_pressure_check >= 5:
            from goddess_gguf import GPU_RESERVE_MIB, free_vram_mib

            self.last_pressure_check = now
            free = free_vram_mib()
            if free is not None and free < GPU_RESERVE_MIB:
                self.unload()
                print('GODDESS GPU RESERVE REACHED. RELEASED INFERENCE MEMORY.', flush=True)

    def answer(self, request):
        snapshot = request.get('snapshot')
        question = request['question']
        normalized_question = question.strip().lower().rstrip('?')
        identity = pilot.IDENTITY_REPLIES.get(normalized_question)
        if identity is not None:
            return {'status': 'ok', 'answer': identity, 'metrics': {'backend': 'character'}}
        asks_about_back = bool(re.search(r'\b(?:ct|change tier)\s+back\b', question, re.I))
        tier_view = 'preview' if asks_about_back else 'current'
        summary = ''
        if snapshot is not None:
            summary = pilot.tier_reply(snapshot, asks_about_back)
        if self.args.mode == 'stub':
            return {'status': 'ok', 'answer': summary or "I'M HERE AND I CAN HEAR YOU THROUGH BRICK.",
                    'tier_view': tier_view if summary else None}
        if request.get('brick_sha256') != self.digest:
            return {'status': 'reference_mismatch',
                    'answer': "I CAN'T CHECK MY REFERENCE AGAINST THIS VERSION OF BRICK."}

        from reference import context, evidence, find
        start = time.monotonic()
        query = pilot.reference_query(question)
        if snapshot is not None and not asks_about_back:
            hits = [self.tier_references['tier']]
        else:
            hits = [evidence(query, hit, 900) for hit in find(self.database, query)]
            if asks_about_back:
                hits = [self.tier_references['backtier'], *hits[:2]]
        citations = [f"{hit['path']}:{hit['first']}-{hit['last']}" for hit in hits]
        if self.args.mode == 'optimized' and summary and normalized_question in {
            'what tier am i in', 'what tier am i in, and what would ct back do here',
        }:
            return {'status': 'ok', 'answer': summary, 'tier_view': tier_view, 'citations': citations,
                    'metrics': {'backend': 'brick_snapshot', 'answer_s': round(time.monotonic() - start, 3)}}
        prompt = context(question, hits) if query else question
        if snapshot is not None:
            prompt += ('\n\nBRICK VERIFIED SUMMARY (paths are shown separately). '
                       'Repeat only the summary verbatim.\n' + summary)
        elif asks_about_back:
            prompt += ('\n\nExplain only the supplied ct back behavior. Start by stating what happens '
                       'when a real tier named BACK exists. Then state what happens when that tier is absent '
                       'and a previous tier exists, and give the exact error when neither exists.')
        max_tokens = 80 if snapshot is not None else 220
        persona = pilot.persona_for(question)
        if self.args.mode == 'optimized' and self.model is not None and self.model.process.poll() is not None:
            self.unload()
        cold = self.model is None
        if self.args.mode == 'optimized':
            from goddess_gguf import GgufBackend, GPU_START_MIB, MODEL_DIRECTORY, free_vram_mib
            if cold:
                free = free_vram_mib()
                if free is not None and free < GPU_START_MIB:
                    return {'status': 'resource_pressure',
                            'answer': "I NEED MORE FREE MEMORY ON THE DESKTOP GPU TO ANSWER THAT."}
                default_model = MODEL_DIRECTORY / 'goddess-e4b-02-Q5_K_M.gguf'
                model_path = Path(os.environ.get('T1OS_GODDESS_GGUF', default_model))
                draft = MODEL_DIRECTORY / 'mtp-gemma-4-E4B-it-Q8_0.gguf'
                if model_path != default_model or os.environ.get('T1OS_GODDESS_DISABLE_MTP') == '1' or not draft.is_file():
                    draft = None
                self.model = GgufBackend(model_path, draft=draft, draft_tokens=1, log=self.args.gguf_log)
                self.last_pressure_check = time.monotonic()
            ready = time.monotonic()
            response = self.model.generate([{'role': 'system', 'content': persona},
                                            {'role': 'user', 'content': prompt}], max_tokens)
            answer = response['content'].strip()
            extra_metrics = {'backend': 'llama.cpp', 'generation': response.get('timings', {})}
        else:
            from train import BASE_REVISION, generate_answer, load_model
            import torch

            if cold:
                from peft import PeftModel

                base = Path.home() / '.local/share/goddess-training/base' / BASE_REVISION
                tokenizer, model = load_model(base)
                if self.args.mode == 'model':
                    model = PeftModel.from_pretrained(model, TRAINING / 'runs/e4b-goddess-02/adapter', local_files_only=True)
                self.model = tokenizer, model
            ready = time.monotonic()
            answer = generate_answer(*self.model, prompt, max_tokens=max_tokens, persona=persona)
            rss = next(int(line.split()[1]) for line in Path('/proc/self/status').read_text().splitlines()
                       if line.startswith('VmHWM:'))
            extra_metrics = {'peak_cuda_bytes': torch.cuda.max_memory_allocated(), 'peak_rss_kib': rss}
        fallback = bool(summary and answer.upper() != summary)
        if fallback:
            answer = summary
        self.last_use = time.monotonic()
        return {'status': 'ok', 'answer': answer, 'tier_view': tier_view if summary else None, 'citations': citations,
                'metrics': {'cold': cold, 'load_s': round(ready - start, 3),
                       'answer_s': round(self.last_use - ready, 3),
                       'snapshot_fallback': fallback, **extra_metrics}}


def interactive(worker):
    lines = queue.Queue()

    def read_input():
        try:
            for line in sys.stdin:
                lines.put(line.strip())
                if line.strip().lower() == '/exit':
                    break
        finally:
            lines.put(None)

    threading.Thread(target=read_input, daemon=True).start()
    print("GODDESS> I'M HERE. ASK ME A QUESTION, OR TYPE /EXIT TO LEAVE.", flush=True)
    while True:
        try:
            question = lines.get(timeout=1)
        except queue.Empty:
            worker.service_idle()
            continue
        if question is None or question.lower() == '/exit':
            return
        if question:
            request = {'question': question, 'brick_sha256': worker.digest}
            try:
                reply = worker.answer(request)
            except (OSError, ValueError, RuntimeError) as error:
                print("GODDESS> I COULDN'T ANSWER THAT JUST NOW. YOU CAN ASK ME AGAIN.", flush=True)
                print(str(error), file=sys.stderr, flush=True)
                continue
            print('GODDESS> ' + pilot.plain_text(reply['answer']).upper(), flush=True)
            for citation in reply.get('citations', []):
                print('  ' + citation, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path, nargs='?')
    parser.add_argument('--mode', choices=('stub', 'stock', 'model', 'optimized'), default='model')
    parser.add_argument('--gguf-log', type=Path)
    parser.add_argument('--idle-seconds', type=float, default=90)
    args = parser.parse_args()
    if args.directory is None:
        worker = Worker(args)
        atexit.register(worker.unload)
        try:
            interactive(worker)
        except KeyboardInterrupt:
            pass
        return
    marker = args.directory / 'pilot.json'
    run = pilot.read_message(marker, 1024)['run']
    if not isinstance(run, str) or not pilot.IDENTIFIER.fullmatch(run):
        raise ValueError('Invalid pilot session')
    worker = Worker(args)
    atexit.register(worker.unload)
    completed = set()
    print(f'GODDESS WORKER READY ({args.mode})', flush=True)
    while marker.is_file():
        for path in sorted(args.directory.glob('request-*.json')):
            identity = path.stem.removeprefix('request-')
            if not pilot.IDENTIFIER.fullmatch(identity):
                continue
            reply_path = args.directory / f'reply-{identity}.json'
            if identity in completed or reply_path.exists():
                continue
            try:
                request = pilot.read_message(path, pilot.REQUEST_LIMIT)
                validate(request, run, identity)
                reply = worker.answer(request)
            except FileNotFoundError:
                continue
            except (OSError, ValueError, TypeError, RuntimeError) as error:
                print(f'REQUEST FAILED ({type(error).__name__})', flush=True)
                reply = {'status': 'error', 'answer': "I COULDN'T FINISH THAT REQUEST. YOU CAN ASK ME AGAIN."}
            if path.exists() and marker.exists():
                pilot.publish(reply_path, dict(reply, version=pilot.VERSION, run=run, id=identity), pilot.REPLY_LIMIT)
                completed.add(identity)
                print(json.dumps({'id': identity, 'status': reply['status'], **reply.get('metrics', {})}), flush=True)
        worker.service_idle()
        time.sleep(0.05)


if __name__ == '__main__':
    os.environ.setdefault('HF_HUB_OFFLINE', '1')
    main()
