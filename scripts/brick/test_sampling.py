"""Exercise the shipped connection loop with deterministic telemetry and no OS actions."""

import ast
import socket
import sys
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock, patch

from catalogue import BUILD


def server():
    source = BUILD / "operations/operationsserver.py"
    names = {"acceptloop", "acceptconnections", "telemetryworker", "sampletelemetry", "collecttelemetry"}
    parts = [
        node
        for node in ast.parse(source.read_bytes()).body
        if isinstance(node, ast.FunctionDef) and node.name in names
    ]
    ns = {
        "sys": sys,
        "time": time,
        "threading": threading,
        "socket": socket,
        "SERVERSTOP": False,
        "REAPINTERVAL": 0.5,
        "LASTREAP": 0.0,
        "ACCEPTTIMEOUT": 1.0,
        "TELEMETRYINTERVAL": 60,
        "TELEMETRYLOCK": threading.Lock(),
        "SAMPLELOCK": threading.Lock(),
        "TELEMETRY": {},
        "TELEMETRYPREVIOUSTIME": 0.0,
        "SYSTEMPREVIOUS": None,
        "TELEMETRYPREVIOUS": {},
        "processrecords": Mock(return_value={}),
        "systemcounters": dict,
        "graphicstelemetry": dict,
        "reaptracked": Mock(),
        "print": Mock(),
    }
    exec(compile(ast.Module(body=parts, type_ignores=[]), str(source), "exec"), ns)  # noqa: S102 - repository test
    return ns


class SamplingTests(unittest.TestCase):
    def test_accept_while_sampling_and_clean_shutdown(self):
        ns = server()
        started, release, accepted = threading.Event(), threading.Event(), threading.Event()
        worker = []

        def blocked():
            worker.append(threading.current_thread())
            started.set()
            release.wait(3)
            return {}

        def listen():
            if started.wait(2) and not release.is_set():
                accepted.set()
            ns["SERVERSTOP"] = True
            return None, None

        ns["processrecords"].side_effect = blocked
        sock = Mock()
        sock.accept.side_effect = listen
        with ThreadPoolExecutor(max_workers=1) as runner:
            task = runner.submit(ns["acceptloop"], sock)
            try:
                self.assertTrue(accepted.wait(1.5), "An unrelated client waited for system statistics")
                ns["reaptracked"].assert_called_once()
            finally:
                release.set()
            task.result(3)
        self.assertEqual(len(worker), 1)
        self.assertFalse(worker[0].is_alive())
        self.assertGreater(ns["TELEMETRY"]["sampled"], 0)

    def test_concurrent_statistics_share_one_sample(self):
        ns = server()
        ready = threading.Barrier(8)
        ns["processrecords"].side_effect = lambda: time.sleep(0.04) or {}

        def request():
            ready.wait(2)
            return ns["sampletelemetry"]()

        with ThreadPoolExecutor(max_workers=8) as pool:
            tasks = [pool.submit(request) for _ in range(8)]
            snapshots = [t.result(4) for t in tasks]
        self.assertEqual(len({s["sampled"] for s in snapshots}), 1)
        ns["processrecords"].assert_called_once()
        ns["sampletelemetry"](True)
        self.assertEqual(ns["processrecords"].call_count, 2)

    def test_failed_sample_does_not_disable_the_next(self):
        ns = server()
        first, retry, wake, stop = (threading.Event() for _ in range(4))

        def sample():
            if not first.is_set():
                first.set()
                raise OSError("test only")
            retry.set()

        ns["sampletelemetry"] = sample
        with ThreadPoolExecutor(max_workers=1) as pool:
            worker = pool.submit(ns["telemetryworker"], wake, stop)
            try:
                wake.set()
                self.assertTrue(first.wait(2))
                wake.set()
                self.assertTrue(retry.wait(2))
            finally:
                stop.set()
                wake.set()
            worker.result(3)
        ns["print"].assert_called_once()

    def test_fallback_when_starting_worker_fails(self):
        ns = server()
        sock = Mock()

        def stop():
            ns["SERVERSTOP"] = True
            return None, None

        sock.accept.side_effect = stop
        with patch.object(threading.Thread, "start", side_effect=RuntimeError("unavailable")):
            ns["acceptloop"](sock)
        ns["reaptracked"].assert_called_once()
        ns["processrecords"].assert_called_once()
        sock.accept.assert_called_once()
