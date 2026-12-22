"""Literal offline tokenisation shared by the input and output measurements."""

import hashlib
import json
import subprocess
import tempfile
from pathlib import Path

from trials import EVIDENCE

DATA = EVIDENCE / "v2"
TOKENS = DATA / "tokens.json"


def compact(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def fingerprint(data):
    return hashlib.sha256(compact(data).encode("utf8")).hexdigest()


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def invoke(executable, model, text, *, single=False):
    # Give llama-tokenize an exact binary file. Never pass command examples
    # as arguments to a command interpreter. No model inference is needed.
    with tempfile.TemporaryDirectory() as folder:
        prompt = Path(folder) / "input.txt"
        prompt.write_bytes(text.encode("utf8"))
        args = [
            executable,
            "--model",
            model,
            "--offline",
            "--ids",
            "--no-bos",
            "--no-escape",
            "-bf",
            prompt,
        ]
        if single:
            args.append("--no-parse-special")
        done = subprocess.run(
            args,
            check=True,
            capture_output=True,
            timeout=90,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        ids = json.loads(done.stdout)
        if not ids or not all(type(i) is int and i >= 0 for i in ids):
            raise ValueError("Bad tokenizer response")
        return ids
