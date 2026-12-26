"""Stage an offline Linux candidate. Only a system installation can activate the package."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'development/GODDESS/training'))
from reference import build, overlay_sha256
from train import DIRECTIVES, language

PUBLIC = (DIRECTIVES, 'source/build software/GODDESS/pilot.py', 'source/build software/GODDESS/calculation.py',
          'source/build software/expanse/expanse.py', 'source/build software/array/array.py',
          'source/build software/windows/windowserver.py', 'source/entry/init/ANGEL.md',
          'source/entry/roothealth/README.md', 'source/python/README.md')
WORKER = ('scripts/brick/catalogue.py', 'development/GODDESS/training/reference.py',
          'development/GODDESS/training/train.py', 'scripts/vm/goddess worker.py',
          'scripts/vm/goddess_gguf.py', 'scripts/vm/goddess_brick.py', 'scripts/vm/goddess_writing.py',
          'scripts/vm/goddess_reference_answers.py', 'scripts/vm/goddess_knowledge.py', 'scripts/vm/goddess_channel.py',
          'source/build software/GODDESS/native.py')


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def stage(out, runtime, model, adapter=None, cuda=None):
    out.mkdir(parents=True, exist_ok=False)
    def put(path, name):
        dst = out / name
        dst.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(path, dst)
        dst.chmod(0o755 if name.startswith('runtime/') else 0o644)
    for name in PUBLIC + WORKER:
        if (ROOT / name).is_file():
            put(ROOT / name, name)
        elif name in WORKER or name.endswith('.py'):
            raise FileNotFoundError(name)
    put(runtime / 'llama-server', 'runtime/llama-server')
    for library in sorted(runtime.glob('*.so*')):
        if library.name.startswith(('libllama.so', 'libllama-common.', 'libllama-server-impl.', 'libggml', 'libmtmd.')):
            put(library, 'runtime/' + library.name)
    if cuda:
        for library in ('cuda_runtime/lib/libcudart.so.12', 'cublas/lib/libcublas.so.12', 'cublas/lib/libcublasLt.so.12'):
            put(cuda / library, 'runtime/' + Path(library).name)
    put(model, 'models/model.gguf')
    if adapter:
        put(adapter, 'models/adapter.gguf')
    overlays = {name: (out / name).read_bytes() for name in PUBLIC if (out / name).is_file()}
    release = overlay_sha256(overlays)
    build(out / 'reference.sqlite', release, overlays=overlays, packaged=True)
    files = {p.relative_to(out).as_posix(): sha(p) for p in sorted(out.rglob('*')) if p.is_file()}
    manifest = out / 'manifest.json'
    manifest.write_text(json.dumps(dict(format=1, revision=release, language=language().digest,
                                        reference_sha256=release, files=files), sort_keys=True), encoding='utf8')
    print('Candidate manifest SHA-256', sha(manifest), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('out', type=Path)
    parser.add_argument('--runtime', required=True, type=Path)
    parser.add_argument('--model', required=True, type=Path)
    parser.add_argument('--adapter', type=Path)
    parser.add_argument('--cuda', type=Path, help='Optional local CUDA runtime directory for offline testing')
    stage(**vars(parser.parse_args()))
