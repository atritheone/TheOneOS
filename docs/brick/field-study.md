# Brick, PowerShell and Bash in practice

> **Historical baseline · 22 December 2026.** See the [implemented shell](README.md), [current reference](reference.md) and [new VM results](release.md). Source line numbers below refer to the original checkout.

**22 December 2026** · [Plan](plan.md) · [All commands](trials.md) · [Current Brick](current.md) · [Proposals](directives.md)

Brick was economical when the operation already had a name. A numbered range, an unambiguous replacement and a whole-batch collision check all took fewer characters than their PowerShell equivalents. The sharpest cost came **between** directives. A search could find the right rows but could not pass them to a file, a calculation or another directive. A failed step did not stop a write.

## Results

| Outcome on the 56 chosen tasks | Brick JSONL | PowerShell | Bash |
|---|---:|---:|---:|
| Achieved directly with the submitted commands | 30 | 56 | 55 |
| Achieved after a workaround or follow-up | 6 | 0 | 0 |
| Requested operation missing or unsuccessful in this setup | 20 | 0 | 1 |

Scoring uses the requested outcome. A correct refusal earns credit. A zero exit with the wrong contents does not. “Direct” permits a planned sequence, including a pipeline or guard. “Workaround” required a failed attempt, another inspection or adapting a later command to a prior result. A gap includes a partial answer, such as printing a file when asked to validate it. The Bash preview in [T34](trials.md#t34) only printed the intended action. PowerShell's `-WhatIf` consulted the actual command. Neither PowerShell nor Bash offers the same guarantee on every tool.

The set deliberately includes editing, data handling and orchestration problems. Use it as an engineering checklist. No model was scored. Choice of commands, use of aliases, operating system and installed software affect these numbers. The [transcripts](evidence/trials.jsonl) let a reader rescore them.

| On the 30 direct Brick successes only | Brick | PowerShell | Bash |
|---|---:|---:|---:|
| Written commands or stages | **53** | 61 | 56 |
| Input characters | 1,302 | 2,018 | **1,273** |
| Tasks where Brick used fewer / equal / more stages | — | 9 / 18 / 3 | 6 / 20 / 4 |

One occurrence of a directive, cmdlet, utility or shell built-in counts once, including pipeline stages, nested commands, tests and both written branches. Pure assignments, method calls, redirects, keywords, loops and implicit repetition don't add stages. Process count, API calls and tokens are separate metrics. T45 limited host output with a second stage. T12 and T51 explicitly included checks in the host commands. The sums are sensitive to those choices. All command counts appear in [the task log](trials.md).

### Where the difference matters

| Job | Brick today | What the comparison showed |
|---|---|---|
| Read rows 2–3 with numbers | `read app.log from 2 to 3 with numbers` | One stage vs three PowerShell stages or a small awk expression. |
| Replace ERROR only when unique | `replace "ERROR" with "FAIL" in app.log` | Refused two hits. The hosts needed a guard. This is a useful default to retain. |
| Copy a set of logs into a collision | `copy *.log to clash` | Preflight failed before app.log appeared. Both hosts needed explicit checks for the whole set. These checks are not race-free transactions. |
| Create a path three levels deep | Three `create tier` directives | One `New-Item` or `mkdir -p`. |
| Append four lines | Four `write in` directives in one submission | One host command. One-shot Brick also accepted a quoted literal newline. An equivalent multiline session submission went to the VM's conversation route. |
| Find context | Search, read hit number, issue a range read | `Select-String -Context` and `grep -C` returned the window immediately. |
| Extract and save | `search FAIL in app.log` printed lines 2 and 4 | Only the hosts created fails.txt from the matching content without copying text by hand. |
| Aggregate data | `read costs.csv` displayed three rows | `Import-Csv` plus `Measure-Object` and a simple awk sum returned 66. A host AI answering a document question is a different path from a native directive. |
| Compare trees | `compare archive with mirror` reported one differing path | Useful output, but the same `failed` code also covered invalid inputs. Bash diff distinguished return codes 1 and 2. |
| Guard a change | `change tier missing; create guard.txt` | A marker appeared in the original tier. PowerShell and Bash `&&` skipped creation. Semicolons in those shells also mean sequencing. Brick lacks the equivalent conditional chain. |
| Run a program | `run software.py behind` | The exact example failed in both VM interfaces with a generic Operations error. The same print-only workload returned 4729 on the hosts. |

PowerShell's useful models are [object pipelines](https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.core/about/about_pipelines?view=powershell-7.5), [conditional pipeline chains](https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.core/about/about_pipeline_chain_operators?view=powershell-7.5) and [preview on supporting commands](https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.core/about/about_commonparameters?view=powershell-7.5#-whatif). Bash combines byte streams, redirection, conditional lists and job control with independent tools, as described in the [Bash manual](https://man7.org/linux/man-pages/man1/bash.1.html). Brick can offer explicit record types and byte streams in English, with service-owned permissions and results for every step.

## What was actually run

* PowerShell **7.7.0** via `pwsh` on Windows 10 build 19045, with a private local temporary directory. Ubuntu 24.04.5 on WSL2 ran GNU Bash **5.2.21** on its Linux temporary filesystem. These were local runs on the same PC.
* A fresh snapshot and linked VirtualBox clone used the project's [VM harness](../../scripts/VM%20TESTING.md), with the current build source over the validated VDI, a normal test desktop login, a disconnected virtual network adapter and the fixed test bridge. No model worker was attached. The test driver supplied commands, collected events and timed them. No guest helper script performed shell work. The original VM stayed off. Both derivative machines were removed.
* The guest reported **0.32a**, Python 3.14.7 and role `master`. The checkout's version file said **0.33**. This was a verified source overlay on that guest image. The checkout was at `7782da1873ec384bb0e480772d650b6bc3800082` with pre-existing GODDESS work. Guest `show details` matched local SHA-256 for Brick, Search and Operations Server. Brick was 675,766 bytes, digest `198389bcad271e3716808568b6934687a928ba03c7c7dc2c7261ad1a916706f1`.
* Only available shell commands solved the tasks. “Bash” includes installed GNU utilities, awk, json_pp, Git and tar. PowerShell used cmdlets, expressions, Git and tar. Both used the installed Python compiler CLI for syntax tests and launched the same one-line `print(4729)` program as the workload. Python 3.14.11 on Windows and 3.12.3 in WSL wrote cache files when compiling. Brick checked syntax without executing the program. No fallback program supplied a missing Brick feature. No package installs, remote repositories or network requests were needed for the matched set.
* The 56 tasks ran in order in each shell. A preliminary run exposed an encoding failure in the host logger and routing ambiguity in a tree comparison. The scored pass used UTF-8 logging, a fresh workspace and qualified comparison paths. The PS wildcard guard also needed `$_.Name` rather than interpolating a FileInfo object's entire path. The run used the corrected commands. Counts cover the final submitted solutions with recorded follow-ups. Exploratory attempts are excluded.
* The [fixtures](evidence/fixtures.json) give the input data, timing commands and hashes. The four-line LF log was 51 bytes before and 49 after. Independent checks confirmed the same SHA-256 on all three platforms before and after editing. Other text checks compare logical lines unless explicitly testing bytes. The PS hidden attribute was set for parity with a Unix dot file.

### How to repeat it

1. Use a new private directory on each host and a fresh disposable guest following the project's test setup. The local VM test scripts and fixtures are excluded from Git. Use the currently deployed `brick.py session --jsonl` through the Operations bridge after test login. Wait for `ready`, create and enter a private test tier. Keep one process open per shell.
2. Run [T01–T14](trials.md#t01), then create each tier in `before15.tiers` in order. For `before15.files` append each listed string as one UTF-8 LF-terminated line. Use `write in` with single-quoted content in Brick. Apply the Windows hidden attribute to work/.hidden. Continue T15–T56. Use a unique frame ID for every Brick line. Wait for the matching terminal event. Keep the sequence even after expected refusals. Treat all paths as disposable.
3. Verify actual contents, error streams, individual step outcomes and the two log digests. The comparison uses `session` for the matched trials and independent `execute` probes. Avoid `!` except in the explicit test of the VM-only directive override. A session must keep stdin available for protocol frames.
4. Run the timing commands in [fixtures.json](evidence/fixtures.json) against the edited app.log, then against the verified Brick source. Keep source copies on each host's native filesystem. Use an already booted guest. Retain failed and high-latency samples. See the measurement notes below.
## Response time

**Median / p95 in milliseconds as seen by the calling agent.** Each row has 25 verified observations per shell after two discarded warm-ups per condition. Percentiles use nearest rank. The [measurements](evidence/timings.jsonl) include every retained sample.

| Request | Brick via VM | PowerShell via pipe | Bash via WSL pipe |
|---|---:|---:|---:|
| Warm location | 133.9 / 144.9 | 1.21 / 1.82 | 0.35 / 0.46 |
| Warm last two lines | 134.2 / 144.3 | 1.54 / 2.10 | 1.45 / 1.76 |
| Warm search for FAIL | 133.7 / 140.8 | 1.60 / 2.27 | 1.64 / 1.83 |
| Warm SHA-256 | 133.0 / 138.5 | 1.24 / 1.95 | 1.81 / 2.09 |
| Warm ten tail reads in one request | 136.2 / 178.6 | 5.38 / 8.03 | 9.02 / 9.67 |
| Warm tail + search + digest together | 135.3 / 249.9 | 2.32 / 3.05 | 3.74 / 4.36 |
| Fresh process, location | 659.4 / 733.6 | 171.9 / 178.6 | 102.7 / 116.3 |
| Fresh process, tail + search + digest | 678.8 / 741.1 | 193.9 / 206.7 | 109.0 / 117.5 |

Warm host timings go from writing commands to reading a completion marker over a persistent process pipe. The WSL process stayed open. Fresh timings include process launch and exit. Ubuntu was already running. Brick fresh processes always start at `1/`, so the workflow included `change tier`. Timings include different output formats. The clock was a monotonic client counter. Warm workload order was shuffled, with Brick, PowerShell then Bash measured serially within each workload.

Brick used the deployed test-agent share, Operations broker and JSONL send/poll protocol. The host checked the share every 5 ms. The guest worker sleeps 50 ms after processing and 150 ms when idle in the local `guestadditions.py`. **145 of 150** warm Brick trials needed one additional poll, three needed two and two needed none. Even a trivial `tier` paid this cost. Adding three individual medians gives about 401 ms versus 135 ms for the combined observation. That sum estimates the cost of three round trips. Only the combined workflow was timed as a unit.

Inside the guest, one-shot agent timing around the broker measured medians of **560.9 ms** for location and **588.5 ms** for the three-operation workflow. This includes process startup, execution and collection. In 11 additional shuffled guest batches, changing tier and asking for location once took 560.5 ms median, 100 locations took 553.7 ms, 100 small tail reads took 611.5 ms and 10 searches took 818.0 ms. The location inversion illustrates the noise floor. Search launches a separate helper each time. Profile that path before choosing an optimisation. These measurements cannot isolate interpreter cost or rank native engines.

### The real source file

We also timed the same Brick source on each filesystem. Results are warm medians in ms, 15 verified samples after two warm-ups. Brick's range included numbers. The other two selected the same content without numbers.

| Job | Brick | PowerShell | Bash |
|---|---:|---:|---:|
| Locate `def checksyntax(` at line 20,166 | 144.2 | 4.62 | 2.64 |
| Read lines 20,128–20,165 | 144.8 | 78.87 | 2.35 |
| Read the last five lines | 139.9 | 2.01 | 1.41 |
| SHA-256 | 151.6 | 2.07 | 2.15 |

The PowerShell expression materialised the first 20,165 lines. Other access patterns can be faster. The timings describe the recorded commands.

**Large read.** For a request for lines 1 through 5,100, both host commands returned all 5,100. Brick's numbered one-shot result kept 5,000 display entries including a trailing blank. It started on line 102. JSONL started at the same line, ended partway through 364 and still reported success. A separate 9,015-byte test file lost its end marker in a warm read but `read last 1` recovered it. A chain of 600 `tier` directives produced a terminal `ok` with `truncated: true` and no step results. These are three different loss mechanisms.

**Verified workaround.** Fifty-one numbered range requests of 100 lines, ending at 5,100, recovered all lines without mismatches. Including transport they totalled 7,719.148 ms. Reassembling with LF gave `bc53ee28df267ae1fc4c11932617a8d71d2409500b03ac9e54eb8dddab009e2b`. [Per-page observations](evidence/reading.jsonl) include lengths and times. This workaround depends on line length and a stable source. A cursor with revision checks and explicit boundaries would remove both guesses.

## What the implementation explains

| Evidence | Interpretation and action |
|---|---|
| [Registry](current.md) | 105 canonical directives, 79 aliases, 136 registered forms, 10 categories. 97 eligible for headless dispatch, 8 GUI-only. 42 carry grammar metadata. Headless eligibility alone does not establish that an operation works. |
| [Dispatch](../../source/build%20software/brick/brick.py#L11736) | Longest case-folded registered prefix wins. `shlex.split` strips quote provenance. On a parse error the dispatcher falls back to whitespace splitting. In `execute`, an unclosed quote created a file whose name included the quote and the remainder of the chain. `read "log"` selected the operation reader. `read ./log` worked. |
| [Submission routing](../../source/build%20software/brick/brick.py#L14707) | With `T1OS_VM_TEST` enabled the session classifies the entire submission before running it. `copy tier base to other; compare base with other` was routed to GODDESS because other did not yet exist. A listing showed only base. Qualifying the paths with `./` worked, as did the bare comparison after creation. One-shot execution of the equivalent chain succeeded. This routing observation is specific to test mode. |
| [Semicolons](../../source/build%20software/brick/brick.py#L12035) | Unquoted separators sequence all segments. No dataflow or success gate. In the guest `create go.txt && create next.txt` created **one** file with the symbols in its name. `create conditional.txt if missing` also created that entire name. |
| [Results](../../source/build%20software/brick/brick.py#L11686) and [display](../../source/build%20software/brick/brick.py#L8351) | Legacy handlers can signal through colours, return values or printed text. Bare `create`, `create tier`, `change tier`, `search` and `run` all prompted for arguments but returned `done` in one successful one-shot chain. Of 97 native per-directive results in T01–56, only the wildcard copy contained nonempty `items` or `data`. Outside that set, `python status` also provided structured data. |
| [Headless I/O](../../source/build%20software/brick/brick.py#L12073) | One-shot captures screen, stdout and stderr and checks error prefixes. Session output takes only the first 8,192 characters of a 5,000-entry scrollback. Beyond 48 KiB of encoded event length the session substitutes a minimal truncated frame. The JSONL reader allows 16 KiB lines, 4,096 characters of submission text and 8,192 distinct IDs. Reusing an ID returned `duplicate_id`. A new ID replayed the append. |
| [Files](../../source/build%20software/brick/brick.py#L16904) and [search](../../source/build%20software/search/search.py#L105) | `write in` creates if needed, appends a line and fsyncs. It can strip surrounding bars or quotes. `read last` scans forward into a deque. Content search folds case even for `exact`. Name wildcards and literal content have different semantics. Search skips binary files and files over 16 MiB and caps matches at 2,000. |
| [Compare](../../source/build%20software/brick/brick.py#L19842) and [replace](../../source/build%20software/brick/brick.py#L19941) | Comparison can hash files, render a unified diff or compare tier manifests, with a 500-line or row display limit. Replacement checks cardinality, writes a temporary file, fsyncs it and renames it. Quoted `"all"` was still taken as a modifier. The single-file safeguard does not cover multiple edits. |
| [Syntax](../../source/build%20software/brick/brick.py#L20128) | `syntaxpaths` accumulates files in a directory but falls through. `return found` appears after `return None` inside `directivespec`. A single valid file passed, the tier reported no Python files, and the nested bad file independently failed at line 1, column 9. The [development diagnostic](../../source/build%20software/brick/brick.py#L22263) tests an individual file. |
| [Launch](../../source/build%20software/brick/brick.py#L6428) and [Operations](../../source/build%20software/operations/operationsserver.py#L1543) | Foreground execution requires a console. Behind execution requests a catalogue launch using Runner for user Python. Operations checks session ownership. Brick collapses a non-OK reply to `None`. A missing desktop association is plausible, but the exact rejection was not exposed. No conclusion about graphical Runner follows from this result. |
| [Wait](../../source/build%20software/brick/brick.py#L18252) | JSONL rejects `wait for` and `follow log` along with account prompts and `read -`. One-shot `wait for 1` located a live operation then returned `name 'stoppable' is not defined`. The copied log code also refers to `f`. Fix both paths and test a real running operation. |
| [Assistant proposals](../../source/build%20software/brick/brick.py#L14951) | The existing pilot validates a directive and argument list, checks scope and expiry, and records a tool result before summarisation. Preserve those boundaries. A conversation worker was deliberately absent from these shell tests. |

The [probe ledger](evidence/probes.jsonl) includes nine successful built-in diagnostic invocations, with 29 checks inside `test directives`. The focused suites overlap those checks. Their passing status coexists with the defects above.

## Recovery

`delete` sends items to rubbish. `destroy` is permanent. After `delete carry.txt`, `list rubbish` worked in the original tier, but `restore carry.txt` there failed with “not in rubbish”. The tested recovery was

```text
change tier 1/.rubbish
restore carry.txt
change tier back
read carry.txt
```

It returned `keep this`. The success message travelled on the diagnostic stream. `change tier back` prefers a real child named back and otherwise swaps with the previous tier. Use an explicit saved location for unattended recovery. Preserve the rubbish identifier as part of the deletion result.

## A two-file maintenance job

A second experiment placed `port = 7001` in project/api.py, project/lib/settings.py and project/example.txt. The job was to change only Python files, verify syntax and show the changed paths. All three achieved it. Then the second Python file acquired a duplicate line. The next edit had to reject the whole batch if **any** file did not have exactly one match.

```text
copy tier project to before
search exact "port = 7001" in project
replace "port = 7001" with "port = 7002" in project/api.py
replace "port = 7001" with "port = 7002" in project/lib/settings.py
check syntax project/api.py
check syntax project/lib/settings.py
compare before with project
read project/example.txt
```

The comparison showed exactly api.py and lib/settings.py. The text example stayed at 7001. For the second pass the same two sequential replacements targeted 7002 → 7003. Brick changed api.py and refused settings.py. `compare before2 with project` showed one changed path. Reversing that edit and comparing again proved recovery.

The host runs used a preflight across the whole set. The important commands were

```powershell
$files = Get-ChildItem project -Recurse -File -Filter *.py
$invalid = $files | Where-Object { (Get-Content $_ -Raw).Split('port = 7002').Count -ne 2 }
if ($invalid) { Write-Warning "aborted at $($invalid.Name)" } else {
    foreach ($file in $files) {
        (Get-Content $file -Raw).Replace('port = 7002','port = 7003') | Set-Content $file -NoNewline
    }
}
git diff --no-index --quiet before2 project
```

```bash
mapfile -d '' files < <(find project -name '*.py' -type f -print0)
valid=true
for f in "${files[@]}"; do
    [ "$(grep -oF 'port = 7002' "$f" | wc -l)" -eq 1 ] || { echo "aborted at $f"; valid=false; break; }
done
if "$valid"; then sed -i 's/port = 7002/port = 7003/g' "${files[@]}"; fi
diff -qr before2 project
```

Both reported the ambiguous settings file and identical trees. The explicit checks protect this static fixture. They do not prevent another writer racing between check and use. Today Brick can also inspect every file in separate requests before editing. A native revision-bound change set would enforce the rule consistently and give a recovery record.

## Evidence conventions

[Trials](evidence/trials.jsonl) preserve the three inputs, written stage counts, grade, intended spelling, observed output excerpts, native codes and Brick step results. [Probes](evidence/probes.jsonl) cover additional diagnostics, including negative controls. Empty result fields, IDs, host-specific paths and host process names are omitted or normalised. Each native result retains its `ok` boolean. Empty `items` and `data` are omitted. The excerpts trim presentation whitespace. PowerShell error counts and last native status describe different channels. Bash shows the final function status. Inspect intermediate results and the verified filesystem outcome. Timing records measure only the named timing experiments.
