"""Local llama.cpp inference for the GODDESS pilot."""

from pathlib import Path
import ctypes
from ctypes import wintypes
import json
import os
import socket
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
import uuid


ROOT = Path(__file__).resolve().parents[2]
RUNTIME = Path(os.environ.get('T1OS_GODDESS_RUNTIME', ROOT / 'development/GODDESS/Gemma 4 E4B/runtime/llama-server.exe'))
MODEL_DIRECTORY = Path(os.environ.get('T1OS_GODDESS_MODEL_DIRECTORY',
                                      Path(os.environ.get('LOCALAPPDATA', Path.home())) / 'T1OS/GODDESS/models'))
GPU_RESERVE_MIB = 2048
GPU_START_MIB = GPU_RESERVE_MIB + 4096


def free_vram_mib():
    try:
        values = subprocess.check_output(
            ['nvidia-smi', '--query-gpu=memory.free', '--format=csv,noheader,nounits'],
            timeout=2, stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        ).splitlines()
        return int(values[0]) if len(values) == 1 else None
    except (ValueError, OSError, subprocess.SubprocessError):
        return None


class ProcessMemoryCounters(ctypes.Structure):
    _fields_ = [('size', wintypes.DWORD), ('page_faults', wintypes.DWORD)] + [
        (name, ctypes.c_size_t) for name in ('peak_working', 'working', 'peak_paged_pool', 'paged_pool',
                                           'peak_nonpaged_pool', 'nonpaged_pool', 'pagefile',
                                           'peak_pagefile', 'private_commit')
    ]


class GgufBackend:
    def __init__(self, model, placement='host', draft=None, cache='f16', context=4096, log=None,
                 server=RUNTIME, draft_tokens=3):
        self.start = time.monotonic()
        self.process = None
        self.log = open(log, 'ab') if log else tempfile.TemporaryFile()
        self.key = uuid.uuid4().hex
        with socket.socket() as port_probe:
            port_probe.bind(('127.0.0.1', 0))
            port = port_probe.getsockname()[1]
        self.url = f'http://127.0.0.1:{port}'
        command = [server, '--model', model, '--host', '127.0.0.1', '--port', str(port),
                   '--api-key', self.key, '--no-mmproj', '--parallel', '1', '--ctx-size', str(context),
                   '--flash-attn', 'on', '--cache-type-k', cache, '--cache-type-v', cache,
                   '--gpu-layers', 'all', '--fit', 'off', '--cache-ram', '0', '--jinja',
                   '--offline', '--no-agent']
        if placement == 'host':
            command += ['--load-mode', 'mmap', '--lazy-mode', 'off',
                        '--override-tensor', r'per_layer_token_embd\.weight=CPU']
        elif placement == 'lazy':
            command += ['--load-mode', 'mmap', '--lazy-mode', 'on']
        elif placement != 'auto':
            raise ValueError(f'Unknown GGUF placement {placement}')
        if draft:
            command += ['--spec-type', 'draft-mtp', '--spec-draft-model', draft, '--spec-draft-n-max', str(draft_tokens)]
        try:
            self.process = subprocess.Popen(command, stdout=self.log, stderr=subprocess.STDOUT,
                                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            while time.monotonic() - self.start < 50:
                if self.process.poll() is not None:
                    raise RuntimeError(f'llama-server exited with {self.process.returncode}')
                try:
                    if self.request('/health', timeout=1).get('status') == 'ok':
                        self.load_seconds = time.monotonic() - self.start
                        break
                except (urllib.error.URLError, TimeoutError):
                    pass
                time.sleep(0.05)
            else:
                raise RuntimeError('llama-server readiness timed out')
        except BaseException:
            self.close()
            raise

    def close(self):
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=5)
        self.log.close()

    def memory(self):
        if self.process is None:
            return {}
        if os.name != 'nt':
            status = Path(f'/proc/{self.process.pid}/status').read_text()
            maps = Path(f'/proc/{self.process.pid}/smaps_rollup').read_text()
            return {line.split(':')[0] + '_kib': int(line.split()[1]) for line in (status + maps).splitlines()
                    if line.split(':')[0] in ('VmHWM', 'RssAnon', 'RssFile', 'Pss')}
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = kernel.OpenProcess(0x0410, False, self.process.pid)
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            counters = ProcessMemoryCounters()
            counters.size = ctypes.sizeof(counters)
            query = kernel.K32GetProcessMemoryInfo
            query.argtypes = (wintypes.HANDLE, ctypes.POINTER(ProcessMemoryCounters), wintypes.DWORD)
            query.restype = wintypes.BOOL
            if not query(handle, ctypes.byref(counters), counters.size):
                raise ctypes.WinError(ctypes.get_last_error())
            return {'private_commit_bytes': counters.private_commit,
                    'peak_commit_bytes': counters.peak_pagefile,
                    'peak_working_set_bytes': counters.peak_working, 'page_faults': counters.page_faults}
        finally:
            kernel.CloseHandle(handle)

    def request(self, path, payload=None, timeout=50):
        headers = {'Authorization': f'Bearer {self.key}', 'Content-Type': 'application/json'}
        data = json.dumps(payload).encode('utf-8') if payload is not None else None
        req = urllib.request.Request(self.url + path, data, headers)
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return json.load(response)

    def generate(self, turns, max_tokens, cache_prompt=False, *, thinking=False):
        if thinking:
            response = self.request('/chat/completions', {
                'messages': turns, 'chat_template_kwargs': {'enable_thinking': True},
                'reasoning_format': 'deepseek', 'reasoning_budget': 192,
                'temperature': 0, 'seed': 42, 'max_tokens': max_tokens,
                'cache_prompt': cache_prompt,
            })
            choice = response['choices'][0]
            return {'content': choice['message'].get('content') or '',
                    'timings': response.get('timings', {}), 'stop_type': choice.get('finish_reason')}
        return self.complete(self.format_turns(turns), max_tokens, cache_prompt)

    def format_turns(self, turns):
        return self.request('/apply-template', {
            'messages': turns, 'chat_template_kwargs': {'enable_thinking': False},
        })['prompt']

    def first_token_seconds(self, turns, count=32):
        start = time.monotonic()
        payload = {'prompt': self.format_turns(turns), 'n_predict': count, 'temperature': 0,
                   'seed': 42, 'cache_prompt': False, 'stream': True}
        request = urllib.request.Request(self.url + '/completion', json.dumps(payload).encode(),
                                        {'Authorization': f'Bearer {self.key}', 'Content-Type': 'application/json'})
        first = None
        with urllib.request.urlopen(request, timeout=50) as response:
            for line in response:
                if line.startswith(b'data: {') and first is None and json.loads(line[6:]).get('content'):
                    first = time.monotonic() - start
        return first

    def complete(self, prompt, max_tokens, cache_prompt=False):
        response = self.request('/completion', {'prompt': prompt, 'n_predict': max_tokens,
                                'temperature': 0, 'seed': 42, 'cache_prompt': cache_prompt,
                                'return_tokens': True})
        if response.get('truncated'):
            raise ValueError('The prompt exceeded the configured model context.')
        return response
