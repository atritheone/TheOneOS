"""Local llama.cpp inference for the GODDESS pilot."""

from pathlib import Path
import ctypes
from ctypes import wintypes
import json
import os
import re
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
REASONING_TOKENS = 192


def model_files():
    aggressive = MODEL_DIRECTORY / 'Gemma-4-E4B-Aggressive-Q5_K_M.gguf'
    merged = MODEL_DIRECTORY / 'goddess-e4b-02-Q5_K_M.gguf'
    configured = os.environ.get('T1OS_GODDESS_GGUF')
    if configured:
        model = Path(configured)
    else:
        model = merged if merged.is_file() and not aggressive.is_file() else aggressive
    lora = None
    if model.name.casefold() == aggressive.name.casefold():
        lora = MODEL_DIRECTORY / 'goddess-e4b-02-lora-f32.gguf'
    draft = MODEL_DIRECTORY / 'mtp-gemma-4-E4B-it-Q8_0.gguf'
    if model != merged or os.environ.get('T1OS_GODDESS_DISABLE_MTP') == '1' or not draft.is_file():
        draft = None
    return model, lora, draft


class InferenceCancelled(Exception):
    """Brick withdrew the request before inference completed."""


class InferenceThermalLimit(Exception):
    """An instrumented test exceeded its GPU limit or lost telemetry."""


class TestGpuGuard:
    def __init__(self, core_limit, power_limit, log):
        self.core_limit = core_limit
        self.power_limit = power_limit
        self.log = log
        self.next_sample = 0.0
        self.cool_until = 0.0
        self.core = None

    def check(self, *, force=False):
        if not force and time.monotonic() < self.next_sample:
            return
        self.next_sample = time.monotonic() + .5
        try:
            line = subprocess.check_output(
                ['nvidia-smi', '--query-gpu=temperature.gpu,power.draw,power.limit', '--format=csv,noheader,nounits'],
                encoding='utf-8', timeout=2, stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            ).strip()
            core, draw, limit = map(float, line.split(','))
            if not 0 < core < 120 or not 0 < limit or not 0 <= draw:
                raise ValueError('Out-of-range GPU sample')
            with self.log.open('a', encoding='utf-8') as stream:
                stream.write(json.dumps({'unix_s': time.time(), 'core_c': core, 'draw_w': draw, 'limit_w': limit}) + '\n')
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            raise InferenceThermalLimit('GPU telemetry is unavailable') from error
        self.core = core
        if core >= self.core_limit:
            raise InferenceThermalLimit(f'GPU core reached {core:.0f} °C')
        if limit > self.power_limit:
            raise InferenceThermalLimit(f'GPU power limit rose to {limit:.0f} W')

    def prepare(self, cancelled, *, cool_core=60):
        deadline = time.monotonic() + 15
        while True:
            if cancelled is not None and cancelled():
                raise InferenceCancelled
            self.check()
            if time.monotonic() >= self.cool_until and self.core <= min(cool_core, self.core_limit - 8):
                return
            if time.monotonic() >= deadline:
                raise InferenceThermalLimit('GPU core did not cool between test requests')
            time.sleep(.25)

    def generate(self, backend, turns, budget, *, thinking, cancelled):
        self.prepare(cancelled, cool_core=54 if thinking or budget >= 480 else 60)

        def check_cancelled():
            self.check()
            return cancelled is not None and cancelled()

        try:
            result = self.paced_completion(backend, turns, budget, check_cancelled, thinking=thinking)
            self.check(force=True)
            return result
        finally:
            self.cool_until = time.monotonic() + 3

    def paced_completion(self, backend, turns, budget, cancelled, *, thinking=False):
        start_channel = end_channel = None
        if thinking:
            prompt = backend.format_turns(turns, thinking=True)
            if '<|think|>' not in prompt:
                return backend.generate(turns, budget, thinking=True, cancelled=cancelled)
            start_channel = backend.channel_token('<|channel>')
            end_channel = backend.channel_token('<channel|>')
        else:
            prompt = backend.format_turns(turns)
        tokens = []
        pieces = []
        timings = {}
        thought_start = None
        visible = []
        chunk_size = 16 if thinking or budget >= 480 else 32
        while len(tokens) < budget:
            limit = min(chunk_size, budget - len(tokens))
            if thought_start is not None:
                limit = min(limit, REASONING_TOKENS - (len(tokens) - thought_start))
                if not limit:
                    tokens.append(end_channel)
                    thought_start = None
                    continue
            chunk = backend.complete([prompt, *tokens], limit, cache_prompt=True, cancelled=cancelled)
            self.check(force=True)
            if thinking:
                for index, token in enumerate(chunk['tokens'], len(tokens) + 1):
                    if token == start_channel:
                        thought_start = index
                    elif token == end_channel:
                        thought_start = None
                    elif thought_start is None:
                        visible.append(token)
            else:
                pieces.append(chunk['content'])
            tokens.extend(chunk['tokens'])
            for key in ('predicted_n', 'predicted_ms', 'prompt_n', 'prompt_ms', 'draft_n', 'draft_n_accepted'):
                timings[key] = timings.get(key, 0) + chunk.get('timings', {}).get(key, 0)
            stopped = chunk.get('stop_type')
            if stopped != 'limit':
                break
            if not chunk['tokens']:
                raise RuntimeError('llama.cpp returned an empty continuation chunk')
            if len(tokens) < budget:
                self.cool_until = time.monotonic() + .9
                self.prepare(cancelled, cool_core=54 if chunk_size == 16 else 60)
        content = backend.visible_text(visible) if thinking else ''.join(pieces)
        return {'content': content, 'timings': timings, 'stop_type': stopped, 'gpu_paced': True}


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
                 server=RUNTIME, draft_tokens=3, lora=None):
        if lora is not None and not Path(lora).is_file():
            raise FileNotFoundError(f'GODDESS LoRA adapter is missing: {lora}')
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
        if lora:
            command += ['--lora', lora]
        if draft:
            command += ['--spec-type', 'draft-mtp', '--spec-draft-model', draft, '--spec-draft-n-max', str(draft_tokens)]
        try:
            if os.name == 'posix' and hasattr(os, 'memfd_create'):
                # Keep the bearer secret out of the Linux process listing.
                with os.fdopen(os.memfd_create('inference'), 'wb') as key_file:
                    key_file.write((self.key + '\n').encode('ascii'))
                    key_file.seek(0)
                    pos = command.index('--api-key')
                    command[pos:pos+2] = ['--api-key-file', f'/proc/self/fd/{key_file.fileno()}']
                    self.process = subprocess.Popen(command, stdout=self.log, stderr=subprocess.STDOUT,
                                                    pass_fds=(key_file.fileno(),))
            else:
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

    def connection(self, path, payload=None, timeout=50):
        headers = {'Authorization': f'Bearer {self.key}', 'Content-Type': 'application/json'}
        data = json.dumps(payload).encode('utf-8') if payload is not None else None
        req = urllib.request.Request(self.url + path, data, headers)
        return urllib.request.urlopen(req, timeout=timeout)

    def request(self, path, payload=None, timeout=50):
        with self.connection(path, payload, timeout) as response:
            return json.load(response)

    def request_stream(self, path, payload, cancelled, *, chat=False):
        if cancelled():
            raise InferenceCancelled
        text = []
        tokens = []
        timings = {}
        stop = None
        check_at = time.monotonic()
        with self.connection(path, dict(payload, stream=True)) as response:
            for line in response:
                now = time.monotonic()
                if now >= check_at:
                    if cancelled():
                        raise InferenceCancelled
                    check_at = now + .04
                if not line.startswith(b'data:'):
                    continue
                value = line[5:].strip()
                if value == b'[DONE]':
                    break
                message = json.loads(value)
                if message.get('error'):
                    raise RuntimeError('llama.cpp reported a streaming inference error')
                if message.get('truncated'):
                    raise ValueError('The prompt exceeded the configured model context.')
                if message.get('timings'):
                    timings = message['timings']
                if chat:
                    for choice in message.get('choices', []):
                        text.append(choice.get('delta', {}).get('content') or '')
                        stop = choice.get('finish_reason') or stop
                else:
                    text.append(message.get('content') or '')
                    if payload.get('return_tokens'):
                        tokens.extend(message.get('tokens') or [])
                    if message.get('stop'):
                        stop = message.get('stop_type')
                        break
        if cancelled():
            raise InferenceCancelled
        if stop is None:
            raise RuntimeError('llama.cpp closed its stream without finishing the reply')
        result = {'content': ''.join(text), 'timings': timings, 'stop_type': stop}
        if payload.get('return_tokens'):
            result['tokens'] = tokens
        return result

    def generate(self, turns, max_tokens, cache_prompt=False, *, thinking=False, cancelled=None):
        if thinking:
            payload = {
                'messages': turns, 'chat_template_kwargs': {'enable_thinking': True},
                'reasoning_format': 'deepseek', 'reasoning_budget_tokens': REASONING_TOKENS,
                'temperature': 0, 'seed': 42, 'max_tokens': max_tokens,
                'cache_prompt': cache_prompt,
            }
            if cancelled is not None:
                return self.request_stream('/chat/completions', payload, cancelled, chat=True)
            response = self.request('/chat/completions', payload)
            choice = response['choices'][0]
            return {'content': choice['message'].get('content') or '',
                    'timings': response.get('timings', {}), 'stop_type': choice.get('finish_reason')}
        return self.complete(self.format_turns(turns), max_tokens, cache_prompt, cancelled=cancelled)

    def format_turns(self, turns, *, thinking=False):
        return self.request('/apply-template', {
            'messages': turns, 'chat_template_kwargs': {'enable_thinking': thinking},
        })['prompt']

    def channel_token(self, marker):
        tokens = self.request('/tokenize', {'content': marker, 'parse_special': True})['tokens']
        if len(tokens) != 1:
            raise ValueError('Unexpected Gemma reasoning channel token')
        return tokens[0]

    def visible_text(self, tokens):
        if not tokens:
            return ''
        answer = self.request('/detokenize', {'tokens': tokens})['content']
        return re.sub(r'(?:\s*<(?:turn\||eos)>)+\s*\Z', '', answer, flags=re.I)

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

    def complete(self, prompt, max_tokens, cache_prompt=False, *, cancelled=None):
        payload = {'prompt': prompt, 'n_predict': max_tokens, 'temperature': 0, 'seed': 42,
                   'cache_prompt': cache_prompt, 'return_tokens': True}
        if cancelled is not None:
            return self.request_stream('/completion', payload, cancelled)
        response = self.request('/completion', payload)
        if response.get('truncated'):
            raise ValueError('The prompt exceeded the configured model context.')
        return response
