"""One local worker per Brick process, served only over an inherited socket pair."""
import json
import os
from pathlib import Path
import runpy
import select
import socket
import sys
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def main():
    if len(sys.argv) != 2 or not sys.flags.isolated or os.geteuid() == 0:
        raise SystemExit('The private worker requires an isolated unprivileged interpreter.')
    with socket.socket(fileno=int(sys.argv[1])) as pipe:
        if pipe.family != socket.AF_UNIX or pipe.type != socket.SOCK_SEQPACKET:
            raise ValueError('Unexpected transport')
        sys.path.insert(0, str(HERE))
        # GgufBackend binds its default executable at import time.
        os.environ['T1OS_GODDESS_RUNTIME'] = str(ROOT / 'runtime/llama-server')
        import goddess_gguf as backend
        model = ROOT / 'models/model.gguf'
        adapter = ROOT / 'models/adapter.gguf'
        backend.model_files = lambda: (model, adapter if adapter.exists() else None, None)
        module = runpy.run_path(str(HERE / 'goddess worker.py'))
        pilot = module['pilot']
        worker = module['Worker'](SimpleNamespace(packaged=True, mode='optimized', idle_seconds=90, gguf_log=None))
        run = os.urandom(16).hex()
        try:
            pipe.send(json.dumps(dict(run=run, version=pilot.VERSION, brick_sha256=worker.digest,
                                      language_digest=worker.language.digest)).encode())
            while True:
                if not select.select([pipe], [], [], 1)[0]:
                    worker.service_idle()
                    continue
                raw = pipe.recv(pilot.REQUEST_LIMIT + 1)
                if not raw or len(raw) > pilot.REQUEST_LIMIT:
                    return
                request = json.loads(raw)
                identity = request.get('id')
                if request.get('version') != pilot.VERSION or not pilot.IDENTIFIER.fullmatch(identity):
                    return
                module['validate'](request, run, identity)
                if request.get('brick_sha256') != worker.digest or request.get('language_digest') != worker.language.digest:
                    return
                try:
                    reply = worker.answer(request, cancelled=lambda: bool(select.select([pipe], [], [], 0)[0]))
                except backend.InferenceCancelled:
                    return
                except (OSError, ValueError, RuntimeError, TypeError):
                    worker.unload()
                    reply = dict(status='error', answer='I COULD NOT COMPLETE THIS REQUEST.')
                result = json.dumps(dict(reply, id=identity, run=run, version=pilot.VERSION), ensure_ascii=False).encode()
                if len(result) > pilot.REPLY_LIMIT:
                    return
                pipe.send(result)
        finally:
            worker.unload()


if __name__ == '__main__':
    main()
