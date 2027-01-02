"""Report end-to-end timings and peak working sets on a disposable Windows lab workload."""
import argparse
import ctypes
import json
import os
from pathlib import Path
from statistics import median
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter


class MemoryCounters(ctypes.Structure):
    _fields_ = [("cb", ctypes.c_ulong), ("faults", ctypes.c_ulong),
                ("peak", ctypes.c_size_t), ("rest", ctypes.c_size_t * 7)]


def run(launcher, count):
    # Run the embedded Python entry directly to measure the runtime instead of the small native stub.
    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    with TemporaryDirectory(prefix="Lintel-Lab-Benchmark-") as temp:
        work = Path(temp)
        env = dict(os.environ, LOCALAPPDATA=str(work/"profile"), LINTEL_NO_BROKER="1")
        (work/"data.csv").write_bytes(b"n\n" + b"1\n"*10000)
        (work/"source.bin").write_bytes(b"x"*1048576)
        script = work/"test.bpl"
        cases = {
            "v1_start": ("exit 0", b""),
            "v2_start": ("require bpl 2\nexit 0", b""),
            "v2_loop_1000": ("require bpl 2\nlet n be 0\nrepeat 1000 times\nset n to value n plus 1\nend\nwrite value n", b"1000"),
            "v2_stream_10000": ("require bpl 2\ncapture data from read data.csv as csv streaming then sum n\nwrite value data.rows[0].sum", b"10000"),
            "copy_1_MiB": ("require bpl 2\ncopy source.bin to OUTPUT", b""),
            "copy_1_MiB_progress": ("require bpl 2\nprogress start test 'Test'\ncopy source.bin to OUTPUT\nprogress finish test", b""),
        }
        results = {}
        for test, (source, expected) in cases.items():
            samples, peaks = [], []
            for i in range(count):
                target = work/f"{test}-{i}.bin"
                script.write_text(source.replace("OUTPUT", target.name), "utf8")
                start = perf_counter()
                with subprocess.Popen([sys.executable, "-I", "-S", "-B", "-X", "utf8", launcher, "--local",
                                       "--file", script.name], cwd=work, stdin=subprocess.DEVNULL,
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env) as proc:
                    out, err = proc.communicate(timeout=30)
                    samples.append(round(1000*(perf_counter()-start), 2))
                    assert proc.returncode == 0 and out.strip() == expected, (test, out, err)
                    info = MemoryCounters()
                    info.cb = ctypes.sizeof(info)
                    if not psapi.GetProcessMemoryInfo(ctypes.c_void_p(int(proc._handle)), ctypes.byref(info), info.cb):
                        raise ctypes.WinError(ctypes.get_last_error())
                    peaks.append(info.peak)
                if "OUTPUT" in source:
                    assert target.read_bytes() == (work/"source.bin").read_bytes()
            results[test] = dict(median_ms=median(samples), peak_MiB=round(max(peaks)/1048576, 2), samples_ms=samples)
        print(json.dumps(results, indent=2))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("launcher", type=Path)
    cli.add_argument("--count", type=int, choices=range(1, 10), default=3)
    args = cli.parse_args()
    run(args.launcher.resolve(strict=True), args.count)
