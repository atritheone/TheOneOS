"""Run one pass on an already booted disposable image or on the two native hosts.

The caller chooses, authenticates and discards the image. This script never
changes a VM, its authentication or the production deployment.
"""

import argparse
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def run(folder, mode, number, exchange):
    folder = folder.resolve()
    folder.mkdir(exist_ok=True, parents=True)
    seed = ["--samples", "50", "--seed", str(50 + number)]
    if exchange:
        exchange = exchange.resolve(strict=True)
        if folder.is_relative_to(exchange):
            raise ValueError("Keep evidence outside the exchange")

    def invoke(name, *args):
        argv = [sys.executable, "-B", "-X", "utf8", str(HERE / (name + ".py"))]
        if exchange:
            argv.append(str(exchange))
        print("Starting", name, mode, number, flush=True)
        subprocess.run(
            [*argv, *map(str, args)],
            check=True,
            cwd=HERE.parents[1],
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

    def timing(tag, fresh=False, signal=False):
        output = folder / f"bench-{tag}{number}.jsonl"
        options = [*seed]
        if fresh:
            options.extend(["--fresh", "50"])
        if signal:
            options.append("--notify")
        invoke("bench_hosts" if tag == "hosts" else "bench", output, *options)

    def verify(name, *args):
        invoke("verify_vm", folder / name, *args)

    if mode == "hosts":
        timing("hosts", fresh=True)
        return
    if mode == "standard":
        timing("stock")
        verify(f"releasestock{number}")
        if number == 1:
            verify("matched-stock", "--matched")
    elif mode == "active":
        if number == 2:
            timing("notify", signal=True)
        timing("release", fresh=True)
        if number == 1:
            timing("notify", signal=True)
        verify(f"release{number}")
        if number == 1:
            verify("matched-fast", "--matched", "--extended")
    elif mode == "adaptive":
        timing("burst", fresh=True, signal=True)
        invoke("bench_scale", folder / f"bench-scale{number}.jsonl", *seed)
        verify(f"burst{number}", "--matched")
    print("Verified", mode, number, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("hosts", "standard", "active", "adaptive"))
    parser.add_argument("number", type=int, choices=(1, 2))
    parser.add_argument("folder", type=Path)
    parser.add_argument("--exchange", type=Path)
    opt = parser.parse_args()
    if bool(opt.exchange) == (opt.mode == "hosts"):
        parser.error("Provide --exchange only for the three guest modes.")
    run(opt.folder, opt.mode, opt.number, opt.exchange)
