# Brick 2 measurements

[Release report](release.md) · [Test guide](../../scripts/brick/README.md) · [Regenerate](../../scripts/brick/report.py)

## End-to-end timings

4,000 observations, 0 failed checks. Each cell reports **median / p95 / p99** in milliseconds across two runs of 50. An em dash marks an unmeasured combination. The comparison includes each transport. See the [raw samples](evidence/v2/timings.jsonl).

| Task | Standard mailbox | Active polling | Active + notifications | Adaptive + notifications | PowerShell 7 on Windows | Ubuntu Bash |
|---|---:|---:|---:|---:|---:|---:|
| Location | 69.45 / 75.95 / 76.72 | 23.78 / 29.25 / 35.74 | 21.75 / 27.73 / 33.53 | 16.89 / 24.40 / 29.62 | 0.84 / 1.05 / 1.19 | 0.19 / 0.23 / 0.31 |
| Last two lines | 69.55 / 75.76 / 81.56 | 23.95 / 30.42 / 34.66 | 22.63 / 28.96 / 31.01 | 17.79 / 22.66 / 27.06 | 1.32 / 1.70 / 2.74 | 1.02 / 1.25 / 1.29 |
| Find FAIL | 69.41 / 75.40 / 80.78 | 23.94 / 29.79 / 30.43 | 22.70 / 27.75 / 30.62 | 17.80 / 22.65 / 25.64 | 1.20 / 1.48 / 2.64 | 1.19 / 1.52 / 1.62 |
| SHA-256 | 69.47 / 75.49 / 80.74 | 23.88 / 29.66 / 35.42 | 22.22 / 28.50 / 29.47 | 17.50 / 21.41 / 27.87 | 1.05 / 1.38 / 1.64 | 1.36 / 1.65 / 1.79 |
| Tail + find + hash | 69.90 / 77.17 / 81.33 | 24.37 / 30.66 / 35.24 | 24.74 / 32.11 / 34.58 | 19.97 / 26.82 / 30.07 | 2.23 / 2.79 / 2.98 | 3.19 / 3.61 / 3.83 |
| Source search | 74.58 / 80.44 / 82.86 | 29.40 / 35.01 / 36.19 | 26.28 / 32.19 / 35.18 | 21.99 / 30.44 / 35.97 | 4.76 / 9.22 / 11.51 | 2.24 / 2.56 / 2.91 |
| Fresh location | — | 234.49 / 251.41 / 262.35 | — | 231.67 / 246.23 / 257.55 | 174.78 / 195.05 / 203.48 | 110.41 / 127.05 / 132.86 |

### Same five results in one submission

All three shells must return the last two lines, the two matching lines and the same SHA-256 digest, in that order. Brick also returns the boundaries, schema and outcome of each read. The two host shells return console text. The byte counts use different representations. Brick’s column counts row JSON plus separators as recorded in `page_bytes`. Host counts cover trimmed UTF-8 console output. The counts exclude envelopes, receipts, mailbox overhead and the host harness marker.

| Shell | Characters | Median result bytes | Submitted command |
|---|---:|---:|---|
| Brick 2 | 70 | 859 | `read last 2 from app.log also search FAIL in app.log also hash app.log` |
| PowerShell | 134 | 119 | `Get-Content app.log -Tail 2; Select-String -SimpleMatch FAIL app.log \| Select-Object -ExpandProperty Line; (Get-FileHash app.log).Hash` |
| Bash | 59 | 128 | `tail -n 2 app.log; grep -nF FAIL app.log; sha256sum app.log` |

## Inside the guest

The same active polling samples give two nested measurements for warm work. **Engine** includes parsing, validation and evaluation through the result page. **Guest pipe** also includes the broker's input encoding, transport to the running process, reply encoding and decoding. The fresh row measures the guest's one-shot process instead of the pipe. First row is the median time to the first internal item of the first step. RSS is the highest process high-water mark observed, in MiB. It is cumulative within a session.

| Task | Engine p50 / p95 / p99 | Guest pipe or process p50 / p95 / p99 | Median parse | Median first row | Median CPU | Peak RSS |
|---|---:|---:|---:|---:|---:|---:|
| Location | 0.85 / 1.36 / 2.33 | 2.30 / 4.34 / 7.14 | 0.06 | 0.09 | 1.10 | 88.09 |
| Last two lines | 1.56 / 1.95 / 2.08 | 3.02 / 4.77 / 6.62 | 0.10 | 0.55 | 1.85 | 88.09 |
| Find FAIL | 1.60 / 2.06 / 3.02 | 3.06 / 5.28 / 6.92 | 0.11 | 0.59 | 1.91 | 88.09 |
| SHA-256 | 1.46 / 1.86 / 2.02 | 2.83 / 4.92 / 6.84 | 0.09 | 0.52 | 1.69 | 88.09 |
| Tail + find + hash | 3.36 / 4.40 / 5.10 | 4.95 / 7.12 / 8.30 | 0.18 | 0.55 | 3.57 | 88.09 |
| Source search | 5.29 / 6.71 / 7.69 | 6.86 / 8.35 / 10.54 | 0.12 | 3.92 | 5.56 | 88.09 |
| Fresh location | 4.96 / 5.97 / 6.31 | 216.58 / 233.29 / 243.22 | — | — | 5.25 | 67.82 |

The raw file groups observations by mode, task and pass. The arrays are aligned. `index` is the original zero-based position within the pass, shared by both host shells. The keys `stock`, `release`, `notify` and `burst` identify the standard mailbox, active polling, active polling with host notifications and adaptive polling with host notifications. A split response has no single pipe duration. Such a sample remains in the wall and engine distributions. The pipe cell indicates its sample count when below 100. `pwsh` and `bash` are native shell timings. `ok` records the check on every sample. Times ending in `_ms` use milliseconds.

## Performance targets

These are the [original objectives](plan.md#how-to-know-brick-is-better). Each p95 is the 95th ordered observation out of 100. A target requires a value strictly below its limit, all expected timings and all correct outcomes. The source search returns a single matching line on the first page. The adaptive exchange uses experimental polling and Windows directory notifications. This table tests specific goals on this machine.

| Channel | Task | Observations | Limit (ms) | p95 (ms) | Result |
|---|---|---:|---:|---:|---|
| Guest pipe | Last two lines | 100 | 10 | 4.77 | Met |
| Guest pipe | Source search | 100 | 50 | 8.35 | Met |
| Guest process | Fresh location | 100 | 250 | 233.29 | Met |
| Adaptive exchange | Location | 100 | 50 | 24.40 | Met |
| Adaptive exchange | Last two lines | 100 | 50 | 22.66 | Met |
| Adaptive exchange | Find FAIL | 100 | 50 | 22.65 | Met |
| Adaptive exchange | SHA-256 | 100 | 50 | 21.41 | Met |
| Adaptive exchange | Tail + find + hash | 100 | 50 | 26.82 | Met |
| Adaptive exchange | Source search | 100 | 50 | 30.44 | Met |

## Larger fixtures and full output

Another 1,000 samples with 0 failed checks used the adaptive test worker and Windows notifications. The corpus includes 50,000 UTF-8 lines (700,000 bytes), a long row and a tree of 1,024 visible and 16 hidden files. Each request had a warm-up on each boot. Bytes show median input charged by Brick. Index construction happened during warm-up. [Measurements](evidence/v2/scale.jsonl) · [Commands and checks](../../scripts/brick/bench_scale.py)

| Task | Engine p50 / p95 / p99 | Wall p50 / p95 / p99 | Bytes read | Peak RSS (MiB) |
|---|---:|---:|---:|---:|
| Five results using saved values | 4.48 / 5.65 / 6.25 | 21.47 / 28.02 / 32.68 | 147 | 84.80 |
| Read through a limit of three lines | 1.68 / 2.48 / 2.79 | 18.33 / 25.10 / 32.37 | 42 | 84.80 |
| Lines 49,991–50,000 | 1.74 / 3.22 / 3.68 | 18.42 / 23.47 / 27.59 | 140 | 84.80 |
| Last two lines with absolute numbers | 1.49 / 2.36 / 3.85 | 18.16 / 25.70 / 32.79 | 28 | 84.80 |
| Seven bytes across character boundaries | 1.40 / 2.06 / 2.51 | 17.82 / 23.01 / 25.88 | 7 | 84.80 |
| Literal search with no matches | 3.87 / 5.13 / 6.70 | 20.79 / 29.96 / 47.52 | 700,000 | 84.80 |
| Single 40,002-character line | 1.37 / 2.60 / 3.06 | 36.75 / 44.69 / 50.31 | 40,007 | 84.80 |
| Count visible files under 16 tiers | 108.95 / 164.87 / 172.25 | 136.58 / 195.28 / 220.55 | 0 | 84.80 |
| Expose and count one tier | 7.82 / 10.31 / 11.01 | 24.64 / 32.69 / 38.29 | 0 | 84.80 |
| Check private state and require denial | 0.86 / 1.94 / 3.78 | 17.76 / 25.11 / 28.22 | 0 | 84.80 |

This second version retains the two lines, two matches and digest using named session values. It uses nine stages. The three-stage `also` version above returns the same five results without retaining intermediate values in the session.

```text
read last 2 from app.log then remember as tail; search FAIL in app.log then remember as hits; hash app.log then remember as digest; show value tail then combine with value hits then combine with value digest
```

## Startup and listing changes

The [earlier Brick 2 build](evidence/v2/prior.json) had the same catalogue. Each column has 100 observations from two boots using the same workload order. The earlier observations are separate from the 5,000 release requests. These are comparisons between builds on this machine. Load, caches and scheduling can affect both distributions.

| Measurement | Earlier median / p95 / p99 (ms) | Current median / p95 / p99 (ms) | Median change |
|---|---:|---:|---:|
| Entry point imports and definitions | 37.43 / 41.11 / 43.05 | 22.25 / 24.60 / 25.54 | -40.6% |
| Fresh process through the guest broker | 243.55 / 260.96 / 272.10 | 216.58 / 233.29 / 243.22 | -11.1% |
| Fresh process on the adaptive guest | 246.29 / 265.94 / 273.97 | 217.48 / 229.74 / 235.16 | -11.7% |
| Count visible files under 16 tiers | 207.44 / 372.48 / 377.28 | 108.95 / 164.87 / 172.25 | -47.5% |
| Expose and count one tier | 13.69 / 15.34 / 15.89 | 7.82 / 10.31 / 11.01 | -42.9% |

The active polling guest measured initial imports and definitions at **22.25 ms** median. Loading the core and creating a session took another **30.94 ms**. The first measurement starts within the script, after Python starts and reads its entry point. Neither interval alone measures process launch. The guest broker times the whole request. No timings from different clocks are subtracted.

A fresh query now loads clock and rubbish-management helpers only if it uses them. File listings can omit fields that the next count or projection cannot read. Brick still checks access, visits hidden entries for budgeting, records revisions and rejects stale data. The last two rows measure that work inside the engine.

## Operations Server sampling

During a periodic scan of running processes, Operations Server used to pause accepting clients. [Deterministic tests](../../scripts/brick/test_sampling.py) hold a scan open while an unrelated client connects. They also request statistics from eight threads, test failure and retry, and check shutdown. One worker now takes the periodic sample. Concurrent readers can reuse the same fresh result. Child cleanup still runs in the connection loop.

The [paired adaptive runs](evidence/v2/sampler.json) used the same task order and the same 28 other measured source files. Each column uses two fresh boots, 50 requests per task on each boot. All 1,200 observations are separate from the 5,000 release samples. The paired experiment preceded the final change to graphical Tab completion. The last two columns count requests over 50 ms. These timings include the exchange. Scheduling and host load can vary between boots.

| Task | Before median / p95 / p99 (ms) | After median / p95 / p99 (ms) | Before over 50 ms | After over 50 ms |
|---|---:|---:|---:|---:|
| Location | 16.71 / 22.50 / 61.25 | 17.12 / 23.63 / 26.33 | 3 | 0 |
| Last two lines | 17.78 / 58.06 / 64.54 | 17.88 / 23.90 / 26.51 | 7 | 0 |
| Find FAIL | 17.97 / 54.26 / 61.86 | 17.84 / 23.00 / 28.55 | 6 | 0 |
| SHA-256 | 17.41 / 20.91 / 24.13 | 17.63 / 22.85 / 26.71 | 0 | 0 |
| Tail + find + hash | 19.89 / 24.39 / 60.94 | 20.25 / 25.95 / 27.88 | 2 | 0 |
| Source search | 21.48 / 25.99 / 61.50 | 21.67 / 29.38 / 31.95 | 2 | 0 |
| **All warm requests** | 18.54 / 25.41 / 61.86 | 18.77 / 25.49 / 29.41 | **20** | **0** |

## Exact bulk reads

Every row below covers lines 1 through 5,100 with consecutive line numbers and an exact comparison against this checkout after joining lines with LF. These are verification runs, separate from the timing distributions above. All used the standard controller with a 5 ms poll. See [run metadata](evidence/v2/runs.json).

| Run | Workload | Bridge | Pages | Frames | Sum of engine times (ms) | Wall (ms) |
|---|---|---|---:|---:|---:|---:|
| release1 | proposal | Active polling | 26 | 78 | 222.86 | 927.23 |
| release2 | proposal | Active polling | 26 | 78 | 213.37 | 883.50 |
| releasestock1 | proposal | Standard mailbox | 26 | 78 | 217.04 | 2080.84 |
| releasestock2 | proposal | Standard mailbox | 26 | 78 | 218.62 | 2088.70 |
| matched-fast | matched | Active polling | 26 | 78 | 224.48 | 926.30 |
| matched-stock | matched | Standard mailbox | 26 | 78 | 228.47 | 2091.90 |
| burst1 | matched | Adaptive | 26 | 78 | 237.26 | 868.27 |
| burst2 | matched | Adaptive | 26 | 78 | 212.65 | 844.43 |

## Work required

Each number counts written stages. A skipped guard or refusal still costs a stage. Characters count Unicode code points in the submitted text, including T04’s 51-character input block. The counts exclude transport syntax, submission delimiters between requests, fixtures and independent assertions. The original host commands, including their arguments and utility invocations, are linked by task below.

| Workload | Brick 2 stages | PowerShell stages | Bash stages | Brick 2 characters | PowerShell characters | Bash characters |
|---|---:|---:|---:|---:|---:|---:|
| All 56 attempts | 97 | 113 | 99 | 2,562 | 3,656 | 2,221 |
| 55 common successes | 96 | 112 | 98 | 2,517 | 3,614 | 2,172 |

Brick used 56 submissions in the matched English run. T37 returns both listings in one request with `also`. Bash printed a hypothetical plan in T34. This is the sole excluded attempt on the second line.

| Against | Brick used fewer stages | Equal | More | Shorter text | Equal | Longer |
|---|---:|---:|---:|---:|---:|---:|
| PowerShell | 14 | 37 | 5 | 47 | 0 | 9 |
| Bash | 8 | 40 | 8 | 17 | 0 | 39 |

## Every matched request

The last three columns count stages. The result column shows Brick’s terminal code. Each of the six expected failures includes a check of the relevant data, path or side effect. [First run](evidence/v2/trials.jsonl) and [independent repeat](evidence/v2/repeat.jsonl) record both interfaces, codes for each stage and validation flags.

| Task | English sent to Brick 2 | Result | Brick | PowerShell | Bash |
|---|---|---|---:|---:|---:|
| [T01](trials.md#t01) | `tier` | `location` | 1 | 1 | 1 |
| [T02](trials.md#t02) | `create tier work/inbox/ready with parents` | `committed` | 1 | 1 | 1 |
| [T03](trials.md#t03) | `create "work/notes; v1.txt"` | `committed` | 1 | 1 | 1 |
| [T04](trials.md#t04) | `append text to app.log from input` | `committed` | 1 | 1 | 1 |
| [T05](trials.md#t05) | `read app.log from 2 to 3 with numbers` | `read` | 1 | 3 | 1 |
| [T06](trials.md#t06) | `read last 2 from app.log` | `read` | 1 | 1 | 1 |
| [T07](trials.md#t07) | `hash app.log` | `hashed` | 1 | 1 | 1 |
| [T08](trials.md#t08) | `create app.log` | `already_exists` | 1 | 1 | 2 |
| [T09](trials.md#t09) | `copy app.log to old.log then compare app.log with old.log` | `equal` | 2 | 3 | 2 |
| [T10](trials.md#t10) | `replace "503" with "504" in app.log` | `committed` | 1 | 2 | 1 |
| [T11](trials.md#t11) | `compare old.log with app.log` | `different` | 1 | 3 | 1 |
| [T12](trials.md#t12) | `replace "ERROR" with "FAIL" in app.log; read app.log` | `match_count` | 2 | 4 | 6 |
| [T13](trials.md#t13) | `replace all "ERROR" with "FAIL" in app.log then read app.log` | `read` | 2 | 3 | 2 |
| [T14](trials.md#t14) | `move "work/notes; v1.txt" to work/inbox/ready/brief.txt then open tier work/inbox/ready` | `listed` | 2 | 2 | 2 |
| [T15](trials.md#t15) | `search files "*.txt" in work` | `listed` | 1 | 1 | 1 |
| [T16](trials.md#t16) | `search all api ERROR in old.log` | `searched` | 1 | 1 | 2 |
| [T17](trials.md#t17) | `search "error api" in old.log matching case` | `searched` | 1 | 1 | 1 |
| [T18](trials.md#t18) | `search "5[0-9][0-9]$" in app.log as a pattern` | `searched` | 1 | 1 | 1 |
| [T19](trials.md#t19) | `search absent in old.log` | `searched` | 1 | 1 | 1 |
| [T20](trials.md#t20) | `read app.log giving lines then count by first word then sort by count descending` | `sorted` | 3 | 4 | 4 |
| [T21](trials.md#t21) | `list files in work recursively then sort by size descending then take 2 then keep name and size` | `transformed` | 4 | 3 | 3 |
| [T22](trials.md#t22) | `search FAIL in app.log then keep text then save as fails.txt` | `committed` | 3 | 3 | 1 |
| [T23](trials.md#t23) | `copy *.log to archive then open tier archive` | `listed` | 2 | 2 | 2 |
| [T24](trials.md#t24) | `copy tier archive to mirror then compare archive with mirror` | `equal` | 2 | 2 | 2 |
| [T25](trials.md#t25) | `delete old.log then restore last deletion then read last 1 from old.log` | `read` | 3 | 3 | 3 |
| [T26](trials.md#t26) | `read names.txt giving lines then remove duplicates then sort by text` | `sorted` | 3 | 2 | 1 |
| [T27](trials.md#t27) | `read costs.csv as a table then sum credits` | `aggregated` | 2 | 2 | 1 |
| [T28](trials.md#t28) | `check json config.json` | `valid` | 1 | 2 | 1 |
| [T29](trials.md#t29) | `check syntax src/probe.py` | `checked` | 1 | 1 | 1 |
| [T30](trials.md#t30) | `check syntax src` | `syntax_error` | 1 | 1 | 1 |
| [T31](trials.md#t31) | `run src/probe.py behind then wait for it up to 30 seconds then read its log` | `log` | 3 | 2 | 3 |
| [T32](trials.md#t32) | `change tier missing then create guard.txt; check file guard.txt` | `not_found` | 3 | 3 | 3 |
| [T33](trials.md#t33) | `create app.log if missing then read last 1 from app.log` | `read` | 2 | 3 | 2 |
| [T34](trials.md#t34) | `copy app.log to archive/next.log as a preview` | `preview` | 1 | 1 | 1 |
| [T35](trials.md#t35) | `pack archive as logs.tar then list contents of logs.tar` | `verified` | 2 | 2 | 2 |
| [T36](trials.md#t36) | `start repository in repo then stage repo/note.txt then show changes in repo` | `changes` | 3 | 3 | 3 |
| [T37](trials.md#t37) | `expose tier work also open tier work` | `collected` | 2 | 2 | 2 |
| [T38](trials.md#t38) | `set environment BRICK_STUDY to "test" then show environment BRICK_STUDY` | `environment` | 2 | 2 | 2 |
| [T39](trials.md#t39) | `help read` | `help` | 1 | 1 | 1 |
| [T40](trials.md#t40) | `search "WARN db" in app.log with 1 line around` | `searched` | 1 | 1 | 1 |
| [T41](trials.md#t41) | `read app.log from byte 1 to 12` | `read` | 1 | 1 | 1 |
| [T42](trials.md#t42) | `open tiers work up to 2 levels` | `listed` | 1 | 1 | 1 |
| [T43](trials.md#t43) | `write in "café; 東京" unicode.txt then read unicode.txt` | `read` | 2 | 2 | 2 |
| [T44](trials.md#t44) | `read unicode.txt as text then remember as greeting then show value greeting twice` | `value` | 3 | 2 | 2 |
| [T45](trials.md#t45) | `list operations` | `operations` | 1 | 2 | 2 |
| [T46](trials.md#t46) | `show details work` | `details` | 1 | 2 | 2 |
| [T47](trials.md#t47) | `list files in archive matching "*.log" then read first 1 from each` | `read` | 2 | 3 | 1 |
| [T48](trials.md#t48) | `write in "changed" mirror/app.log then compare archive with mirror` | `different` | 2 | 2 | 2 |
| [T49](trials.md#t49) | `compare absent.txt with app.log` | `not_found` | 1 | 3 | 1 |
| [T50](trials.md#t50) | `check file absent.txt` | `checked` | 1 | 1 | 1 |
| [T51](trials.md#t51) | `copy old.log to clash then copy *.log to clash; open tier clash` | `already_exists` | 3 | 7 | 5 |
| [T52](trials.md#t52) | `write in "\|keep\|" bars.txt then read bars.txt` | `read` | 2 | 2 | 2 |
| [T53](trials.md#t53) | `read "log"` | `read` | 1 | 1 | 1 |
| [T54](trials.md#t54) | `write "ready" to a.txt and b.txt and c.txt as lines` | `committed` | 1 | 1 | 2 |
| [T55](trials.md#t55) | `change tier work then create trial.txt then return to previous tier then tier` | `location` | 4 | 4 | 3 |
| [T56](trials.md#t56) | `search FAIL in archive then keep name then remove duplicates` | `transformed` | 3 | 2 | 2 |

T04 used this literal block with a final LF after the fourth line.

```text
INFO start
ERROR api 503
WARN db 210
ERROR api 502
```
