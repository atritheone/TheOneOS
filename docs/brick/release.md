# Brick release report

> These measurements describe the earlier two-language build. [Current Brick](README.md) ships one language and 235 directives. See the [current VM results](evidence/default/verified.json) for the build tested after the change.

**22 December 2026 · Checkout build verified in disposable VirtualBox guests**

[Try Brick](README.md) · [Every measured task and timing](measurements.md) · [Implementation and limits](implementation.md) · [Reproduce](../../scripts/brick/README.md)

## What passed

**Brick completed 56 of 56 tasks directly, up from 30 direct successes and six workarounds.** A second boot reproduced the result. On each boot we started separate sessions for English directives and typed calls, built new fixtures and checked the resulting data or effects. Six tasks require a specific rejection. A success flag on one of those tasks would fail the run.

| Original workload | Direct successes | Additional workarounds | Gaps | Written stages across all attempts | Characters |
|---|---:|---:|---:|---:|---:|
| Brick before the changes | 30 | 6 | 20 | 99 | See [original study](field-study.md) |
| Brick 2 | 56 | 0 | 0 | 97 | 2,562 |
| PowerShell 7 on Windows | 56 | 0 | 0 | 113 | 3,656 |
| Bash on Ubuntu WSL | 55 | 0 | 1 | 99 | 2,221 |

Brick 2 required fewer stages than PowerShell on 14 tasks, tied on 37 and required more on five. Against Bash the split was eight, 40 and eight. Brick’s English took fewer characters than PowerShell on 47 tasks and fewer than Bash on 17. The comparison includes installed shell utilities such as Git, Python and tar. T34 required a preview from the actual copy operation. The tested Bash command printed the intended paths without validating the copy. On the 55 common successes, the stage totals are 96, 112 and 98 respectively.

These are specific solutions to a fixed workload. A stage is a written directive, utility or command invocation in the original counting scheme. One stage might operate on many files. Different quoting, aliases or shell programs could change the result. The [current comparison](comparison.md) shows the English request, corresponding typed call, PowerShell and Bash for every task. The [original commands](trials.md) also include Brick 1. The new performance runs executed both host shells again.

### What changed in the comparison

[The literal proposals](evidence/v2/proposal-trials.jsonl) and their [repeat](evidence/v2/proposal-repeat.jsonl) are regression tests. For the scored run we made nine tasks more explicit. T12, T14, T23, T25, T32, T37 and T55 include reads, listings or checks also present in the host commands. T48 and T51 include the setup step the other shells performed during the task. T51 includes its final listing too. The four attached LF-terminated log lines in T04 cost 51 characters. T37 uses `expose tier work also open tier work` to return the three visible and hidden entries followed by the two ordinary entries in the same request. That brings the English total to **56 requests**. Shared setup and independent assertions are excluded for every shell.

| Outcome under test | How it was verified |
|---|---|
| T08, T12 and T51 · existing file, ambiguous edit, wildcard collision | `already_exists`, `match_count` and `already_exists`. File contents and destination membership stayed intact. |
| T30 · invalid nested Python | `syntax_error` after checking both files. The diagnostic points to line 1, column 9 of `src/lib/bad.py`. |
| T32 · failed navigation | `not_found`, a skipped create, no marker and unchanged current tier. The corresponding valid navigation creates the file only inside that tier. |
| T49 · missing input | `not_found` with the missing path. T11 and T48 instead identify real differences. |
| T20, T21, T22 and T27 · data work | Counts 2, 1, 1. Two files of 11 and 5 bytes. Exactly 26 output bytes. A numeric sum of 66, including a repeat with a comma inside a quoted cell. |
| T31 and T38 · program lifecycle | The background program printed 4729 and exited with status 0. Independent probes covered a nonzero exit, arguments, streams, cancellation, timeouts, private logs and isolated environment variables. |
| T34, T35 and T36 · tools | A concrete preview with no target written, a tar archive that extracted byte-for-byte and one staged repository path. Independent tests verified Git interoperability and unsafe archive rejection. |

The [matched English and typed receipts](evidence/v2/trials.jsonl), [other boot](evidence/v2/repeat.jsonl) and [assertions](../../scripts/brick/trials.py) separate an observed outcome from the checks that earned it. The grammar accepted all 105 original names and 79 aliases. The 236 canonical directives include 131 additional names. The catalogue tests parse each example, verify its typed form, reject malformed arguments and check availability under GUI and headless settings. They do not perform every OS-changing action.

## Where the stage count changes

The two largest savings shared by both comparisons came from checks Brick performs before a write. In [T12](trials.md#t12), `replace "ERROR" with "FAIL" in app.log` rejected the ambiguous edit itself. A separate read confirmed the unchanged text. PowerShell split the whole string to count matches before editing. Bash combined `grep` and `wc` before reaching `sed`. The totals were two, four and six stages. In [T51](trials.md#t51), Brick checked all wildcard destinations as part of the copy. Including setup and the final listing, the totals were three, seven and five.

Nine tasks took more stages in Brick than at least one host solution. Every row still took only one Brick submission. A larger stage count can reflect an explicit check, a separately named transformation or a redundant step in the tested solution.

| Task | Brick / PowerShell / Bash | Why the counts differed |
|---|---:|---|
| [T21 · Two largest files](trials.md#t21) | 4 / 3 / 3 | Brick separates `take 2` and `keep name and size`. PowerShell combines both in `Select-Object`. Bash formats the size and path inside `find`. |
| [T22 · Save matching lines](trials.md#t22) | 3 / 3 / 1 | Brick and PowerShell select the text field of each match. Bash redirects `grep` output directly. Brick’s default writer refuses an occupied destination. |
| [T26 · Distinct sorted lines](trials.md#t26) | 3 / 2 / 1 | Brick names reading, deduplication and sorting separately. Both host sort commands offer a uniqueness option. |
| [T27 · Sum a CSV column](trials.md#t27) | 2 / 2 / 1 | Bash used one `awk` program on simple comma-separated input. The Brick test also exercised a quoted comma, which requires a CSV-aware reader. |
| [T31 · Background output](trials.md#t31) | 3 / 2 / 3 | Brick names launch, waiting and retrieval. PowerShell handled waiting and redirection inside `Start-Process`. |
| [T44 · Reuse a variable](trials.md#t44) | 3 / 2 / 2 | Brick gives the snapshot its own stage. Assignment surrounds the read in both host shells. |
| [T47 · First lines](trials.md#t47) | 2 / 3 / 1 | Brick lists a typed file selection before `read first 1 from each`. Bash expands the wildcard for `head`. |
| [T55 · Return to the previous tier](trials.md#t55) | 4 / 4 / 3 | The measured solution requested `tier` at the end. Both `return to previous tier` and Bash’s `cd -` already return the path. This is an opportunity to shorten the caller. |
| [T56 · Names of matching files](trials.md#t56) | 3 / 2 / 2 | Brick projects and deduplicates names after searching. The host searches offer one result per file. For nested tiers where names repeat, project `path` in Brick to retain each distinct location. |

The [timing workload](measurements.md#same-five-results-in-one-submission) provided another useful test of composition. Saving each intermediate result in a variable and combining them took nine stages. The new `also` form returns all three independent read groups in three stages. The [window](evidence/v2/collection.png) and the [typed request](implementation.md#several-answers-in-one-request) show both ways to use it.

## What the model has to write

The [local tokenizer](comparison.md#command-cost-for-an-ai) counted **674 tokens in Brick English**, 1,146 in PowerShell and 824 in Bash. English used fewer tokens on 54 tasks against PowerShell and 34 against Bash. Explicit Brick call objects used 2,415 tokens. These measurements cover the submitted inputs, including T04’s text, and exclude the conversation and tool responses. A shorter input can still lead to a larger answer.

The full catalogue alone costs 42,297 tokens, far above the 4,096-token context used in this experiment. The [choice checker](../../scripts/brick/choices.py) allows a caller to offer a few trusted sentences, match a model response locally and construct the typed request itself. It checks the full chain, selected file, limits and the session’s grammar digest. It does not infer the user’s intention.

### What the client sends back

On a second copy of the edited log, the [five requested values](comparison.md#the-cost-of-returning-five-values) took **352 tokens with complete row metadata, 109 with just the text and digest**. The client verified all three groups before preparing a response. The shorter English command plus the reduced rows took 129 tokens in total. Asking Brick to select the fields with three `then keep` clauses took 141 tokens in total and also reduced how much row data the client received.

That saving is appropriate for a summary of the lines. A later edit or citation might require the omitted paths, revisions and positions. This comparison uses compact arrays of model-facing rows in a separate fixed tier and excludes receipts. The timing study below reports Brick’s own row accounting for its own paths.

## The model test

In [252 fixed prompts](assessment.md), one local model selected the right command or asked for clarification on 31 of 42 first attempts with Brick, 30 with PowerShell and 32 with Bash. For exact template writing the scores were 19, eight and 17. These test scores differ from the 56 verified shell outcomes above. The latter measure what the shell can do with a correct command. A model can still choose the wrong file, omit quotes or guess a missing operand. The model had no authority to execute its suggestions.

A [subsequent parser check](assessment-results.md#what-the-brick-parser-would-accept) found 16 invalid first attempts in the writing condition. Seven more parsed successfully while choosing different steps or guessing an omitted value. The [reviewed transfer example](implementation.md#bind-an-approved-file-transfer) uses the intended action and file names from the caller. In the guest, a wrong destination was rejected, a correct preview left the target absent and a single approved copy could be retried with the same key without duplicating the write.

The first model choices for navigation used a semicolon in two of three cases per shell. We [tested every distinct write option](assessment-results.md#file-effects-of-the-offered-commands) in 108 additional fixtures, separately from inference. When navigation failed, a semicolon let the write occur in the starting folder on all nine checks. The [dependent creation helper](implementation.md#require-successful-navigation-before-creating-a-file) checks the two intended names and `then` before requesting a preview. It rejected all nine incorrect alternatives in the guest. An approved plan created only the selected file, and repeating its key returned the same receipt.

## Speed

All **5,000 timed requests** returned the expected outcomes. The [measurements](measurements.md) cover 4,000 comparisons and 1,000 tests on larger fixtures and boundary cases. Each condition has 100 observations across two runs. The three VM configurations each used two independent boots. Warm requests were shuffled after warm-up and fresh processes ran last. Values below are medians in milliseconds.

| Request | Brick inside guest pipe | Standard VM exchange | Adaptive VM experiment | PowerShell | Bash |
|---|---:|---:|---:|---:|---:|
| Last two lines | 3.02 | 69.55 | 17.79 | 1.32 | 1.02 |
| Tail, find and hash together | 4.95 | 69.90 | 19.97 | 2.23 | 3.19 |
| Find a function in Brick’s source | 6.86 | 74.58 | 21.99 | 4.76 | 2.24 |

The [original combined request](field-study.md) took 135.3 ms through the VM exchange. The updated Operations broker waits up to 30 ms for a small v2 reply so one exchange can carry it all. With the standard worker, the request took 69.90 ms. A test worker polling every 4 ms during a burst brought that to 24.37 ms. Adding Windows directory notifications to the controller gave 24.74 ms. The adaptive worker rescans immediately, polls every 1 ms for 25 ms and every 8 ms until 250 ms. This combination with notifications took **19.97 ms**. Both test workers return to a 150 ms wait when idle. The regular VM worker is unchanged.

### Speed targets

Brick met **all nine** [p95 targets](measurements.md#performance-targets). The direct guest objectives cover a warm read, first page of source search and a fresh location query. The revised exchange objective applies to each of six warm tasks.

| Measurement | Objective | Observed p95 |
|---|---:|---:|
| Last two lines through the guest pipe | Below 10 ms | 4.77 ms |
| Guest source search through the first page | Below 50 ms | 8.35 ms |
| Fresh location through the guest broker | Below 250 ms | 233.29 ms |
| Highest of six warm p95s on the adaptive exchange | Below 50 ms each | 30.44 ms for source search |

The [Operations Server tests](../../scripts/brick/test_sampling.py) reproduced a delay when a periodic scan of running processes held up unrelated connections. A single worker now collects those statistics, and concurrent readers share a fresh sample. The connection loop still reaps child processes. The number of warm adaptive requests taking over 50 ms went from **20 of 600 to 0 of 600**. The combined p99 across the six tasks fell from 61.86 to 29.41 ms. The median edged up from 18.54 to 18.77 ms. The [comparison](measurements.md#operations-server-sampling) checks the same task order and 28 identical source files alongside the one changed server. The two builds ran on different boots, so host load and scheduling also contribute to the difference.

The guest pipe measurements come from the active polling runs. They include serialisation and communication with Brick. The engine alone took 3.36 ms median for the combined request. The active sessions’ highest reported process memory was 88.09 MiB. The [complete samples](evidence/v2/timings.jsonl) retain outliers. The tables include p95, p99, CPU and time to the first internal item.

The host shells were faster over their local pipes. The end-to-end Brick numbers include the VM exchange. Fresh Bash includes WSL startup. All fresh tests created new processes on running systems with normal OS caches. The three shells searched identical source bytes during this comparison. The earlier study used a different revision. Each combined request returned the last two lines, both matches and the same digest from the same 49-byte log. Brick returned 859 bytes of typed rows including paths and positions. PowerShell and Bash printed 119 and 128 bytes of trimmed console text respectively. Those counts exclude transport and receipts.

### Large files and tiers

The original structured session lost parts of the requested 5,100 lines. A manual workaround took 51 calls and 7.72 seconds. In [eight checks across six fresh guests](measurements.md#exact-bulk-reads), a single read and its continuations returned **5,100 exact, consecutive lines in 26 pages** every time. The standard worker took 2.08–2.09 seconds, active polling took 0.88–0.93 seconds and adaptive polling took 0.84–0.87 seconds. All eight used a polling controller. One-shot mode reports an incomplete result and recommends a session if paging is needed.

After building the line index, reading lines 49,991 through 50,000 charged 140 bytes and took 1.74 ms in the engine. A no-match search checked all 700,000 bytes. Counting files in a tree of 1,024 ordinary and 16 hidden files took 108.95 ms in the engine, down from 207.44 ms in the [earlier build](measurements.md#startup-and-listing-changes). The current end-to-end median was 136.58 ms. The engine skips unused metadata when only a count is needed. [Larger fixtures and full output](measurements.md#larger-fixtures-and-full-output)

## Durability and permissions

[Listing and startup tests](../../scripts/brick/test_traversal.py) check that a count still visits the expected entries, a projection retains the same fields and a subsequent edit invalidates both a preview and a paged result. When the working tier falls outside the available drives, Brick now returns a denial without leaking a physical path or throwing a second exception during formatting.

[Additional file and data tests](../../scripts/brick/test_integrity.py) caught errors beyond the 56 tasks. An unfinished `move note to` fails before the first effect. `move note to "to"` still works. A wildcard preview succeeds on the first use of the private journal and detects a foreign file added during approval. Numbered edits agree with line reads on text containing Unicode separators. Boolean and numeric JSON values compare separately. Multi-file byte streams save their original bytes. A generated field that would overwrite a grouping key now reports a conflict.

We interrupted a real publication by resetting an isolated clone after the first file changed and before the last changed. The [first restart](evidence/v2/recovery-boot.json) hit a kernel panic in `/init` before Brick started. We preserved the log and restarted the same clone with the same disk, without touching the interrupted files. That boot succeeded. The cause of the first boot failure remains unknown.

**Five of 110 files held the new version**. The other 105 were untouched. The handshake advertised the unfinished transaction. After `recover changes`, all 110 original hashes matched, no staged files remained and there were no pending changes. Replaying the interrupted operation key returned `outcome_unknown`. A separate test with a completed key replayed the original receipt across sessions without appending again.

An [independent repeat](evidence/v2/recovery-repeat.json) on a fresh clone booted on the first restart. Eight files had changed and 102 were untouched. Recovery restored all 110 original hashes and left no pending changes. Retrying the interrupted key again returned `outcome_unknown`.

[Power-loss result and 29 post-reboot source hashes](evidence/v2/recovery.json) · [Guest check](../../scripts/brick/guest_recovery.py) · [Host interruption tests](../../scripts/brick/test_recovery.py)

An earlier recovery test exposed a metadata change during login. Recovery now distinguishes a system restart from a concurrent edit during the same boot. A changed metadata timestamp is tolerated only across a known boot boundary when file identity, contents, owner, group, mode, link count, size and modification time still agree. The host suite additionally stops child processes at 12 publication or receipt boundaries. Tests cover concurrent creation, interrupted journals, stale preview sources and newly occupied destinations.

Local multi-file publication is sequential. Other readers may see changes before the whole batch finishes. Recovery is an explicit operation and can refuse to overwrite newer data. The private journal and receipt store have finite quotas. A job ID does not grant a second session access to a private log. The broker continues to check the caller and uses the existing Runner identity.

### Approvals in the graphical shell

The project’s scripted GODDESS pilot passed its six existing categories with 35 recorded cases. The tests include a failed summary after a successful write, a changed working tier, an interrupted request and approval after the pilot had restarted. The [status trace](evidence/v2/pilot.json) keeps the successful tool receipt separate from the failed summary.

In a separate graphical check, Tab completed `has` to `hash` after `also`. It completed `no` as `"note; create marker"`, a single file containing `literal`. The [proposal](evidence/v2/proposal.png) shows the intended new tier `FieldNotes` and the [decision](evidence/v2/approval.png) shows a successful approval, an attempted second approval and a cancelled proposal for `CancelledNotes`. An [independent session](../../scripts/brick/guest_pilot.py) found none of the three targets before approval. Afterwards only `FieldNotes` existed. The responder used fixed test replies. The model assessment used a separate offline process.

## What shipped in this checkout

| [Phase](plan.md#delivery-order) | Implemented path | Evidence |
|---|---|---|
| 0 · Existing behaviour | Required arguments and quotes, recursive Python, comparison outcomes, wait, launch errors and clipping in version 1 | Earlier regression checks and 59 checks in the nine existing guest suites |
| 1 · One language | Shared grammar for GUI, one-shot, JSONL, typed calls and approved proposals. Completion, help and compatibility review | [All spellings](../../scripts/brick/test_catalogue.py), [session tests](../../scripts/brick/test_session.py), [GUI](evidence/v2/desktop.png), [three read groups](evidence/v2/collection.png) and [switch back](evidence/v2/preview.png) |
| 2 · File work | Exact ranges, binary attachments, cursors, guarded creation, search and context | [Boundary cases](../../scripts/brick/guest_limits.py) and [bulk reads](measurements.md#exact-bulk-reads) |
| 3 · Records | Typed piping, grouping, projection, filters, joins, decimal arithmetic and safe saving | [Stream tests](../../scripts/brick/test_streams.py) and [comparison workload](../../scripts/brick/trials.py) |
| 4 · Changes | Reviewed plans, stale detection, changes, undo, rubbish identifiers, keys and recovery | [Two-file edit and replay](../../scripts/brick/guest_checks.py) and the reboot above |
| 5 · Jobs | Broker-authorised execution, streams, status, bounded capture, deadlines and cancellation | [Job checks](../../scripts/brick/guest_jobs.py) and [three live cancellation forms](../../scripts/brick/guest_cancel.py) |
| 6 · Tools | Project, archive, local repository, OS services, recipes and optional transport adapters | [Project checks](../../scripts/brick/guest_projects.py), [native services](../../scripts/brick/guest_native.py), [provider tests](../../scripts/brick/test_providers.py) and [extensions](../../scripts/brick/test_extensions.py) |

The guest reported 0.32a on a test derivative of the validated image. The checkout version file reads 0.33. The tested software came from the checkout. [Source fingerprints](evidence/v2/verified.json) and a [repeat](evidence/v2/verified-repeat.json) cover all 25 core modules and the four changed existing applications. Each was hashed from inside Brick and compared with the host copy. The report also includes LF-normalised hashes for checkouts where Git rewrites line endings. The [packaging test](../../scripts/brick/test_package.py) built the OS file inventory and checked all 29 paths, digests and file modes. The 25 modules are read-only. The existing Brick, Array and Operations Server entry points keep their executable status. Ubuntu also ran the independent POSIX profile check. The original VM, hardware images and project deployment state were left alone.

The [host suite](../../scripts/brick/README.md#host-checks) passed all **110 tests on Windows and all 110 on Ubuntu WSL** with schema validation enabled. The existing Brick window startup test, Python Runner contract and 21 GODDESS transport tests passed as well. The VM agent contract reported a matching cached result on its last check. The authenticated guest runs above used the live test agent.

## Remaining limits

* The measured build required an explicit language switch. Current Brick opens directly in the new language.
* Forty-three actions use their original service handlers. Installed service permissions and interactive requirements still apply. Archives, Git and network providers implement the [documented subset](implementation.md#installed-features-and-boundaries). Remote repository operations require a separately installed provider. The guests were disconnected. Real external writes, network delivery, administration and hardware changes were excluded.
* File reads, data transforms and history are bounded. Some operators collect rows in memory. A recipe preview cannot predict a read that depends on an earlier simulated write. There is no general promise of atomic transactions across providers.
* The [model assessment](assessment.md) measures one installed model with fixed, synthetic tasks. Human first-reading accuracy requires actual participants. Hardware performance, a full autonomous agent comparison and comparative human readability remain unverified. The evidence supports the measured tasks and speedups only.
