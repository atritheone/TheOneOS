# One task, three shells

[Quick start](README.md) · [Release report](release.md) · [Timings](measurements.md) · [Local model experiment](assessment.md)

These are the 56 matched Brick 2 requests and the original commands run on PowerShell 7 for Windows and Bash in Ubuntu WSL. The examples share state. Run only in the [disposable fixtures](../../scripts/brick/README.md). Some operations change files or launch programs. All six intended refusals passed. Bash’s T34 printed a proposed copy and did not meet the preview requirement.

## Command cost for an AI

The table counts **tokens in the command inputs** using the local Gemma 4 E4B vocabulary. Each submission is counted independently without a chat template, start token, transport wrapper, prompt, help, response, retry or cache. T04 includes the attached text. The same 56 tasks can be sent to Brick as English or as typed calls. The typed column uses the compact JSON value of `call` with explicit steps and links, including the first `start`.

| Workload | Brick English | Brick typed | PowerShell | Bash |
|---|---:|---:|---:|---:|
| All 56 attempts | 674 | 2,415 | 1,146 | 824 |
| 55 common successes | 661 | 2,381 | 1,132 | 805 |

| English Brick input against | Fewer tokens | Same | More |
|---|---:|---:|---:|
| Brick typed | 56 | 0 | 0 |
| PowerShell | 54 | 0 | 2 |
| Bash | 34 | 6 | 16 |

A common use for the typed interface is to let the caller build the JSON after the model has selected an action and supplied its operands. In that arrangement the model need not generate the repeated keys or links. Raw token counts cannot predict correct tool choice or the total cost of a completed task.

### How much reference material fits

The local model experiment allowed 4,096 context tokens. A compact copy of the entire [catalogue](evidence/v2/catalogue.json) costs 42,297 tokens. Two selected JSON Schemas together for `files.read` and `files.hash` cost 1,451 tokens. Their two introductory examples cost 17. Examples are shorter and omit validation rules. Keep the full catalogue in the client and give the model the relevant choices.

The [counts](evidence/v2/tokens.json) record the model, tokenizer and exact input fingerprints. The [measurement script](../../scripts/brick/command_cost.py) uses the installed offline tokenizer. It checks separated inputs against nine individual tokenisations, including a literal LF block. This pass uses vocabulary lookup only and generates no model replies.

### The cost of returning five values

On an independent guest fixture, the client checked every group and the successful receipt. It then prepared three compact JSON arrays inside one outer array for a model. The last two variants return exactly the same four lines and SHA-256 value. They omit file names, line positions and revision details. Keep those fields when a later step needs to cite or edit the source.

| What reaches the model | Input tokens | Result bytes | Result tokens | Combined tokens |
|---|---:|---:|---:|---:|
| Short command, all row fields | 20 | 791 | 352 | 372 |
| Longer command, Brick selects fields | 32 | 180 | 109 | 141 |
| Short command, client selects fields | 20 | 180 | 109 | 129 |

```text
read last 2 from app.log also search FAIL in app.log also hash app.log
read last 2 from app.log then keep text also search FAIL in app.log then keep text also hash app.log then keep sha256
```

The third option reduces model context while still sending the complete rows to the client. All three omit transport, receipts, tool definitions and chat formatting from the token count. Input and result are tokenised separately. No model ran. These numbers depend on the exact paths and revision strings. [Captured rows](evidence/v2/result-cost.json) · [Client and measurement](../../scripts/brick/result_cost.py)

## Look up a task

Stages count written directives or utility invocations. The two Brick forms use the same stages. Each task’s link opens the original result, including any Brick 1 workaround. The terminal code comes from the [new checked run](evidence/v2/trials.jsonl).

**Location, creation and exact edits**

* [T01 · Show the current working location.](#t01)
* [T02 · Create the missing path work/inbox/ready.](#t02)
* [T03 · Create a file with spaces and a semicolon.](#t03)
* [T04 · Append four LF-terminated log lines in order.](#t04)
* [T05 · Read lines 2–3 with original line numbers.](#t05)
* [T06 · Show the last two lines.](#t06)
* [T07 · Obtain the SHA-256 of the log.](#t07)
* [T08 · Reject creation over an existing log without changing it.](#t08)
* [T09 · Copy the log and check byte equality.](#t09)
* [T10 · Change the known single 503 to 504.](#t10)
* [T11 · Report the removed and added lines.](#t11)
* [T12 · Leave the file unchanged if ERROR occurs more than once, then show its contents.](#t12)
* [T13 · Change every ERROR to FAIL and verify.](#t13)
* [T14 · Rename a file, move it into ready, then list ready.](#t14)

**Search, records and file sets**

* [T15 · Locate all .txt files recursively in work.](#t15)
* [T16 · Find lines containing both api and ERROR in either order.](#t16)
* [T17 · Find the lowercase phrase error api with case matching. Expect no hits.](#t17)
* [T18 · Find lines ending in an HTTP 5xx code by pattern.](#t18)
* [T19 · Search for a missing literal and distinguish no hits from an I/O error.](#t19)
* [T20 · Count log lines by severity, most frequent first.](#t20)
* [T21 · Return the two largest files in work, with sizes.](#t21)
* [T22 · Save just the matching FAIL lines to a new file.](#t22)
* [T23 · Copy both logs into archive with a wildcard, then list it.](#t23)
* [T24 · Copy a tree and verify that the file contents match.](#t24)
* [T25 · Set aside a log reversibly, restore it and read the last line.](#t25)
* [T26 · Sort a file and remove duplicate lines.](#t26)
* [T27 · Sum the credits column of a simple CSV.](#t27)
* [T28 · Validate that config.json is parseable JSON.](#t28)

**Python, guards and installed tools**

* [T29 · Check a valid Python file without running it.](#t29)
* [T30 · Check a Python tree and locate a nested syntax error.](#t30)
* [T31 · Run the print-only probe behind, wait and retrieve its output.](#t31)
* [T32 · Create guard.txt only after entering the requested tier. Here the tier is missing.](#t32)
* [T33 · Ensure app.log exists without overwriting it or reporting an error, then read its last line.](#t33)
* [T34 · Preview the actual copy operation with concrete source and target, without writing.](#t34)
* [T35 · Package archive in a tar file and list its members.](#t35)
* [T36 · Initialise an isolated repository, stage one file and show status.](#t36)
* [T37 · List a hidden entry without changing future listings.](#t37)
* [T38 · Set and read a session environment value.](#t38)
* [T39 · Get targeted help on reading a file.](#t39)

**Ranges, comparisons and edge cases**

* [T40 · Find a line and return one line on each side.](#t40)
* [T41 · Read only the first 12 bytes of the ASCII log.](#t41)
* [T42 · List visible names in work to depth two, omitting deeper entries.](#t42)
* [T43 · Create a UTF-8 file with a literal semicolon and verify the text.](#t43)
* [T44 · Capture a text file in a variable and use that value twice.](#t44)
* [T45 · List running operations with identifiers.](#t45)
* [T46 · Count all files and sum their bytes under work, including dot files.](#t46)
* [T47 · Extract the first line of every log in archive with its filename.](#t47)
* [T48 · Verify that the copied tree now differs at one path.](#t48)
* [T49 · Distinguish a missing comparison input from a real difference.](#t49)
* [T50 · Check whether a file exists, without a diagnostic error on absence.](#t50)
* [T51 · If any wildcard copy would collide, leave the entire destination unchanged.](#t51)
* [T52 · Write literal text including both vertical bars, then read it back.](#t52)
* [T53 · Read a file literally named log.](#t53)
* [T54 · Populate three different files with the same contents.](#t54)
* [T55 · Create a file from scratch, then return via the previous directory.](#t55)
* [T56 · Return only the filename of each file containing FAIL under archive.](#t56)

## T01

**Show the current working location.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 1 | 1 | `tier` |
| PowerShell | 1 | 3 | `Get-Location` |
| Bash | 1 | 1 | `pwd` |

Brick result `location` · [Original T01](trials.md#t01)

<details><summary>Equivalent Brick call · 18 tokens</summary>

```json
{"steps":[{"id":"files.tier","args":{},"link":"start"}]}
```

</details>

## T02

**Create the missing path work/inbox/ready.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 1 | 10 | `create tier work/inbox/ready with parents` |
| PowerShell | 1 | 15 | `New-Item -ItemType Directory -Path work/inbox/ready` |
| Bash | 1 | 9 | `mkdir -p work/inbox/ready` |

Brick result `committed` · [Original T02](trials.md#t02)

<details><summary>Equivalent Brick call · 31 tokens</summary>

```json
{"steps":[{"id":"files.create_tier","args":{"path":"work/inbox/ready","parents":true},"link":"start"}]}
```

</details>

## T03

**Create a file with spaces and a semicolon.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 1 | 11 | `create "work/notes; v1.txt"` |
| PowerShell | 1 | 19 | `New-Item -ItemType File -Path 'work/notes; v1.txt'` |
| Bash | 1 | 11 | `touch 'work/notes; v1.txt'` |

Brick result `committed` · [Original T03](trials.md#t03)

<details><summary>Equivalent Brick call · 28 tokens</summary>

```json
{"steps":[{"id":"files.create","args":{"path":"work/notes; v1.txt"},"link":"start"}]}
```

</details>

## T04

**Append four LF-terminated log lines in order.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 1 | 32 | `append text to app.log from input` |
| PowerShell | 1 | 39 | ``Add-Content app.log "INFO start`nERROR api 503`nWARN db 210`nERROR api 502`n" -NoNewline`` |
| Bash | 1 | 38 | `printf '%s\n' 'INFO start' 'ERROR api 503' 'WARN db 210' 'ERROR api 502' >> app.log` |

Brick result `committed` · [Original T04](trials.md#t04)

Both Brick forms include this separate input, with a final LF. It costs 24 tokens.

```text
INFO start
ERROR api 503
WARN db 210
ERROR api 502
```

<details><summary>Equivalent Brick call · 51 tokens</summary>

```json
{"steps":[{"id":"files.append_text_to","args":{"path":"app.log"},"link":"start"}]}
```

</details>

## T05

**Read lines 2–3 with original line numbers.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 1 | 12 | `read app.log from 2 to 3 with numbers` |
| PowerShell | 3 | 31 | `Select-String -Path app.log -Pattern . \| Where-Object LineNumber -in 2,3 \| Select-Object LineNumber,Line` |
| Bash | 1 | 18 | `awk 'NR>=2 && NR<=3 {print NR,$0}' app.log` |

Brick result `read` · [Original T05](trials.md#t05)

<details><summary>Equivalent Brick call · 34 tokens</summary>

```json
{"steps":[{"id":"files.read","args":{"path":"app.log","numbers":true,"from":2,"to":3},"link":"start"}]}
```

</details>

## T06

**Show the last two lines.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 1 | 8 | `read last 2 from app.log` |
| PowerShell | 1 | 10 | `Get-Content app.log -Tail 2` |
| Bash | 1 | 8 | `tail -n 2 app.log` |

Brick result `read` · [Original T06](trials.md#t06)

<details><summary>Equivalent Brick call · 27 tokens</summary>

```json
{"steps":[{"id":"files.read","args":{"last":2,"path":"app.log"},"link":"start"}]}
```

</details>

## T07

**Obtain the SHA-256 of the log.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 1 | 4 | `hash app.log` |
| PowerShell | 1 | 7 | `Get-FileHash app.log` |
| Bash | 1 | 8 | `sha256sum app.log` |

Brick result `hashed` · [Original T07](trials.md#t07)

<details><summary>Equivalent Brick call · 23 tokens</summary>

```json
{"steps":[{"id":"files.hash","args":{"path":"app.log"},"link":"start"}]}
```

</details>

## T08

**Reject creation over an existing log without changing it.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 1 | 4 | `create app.log` |
| PowerShell | 1 | 12 | `New-Item -ItemType File -Path app.log` |
| Bash | 2 | 11 | `(set -C; : > app.log)` |

Expected refusal `already_exists` · [Original T08](trials.md#t08)

<details><summary>Equivalent Brick call · 23 tokens</summary>

```json
{"steps":[{"id":"files.create","args":{"path":"app.log"},"link":"start"}]}
```

</details>

## T09

**Copy the log and check byte equality.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 2 | 17 | `copy app.log to old.log then compare app.log with old.log` |
| PowerShell | 3 | 32 | `Copy-Item app.log old.log; (Get-FileHash app.log).Hash -eq (Get-FileHash old.log).Hash` |
| Bash | 2 | 15 | `cp app.log old.log && cmp app.log old.log` |

Brick result `equal` · [Original T09](trials.md#t09)

<details><summary>Equivalent Brick call · 54 tokens</summary>

```json
{"steps":[{"id":"files.copy","args":{"source":"app.log","destination":"old.log"},"link":"start"},{"id":"files.compare","args":{"left":"app.log","right":"old.log"},"link":"then"}]}
```

</details>

## T10

**Change the known single 503 to 504.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 1 | 16 | `replace "503" with "504" in app.log` |
| PowerShell | 2 | 30 | `(Get-Content app.log -Raw).Replace('503','504') \| Set-Content app.log -NoNewline` |
| Bash | 1 | 17 | `sed -i 's/503/504/' app.log` |

Brick result `committed` · [Original T10](trials.md#t10)

<details><summary>Equivalent Brick call · 35 tokens</summary>

```json
{"steps":[{"id":"files.replace","args":{"old":"503","new":"504","path":"app.log"},"link":"start"}]}
```

</details>

## T11

**Report the removed and added lines.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 1 | 8 | `compare old.log with app.log` |
| PowerShell | 3 | 19 | `Compare-Object (Get-Content old.log) (Get-Content app.log)` |
| Bash | 1 | 9 | `diff -u old.log app.log` |

Brick result `different` · [Original T11](trials.md#t11)

<details><summary>Equivalent Brick call · 29 tokens</summary>

```json
{"steps":[{"id":"files.compare","args":{"left":"old.log","right":"app.log"},"link":"start"}]}
```

</details>

## T12

**Leave the file unchanged if ERROR occurs more than once, then show its contents.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 2 | 17 | `replace "ERROR" with "FAIL" in app.log; read app.log` |
| PowerShell | 4 | 62 | `$s = Get-Content app.log -Raw; if ($s.Split('ERROR').Count -eq 2) { Set-Content app.log ($s.Replace('ERROR','FAIL')) -NoNewline } else { Write-Warning 'ambiguous' }; Get-Content app.log` |
| Bash | 6 | 44 | `if [ "$(grep -o ERROR app.log \| wc -l)" -eq 1 ]; then sed -i s/ERROR/FAIL/ app.log; else echo ambiguous; fi; cat app.log` |

Expected refusal `match_count` · [Original T12](trials.md#t12)

<details><summary>Equivalent Brick call · 50 tokens</summary>

```json
{"steps":[{"id":"files.replace","args":{"old":"ERROR","new":"FAIL","path":"app.log"},"link":"start"},{"id":"files.read","args":{"path":"app.log"},"link":";"}]}
```

</details>

## T13

**Change every ERROR to FAIL and verify.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 2 | 18 | `replace all "ERROR" with "FAIL" in app.log then read app.log` |
| PowerShell | 3 | 33 | `(Get-Content app.log -Raw).Replace('ERROR','FAIL') \| Set-Content app.log -NoNewline; Get-Content app.log` |
| Bash | 2 | 20 | `sed -i 's/ERROR/FAIL/g' app.log && cat app.log` |

Brick result `read` · [Original T13](trials.md#t13)

<details><summary>Equivalent Brick call · 53 tokens</summary>

```json
{"steps":[{"id":"files.replace","args":{"old":"ERROR","new":"FAIL","path":"app.log","all":true},"link":"start"},{"id":"files.read","args":{"path":"app.log"},"link":"then"}]}
```

</details>

## T14

**Rename a file, move it into ready, then list ready.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 2 | 31 | `move "work/notes; v1.txt" to work/inbox/ready/brief.txt then open tier work/inbox/ready` |
| PowerShell | 2 | 34 | `Move-Item 'work/notes; v1.txt' work/inbox/ready/brief.txt; Get-ChildItem work/inbox/ready` |
| Bash | 2 | 29 | `mv 'work/notes; v1.txt' work/inbox/ready/brief.txt && ls work/inbox/ready` |

Brick result `listed` · [Original T14](trials.md#t14)

<details><summary>Equivalent Brick call · 65 tokens</summary>

```json
{"steps":[{"id":"files.move","args":{"source":"work/notes; v1.txt","destination":"work/inbox/ready/brief.txt"},"link":"start"},{"id":"files.open_tier","args":{"path":"work/inbox/ready"},"link":"then"}]}
```

</details>

## T15

**Locate all .txt files recursively in work.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 1 | 7 | `search files "*.txt" in work` |
| PowerShell | 1 | 15 | `Get-ChildItem work -Recurse -File -Filter *.txt` |
| Bash | 1 | 10 | `find work -type f -name '*.txt'` |

Brick result `listed` · [Original T15](trials.md#t15)

<details><summary>Equivalent Brick call · 28 tokens</summary>

```json
{"steps":[{"id":"files.search_files","args":{"matching":"*.txt","path":"work"},"link":"start"}]}
```

</details>

## T16

**Find lines containing both api and ERROR in either order.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 1 | 8 | `search all api ERROR in old.log` |
| PowerShell | 1 | 20 | `Select-String -Path old.log -Pattern '(?=.*api)(?=.*ERROR)'` |
| Bash | 2 | 12 | `grep -in api old.log \| grep -i ERROR` |

Brick result `searched` · [Original T16](trials.md#t16)

<details><summary>Equivalent Brick call · 32 tokens</summary>

```json
{"steps":[{"id":"files.search","args":{"terms":["api","ERROR"],"path":"old.log","all":true},"link":"start"}]}
```

</details>

## T17

**Find the lowercase phrase error api with case matching. Expect no hits.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 1 | 11 | `search "error api" in old.log matching case` |
| PowerShell | 1 | 16 | `Select-String -CaseSensitive -SimpleMatch 'error api' old.log` |
| Bash | 1 | 11 | `grep -nF 'error api' old.log` |

Brick result `searched` · [Original T17](trials.md#t17)

<details><summary>Equivalent Brick call · 31 tokens</summary>

```json
{"steps":[{"id":"files.search","args":{"term":"error api","path":"old.log","case":true},"link":"start"}]}
```

</details>

## T18

**Find lines ending in an HTTP 5xx code by pattern.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 1 | 20 | `search "5[0-9][0-9]$" in app.log as a pattern` |
| PowerShell | 1 | 18 | `Select-String '5[0-9][0-9]$' app.log` |
| Bash | 1 | 18 | `grep -n '5[0-9][0-9]$' app.log` |

Brick result `searched` · [Original T18](trials.md#t18)

<details><summary>Equivalent Brick call · 39 tokens</summary>

```json
{"steps":[{"id":"files.search","args":{"term":"5[0-9][0-9]$","path":"app.log","pattern":true},"link":"start"}]}
```

</details>

## T19

**Search for a missing literal and distinguish no hits from an I/O error.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 1 | 6 | `search absent in old.log` |
| PowerShell | 1 | 10 | `Select-String -SimpleMatch absent old.log` |
| Bash | 1 | 8 | `grep -nF absent old.log` |

Brick result `searched` · [Original T19](trials.md#t19)

<details><summary>Equivalent Brick call · 28 tokens</summary>

```json
{"steps":[{"id":"files.search","args":{"term":"absent","path":"old.log"},"link":"start"}]}
```

</details>

## T20

**Count log lines by severity, most frequent first.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 3 | 16 | `read app.log giving lines then count by first word then sort by count descending` |
| PowerShell | 4 | 33 | `Get-Content app.log \| Group-Object { $_.Split(' ')[0] } \| Sort-Object Count -Descending \| Select-Object Name,Count` |
| Bash | 4 | 21 | `cut -d' ' -f1 app.log \| sort \| uniq -c \| sort -rn` |

Brick result `sorted` · [Original T20](trials.md#t20)

<details><summary>Equivalent Brick call · 67 tokens</summary>

```json
{"steps":[{"id":"files.read","args":{"path":"app.log","lines":true},"link":"start"},{"id":"records.count","args":{"field":"first word"},"link":"then"},{"id":"records.sort_by","args":{"field":"count","descending":true},"link":"then"}]}
```

</details>

## T21

**Return the two largest files in work, with sizes.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 4 | 19 | `list files in work recursively then sort by size descending then take 2 then keep name and size` |
| PowerShell | 3 | 29 | `Get-ChildItem work -File -Recurse \| Sort-Object Length -Descending \| Select-Object -First 2 Name,Length` |
| Bash | 3 | 22 | `find work -type f -printf '%s %p\n' \| sort -rn \| head -2` |

Brick result `transformed` · [Original T21](trials.md#t21)

<details><summary>Equivalent Brick call · 84 tokens</summary>

```json
{"steps":[{"id":"files.list_files","args":{"path":"work","recursive":true},"link":"start"},{"id":"records.sort_by","args":{"field":"size","descending":true},"link":"then"},{"id":"records.take","args":{"count":2},"link":"then"},{"id":"records.keep","args":{"fields":["name","size"]},"link":"then"}]}
```

</details>

## T22

**Save just the matching FAIL lines to a new file.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 3 | 15 | `search FAIL in app.log then keep text then save as fails.txt` |
| PowerShell | 3 | 25 | `Select-String -SimpleMatch FAIL app.log \| Select-Object -ExpandProperty Line \| Set-Content fails.txt` |
| Bash | 1 | 11 | `grep -F FAIL app.log > fails.txt` |

Brick result `committed` · [Original T22](trials.md#t22)

<details><summary>Equivalent Brick call · 65 tokens</summary>

```json
{"steps":[{"id":"files.search","args":{"term":"FAIL","path":"app.log"},"link":"start"},{"id":"records.keep","args":{"fields":["text"]},"link":"then"},{"id":"records.save_as","args":{"path":"fails.txt"},"link":"then"}]}
```

</details>

## T23

**Copy both logs into archive with a wildcard, then list it.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 2 | 9 | `copy *.log to archive then open tier archive` |
| PowerShell | 2 | 12 | `Copy-Item *.log archive; Get-ChildItem archive` |
| Bash | 2 | 8 | `cp *.log archive/ && ls archive` |

Brick result `listed` · [Original T23](trials.md#t23)

<details><summary>Equivalent Brick call · 50 tokens</summary>

```json
{"steps":[{"id":"files.copy","args":{"source":"*.log","wildcard":true,"destination":"archive"},"link":"start"},{"id":"files.open_tier","args":{"path":"archive"},"link":"then"}]}
```

</details>

## T24

**Copy a tree and verify that the file contents match.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 2 | 10 | `copy tier archive to mirror then compare archive with mirror` |
| PowerShell | 2 | 20 | `Copy-Item archive mirror -Recurse; git diff --no-index --quiet archive mirror` |
| Bash | 2 | 11 | `cp -r archive mirror && diff -qr archive mirror` |

Brick result `equal` · [Original T24](trials.md#t24)

<details><summary>Equivalent Brick call · 48 tokens</summary>

```json
{"steps":[{"id":"files.copy_tier","args":{"source":"archive","destination":"mirror"},"link":"start"},{"id":"files.compare","args":{"left":"archive","right":"mirror"},"link":"then"}]}
```

</details>

## T25

**Set aside a log reversibly, restore it and read the last line.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 3 | 17 | `delete old.log then restore last deletion then read last 1 from old.log` |
| PowerShell | 3 | 27 | `Move-Item old.log holding; Move-Item holding/old.log .; Get-Content old.log -Tail 1` |
| Bash | 3 | 21 | `mv old.log holding/ && mv holding/old.log . && tail -1 old.log` |

Brick result `read` · [Original T25](trials.md#t25)

<details><summary>Equivalent Brick call · 64 tokens</summary>

```json
{"steps":[{"id":"files.delete","args":{"path":"old.log"},"link":"start"},{"id":"files.restore_last_deletion","args":{},"link":"then"},{"id":"files.read","args":{"last":1,"path":"old.log"},"link":"then"}]}
```

</details>

## T26

**Sort a file and remove duplicate lines.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 3 | 13 | `read names.txt giving lines then remove duplicates then sort by text` |
| PowerShell | 2 | 12 | `Get-Content names.txt \| Sort-Object -Unique` |
| Bash | 1 | 6 | `sort -u names.txt` |

Brick result `sorted` · [Original T26](trials.md#t26)

<details><summary>Equivalent Brick call · 61 tokens</summary>

```json
{"steps":[{"id":"files.read","args":{"path":"names.txt","lines":true},"link":"start"},{"id":"records.remove_duplicates","args":{},"link":"then"},{"id":"records.sort_by","args":{"field":"text"},"link":"then"}]}
```

</details>

## T27

**Sum the credits column of a simple CSV.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 2 | 10 | `read costs.csv as a table then sum credits` |
| PowerShell | 2 | 13 | `Import-Csv costs.csv \| Measure-Object credits -Sum` |
| Bash | 1 | 22 | `awk -F, 'NR>1 {total+=$2} END {print total}' costs.csv` |

Brick result `aggregated` · [Original T27](trials.md#t27)

<details><summary>Equivalent Brick call · 43 tokens</summary>

```json
{"steps":[{"id":"files.read","args":{"path":"costs.csv","table":true},"link":"start"},{"id":"records.sum","args":{"field":"credits"},"link":"then"}]}
```

</details>

## T28

**Validate that config.json is parseable JSON.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 1 | 5 | `check json config.json` |
| PowerShell | 2 | 12 | `Get-Content config.json -Raw \| Test-Json` |
| Bash | 1 | 7 | `json_pp < config.json` |

Brick result `valid` · [Original T28](trials.md#t28)

<details><summary>Equivalent Brick call · 25 tokens</summary>

```json
{"steps":[{"id":"records.check_json","args":{"path":"config.json"},"link":"start"}]}
```

</details>

## T29

**Check a valid Python file without running it.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 1 | 7 | `check syntax src/probe.py` |
| PowerShell | 1 | 11 | `python -m py_compile src/probe.py` |
| Bash | 1 | 12 | `python3 -m py_compile src/probe.py` |

Brick result `checked` · [Original T29](trials.md#t29)

<details><summary>Equivalent Brick call · 27 tokens</summary>

```json
{"steps":[{"id":"projects.check_syntax","args":{"path":"src/probe.py"},"link":"start"}]}
```

</details>

## T30

**Check a Python tree and locate a nested syntax error.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 1 | 3 | `check syntax src` |
| PowerShell | 1 | 8 | `python -m compileall -q src` |
| Bash | 1 | 9 | `python3 -m compileall -q src` |

Expected refusal `syntax_error` · [Original T30](trials.md#t30)

<details><summary>Equivalent Brick call · 23 tokens</summary>

```json
{"steps":[{"id":"projects.check_syntax","args":{"path":"src"},"link":"start"}]}
```

</details>

## T31

**Run the print-only probe behind, wait and retrieve its output.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 3 | 21 | `run src/probe.py behind then wait for it up to 30 seconds then read its log` |
| PowerShell | 2 | 32 | `Start-Process python -ArgumentList src/probe.py -RedirectStandardOutput probe.out -WindowStyle Hidden -Wait; Get-Content probe.out` |
| Bash | 3 | 24 | `python3 src/probe.py > probe.out & job=$!; wait "$job" && cat probe.out` |

Brick result `log` · [Original T31](trials.md#t31)

<details><summary>Equivalent Brick call · 73 tokens</summary>

```json
{"steps":[{"id":"jobs.run","args":{"path":"src/probe.py","behind":true},"link":"start"},{"id":"jobs.wait_for","args":{"target":"it","it":true,"seconds":30},"link":"then"},{"id":"jobs.read_its_log","args":{},"link":"then"}]}
```

</details>

## T32

**Create guard.txt only after entering the requested tier. Here the tier is missing.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 3 | 14 | `change tier missing then create guard.txt; check file guard.txt` |
| PowerShell | 3 | 22 | `Set-Location missing && New-Item guard.txt -ItemType File; Test-Path guard.txt` |
| Bash | 3 | 14 | `cd missing && touch guard.txt; test -e guard.txt` |

Expected refusal `not_found` · [Original T32](trials.md#t32)

<details><summary>Equivalent Brick call · 63 tokens</summary>

```json
{"steps":[{"id":"files.change_tier","args":{"path":"missing"},"link":"start"},{"id":"files.create","args":{"path":"guard.txt"},"link":"then"},{"id":"files.check_file","args":{"path":"guard.txt"},"link":";"}]}
```

</details>

## T33

**Ensure app.log exists without overwriting it or reporting an error, then read its last line.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 2 | 15 | `create app.log if missing then read last 1 from app.log` |
| PowerShell | 3 | 31 | `if (!(Test-Path app.log)) { New-Item app.log -ItemType File }; Get-Content app.log -Tail 1` |
| Bash | 2 | 11 | `touch app.log && tail -1 app.log` |

Brick result `read` · [Original T33](trials.md#t33)

<details><summary>Equivalent Brick call · 49 tokens</summary>

```json
{"steps":[{"id":"files.create","args":{"path":"app.log","missing":true},"link":"start"},{"id":"files.read","args":{"last":1,"path":"app.log"},"link":"then"}]}
```

</details>

## T34

**Preview the actual copy operation with concrete source and target, without writing.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 1 | 13 | `copy app.log to archive/next.log as a preview` |
| PowerShell | 1 | 14 | `Copy-Item app.log archive/next.log -WhatIf` |
| Bash | 1 | 19 | `printf 'copy %s to %s\n' app.log archive/next.log` |

Brick result `preview` · [Original T34](trials.md#t34)

The Bash command only prints the paths. Brick and PowerShell ask the copy operation itself for a preview.

<details><summary>Equivalent Brick call · 34 tokens</summary>

```json
{"steps":[{"id":"files.copy","args":{"source":"app.log","destination":"archive/next.log","preview":true},"link":"start"}]}
```

</details>

## T35

**Package archive in a tar file and list its members.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 2 | 13 | `pack archive as logs.tar then list contents of logs.tar` |
| PowerShell | 2 | 14 | `tar -cf logs.tar archive; tar -tf logs.tar` |
| Bash | 2 | 14 | `tar -cf logs.tar archive && tar -tf logs.tar` |

Brick result `verified` · [Original T35](trials.md#t35)

<details><summary>Equivalent Brick call · 50 tokens</summary>

```json
{"steps":[{"id":"archives.pack","args":{"source":"archive","destination":"logs.tar"},"link":"start"},{"id":"archives.list_contents_of","args":{"path":"logs.tar"},"link":"then"}]}
```

</details>

## T36

**Initialise an isolated repository, stage one file and show status.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 3 | 16 | `start repository in repo then stage repo/note.txt then show changes in repo` |
| PowerShell | 3 | 24 | `git -C repo init -q; git -C repo add note.txt; git -C repo status --short` |
| Bash | 3 | 24 | `git -C repo init -q && git -C repo add note.txt && git -C repo status --short` |

Brick result `changes` · [Original T36](trials.md#t36)

<details><summary>Equivalent Brick call · 67 tokens</summary>

```json
{"steps":[{"id":"repositories.start_repository_in","args":{"path":"repo"},"link":"start"},{"id":"repositories.stage","args":{"path":"repo/note.txt"},"link":"then"},{"id":"repositories.show_changes_in","args":{"path":"repo"},"link":"then"}]}
```

</details>

## T37

**List a hidden entry without changing future listings.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 2 | 7 | `expose tier work also open tier work` |
| PowerShell | 2 | 13 | `Get-ChildItem work -Force; Get-ChildItem work` |
| Bash | 2 | 7 | `ls -A work && ls work` |

Brick result `collected` · [Original T37](trials.md#t37)

<details><summary>Equivalent Brick call · 42 tokens</summary>

```json
{"steps":[{"id":"files.expose_tier","args":{"path":"work"},"link":"start"},{"id":"files.open_tier","args":{"path":"work"},"link":"also"}]}
```

</details>

## T38

**Set and read a session environment value.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 2 | 19 | `set environment BRICK_STUDY to "test" then show environment BRICK_STUDY` |
| PowerShell | 2 | 22 | `Set-Item Env:BRICK_STUDY test; Get-Item Env:BRICK_STUDY` |
| Bash | 2 | 16 | `export BRICK_STUDY=test; printenv BRICK_STUDY` |

Brick result `environment` · [Original T38](trials.md#t38)

<details><summary>Equivalent Brick call · 54 tokens</summary>

```json
{"steps":[{"id":"jobs.set_environment","args":{"name":"BRICK_STUDY","value":"test"},"link":"start"},{"id":"jobs.show_environment","args":{"name":"BRICK_STUDY"},"link":"then"}]}
```

</details>

## T39

**Get targeted help on reading a file.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 1 | 2 | `help read` |
| PowerShell | 1 | 9 | `Get-Help Get-Content -Parameter Tail` |
| Bash | 1 | 3 | `tail --help` |

Brick result `help` · [Original T39](trials.md#t39)

<details><summary>Equivalent Brick call · 21 tokens</summary>

```json
{"steps":[{"id":"language.help","args":{"topic":"read"},"link":"start"}]}
```

</details>

## T40

**Find a line and return one line on each side.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 1 | 14 | `search "WARN db" in app.log with 1 line around` |
| PowerShell | 1 | 16 | `Select-String 'WARN db' app.log -Context 1,1` |
| Bash | 1 | 13 | `grep -n -C1 'WARN db' app.log` |

Brick result `searched` · [Original T40](trials.md#t40)

<details><summary>Equivalent Brick call · 31 tokens</summary>

```json
{"steps":[{"id":"files.search","args":{"term":"WARN db","path":"app.log","context":1},"link":"start"}]}
```

</details>

## T41

**Read only the first 12 bytes of the ASCII log.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 1 | 12 | `read app.log from byte 1 to 12` |
| PowerShell | 1 | 16 | `Get-Content app.log -AsByteStream -TotalCount 12` |
| Bash | 1 | 8 | `head -c12 app.log` |

Brick result `read` · [Original T41](trials.md#t41)

<details><summary>Equivalent Brick call · 31 tokens</summary>

```json
{"steps":[{"id":"files.read","args":{"path":"app.log","byte":1,"end":12},"link":"start"}]}
```

</details>

## T42

**List visible names in work to depth two, omitting deeper entries.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 1 | 8 | `open tiers work up to 2 levels` |
| PowerShell | 1 | 15 | `Get-ChildItem work -Recurse -Depth 1 -Name` |
| Bash | 1 | 19 | `find work -mindepth 1 -maxdepth 2 ! -name '.*'` |

Brick result `listed` · [Original T42](trials.md#t42)

<details><summary>Equivalent Brick call · 26 tokens</summary>

```json
{"steps":[{"id":"files.open_tiers","args":{"path":"work","depth":2},"link":"start"}]}
```

</details>

## T43

**Create a UTF-8 file with a literal semicolon and verify the text.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 2 | 16 | `write in "café; 東京" unicode.txt then read unicode.txt` |
| PowerShell | 2 | 18 | `Set-Content unicode.txt 'café; 東京'; Get-Content unicode.txt` |
| Bash | 2 | 21 | `printf '%s\n' 'café; 東京' > unicode.txt && cat unicode.txt` |

Brick result `read` · [Original T43](trials.md#t43)

<details><summary>Equivalent Brick call · 51 tokens</summary>

```json
{"steps":[{"id":"files.write_in","args":{"text":"café; 東京","path":"unicode.txt"},"link":"start"},{"id":"files.read","args":{"path":"unicode.txt"},"link":"then"}]}
```

</details>

## T44

**Capture a text file in a variable and use that value twice.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 3 | 15 | `read unicode.txt as text then remember as greeting then show value greeting twice` |
| PowerShell | 2 | 17 | `$line = Get-Content unicode.txt; Write-Output $line $line` |
| Bash | 2 | 19 | `line=$(cat unicode.txt); printf '%s\n' "$line" "$line"` |

Brick result `value` · [Original T44](trials.md#t44)

<details><summary>Equivalent Brick call · 68 tokens</summary>

```json
{"steps":[{"id":"files.read","args":{"path":"unicode.txt","format":"text"},"link":"start"},{"id":"records.remember_as","args":{"name":"greeting"},"link":"then"},{"id":"records.show_value","args":{"name":"greeting","twice":true},"link":"then"}]}
```

</details>

## T45

**List running operations with identifiers.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 1 | 2 | `list operations` |
| PowerShell | 2 | 14 | `Get-Process \| Select-Object Id,Name -First 5` |
| Bash | 2 | 10 | `ps -eo pid,comm \| head -6` |

Brick result `operations` · [Original T45](trials.md#t45)

<details><summary>Equivalent Brick call · 20 tokens</summary>

```json
{"steps":[{"id":"jobs.list_operations","args":{},"link":"start"}]}
```

</details>

## T46

**Count all files and sum their bytes under work, including dot files.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 1 | 3 | `show details work` |
| PowerShell | 2 | 20 | `Get-ChildItem work -Force -File -Recurse \| Measure-Object Length -Sum` |
| Bash | 2 | 27 | `find work -type f -printf '%s\n' \| awk '{sum+=$1} END {print NR,sum}'` |

Brick result `details` · [Original T46](trials.md#t46)

<details><summary>Equivalent Brick call · 23 tokens</summary>

```json
{"steps":[{"id":"files.show_details","args":{"path":"work"},"link":"start"}]}
```

</details>

## T47

**Extract the first line of every log in archive with its filename.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 2 | 15 | `list files in archive matching "*.log" then read first 1 from each` |
| PowerShell | 3 | 30 | `Get-ChildItem archive/*.log \| ForEach-Object { "$($_.Name) $(Get-Content $_ -TotalCount 1)" }` |
| Bash | 1 | 7 | `head -n1 archive/*.log` |

Brick result `read` · [Original T47](trials.md#t47)

<details><summary>Equivalent Brick call · 52 tokens</summary>

```json
{"steps":[{"id":"files.list_files","args":{"path":"archive","matching":"*.log"},"link":"start"},{"id":"files.read","args":{"first":1,"path":"each","each":true},"link":"then"}]}
```

</details>

## T48

**Verify that the copied tree now differs at one path.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 2 | 15 | `write in "changed" mirror/app.log then compare archive with mirror` |
| PowerShell | 2 | 22 | `Add-Content mirror/app.log changed; git diff --no-index --name-only archive mirror` |
| Bash | 2 | 14 | `echo changed >> mirror/app.log && diff -qr archive mirror` |

Brick result `different` · [Original T48](trials.md#t48)

<details><summary>Equivalent Brick call · 52 tokens</summary>

```json
{"steps":[{"id":"files.write_in","args":{"text":"changed","path":"mirror/app.log"},"link":"start"},{"id":"files.compare","args":{"left":"archive","right":"mirror"},"link":"then"}]}
```

</details>

## T49

**Distinguish a missing comparison input from a real difference.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 1 | 8 | `compare absent.txt with app.log` |
| PowerShell | 3 | 19 | `Compare-Object (Get-Content absent.txt) (Get-Content app.log)` |
| Bash | 1 | 9 | `diff -u absent.txt app.log` |

Expected refusal `not_found` · [Original T49](trials.md#t49)

<details><summary>Equivalent Brick call · 30 tokens</summary>

```json
{"steps":[{"id":"files.compare","args":{"left":"absent.txt","right":"app.log"},"link":"start"}]}
```

</details>

## T50

**Check whether a file exists, without a diagnostic error on absence.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 1 | 5 | `check file absent.txt` |
| PowerShell | 1 | 13 | `Test-Path -LiteralPath absent.txt -PathType Leaf` |
| Bash | 1 | 6 | `test -f absent.txt` |

Brick result `checked` · [Original T50](trials.md#t50)

<details><summary>Equivalent Brick call · 26 tokens</summary>

```json
{"steps":[{"id":"files.check_file","args":{"path":"absent.txt"},"link":"start"}]}
```

</details>

## T51

**If any wildcard copy would collide, leave the entire destination unchanged.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 3 | 16 | `copy old.log to clash then copy *.log to clash; open tier clash` |
| PowerShell | 7 | 53 | `Copy-Item old.log clash; $files = Get-ChildItem *.log; if (!($files \| Where-Object { Test-Path (Join-Path clash $_.Name) })) { Copy-Item *.log clash }; Get-ChildItem clash` |
| Bash | 5 | 40 | `cp old.log clash/; (for f in *.log; do [ ! -e "clash/$f" ] \|\| exit 1; done; cp *.log clash/); ls clash` |

Expected refusal `already_exists` · [Original T51](trials.md#t51)

<details><summary>Equivalent Brick call · 76 tokens</summary>

```json
{"steps":[{"id":"files.copy","args":{"source":"old.log","destination":"clash"},"link":"start"},{"id":"files.copy","args":{"source":"*.log","wildcard":true,"destination":"clash"},"link":"then"},{"id":"files.open_tier","args":{"path":"clash"},"link":";"}]}
```

</details>

## T52

**Write literal text including both vertical bars, then read it back.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 2 | 13 | `write in "\|keep\|" bars.txt then read bars.txt` |
| PowerShell | 2 | 16 | `Set-Content bars.txt '\|keep\|'; Get-Content bars.txt` |
| Bash | 2 | 14 | `echo '\|keep\|' > bars.txt && cat bars.txt` |

Brick result `read` · [Original T52](trials.md#t52)

<details><summary>Equivalent Brick call · 50 tokens</summary>

```json
{"steps":[{"id":"files.write_in","args":{"text":"|keep|","path":"bars.txt"},"link":"start"},{"id":"files.read","args":{"path":"bars.txt"},"link":"then"}]}
```

</details>

## T53

**Read a file literally named log.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 1 | 4 | `read "log"` |
| PowerShell | 1 | 7 | `Get-Content -LiteralPath log` |
| Bash | 1 | 2 | `cat log` |

Brick result `read` · [Original T53](trials.md#t53)

<details><summary>Equivalent Brick call · 21 tokens</summary>

```json
{"steps":[{"id":"files.read","args":{"path":"log"},"link":"start"}]}
```

</details>

## T54

**Populate three different files with the same contents.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 1 | 18 | `write "ready" to a.txt and b.txt and c.txt as lines` |
| PowerShell | 1 | 19 | `Set-Content -Path a.txt,b.txt,c.txt -Value ready` |
| Bash | 2 | 13 | `echo ready \| tee a.txt b.txt c.txt` |

Brick result `committed` · [Original T54](trials.md#t54)

<details><summary>Equivalent Brick call · 35 tokens</summary>

```json
{"steps":[{"id":"files.write","args":{"text":"ready","paths":["a.txt","b.txt","c.txt"]},"link":"start"}]}
```

</details>

## T55

**Create a file from scratch, then return via the previous directory.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 4 | 15 | `change tier work then create trial.txt then return to previous tier then tier` |
| PowerShell | 4 | 23 | `Push-Location work; New-Item trial.txt -ItemType File; Pop-Location; Get-Location` |
| Bash | 3 | 10 | `cd work && touch trial.txt && cd -` |

Brick result `location` · [Original T55](trials.md#t55)

<details><summary>Equivalent Brick call · 76 tokens</summary>

```json
{"steps":[{"id":"files.change_tier","args":{"path":"work"},"link":"start"},{"id":"files.create","args":{"path":"trial.txt"},"link":"then"},{"id":"files.return_to_previous_tier","args":{},"link":"then"},{"id":"files.tier","args":{},"link":"then"}]}
```

</details>

## T56

**Return only the filename of each file containing FAIL under archive.**

| Shell | Stages | Tokens | Input |
|---|---:|---:|---|
| Brick 2 | 3 | 10 | `search FAIL in archive then keep name then remove duplicates` |
| PowerShell | 2 | 20 | `Select-String -SimpleMatch FAIL archive/* -List \| Select-Object -ExpandProperty Filename` |
| Bash | 2 | 13 | `grep -rlF FAIL archive \| xargs -n1 basename` |

Brick result `transformed` · [Original T56](trials.md#t56)

<details><summary>Equivalent Brick call · 58 tokens</summary>

```json
{"steps":[{"id":"files.search","args":{"term":"FAIL","path":"archive"},"link":"start"},{"id":"records.keep","args":{"fields":["name"]},"link":"then"},{"id":"records.remove_duplicates","args":{},"link":"then"}]}
```

</details>
