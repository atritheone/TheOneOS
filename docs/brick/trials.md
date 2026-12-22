# The 56 shell trials

> **Historical baseline · 22 December 2026.** See the [implemented shell](README.md), [current reference](reference.md) and [new VM results](release.md). Source line numbers below refer to the original checkout.

[Method and findings](field-study.md) · [Plan](plan.md) · [Transcripts](evidence/trials.jsonl) · [Fixtures](evidence/fixtures.json)

These are the commands actually submitted. Each group starts with Brick, then PowerShell 7, then Bash on Ubuntu. An extra line under Brick means a separate request. The numbers count written directive or command stages in the same order. A gap records the nearest probe or an attempted operation. A successful probe alone earns no credit. The last line in each entry is the proposed spelling or a form to keep. **Do not paste proposed forms into today’s Brick.**

The trials share state. Start in a fresh private tier or directory. T01–14 build the initial log and tree. Before T15 create the six empty tiers and ten UTF-8 files in [fixtures.json](evidence/fixtures.json), each line followed by LF. Mark work/.hidden hidden on Windows. The scripts in src are syntax fixtures. Only probe.py runs, printing 4729. No commands below need to run against a personal project. T32 intentionally tests failed navigation in the disposable tier.

| Brick outcome | Tasks |
|---|---|
| Direct | [01](#t01), [02](#t02), [03](#t03), [04](#t04), [05](#t05), [06](#t06), [07](#t07), [08](#t08), [09](#t09), [10](#t10), [11](#t11), [12](#t12), [13](#t13), [14](#t14), [15](#t15), [16](#t16), [19](#t19), [23](#t23), [24](#t24), [25](#t25), [29](#t29), [37](#t37), [42](#t42), [43](#t43), [45](#t45), [46](#t46), [48](#t48), [51](#t51), [54](#t54), [55](#t55) |
| Workaround | [30](#t30), [40](#t40), [47](#t47), [49](#t49), [52](#t52), [53](#t53) |
| Gap | [17](#t17), [18](#t18), [20](#t20), [21](#t21), [22](#t22), [26](#t26), [27](#t27), [28](#t28), [31](#t31), [32](#t32), [33](#t33), [34](#t34), [35](#t35), [36](#t36), [38](#t38), [39](#t39), [41](#t41), [44](#t44), [50](#t50), [56](#t56) |

The Bash copy preview in T34 was only a printed plan. PowerShell provided the actual preview. Both baselines used installed tools for compilers, archives and repositories. T25 used a holding directory for all shells. Brick’s real rubbish flow is documented separately in the [study](field-study.md#recovery).

## T01

**Show the current working location.**

Direct in Brick · 1 / 1 / 1 stages

```text
Brick       tier
PowerShell  Get-Location
Bash        pwd
```

Current tier came back as `1/master/development/FieldStudy` in text and `cwd`.

Keep · `tier`

## T02

**Create the missing path work/inbox/ready.**

Direct in Brick · 3 / 1 / 1 stages

```text
Brick       create tier work; create tier work/inbox; create tier work/inbox/ready
PowerShell  New-Item -ItemType Directory -Path work/inbox/ready
Bash        mkdir -p work/inbox/ready
```

One `create tier` per level. Both comparators created the missing parents in one call.

Proposed · phase 2 · `create tier work/inbox/ready with parents`

## T03

**Create a file with spaces and a semicolon.**

Direct in Brick · 1 / 1 / 1 stages

```text
Brick       create "work/notes; v1.txt"
PowerShell  New-Item -ItemType File -Path 'work/notes; v1.txt'
Bash        touch 'work/notes; v1.txt'
```

One filename survived quoting and the later move.

Keep · `create "work/notes; v1.txt"`

## T04

**Append four LF-terminated log lines in order.**

Direct in Brick · 4 / 1 / 1 stages

```text
Brick       write in "INFO start" app.log; write in "ERROR api 503" app.log; write in "WARN db 210" app.log; write in "ERROR api 502" app.log
PowerShell  Add-Content app.log "INFO start`nERROR api 503`nWARN db 210`nERROR api 502`n" -NoNewline
Bash        printf '%s\n' 'INFO start' 'ERROR api 503' 'WARN db 210' 'ERROR api 502' >> app.log
```

Four appends, each with a final LF. The PS and Bash commands took a block.

Proposed · phase 2 · `append text to app.log from input`

## T05

**Read lines 2–3 with original line numbers.**

Direct in Brick · 1 / 3 / 1 stages

```text
Brick       read app.log from 2 to 3 with numbers
PowerShell  Select-String -Path app.log -Pattern . | Where-Object LineNumber -in 2,3 | Select-Object LineNumber,Line
Bash        awk 'NR>=2 && NR<=3 {print NR,$0}' app.log
```

Returned lines 2 and 3 with their actual numbers. PowerShell used three pipeline stages.

Keep · `read app.log from 2 to 3 with numbers`

## T06

**Show the last two lines.**

Direct in Brick · 1 / 1 / 1 stages

```text
Brick       read last 2 from app.log
PowerShell  Get-Content app.log -Tail 2
Bash        tail -n 2 app.log
```

Returned `WARN db 210` then `ERROR api 502`.

Keep · `read last 2 from app.log`

## T07

**Obtain the SHA-256 of the log.**

Direct in Brick · 1 / 1 / 1 stages

```text
Brick       show details app.log
PowerShell  Get-FileHash app.log
Bash        sha256sum app.log
```

Identical SHA-256 in all three. Brick included it in a formatted metadata table.

Proposed · phase 2 · `hash app.log`

## T08

**Reject creation over an existing log without changing it.**

Direct in Brick · 1 / 1 / 2 stages

```text
Brick       create app.log
PowerShell  New-Item -ItemType File -Path app.log
Bash        (set -C; : > app.log)
```

Creation refused. The backup and later digest verified that the original survived.

Keep · `create app.log`

## T09

**Copy the log and check byte equality.**

Direct in Brick · 2 / 3 / 2 stages

```text
Brick       copy app.log to old.log; compare app.log with old.log
PowerShell  Copy-Item app.log old.log; (Get-FileHash app.log).Hash -eq (Get-FileHash old.log).Hash
Bash        cp app.log old.log && cmp app.log old.log
```

Brick reported identical files. Bash `cmp` returned 0 and PowerShell returned True.

Proposed · phase 1 · `copy app.log to old.log then compare app.log with old.log`

## T10

**Change the known single 503 to 504.**

Direct in Brick · 1 / 2 / 1 stages

```text
Brick       replace "503" with "504" in app.log
PowerShell  (Get-Content app.log -Raw).Replace('503','504') | Set-Content app.log -NoNewline
Bash        sed -i 's/503/504/' app.log
```

One replacement. The next comparison confirmed that the log changed at the intended line.

Keep · `replace "503" with "504" in app.log`

## T11

**Report the removed and added lines.**

Direct in Brick · 1 / 3 / 1 stages

```text
Brick       compare old.log with app.log
PowerShell  Compare-Object (Get-Content old.log) (Get-Content app.log)
Bash        diff -u old.log app.log
```

A readable unified diff showed 503 becoming 504. Brick returned `failed` for that difference.

Proposed · phase 0 · `compare old.log with app.log`

## T12

**Leave the file unchanged if ERROR occurs more than once, then show its contents.**

Direct in Brick · 2 / 4 / 6 stages

```text
Brick       replace "ERROR" with "FAIL" in app.log; read app.log
PowerShell  $s = Get-Content app.log -Raw; if ($s.Split('ERROR').Count -eq 2) { Set-Content app.log ($s.Replace('ERROR','FAIL')) -NoNewline } else { Write-Warning 'ambiguous' }; Get-Content app.log
Bash        if [ "$(grep -o ERROR app.log | wc -l)" -eq 1 ]; then sed -i s/ERROR/FAIL/ app.log; else echo ambiguous; fi; cat app.log
```

Brick rejected two matches without writing. PowerShell and Bash required explicit checks.

Keep · `replace "ERROR" with "FAIL" in app.log`

## T13

**Change every ERROR to FAIL and verify.**

Direct in Brick · 2 / 3 / 2 stages

```text
Brick       replace all "ERROR" with "FAIL" in app.log; read app.log
PowerShell  (Get-Content app.log -Raw).Replace('ERROR','FAIL') | Set-Content app.log -NoNewline; Get-Content app.log
Bash        sed -i 's/ERROR/FAIL/g' app.log && cat app.log
```

Two substitutions. The resulting lines contained 504 and 502.

Keep · `replace all "ERROR" with "FAIL" in app.log then read app.log`

## T14

**Rename a file, move it into ready, then list ready.**

Direct in Brick · 2 / 2 / 2 stages

```text
Brick       move "work/notes; v1.txt" to work/inbox/ready/brief.txt; open tier work/inbox/ready
PowerShell  Move-Item 'work/notes; v1.txt' work/inbox/ready/brief.txt; Get-ChildItem work/inbox/ready
Bash        mv 'work/notes; v1.txt' work/inbox/ready/brief.txt && ls work/inbox/ready
```

The destination path also sets the new filename. `brief.txt` appeared in ready.

Keep · `move "work/notes; v1.txt" to work/inbox/ready/brief.txt`

## T15

**Locate all .txt files recursively in work.**

Direct in Brick · 1 / 1 / 1 stages

```text
Brick       search files "*.txt" in work
PowerShell  Get-ChildItem work -Recurse -File -Filter *.txt
Bash        find work -type f -name '*.txt'
```

All found small.txt, big.txt and brief.txt.

Keep · `search files "*.txt" in work`

## T16

**Find lines containing both api and ERROR in either order.**

Direct in Brick · 1 / 1 / 2 stages

```text
Brick       search all api ERROR in old.log
PowerShell  Select-String -Path old.log -Pattern '(?=.*api)(?=.*ERROR)'
Bash        grep -in api old.log | grep -i ERROR
```

Two matches, lines 2 and 4. Brick expressed the conjunction directly.

Keep · `search all api ERROR in old.log`

## T17

**Find the lowercase phrase error api with case matching. Expect no hits.**

Gap in Brick · 1 / 1 / 1 stages

```text
Brick       search exact "error api" in old.log
PowerShell  Select-String -CaseSensitive -SimpleMatch 'error api' old.log
Bash        grep -nF 'error api' old.log
```

Brick’s `exact` selects a case-insensitive phrase. It returned two uppercase hits for lowercase input.

Proposed · phase 2 · `search "error api" in old.log matching case`

## T18

**Find lines ending in an HTTP 5xx code by pattern.**

Gap in Brick · 1 / 1 / 1 stages

```text
Brick       search "5[0-9][0-9]$" in app.log
PowerShell  Select-String '5[0-9][0-9]$' app.log
Bash        grep -n '5[0-9][0-9]$' app.log
```

The brackets and dollar sign were literal in Brick. Both other shells found lines 2 and 4.

Proposed · phase 2 · `search "5[0-9][0-9]$" in app.log as a pattern`

## T19

**Search for a missing literal and distinguish no hits from an I/O error.**

Direct in Brick · 1 / 1 / 1 stages

```text
Brick       search absent in old.log
PowerShell  Select-String -SimpleMatch absent old.log
Bash        grep -nF absent old.log
```

Valid empty search. A separate missing-file probe in Brick failed. Bash grep returned 1 for no match.

Keep · `search absent in old.log`

## T20

**Count log lines by severity, most frequent first.**

Gap in Brick · 1 / 4 / 4 stages

```text
Brick       read app.log
PowerShell  Get-Content app.log | Group-Object { $_.Split(' ')[0] } | Sort-Object Count -Descending | Select-Object Name,Count
Bash        cut -d' ' -f1 app.log | sort | uniq -c | sort -rn
```

Brick provided lines. The comparators grouped FAIL twice and INFO and WARN once each.

Proposed · phase 3 · `read app.log giving lines then count by first word then sort by count descending`

## T21

**Return the two largest files in work, with sizes.**

Gap in Brick · 2 / 3 / 3 stages

```text
Brick       show details work; open tiers work
PowerShell  Get-ChildItem work -File -Recurse | Sort-Object Length -Descending | Select-Object -First 2 Name,Length
Bash        find work -type f -printf '%s %p\n' | sort -rn | head -2
```

Brick showed a total and the tree. The comparators returned big.txt (11) and small.txt (5).

Proposed · phase 3 · `list files in work recursively then sort by size descending then take 2 then keep name and size`

## T22

**Save just the matching FAIL lines to a new file.**

Gap in Brick · 1 / 3 / 1 stages

```text
Brick       search FAIL in app.log
PowerShell  Select-String -SimpleMatch FAIL app.log | Select-Object -ExpandProperty Line | Set-Content fails.txt
Bash        grep -F FAIL app.log > fails.txt
```

Two hits on screen. Only the comparators produced fails.txt directly from the hits.

Proposed · phase 3 · `search FAIL in app.log then keep text then save as fails.txt`

## T23

**Copy both logs into archive with a wildcard, then list it.**

Direct in Brick · 2 / 2 / 2 stages

```text
Brick       copy *.log to archive; open tier archive
PowerShell  Copy-Item *.log archive; Get-ChildItem archive
Bash        cp *.log archive/ && ls archive
```

Two files copied. The wildcard result contained typed source, target, state and count.

Keep · `copy *.log to archive`

## T24

**Copy a tree and verify that the file contents match.**

Direct in Brick · 2 / 2 / 2 stages

```text
Brick       copy tier archive to mirror; compare ./archive with ./mirror
PowerShell  Copy-Item archive mirror -Recurse; git diff --no-index --quiet archive mirror
Bash        cp -r archive mirror && diff -qr archive mirror
```

The qualified paths kept the whole chain on the directive route. Unqualified paths failed in a separate session probe.

Proposed · phase 1 · `copy tier archive to mirror then compare archive with mirror`

## T25

**Set aside a log reversibly, restore it and read the last line.**

Direct in Brick · 3 / 3 / 3 stages

```text
Brick       move old.log to holding; move holding/old.log to .; read last 1 from old.log
PowerShell  Move-Item old.log holding; Move-Item holding/old.log .; Get-Content old.log -Tail 1
Bash        mv old.log holding/ && mv holding/old.log . && tail -1 old.log
```

All three moved out and back via holding. A separate Brick test exercised actual rubbish recovery.

Proposed · phase 4 · `delete old.log then restore last deletion`

## T26

**Sort a file and remove duplicate lines.**

Gap in Brick · 1 / 2 / 1 stages

```text
Brick       read names.txt
PowerShell  Get-Content names.txt | Sort-Object -Unique
Bash        sort -u names.txt
```

Brick displayed four lines. Both alternatives returned apple, kiwi and pear in order.

Proposed · phase 3 · `read names.txt giving lines then remove duplicates then sort by text`

## T27

**Sum the credits column of a simple CSV.**

Gap in Brick · 1 / 2 / 1 stages

```text
Brick       read costs.csv
PowerShell  Import-Csv costs.csv | Measure-Object credits -Sum
Bash        awk -F, 'NR>1 {total+=$2} END {print total}' costs.csv
```

Brick displayed the CSV. Both comparators computed 66. The Bash version only handles this simple dialect.

Proposed · phase 3 · `read costs.csv as a table then sum credits`

## T28

**Validate that config.json is parseable JSON.**

Gap in Brick · 1 / 2 / 1 stages

```text
Brick       read config.json
PowerShell  Get-Content config.json -Raw | Test-Json
Bash        json_pp < config.json
```

Showing JSON did not establish validity. PowerShell validated it and Ubuntu’s json_pp parsed it.

Proposed · phase 3 · `check json config.json`

## T29

**Check a valid Python file without running it.**

Direct in Brick · 1 / 1 / 1 stages

```text
Brick       check syntax src/probe.py
PowerShell  python -m py_compile src/probe.py
Bash        python3 -m py_compile src/probe.py
```

Brick explicitly passed. Both compiler CLIs exited 0 and wrote bytecode caches.

Keep · `check syntax src/probe.py`

## T30

**Check a Python tree and locate a nested syntax error.**

Workaround in Brick · 4 / 1 / 1 stages

```text
Brick       check syntax src
            search files "*.py" in src
            check syntax src/probe.py; check syntax src/lib/bad.py
PowerShell  python -m compileall -q src
Bash        python3 -m compileall -q src
```

The tier check reported no Python files. Enumerating both files and checking them individually found bad.py at line 1.

Proposed · phase 0 · `check syntax src`

## T31

**Run the print-only probe behind, wait and retrieve its output.**

Gap in Brick · 3 / 2 / 3 stages

```text
Brick       run src/probe.py behind; wait for %1; read log %1
PowerShell  Start-Process python -ArgumentList src/probe.py -RedirectStandardOutput probe.out -WindowStyle Hidden -Wait; Get-Content probe.out
Bash        python3 src/probe.py > probe.out & job=$!; wait "$job" && cat probe.out
```

Launch returned a generic Operations error. JSONL refused to wait. Neither a job nor 4729 was returned. Both other shells returned 4729.

Proposed · phase 5 · `run src/probe.py behind then wait for it up to 30 seconds then read its log`

## T32

**Create guard.txt only after entering the requested tier. Here the tier is missing.**

Gap in Brick · 3 / 3 / 3 stages

```text
Brick       change tier missing; create guard.txt; open tier .
PowerShell  Set-Location missing && New-Item guard.txt -ItemType File; Test-Path guard.txt
Bash        cd missing && touch guard.txt; test -e guard.txt
```

Brick could not enter the tier but created `guard.txt` in the original location. The other shells skipped the write.

Proposed · phase 1 · `change tier missing then create guard.txt`

## T33

**Ensure app.log exists without overwriting it or reporting an error, then read its last line.**

Gap in Brick · 2 / 3 / 2 stages

```text
Brick       create app.log; read last 1 from app.log
PowerShell  if (!(Test-Path app.log)) { New-Item app.log -ItemType File }; Get-Content app.log -Tail 1
Bash        touch app.log && tail -1 app.log
```

The file survived but Brick reported an error. The other two completed cleanly. Bash touch updated timestamps.

Proposed · phase 2 · `create app.log if missing then read last 1 from app.log`

## T34

**Preview the actual copy operation with concrete source and target, without writing.**

Gap in Brick · 2 / 1 / 1 stages

```text
Brick       show details app.log; open tier archive
PowerShell  Copy-Item app.log archive/next.log -WhatIf
Bash        printf 'copy %s to %s\n' app.log archive/next.log
```

PowerShell previewed the actual operation. Bash printed a proposed string only. Brick inspected the paths.

Proposed · phase 4 · `copy app.log to archive/next.log as a preview`

## T35

**Package archive in a tar file and list its members.**

Gap in Brick · 1 / 2 / 2 stages

```text
Brick       open tiers archive
PowerShell  tar -cf logs.tar archive; tar -tf logs.tar
Bash        tar -cf logs.tar archive && tar -tf logs.tar
```

Brick listed files. Both hosts invoked tar and listed both archived logs.

Proposed · phase 6 · `pack archive as logs.tar then list contents of logs.tar`

## T36

**Initialise an isolated repository, stage one file and show status.**

Gap in Brick · 2 / 3 / 3 stages

```text
Brick       open tier repo; list software
PowerShell  git -C repo init -q; git -C repo add note.txt; git -C repo status --short
Bash        git -C repo init -q && git -C repo add note.txt && git -C repo status --short
```

No registered Git directive or listed Git tool. Both comparators invoked Git and reported a staged note.txt.

Proposed · phase 6 · `start repository in repo then stage repo/note.txt then show changes in repo`

## T37

**List a hidden entry without changing future listings.**

Direct in Brick · 2 / 2 / 2 stages

```text
Brick       expose tier work; open tier work
PowerShell  Get-ChildItem work -Force; Get-ChildItem work
Bash        ls -A work && ls work
```

The first listing included .hidden and the second did not. Windows used a hidden attribute.

Keep · `expose tier work`

## T38

**Set and read a session environment value.**

Gap in Brick · 1 / 2 / 2 stages

```text
Brick       set variable BRICK_STUDY to test
PowerShell  Set-Item Env:BRICK_STUDY test; Get-Item Env:BRICK_STUDY
Bash        export BRICK_STUDY=test; printenv BRICK_STUDY
```

No session variable directive. The test router sent the phrase to the unavailable worker. One-shot rejected set as unknown.

Proposed · phase 5 · `set environment BRICK_STUDY to "test" then show environment BRICK_STUDY`

## T39

**Get targeted help on reading a file.**

Gap in Brick · 2 / 1 / 1 stages

```text
Brick       help read
            help
PowerShell  Get-Help Get-Content -Parameter Tail
Bash        tail --help
```

The test session routed `help read` away. One-shot rejected the operand. `help` gave a broad listing.

Proposed · phase 1 · `help read`

## T40

**Find a line and return one line on each side.**

Workaround in Brick · 2 / 1 / 1 stages

```text
Brick       search "WARN db" in app.log
            read app.log from 2 to 4 with numbers
PowerShell  Select-String 'WARN db' app.log -Context 1,1
Bash        grep -n -C1 'WARN db' app.log
```

The hit at line 3 supplied the range for a second request for lines 2–4.

Proposed · phase 2 · `search "WARN db" in app.log with 1 line around`

## T41

**Read only the first 12 bytes of the ASCII log.**

Gap in Brick · 1 / 1 / 1 stages

```text
Brick       read app.log from 1 to 2
PowerShell  Get-Content app.log -AsByteStream -TotalCount 12
Bash        head -c12 app.log
```

Brick returned two whole lines. The hosts returned 12 bytes, ending with the first F.

Proposed · phase 2 · `read app.log from byte 1 to 12`

## T42

**List visible names in work to depth two, omitting deeper entries.**

Direct in Brick · 1 / 1 / 1 stages

```text
Brick       open tiers work up to 2 levels
PowerShell  Get-ChildItem work -Recurse -Depth 1 -Name
Bash        find work -mindepth 1 -maxdepth 2 ! -name '.*'
```

The listings stopped at ready and big.txt. The deeper brief.txt stayed out.

Keep · `open tiers work up to 2 levels`

## T43

**Create a UTF-8 file with a literal semicolon and verify the text.**

Direct in Brick · 2 / 2 / 2 stages

```text
Brick       write in "café; 東京" unicode.txt; read unicode.txt
PowerShell  Set-Content unicode.txt 'café; 東京'; Get-Content unicode.txt
Bash        printf '%s\n' 'café; 東京' > unicode.txt && cat unicode.txt
```

All three returned café and 東京 with the literal semicolon intact.

Keep · `write in "café; 東京" unicode.txt then read unicode.txt`

## T44

**Capture a text file in a variable and use that value twice.**

Gap in Brick · 2 / 2 / 2 stages

```text
Brick       read unicode.txt; read unicode.txt
PowerShell  $line = Get-Content unicode.txt; Write-Output $line $line
Bash        line=$(cat unicode.txt); printf '%s\n' "$line" "$line"
```

Two reads matched here but do not bind a reusable value or preserve a snapshot if the file changes.

Proposed · phase 3 · `read unicode.txt as text then remember as greeting then show value greeting twice`

## T45

**List running operations with identifiers.**

Direct in Brick · 1 / 2 / 2 stages

```text
Brick       list operations
PowerShell  Get-Process | Select-Object Id,Name -First 5
Bash        ps -eo pid,comm | head -6
```

Operation rows included identifiers. The host samples were capped at five processes.

Keep · `list operations`

## T46

**Count all files and sum their bytes under work, including dot files.**

Direct in Brick · 1 / 2 / 2 stages

```text
Brick       show details work
PowerShell  Get-ChildItem work -Force -File -Recurse | Measure-Object Length -Sum
Bash        find work -type f -printf '%s\n' | awk '{sum+=$1} END {print NR,sum}'
```

Four files and 18 bytes, including the hidden file.

Keep · `show details work`

## T47

**Extract the first line of every log in archive with its filename.**

Workaround in Brick · 3 / 3 / 1 stages

```text
Brick       open tier archive
            read archive/app.log from 1 to 1; read archive/old.log from 1 to 1
PowerShell  Get-ChildItem archive/*.log | ForEach-Object { "$($_.Name) $(Get-Content $_ -TotalCount 1)" }
Bash        head -n1 archive/*.log
```

Listed the tier and supplied both paths in the next request. The command echoes identified each file.

Proposed · phase 3 · `list files in archive matching "*.log" then read first 1 from each`

## T48

**Verify that the copied tree now differs at one path.**

Direct in Brick · 2 / 2 / 2 stages

```text
Brick       write in "changed" mirror/app.log; compare archive with mirror
PowerShell  Add-Content mirror/app.log changed; git diff --no-index --name-only archive mirror
Bash        echo changed >> mirror/app.log && diff -qr archive mirror
```

Only app.log was different. Brick and both diff tools signalled a nonzero or failed result.

Proposed · phase 0 · `compare archive with mirror`

## T49

**Distinguish a missing comparison input from a real difference.**

Workaround in Brick · 1 / 3 / 1 stages

```text
Brick       compare absent.txt with app.log
PowerShell  Compare-Object (Get-Content absent.txt) (Get-Content app.log)
Bash        diff -u absent.txt app.log
```

The same failed code accompanied usage text. The separate details check in T50 confirmed absence. Bash diff used exit 2 for trouble and 1 for differences.

Proposed · phase 0 · `compare absent.txt with app.log`

## T50

**Check whether a file exists, without a diagnostic error on absence.**

Gap in Brick · 1 / 1 / 1 stages

```text
Brick       show details absent.txt
PowerShell  Test-Path -LiteralPath absent.txt -PathType Leaf
Bash        test -f absent.txt
```

`show details` returned a diagnostic failure. The comparators exposed a boolean or a test exit status.

Proposed · phase 2 · `check file absent.txt`

## T51

**If any wildcard copy would collide, leave the entire destination unchanged.**

Direct in Brick · 3 / 7 / 5 stages

```text
Brick       copy old.log to clash; copy *.log to clash; open tier clash
PowerShell  Copy-Item old.log clash; $files = Get-ChildItem *.log; if (!($files | Where-Object { Test-Path (Join-Path clash $_.Name) })) { Copy-Item *.log clash }; Get-ChildItem clash
Bash        cp old.log clash/; (for f in *.log; do [ ! -e "clash/$f" ] || exit 1; done; cp *.log clash/); ls clash
```

Brick preflight rejected the batch and left only old.log. The other two required a separate preflight.

Keep · `copy *.log to clash`

## T52

**Write literal text including both vertical bars, then read it back.**

Workaround in Brick · 4 / 2 / 2 stages

```text
Brick       write in "|keep|" bars.txt; read bars.txt
            write in '"|keep|"' retry.txt; read retry.txt
PowerShell  Set-Content bars.txt '|keep|'; Get-Content bars.txt
Bash        echo '|keep|' > bars.txt && cat bars.txt
```

Brick stripped both bars on first write. Nested quotes worked on retry.txt and a later replacement repaired bars.txt.

Proposed · phase 1 · `write in "|keep|" bars.txt then read bars.txt`

## T53

**Read a file literally named log.**

Workaround in Brick · 2 / 1 / 1 stages

```text
Brick       read "log"
            read ./log
PowerShell  Get-Content -LiteralPath log
Bash        cat log
```

`read "log"` selected `read log`. The qualified path returned the file.

Proposed · phase 1 · `read "log"`

## T54

**Populate three different files with the same contents.**

Direct in Brick · 3 / 1 / 2 stages

```text
Brick       write in "ready" a.txt; copy a.txt to b.txt; copy a.txt to c.txt
PowerShell  Set-Content -Path a.txt,b.txt,c.txt -Value ready
Bash        echo ready | tee a.txt b.txt c.txt
```

All three files contained ready. PowerShell accepted a path array and Bash used tee.

Proposed · phase 2 · `write "ready" to a.txt and b.txt and c.txt as lines`

## T55

**Create a file from scratch, then return via the previous directory.**

Direct in Brick · 4 / 4 / 3 stages

```text
Brick       change tier work; create trial.txt; change tier back; tier
PowerShell  Push-Location work; New-Item trial.txt -ItemType File; Pop-Location; Get-Location
Bash        cd work && touch trial.txt && cd -
```

`change tier back` returned here. It toggles two locations and a real child named back has priority.

Proposed · phase 2 · `change tier work then create trial.txt then return to previous tier`

## T56

**Return only the filename of each file containing FAIL under archive.**

Gap in Brick · 1 / 2 / 2 stages

```text
Brick       search FAIL in archive
PowerShell  Select-String -SimpleMatch FAIL archive/* -List | Select-Object -ExpandProperty Filename
Bash        grep -rlF FAIL archive | xargs -n1 basename
```

Two formatted matches named the same file. No projection to app.log alone.

Proposed · phase 3 · `search FAIL in archive then keep name then remove duplicates`
