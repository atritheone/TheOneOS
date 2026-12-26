"""Private transport for an optional, release-pinned Linux worker."""
import hashlib
import json
import os
from pathlib import Path
import re
import select
import signal
import socket
import stat
import subprocess
import sys
import threading
import time

from GODDESS import pilot

ROOT = Path('/the one/software/goddess')
PIN = Path('/the one/settings/goddess/active.sha256')
HEX = re.compile('[a-f0-9]{64}')


def protected(path):
    for p in (path, *path.parents):
        info = p.lstat()
        if info.st_uid or info.st_mode & 0o022 or stat.S_ISLNK(info.st_mode):
            raise PermissionError('Untrusted release path')


def active():
    """Only the OS installation owns the pin. No user or environment override."""
    if sys.platform != 'linux' or os.geteuid() == 0:
        return None
    try:
        protected(PIN)
        info = PIN.stat()
        if not stat.S_ISREG(info.st_mode) or info.st_size > 66:
            return None
        digest = PIN.read_text('ascii').strip()
        return digest if HEX.fullmatch(digest) else None
    except (OSError, ValueError):
        return None


def verify(folder, digest, *, installed=True):
    manifest = folder / 'manifest.json'
    if installed:
        protected(manifest)
    raw = manifest.read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError('Wrong package manifest')
    package = json.loads(raw)
    entries = package['files']
    if package.get('format') != 1 or not isinstance(entries, dict):
        raise ValueError('Invalid package format')
    actual = set()
    for item in folder.rglob('*'):
        if installed:
            protected(item)
        if item.is_symlink():
            raise ValueError('Unexpected symlink')
        if item.is_dir() or item == manifest:
            continue
        name = item.relative_to(folder).as_posix()
        if not item.is_file() or name not in entries:
            raise ValueError('Unexpected package file')
        with item.open('rb') as stream:
            if hashlib.file_digest(stream, 'sha256').hexdigest() != entries[name]:
                raise ValueError('Damaged package file')
        actual.add(name)
    if actual != set(entries):
        raise ValueError('Missing package file')


class Channel:
    def __init__(self):
        self.process = self.pipe = self.run = self.pin = None
        self.lock = threading.Lock()

    def live(self):
        process = self.process
        return bool(self.run and process and process.poll() is None and self.pin == active())

    def close(self):
        if self.pipe is not None:
            self.pipe.close()
            self.pipe = None
        process, self.process = self.process, None
        self.run = self.pin = None
        if process is not None:
            try:
                process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait(timeout=2)

    def receive(self, wait, cancelled):
        end = time.monotonic() + wait
        while not cancelled.is_set() and time.monotonic() < end:
            if select.select([self.pipe], [], [], .05)[0]:
                packet = self.pipe.recv(pilot.REPLY_LIMIT + 1)
                if not packet or len(packet) > pilot.REPLY_LIMIT:
                    raise ValueError('Missing or oversized worker response')
                value = json.loads(packet)
                if not isinstance(value, dict) or value.get('version') != pilot.VERSION:
                    raise ValueError('Unexpected response')
                return value
        raise TimeoutError('Cancelled or expired request')

    def start(self, cancelled):
        if self.live():
            return self.run
        self.close()
        pin = active()
        if not pin:
            raise PermissionError('Worker disabled')
        folder = ROOT / pin
        verify(folder, pin)
        if cancelled.is_set() or active() != pin:
            raise PermissionError('Package changed before launch')
        self.pin = pin
        self.launch(folder, cancelled)
        return self.run

    def launch(self, folder, cancelled):
        self.pipe, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        with child:
            self.process = subprocess.Popen(
                [sys.executable, '-I', '-B', str(folder / 'scripts/vm/goddess_channel.py'), str(child.fileno())],
                cwd=folder, pass_fds=(child.fileno(),), start_new_session=True, stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                env=dict(PATH='/usr/bin:/bin', LANG='C.UTF-8', LD_LIBRARY_PATH=str(folder / 'runtime')))
        ready = self.receive(30, cancelled)
        self.run = ready.get('run')
        if not isinstance(self.run, str) or not pilot.IDENTIFIER.fullmatch(self.run):
            raise ValueError('Invalid run identity')
        self.source, self.language = ready['brick_sha256'], ready['language_digest']

    def exchange(self, request, cancelled):
        if (request['run'], request['brick_sha256'], request['language_digest']) != (self.run, self.source, self.language):
            raise ValueError('Worker identity mismatch')
        packet = json.dumps(request, ensure_ascii=False).encode()
        if len(packet) > pilot.REQUEST_LIMIT or cancelled.is_set():
            raise ValueError('Invalid or expired request')
        self.pipe.send(packet)
        reply = self.receive(pilot.reply_timeout(request['question']), cancelled)
        if reply.get('run') != self.run or reply.get('id') != request['id']:
            raise ValueError('Stale worker reply')
        return reply
