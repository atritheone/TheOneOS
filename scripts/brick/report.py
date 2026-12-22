"""Rebuild the release tables from the validated VM runs and the native-shell timings.

No console transcripts, host paths, account names, job handles or request IDs
are needed for these tables. Do not collect data from a non-disposable system.
"""

import argparse
import hashlib
import json
import math
import statistics
from collections import defaultdict
from pathlib import Path

from catalogue import BUILD, shipped
from trials import EVIDENCE, EXPECTED_FAILURES, FAIL, LOG, TASKS, requests_for

DATA = EVIDENCE / "v2"
RESULT = EVIDENCE.parent / "measurements.md"
LABELS = {
    "stock": "Standard mailbox",
    "release": "Active polling",
    "notify": "Active + notifications",
    "burst": "Adaptive + notifications",
    "pwsh": "PowerShell 7 on Windows",
    "bash": "Ubuntu Bash",
}
CASES = {
    "location": "Location",
    "tail": "Last two lines",
    "find": "Find FAIL",
    "hash": "SHA-256",
    "workflow": "Tail + find + hash",
    "source": "Source search",
    "fresh": "Fresh location",
}
RUNS = {
    "release1": ("proposal", "release", "proposal-trials.jsonl"),
    "release2": ("proposal", "release", "proposal-repeat.jsonl"),
    "releasestock1": ("proposal", "stock", None),
    "releasestock2": ("proposal", "stock", None),
    "matched-fast": ("matched", "release", "trials.jsonl"),
    "matched-stock": ("matched", "stock", "repeat.jsonl"),
    "burst1": ("matched", "burst", None),
    "burst2": ("matched", "burst", None),
}
EXTRA_CASES = {
    "visible_workflow": "Five results using saved values",
    "early": "Read through a limit of three lines",
    "deep": "Lines 49,991–50,000",
    "utf8_tail": "Last two lines with absolute numbers",
    "slice": "Seven bytes across character boundaries",
    "no_match": "Literal search with no matches",
    "fragment": "Single 40,002-character line",
    "tree": "Count visible files under 16 tiers",
    "hidden": "Expose and count one tier",
    "denied": "Check private state and require denial",
}
CONSTANTS = ("guest_version", "catalogue", "directives", "spellings", "files")
PRIOR_CASES = (
    ("release", "fresh", "import_ms", "Entry point imports and definitions"),
    ("release", "fresh", "guest_ms", "Fresh process through the guest broker"),
    ("burst", "fresh", "guest_ms", "Fresh process on the adaptive guest"),
    ("scale", "tree", "elapsed_ms", "Count visible files under 16 tiers"),
    ("scale", "hidden", "elapsed_ms", "Expose and count one tier"),
)


def read_json(path):
    return json.loads(path.read_text("utf8"))


def read_lines(path):
    return [json.loads(line) for line in path.read_text("utf8").splitlines()]


def dump(path, rows):
    if path.suffix == ".jsonl":
        content = "".join(json.dumps(r, separators=(",", ":"), ensure_ascii=False) + "\n" for r in rows)
    else:
        content = json.dumps(rows, indent=2, ensure_ascii=False) + "\n"
    path.write_text(content, encoding="utf8", newline="\n")


def check_trials(records, suite, lang, *, failures=EXPECTED_FAILURES):
    assert [r["id"] for r in records] == [t["id"] for t in TASKS]
    for row, task in zip(records, TASKS, strict=True):
        n = task["id"]
        matched = suite == "matched"
        commands = list(requests_for(task, matched))
        for kind in ("english", "typed"):
            data = row[kind]
            assert data["verified"] and data["id"] == n
            assert data["status"] == ("failed" if n in failures else "ok")
            assert n not in failures or data["code"] == failures[n]
            if matched:
                assert data["requests"] == commands
                assert data["attachment_bytes"] == (len(LOG.encode()) if n == "04" else 0)
                if n == "37":
                    assert [(g["offset"], g["rows"], g["status"]) for g in data["groups"]] == [
                        (0, 3, "ok"),
                        (3, 2, "ok"),
                    ]
            receipts = [data, *data.get("additional", [])]
            assert len(receipts) == len(commands)
            for command, result in zip(commands, receipts, strict=True):
                assert result["complete"] and len(lang.parse(command)) == len(result["steps"])
                assert result["wall_ms"] > 0 and result["elapsed_ms"] >= 0
        for key in ("status", "code", "steps", "schema", "rows", "requests", "attachment_bytes", "groups"):
            assert row["english"].get(key) == row["typed"].get(key)
        for a, b in zip(
            row["english"].get("additional", []), row["typed"].get("additional", []), strict=True
        ):
            assert a["status"] == b["status"] == "ok"
            assert a["steps"] == b["steps"] and a["rows"] == b["rows"]


def earlier_build(source):
    """Retain the previous build's two passes of the targeted measurements."""
    verified = read_json(source / "verified.json")
    timing = read_lines(source / "timings.jsonl")
    scale = read_lines(source / "scale.jsonl")
    check_measurements(timing)
    check_scale(scale)
    selected = {(mode, task) for mode, task, _, _ in PRIOR_CASES}
    return {
        **{k: verified[k] for k in CONSTANTS},
        "groups": [r for r in timing + scale if (r["mode"], r["task"]) in selected],
    }


def compare_builds(verified, groups, extra):
    prior = read_json(DATA / "prior.json")
    for key in CONSTANTS[:-1]:
        assert verified[key] == prior[key]
    assert set(verified["files"]) == set(prior["files"])
    assert verified["files"] != prior["files"]
    samples = {}
    for row in prior["groups"]:
        key = row["mode"], row["task"], row["pass"]
        assert key not in samples
        samples[key] = row["samples"]
    assert set(samples) == {(m, t, i) for m, t, _, _ in PRIOR_CASES for i in (1, 2)}
    lines = []
    for mode, task, metric, label in PRIOR_CASES:
        current = extra[task] if mode == "scale" else groups[mode, task]
        earlier = [samples[mode, task, i] for i in (1, 2)]
        for i, series in enumerate(earlier):
            assert series["index"] == current["index"][50 * i : 50 * (i + 1)]
            assert series["ok"] == [True] * 50
            assert len(series[metric]) == 50 and all(math.isfinite(v) and v > 0 for v in series[metric])
        previous = earlier[0][metric] + earlier[1][metric]
        today = current[metric]
        pct = 100 * (statistics.median(today) / statistics.median(previous) - 1)
        lines.append(f"| {label} | {fmt(previous)} | {fmt(today)} | {pct:+.1f}% |")
    return lines


def warm_samples(source):
    """Keep the warm adaptive measurements in their original order on both boots."""
    baseline = {}
    passes = []
    for number in (1, 2):
        run = read_json(source / f"burst{number}" / "verified.json")
        version = {k: run[k] for k in CONSTANTS}
        assert not baseline or baseline == version
        baseline = version
        assert run["suite"] == "matched" and run["trials_per_mode"] == 56
        rows = read_lines(source / f"bench-burst{number}.jsonl")
        assert len(rows) == 350 and all(r["task"] == "fresh" for r in rows[300:])
        passes.append({k: [r[k] for r in rows[:300]] for k in ("task", "ok", "wall_ms", "pipe_ms")})
    return {**baseline, "passes": passes}


def sampler_table(verified, groups, pair):
    earlier, later = pair["before"], pair["after"]
    for key in CONSTANTS[:-1]:
        assert verified[key] == earlier[key] == later[key]
    assert set(verified["files"]) == set(earlier["files"]) == set(later["files"])
    baseline = later["files"]
    changed = {k for k, digest in baseline.items() if earlier["files"][k] != digest}
    assert changed == {"operations/operationsserver.py"}
    assert {k for k, digest in baseline.items() if verified["files"][k] != digest} <= {"brick/brick.py"}
    assert len(earlier["passes"]) == len(later["passes"]) == 2
    for batch in earlier["passes"] + later["passes"]:
        assert all(len(column) == 300 for column in batch.values())
        assert all(ok is True for ok in batch["ok"])
        for key in ("wall_ms", "pipe_ms"):
            assert all(type(v) in (int, float) and math.isfinite(v) and v > 0 for v in batch[key])
    lines, old, new = [], [], []
    for task, title in CASES.items():
        if task == "fresh":
            continue
        latest = groups["burst", task]
        assert all(ok is True for ok in latest["ok"])
        previous, current = [], []
        for boot, batch in enumerate(earlier["passes"]):
            updated = later["passes"][boot]
            assert batch["task"] == updated["task"]
            positions = [i for i, name in enumerate(batch["task"]) if name == task]
            assert positions == latest["index"][50 * boot : 50 * (boot + 1)]
            previous.extend(batch["wall_ms"][i] for i in positions)
            current.extend(updated["wall_ms"][i] for i in positions)
        old.extend(previous)
        new.extend(current)
        lines.append(
            f"| {title} | {fmt(previous)} | {fmt(current)} | "
            f"{sum(t > 50 for t in previous)} | {sum(t > 50 for t in current)} |"
        )
    assert len(old) == len(new) == 600
    lines.append(
        f"| **All warm requests** | {fmt(old)} | {fmt(new)} | "
        f"**{sum(t > 50 for t in old)}** | **{sum(t > 50 for t in new)}** |"
    )
    return lines


def collect(folder, lang, recovery=None, previous=None, sampler=None):
    """Pack raw samples by metric. The index column preserves original order within each run."""
    records, runs, reference = {}, {}, None
    for run, (suite, mode, name) in RUNS.items():
        data = read_json(folder / run / "verified.json")
        source = {k: data[k] for k in CONSTANTS}
        assert not reference or reference == source
        reference = source
        assert data.get("suite", "proposal") == suite
        assert data["trials_per_mode"] == 56 and data["bulk"]["lines"] == 5100
        checks = read_lines(folder / run / "trials.jsonl")
        check_trials(checks, suite, lang)
        if name:
            records[name] = checks
        runs[run] = {
            "suite": suite,
            "mode": mode,
            **{k: data[k] for k in ("trials_per_mode", "bulk", "passed_suites")},
        }
    for name, rel in (("verified.json", "matched-fast"), ("verified-repeat.json", "matched-stock")):
        records[name] = read_json(folder / rel / "verified.json")
        # Keep the byte-exact guest fingerprints. Git normalises Python files
        # to LF, so also derive a second digest from those same verified bytes.
        records[name]["files_lf"] = {}
        for relative, digest in records[name]["files"].items():
            raw = (BUILD / relative).read_bytes()
            assert hashlib.sha256(raw).hexdigest() == digest, relative
            records[name]["files_lf"][relative] = hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest()
    verify_runs(runs, records["verified.json"], records["verified-repeat.json"])
    records["runs.json"] = runs
    groups = defaultdict(list)
    for stem in ("stock", "release", "notify", "burst", "hosts", "scale"):
        for boot in (1, 2):
            path = folder / f"bench-{stem}{boot}.jsonl"
            for i, row in enumerate(read_lines(path)):
                key = row.pop("shell", stem), row.pop("task"), boot
                groups[key].append({"index": i, **row})
    packed = []
    for (mode, task, boot), rows in sorted(groups.items()):
        assert all(set(row) == set(rows[0]) for row in rows)
        packed.append(
            {"mode": mode, "task": task, "pass": boot, "samples": {k: [r[k] for r in rows] for k in rows[0]}}
        )
    records["timings.jsonl"] = [row for row in packed if row["mode"] != "scale"]
    records["scale.jsonl"] = [row for row in packed if row["mode"] == "scale"]
    check_measurements(records["timings.jsonl"])
    check_scale(records["scale.jsonl"])
    verify_build(records["verified.json"], lang)
    if recovery:
        records["recovery.json"] = read_json(recovery)
        check_recovery(records["recovery.json"], records["verified.json"])
    if previous:
        records["prior.json"] = earlier_build(previous)
    if sampler:
        records["sampler.json"] = {"before": warm_samples(sampler[0]), "after": warm_samples(sampler[1])}
        sampler_table(
            records["verified.json"], check_measurements(records["timings.jsonl"]), records["sampler.json"]
        )
    for name, obj in records.items():
        dump(DATA / name, obj)


def check_recovery(data, verified):
    assert data["files"] == data["recovered"] == data["published"] + data["untouched"] == 110
    assert data["untouched"] > 0 and data["published"] > 0
    assert data["replay"] == "outcome_unknown" and data["pending_after"] == 0
    assert data["catalogue"] == verified["catalogue"] and data["sources"] == verified["files"]


def verify_build(verified, lang):
    assert verified["catalogue"] == lang.digest and verified["directives"] == len(lang.specs)
    assert verified["spellings"] == len(lang.by_name)
    files = verified["files"]
    expected = {p.relative_to(BUILD).as_posix() for p in (BUILD / "brickcore").glob("*.py")}
    expected.update(
        ["brick/brick.py", "array/array.py", "operations/operationsserver.py", "rubbish/rubbish.py"]
    )
    assert set(files) == expected
    for relative, digest in files.items():
        raw = (BUILD / relative).read_bytes()
        # Accept precisely the original build or the LF checkout Git produces.
        assert hashlib.sha256(raw).hexdigest() in {digest, verified["files_lf"][relative]}, relative
        assert hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest() == verified["files_lf"][relative]
    lines = (BUILD / "brick/brick.py").read_text("utf8").splitlines()[:5100]
    assert hashlib.sha256("\n".join(lines).encode()).hexdigest() == verified["bulk"]["sha256_lf"]


def check_measurements(packed):
    result = defaultdict(lambda: defaultdict(list))
    indices = defaultdict(list)
    seen = set()
    for group in packed:
        mode, task, boot, samples = [group[k] for k in ("mode", "task", "pass", "samples")]
        assert mode in LABELS and task in CASES and boot in (1, 2)
        assert (mode, task, boot) not in seen
        seen.add((mode, task, boot))
        assert all(len(column) == 50 for column in samples.values())
        assert all(type(v) is bool for v in samples["ok"])
        assert all(type(v) in (float, int) and math.isfinite(v) and v > 0 for v in samples["wall_ms"])
        if task == "workflow":
            assert all(
                rows == 5 or not valid for rows, valid in zip(samples["rows"], samples["ok"], strict=True)
            )
        indices["hosts" if mode in ("pwsh", "bash") else mode, boot].extend(samples["index"])
        if mode not in ("pwsh", "bash"):
            key = "guest_ms" if task == "fresh" else "pipe_ms"
            assert all(x is None or x > 0 for x in samples[key])
        for k, column in samples.items():
            result[mode, task][k].extend(column)
    assert all(sorted(v) == list(range(len(v))) for v in indices.values())
    assert set(result) == {
        (mode, task)
        for mode in LABELS
        for task in CASES
        if task != "fresh" or mode not in ("stock", "notify")
    }
    assert all(len(g["ok"]) == 100 for g in result.values())
    return result


def check_scale(packed):
    by_task = defaultdict(lambda: defaultdict(list))
    indices = defaultdict(list)
    assert sorted((r["pass"], r["task"]) for r in packed) == sorted(
        (i, key) for i in (1, 2) for key in EXTRA_CASES
    )
    for r in packed:
        assert r["mode"] == "scale"
        assert all(type(v) is bool for v in r["samples"]["ok"])
        for name in ("elapsed_ms", "wall_ms"):
            assert all(type(v) in (float, int) and math.isfinite(v) and v > 0 for v in r["samples"][name])
        for k, values in r["samples"].items():
            assert len(values) == 50
            by_task[r["task"]][k].extend(values)
        indices[r["pass"]].extend(r["samples"]["index"])
    assert all(sorted(v) == list(range(500)) for v in indices.values())
    for key, expected in (
        ("deep", 140),
        ("early", 42),
        ("utf8_tail", 28),
        ("no_match", 700000),
        ("slice", 7),
    ):
        assert set(by_task[key]["bytes_read"]) == {expected}
    return by_task


def stats(values):
    vals = sorted(values)
    return (
        statistics.median(vals),
        vals[math.ceil(len(vals) * 0.95) - 1],
        vals[math.ceil(len(vals) * 0.99) - 1],
        vals[-1],
    )


def fmt(values, count=3):
    return " / ".join(f"{x:.2f}" for x in stats(values)[:count])


def performance_targets(groups):
    """Apply strict p95 goals without silently dropping slow, split or failed requests."""
    goals = [
        ("release", "tail", "pipe_ms", 10, "Guest pipe"),
        ("release", "source", "pipe_ms", 50, "Guest pipe"),
        ("release", "fresh", "guest_ms", 250, "Guest process"),
    ]
    goals.extend(("burst", k, "wall_ms", 50, "Adaptive exchange") for k in CASES if k != "fresh")
    lines = []
    for mode, task, field, bound, channel in goals:
        series = groups[mode, task]
        data = [x for x in series[field] if x is not None]
        complete = len(data) == len(series["ok"]) == 100 and all(series["ok"])
        value = stats(data)[1] if data else None
        measured = f"{value:.2f}" if data else "—"
        result = ("Met" if value < bound else "Missed") if complete else "Incomplete"
        lines.append(f"| {channel} | {CASES[task]} | {len(data)} | {bound} | {measured} | {result} |")
    return lines


def verify_runs(runs, verified, repeat):
    from verify_vm import EXTRA

    assert set(runs) == set(RUNS)
    for run, (suite, mode, _) in RUNS.items():
        result = runs[run]
        assert result["suite"] == suite and result["mode"] == mode
        bulk = result["bulk"]
        assert bulk["lines"] == 5100 and bulk["sha256_lf"] == verified["bulk"]["sha256_lf"]
        assert bulk["pages"] == 26 and bulk["frames"] >= bulk["pages"]
        assert 0 < bulk["engine_ms"] <= bulk["wall_ms"] and result["trials_per_mode"] == 56
        expected = [module.__name__ for module in EXTRA] if run == "matched-fast" else []
        if "brickcore/compatibility.py" in verified["files"]:
            # The archived comparison ran the previous regression suite.
            expected = ["guest_legacy" if name == "guest_default" else name for name in expected]
        assert result["passed_suites"] == expected
    for name, original in (("matched-fast", verified), ("matched-stock", repeat)):
        for field in ("suite", "bulk", "trials_per_mode", "passed_suites"):
            assert runs[name][field] == original[field]


def render():
    lang = shipped()
    verified = read_json(DATA / "verified.json")
    if verified["catalogue"] == lang.digest:
        verify_build(verified, lang)
    else:
        # Historical timings are bound to the registry and two builds recorded
        # at measurement time. Check the current checkout against its own run.
        captured = read_json(DATA / "catalogue.json")
        assert verified["catalogue"] == captured["catalogue"]
        assert verified["directives"] == len(captured["directives"])
        assert verified["spellings"] == sum(1 + len(s["aliases"]) for s in captured["directives"])
        current = EVIDENCE / "default"
        record = read_json(current / "verified.json")
        verify_build(record, lang)
        from verify_vm import EXTRA

        assert record["suite"] == "matched" and record["trials_per_mode"] == len(TASKS)
        assert record["passed_suites"] == [module.__name__ for module in EXTRA]
        check_trials(read_lines(current / "trials.jsonl"), "matched", lang)
    repeat = read_json(DATA / "verified-repeat.json")
    assert all(verified[k] == repeat[k] for k in CONSTANTS)
    assert verified["files_lf"] == repeat["files_lf"]
    runs = read_json(DATA / "runs.json")
    verify_runs(runs, verified, repeat)
    for suite, _, name in RUNS.values():
        if name:
            # These historical builds reported unequal inputs as a successful comparison.
            check_trials(read_lines(DATA / name), suite, lang, failures=FAIL)
    from bench_scale import WORKFLOW

    extra = check_scale(read_lines(DATA / "scale.jsonl"))
    groups = check_measurements(read_lines(DATA / "timings.jsonl"))
    total = sum(len(g["ok"]) for g in groups.values())
    failures = sum(g["ok"].count(False) for g in groups.values())
    tasks = read_lines(DATA / "trials.jsonl")
    lines = [
        "# Brick 2 measurements",
        "",
        "[Release report](release.md) · [Test guide](../../scripts/brick/README.md) · [Regenerate](../../scripts/brick/report.py)",
        "",
        "## End-to-end timings",
        "",
        f"{total:,} observations, {failures} failed checks. Each cell reports **median / p95 / p99** in milliseconds across two runs of 50. An em dash marks an unmeasured combination. The comparison includes each transport. See the [raw samples](evidence/v2/timings.jsonl).",
        "",
        "| Task | " + " | ".join(LABELS.values()) + " |",
        "|---|" + "---:|" * len(LABELS),
    ]
    for key, title in CASES.items():
        cells = [fmt(groups[m, key]["wall_ms"]) if (m, key) in groups else "—" for m in LABELS]
        lines.append(f"| {title} | " + " | ".join(cells) + " |")
    workflow = "read last 2 from app.log also search FAIL in app.log also hash app.log"
    assert len(lang.parse(workflow)) == 3
    from bench_hosts import COMMANDS

    sample = [
        ("Brick 2", workflow, "release"),
        ("PowerShell", COMMANDS["workflow"][0], "pwsh"),
        ("Bash", COMMANDS["workflow"][1], "bash"),
    ]
    fresh = groups["release", "fresh"]
    for field in ("import_ms", "setup_ms", "guest_ms"):
        assert len(fresh[field]) == 100 and all(math.isfinite(v) and v > 0 for v in fresh[field])
    lines += [
        "",
        "### Same five results in one submission",
        "",
        "All three shells must return the last two lines, the two matching lines and the same SHA-256 digest, in that order. Brick also returns the boundaries, schema and outcome of each read. The two host shells return console text. The byte counts use different representations. Brick’s column counts row JSON plus separators as recorded in `page_bytes`. Host counts cover trimmed UTF-8 console output. The counts exclude envelopes, receipts, mailbox overhead and the host harness marker.",
        "",
        "| Shell | Characters | Median result bytes | Submitted command |",
        "|---|---:|---:|---|",
    ]
    for name, command, mode in sample:
        payload = statistics.median(groups[mode, "workflow"]["bytes"])
        safe = command.replace("|", r"\|")
        lines.append(f"| {name} | {len(command)} | {payload:,.0f} | `{safe}` |")
    lines += [
        "",
        "## Inside the guest",
        "",
        "The same active polling samples give two nested measurements for warm work. **Engine** includes parsing, validation and evaluation through the result page. **Guest pipe** also includes the broker's input encoding, transport to the running process, reply encoding and decoding. The fresh row measures the guest's one-shot process instead of the pipe. First row is the median time to the first internal item of the first step. RSS is the highest process high-water mark observed, in MiB. It is cumulative within a session.",
        "",
        "| Task | Engine p50 / p95 / p99 | Guest pipe or process p50 / p95 / p99 | Median parse | Median first row | Median CPU | Peak RSS |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for key, title in CASES.items():
        g = groups["release", key]
        times = [fmt(g[key], 1) if key in g else "—" for key in ("parse_ms", "first_ms", "cpu_ms")]
        values = [v for v in g["guest_ms" if key == "fresh" else "pipe_ms"] if v is not None]
        inner = fmt(values) + ("" if len(values) == 100 else f" ({len(values)}/100)")
        lines.append(
            f"| {title} | {fmt(g['engine_ms'])} | {inner} | "
            + " | ".join(times)
            + f" | {max(g['peak_rss_bytes']) / 1048576:.2f} |"
        )
    lines += [
        "",
        "The raw file groups observations by mode, task and pass. The arrays are aligned. `index` is the original zero-based position within the pass, shared by both host shells. The keys `stock`, `release`, `notify` and `burst` identify the standard mailbox, active polling, active polling with host notifications and adaptive polling with host notifications. A split response has no single pipe duration. Such a sample remains in the wall and engine distributions. The pipe cell indicates its sample count when below 100. `pwsh` and `bash` are native shell timings. `ok` records the check on every sample. Times ending in `_ms` use milliseconds.",
        "",
        "## Performance targets",
        "",
        "These are the [original objectives](plan.md#how-to-know-brick-is-better). Each p95 is the 95th ordered observation out of 100. A target requires a value strictly below its limit, all expected timings and all correct outcomes. The source search returns a single matching line on the first page. The adaptive exchange uses experimental polling and Windows directory notifications. This table tests specific goals on this machine.",
        "",
        "| Channel | Task | Observations | Limit (ms) | p95 (ms) | Result |",
        "|---|---|---:|---:|---:|---|",
        *performance_targets(groups),
        "",
        "## Larger fixtures and full output",
        "",
        f"Another 1,000 samples with {sum(g['ok'].count(False) for g in extra.values())} failed checks used the adaptive test worker and Windows notifications. The corpus includes 50,000 UTF-8 lines (700,000 bytes), a long row and a tree of 1,024 visible and 16 hidden files. Each request had a warm-up on each boot. Bytes show median input charged by Brick. Index construction happened during warm-up. [Measurements](evidence/v2/scale.jsonl) · [Commands and checks](../../scripts/brick/bench_scale.py)",
        "",
        "| Task | Engine p50 / p95 / p99 | Wall p50 / p95 / p99 | Bytes read | Peak RSS (MiB) |",
        "|---|---:|---:|---:|---:|",
    ]
    for k, name in EXTRA_CASES.items():
        g = extra[k]
        lines.append(
            f"| {name} | {fmt(g['elapsed_ms'])} | {fmt(g['wall_ms'])} | {statistics.median(g['bytes_read']):,.0f} | {max(g['peak_rss_bytes']) / 1048576:.2f} |"
        )
    lines += [
        "",
        "This second version retains the two lines, two matches and digest using named session values. It uses nine stages. The three-stage `also` version above returns the same five results without retaining intermediate values in the session.",
        "",
        "```text",
        WORKFLOW,
        "```",
        "",
        "## Startup and listing changes",
        "",
        "The [earlier Brick 2 build](evidence/v2/prior.json) had the same catalogue. Each column has 100 observations from two boots using the same workload order. The earlier observations are separate from the 5,000 release requests. These are comparisons between builds on this machine. Load, caches and scheduling can affect both distributions.",
        "",
        "| Measurement | Earlier median / p95 / p99 (ms) | Current median / p95 / p99 (ms) | Median change |",
        "|---|---:|---:|---:|",
        *compare_builds(verified, groups, extra),
        "",
        f"The active polling guest measured initial imports and definitions at **{fmt(fresh['import_ms'], 1)} ms** median. Loading the core and creating a session took another **{fmt(fresh['setup_ms'], 1)} ms**. The first measurement starts within the script, after Python starts and reads its entry point. Neither interval alone measures process launch. The guest broker times the whole request. No timings from different clocks are subtracted.",
        "",
        "A fresh query now loads clock and rubbish-management helpers only if it uses them. File listings can omit fields that the next count or projection cannot read. Brick still checks access, visits hidden entries for budgeting, records revisions and rejects stale data. The last two rows measure that work inside the engine.",
        "",
        "## Operations Server sampling",
        "",
        "During a periodic scan of running processes, Operations Server used to pause accepting clients. [Deterministic tests](../../scripts/brick/test_sampling.py) hold a scan open while an unrelated client connects. They also request statistics from eight threads, test failure and retry, and check shutdown. One worker now takes the periodic sample. Concurrent readers can reuse the same fresh result. Child cleanup still runs in the connection loop.",
        "",
        "The [paired adaptive runs](evidence/v2/sampler.json) used the same task order and the same 28 other measured source files. Each column uses two fresh boots, 50 requests per task on each boot. All 1,200 observations are separate from the 5,000 release samples. The paired experiment preceded the final change to graphical Tab completion. The last two columns count requests over 50 ms. These timings include the exchange. Scheduling and host load can vary between boots.",
        "",
        "| Task | Before median / p95 / p99 (ms) | After median / p95 / p99 (ms) | Before over 50 ms | After over 50 ms |",
        "|---|---:|---:|---:|---:|",
        *sampler_table(verified, groups, read_json(DATA / "sampler.json")),
        "",
        "## Exact bulk reads",
        "",
        "Every row below covers lines 1 through 5,100 with consecutive line numbers and an exact comparison against this checkout after joining lines with LF. These are verification runs, separate from the timing distributions above. All used the standard controller with a 5 ms poll. See [run metadata](evidence/v2/runs.json).",
        "",
        "| Run | Workload | Bridge | Pages | Frames | Sum of engine times (ms) | Wall (ms) |",
        "|---|---|---|---:|---:|---:|---:|",
    ]
    for name, r in runs.items():
        b = r["bulk"]
        lines.append(
            f"| {name} | {r['suite']} | {LABELS[r['mode']].split(' +')[0]} | {b['pages']} | {b['frames']} | {b['engine_ms']:.2f} | {b['wall_ms']:.2f} |"
        )
    lines += [
        "",
        "## Work required",
        "",
        "Each number counts written stages. A skipped guard or refusal still costs a stage. Characters count Unicode code points in the submitted text, including T04’s 51-character input block. The counts exclude transport syntax, submission delimiters between requests, fixtures and independent assertions. The original host commands, including their arguments and utility invocations, are linked by task below.",
        "",
        "| Workload | Brick 2 stages | PowerShell stages | Bash stages | Brick 2 characters | PowerShell characters | Bash characters |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    counts = {}
    inputs = 0
    for task, row in zip(TASKS, tasks, strict=True):
        result = row["english"]
        inputs += len(result["requests"])
        stages = sum(len(r["steps"]) for r in [result, *result["additional"]])
        chars = sum(map(len, result["requests"])) + result["attachment_bytes"]
        counts[task["id"]] = (stages, *task["steps"][1:], chars, len(task["powershell"]), len(task["bash"]))
    for title, omit in (("All 56 attempts", ()), ("55 common successes", ("34",))):
        totals = [sum(group) for group in zip(*(v for k, v in counts.items() if k not in omit), strict=True)]
        lines.append(f"| {title} | " + " | ".join(f"{n:,}" for n in totals) + " |")
    lines += [
        "",
        f"Brick used {inputs} submissions in the matched English run. T37 returns both listings in one request with `also`. Bash printed a hypothetical plan in T34. This is the sole excluded attempt on the second line.",
        "",
        "| Against | Brick used fewer stages | Equal | More | Shorter text | Equal | Longer |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for i, other in enumerate(("PowerShell", "Bash"), 1):
        differences = []
        for start in (0, 3):
            d = [c[start] - c[start + i] for c in counts.values()]
            differences.extend((sum(x < 0 for x in d), d.count(0), sum(x > 0 for x in d)))
        lines.append(f"| {other} | " + " | ".join(map(str, differences)) + " |")
    lines += [
        "",
        "## Every matched request",
        "",
        "The last three columns count stages. The result column shows Brick’s terminal code. Each of the six expected failures includes a check of the relevant data, path or side effect. [First run](evidence/v2/trials.jsonl) and [independent repeat](evidence/v2/repeat.jsonl) record both interfaces, codes for each stage and validation flags.",
        "",
        "| Task | English sent to Brick 2 | Result | Brick | PowerShell | Bash |",
        "|---|---|---|---:|---:|---:|",
    ]
    for row in tasks:
        n = row["id"]
        r = row["english"]
        command = "<br>".join("`" + s.replace("|", r"\|") + "`" for s in r["requests"])
        code = "<br>".join("`" + res["code"] + "`" for res in [r, *r["additional"]])
        b, p, h = counts[n][:3]
        lines.append(f"| [T{n}](trials.md#t{n}) | {command} | {code} | {b} | {p} | {h} |")
    lines += [
        "",
        "T04 used this literal block with a final LF after the fourth line.",
        "",
        "```text",
        LOG.rstrip("\n"),
        "```",
        "",
    ]
    return "\n".join(lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--collect", type=Path, help="Directory containing all the raw release runs")
    mode.add_argument("--check", action="store_true", help="Validate readings and fail on outdated tables")
    parser.add_argument("--recovery", type=Path, help="Also collect a separate, verified guest reboot record")
    parser.add_argument(
        "--previous", type=Path, help="Preserve the previous v2 evidence directory for comparison"
    )
    parser.add_argument(
        "--sampler-pair",
        type=Path,
        nargs=2,
        metavar=("BEFORE", "AFTER"),
        help="Raw adaptive runs on each side of the Operations Server change",
    )
    args = parser.parse_args()
    if (args.recovery or args.previous or args.sampler_pair) and not args.collect:
        parser.error("Use --recovery, --previous and --sampler-pair with --collect.")
    if not __debug__:
        raise RuntimeError("Enable Python assertions for verification.")
    if args.collect:
        collect(args.collect, shipped(), args.recovery, args.previous, args.sampler_pair)
    content = render()
    if args.check:
        check_recovery(read_json(DATA / "recovery.json"), read_json(DATA / "verified.json"))
        if content != RESULT.read_text("utf8"):
            raise SystemExit("Outdated measurements")
        print("Workload, source hashes, power-loss recovery, timing samples and tables verified.")
    else:
        RESULT.write_text(content, encoding="utf8", newline="\n")
        print("Wrote", RESULT)
