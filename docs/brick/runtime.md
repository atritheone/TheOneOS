# How to build Brick 2

> **Historical design · 22 December 2026.** See the [implemented shell](README.md), [current reference](reference.md) and [new VM results](release.md). Source line numbers below refer to the original checkout.

[Plan](plan.md) · [Language](directives.md) · [Measurements](field-study.md)

This is the original design for the new execution path. The compatibility boundary is the current 105-directive catalogue, the GUI, `execute` format 1, `session --jsonl` version 1 and the test-only GODDESS integration.

## 1. Put a headless core under the existing shell

```text
GUI input     CLI text     JSONL text     JSONL typed call     approved proposal
    \            |              |                |                    /
     +-------- tokenise / validate against one versioned registry ----+
                                  |
                      typed steps with source spans
                                  |
              bind scope → resolve → check authority → plan
                                  |
                 run → typed events → journal / receipts
                                  |
                console        JSONL        legacy format 1
```

Extract in place behind adapters. The current executable has 23,530 source lines in the tested checkout. Retain its profiled path and startup contract. Avoid a second shell with a different parser. The module names below are proposed.

| Proposed module under `source/build software/brick/` | Start from | Deliverable |
|---|---|---|
| `catalogue.py` | [makespec and DIRECTIVESPECS](../../source/build%20software/brick/brick.py#L21014) | Versioned IDs, aliases, type signatures, clause rules, output schema, effects, help and provider capabilities. Build a prefix trie and constant-time ID lookup once. |
| `language.py` | [dispatch](../../source/build%20software/brick/brick.py#L11736), [completion](../../source/build%20software/brick/brick.py#L3467), [highlighting](../../source/build%20software/brick/brick.py#L12591), [connectors](../../source/build%20software/brick/brick.py#L13360), [routing](../../source/build%20software/brick/brick.py#L14707) | A token stream with raw and decoded text, quoting and spans. Parse both complete and incomplete input. Emit a typed syntax tree or a located diagnostic. No filesystem queries during parsing. |
| `context.py` | [drive handling](../../source/build%20software/brick/brick.py#L3185), [tier state](../../source/build%20software/brick/brick.py#L15079) | Explicit session object. Working tier and drive, prior tier, saved locations, hidden policy, values, limits, grants, handles and history. One task cannot mutate another task's process-wide cwd. |
| `results.py` and `render.py` | [directiveresult](../../source/build%20software/brick/brick.py#L11686), [guiprint](../../source/build%20software/brick/brick.py#L8351) | Domain outcomes and typed streams first. Put terminal styling, tables and scrollback in the renderer. Do not infer execution state from text colour, English prefixes or stderr. |
| `executor.py` | [runchain](../../source/build%20software/brick/brick.py#L12035) | Check types, limits and effects before execution. Resolve dynamic selections at their step. Track each transition, cancellation token and producer/consumer queue. |
| `files.py` and `changes.py` | [allowpaths](../../source/build%20software/brick/brick.py#L13046), [transactioncopy](../../source/build%20software/brick/brick.py#L13218), [replace](../../source/build%20software/brick/brick.py#L19941), [rubbish](../../source/build%20software/rubbish/rubbish.py#L485) | Share target resolution, preflight, content revisions, same-volume staging, rollback, recovery and receipts. Preserve kernel and Architect checks. |
| `streams.py` and `records.py` | [readtext](../../source/build%20software/brick/brick.py#L16998), [Search](../../source/build%20software/search/search.py#L268) | Reusable iterators for lines, matches, file entries, records and bytes. Move terminal-free search logic behind a provider. Retain isolation where required by the runtime. |
| `jobs.py` | [opsrun](../../source/build%20software/brick/brick.py#L6428), [Operations Server](../../source/build%20software/operations/operationsserver.py#L1543), [Runner](../../source/build%20software/runner/runner.py#L126) | Catalogue-only launch, scheduler-owned identity, scoped job handles, captured streams, wait, cancellation and exit outcomes. |
| `protocol.py` and `legacy.py` | [BrickSession](../../source/build%20software/brick/brick.py#L12161), [VM bridge](../../source/build%20software/operations/operationsserver.py#L1937) | Version negotiation, strict frames, text and typed requests, streaming, paging, deduplication, backpressure, authenticated resumption and v1 output adapters. |
| `providers/` | [Python manager calls](../../source/build%20software/brick/brick.py#L20482), [Array ZIP handling](../../source/build%20software/array/array.py#L2063), [network receive](../../source/build%20software/brick/brick.py#L19296) | Fixed interfaces for Python, project tools, archives, network, repository and OS services. No user-writable provider discovery or generic host command execution. |

Each extraction keeps the shipped entry point, confirms the packaging manifest includes its dependencies, and runs the same tests in the VM. Move graphics and terminal dependencies behind UI initialisation after checking for import-time registrations. Avoid importing GUI, media or conversation services for a simple read. Do not import Array's GUI into Brick to obtain its ZIP implementation.

## 2. Make each directive a contract

A registry entry is the public interface, separate from the function implementing it. Store one canonical ID, one English name, old aliases, typed positional slots, permitted suffixes, mutually exclusive groups, defaults, example sentences, input and output record versions, terminal capability, effect class, required service, permissions, cost bounds, retry behaviour and known errors. An alias maps to a canonical ID and never changes the effect. Use the same registry for help, highlighting, parsing, suggestions, tool schemas and tests. Publish a compact index with a version and digest. Fetch detailed schemas only on demand.

An abbreviated example follows.

```json
{
  "id": "files.replace",
  "version": 2,
  "name": "replace",
  "operands": [
    {"key":"old","type":"literal","empty":false},
    {"key":"new","connector":"with","type":"literal"},
    {"key":"target","connector":"in","type":"path"}
  ],
  "clauses": ["matching","expecting","once per file","as a preview"],
  "defaults": {"matches":1,"scope":"file"},
  "accepts": ["none"],
  "returns": ["plan.v1","change.v1"],
  "effect": "write",
  "requires": ["files.read","files.write"],
  "interfaces": ["gui","execute","session"],
  "retry": "receipt",
  "errors": ["not_found","match_count","stale_revision","permission_denied"]
}
```

Enforce these rules in CI.

* Every name and alias is unique after normalisation. A longer head cannot consume a quoted operand. Run collision checks against every old usage, real path corpus and adversarial boundary. Generate valid and invalid examples from the same grammar. Reject unreachable forms at build time.
* Text input, direct calls and approved proposals normalise to the same typed steps. A typed path is one path, even if its value is `then`, `*` or `behind`. Never join structured arguments, interpolate text and reparse them. If a provider needs an argument vector, pass the validated vector directly.
* No handler returns implicit success. A missing required argument, wrong input type or unsupported UI mode fails before any side effect. Ordinary messages, including lines beginning with “error”, do not alter status. The permission metadata is descriptive. Enforcement stays with the service and kernel.
* Return both canonical spelling and user spelling where useful. Preserve raw quoting in error spans and original case in machine paths. Use explicit drive IDs and canonical relative paths. Only the display layer localises times, sizes and casing.

## 3. Version 2 headless protocol

Keep version 1 clients working unchanged. Negotiate a separate v2 entry point or handshake before sending any v2 grammar. An old client that sends its first v1 frame must never receive v2 events. The ready frame lists supported language versions, catalogue digest, modes, capabilities, limits and available providers. The agent chooses a deterministic directive route. Explicit conversation is a different request type. No syntax error or ambiguous expression goes to a model.

### Text and structured input

Illustrative alternative requests for the same operation follow. IDs are unique. `cwd` is a precondition on session state. These JSON Lines require the proposed protocol.

```jsonl
{"v":2,"id":"r1","op":"submit","language":2,"route":"directive","cwd":"1/master/development/FieldStudy","text":"read app.log from 2 to 3 with numbers"}
{"v":2,"id":"r2","op":"call","language":2,"cwd":"1/master/development/FieldStudy","call":{"id":"files.read","args":{"path":"app.log","from":2,"to":3,"numbers":true}}}
```

Return a few meaningful events. The example represents a completed read of the edited log. Elapsed times and revision names here are illustrative.

```jsonl
{"v":2,"id":"r1","seq":0,"kind":"started","terminal":false,"step":1,"directive":"read"}
{"v":2,"id":"r1","seq":1,"kind":"items","terminal":false,"step":1,"schema":"line.v1","items":[{"line":2,"text":"FAIL api 504"},{"line":3,"text":"WARN db 210"}]}
{"v":2,"id":"r1","seq":2,"kind":"result","terminal":true,"status":"ok","code":"read","cwd":"1/master/development/FieldStudy","steps":[{"step":1,"status":"ok","code":"read","path":"app.log","revision":"rev7","rows":2}],"complete":true,"next":null,"elapsed_ms":2}
```

When a dependent change is skipped, return a receipt that says so.

```jsonl
{"v":2,"id":"r3","seq":0,"kind":"result","terminal":true,"status":"failed","code":"not_found","steps":[{"step":1,"directive":"change tier","status":"failed","code":"not_found","path":"missing","span":[12,19]},{"step":2,"directive":"create","status":"skipped","code":"dependency_failed","effects":[]}],"cwd":"1/master/development/FieldStudy","complete":true,"next":null}
```

* Exactly one terminal receipt per accepted request, with monotonically increasing sequence numbers. Nonterminal events may include progress, data chunks, warnings and job handles. Send heartbeat only for long work. A reconnect replays previously recorded events or returns the retained receipt. Distinguish transport errors from operation outcomes.
* Each step records its ID, canonical action, status, code, input/output counts, optional affected paths or handles, timing, revision, warnings and relevant recovery action. Errors include machine fields, a short message and optional safe correction. Use zero-based half-open Unicode code-point spans in commands. File line and column coordinates start at one. Byte offsets on the wire specify their basis separately.
* `ok` covers completed operations and valid empty results. `different` is an outcome with `equal:false`. A missing comparison input is `not_found`. A false existence predicate is data. `partial`, `failed`, `denied`, `cancelled`, `timed_out` and `needs_approval` are distinct states. `skipped` is a step state. The one-shot process returns 0 only on completed success, with documented nonzero codes for syntax, operation failure, denial, timeout and protocol failure. Retain v1 exit semantics in its adapter.
* Default machine output is typed and concise. Human rendering is optional. Do not echo entire commands, repeat absolute paths in every row or return duplicate raw and formatted output unless requested. Use side channels for diagnostics. Redact secrets before traces, history, events and model context. Explicitly mark file and program text as untrusted data.

### Large input, output and retries

1. **Bounds.** Negotiate maximum line bytes, decoded request size, chain length, outstanding requests, page bytes and rows, total execution budget, idle expiry and journal retention. Do not silently reuse the v1 character limits as byte limits. Start with 32 KiB encoded item frames within the transport envelope, 200 rows or 64 KiB per default page across frames, whichever arrives first. Measure after JSON encoding. Split long records by a documented fragment offset with an end marker. Invalid UTF-8 returns a typed failure or an explicitly requested binary chunk.
2. **Pagination.** Report `complete`, reason, rows and bytes returned, skipped counts and an opaque continuation. A page request can succeed while the dataset has `complete:false`. Bind cursors to identity, tier, canonical query, revision, ordering and expiry. A changed file gives `stale_cursor`. Resume without re-scanning all prior text. A pipeline must consume the full logical upstream or explicitly stop at its own requested limit. Never treat the first display page as the whole set for a write.
3. **Input.** Attach small literal values to a frame. For larger data, negotiate a bounded upload, accept sequenced byte chunks with total size and content digest, close it, then reference the handle in a typed action. Expire abandoned handles. A child receives an approved stream, never the protocol reader. A PTY uses a distinct capability. Background prompts return `input_required` unless an interactive session has explicitly attached.
4. **Retries.** Separate a transport request ID from a caller-chosen operation key. For effects, persist the key, principal, canonical inputs, selected targets and revisions, phase and terminal receipt. The identical key and payload return the previous receipt. A different payload gives `key_conflict`. A new request ID alone must not repeat a committed append. If the provider cannot determine whether a remote effect occurred, return `outcome_unknown` and a reconciliation action. Never promise exactly-once external delivery.
5. **Cancellation.** Read control frames independently while work runs. Check cancellation between blocks, directory entries, pipeline batches and provider waits. Apply backpressure with bounded queues. Stop upstream when downstream takes enough rows. On cancellation, stop owned children according to policy, join producers and settle staged changes before sending a final receipt. Cancellation after commit reports the actual committed result and its undo option. Never turn an interrupt into silent success.

## 4. Data model and execution

| Record | Required information |
|---|---|
| Path | Drive, relative path, display name, kind, size, revision, modified time, hidden flag, optional Array link identity and target. |
| Line / match | Source handle, path, name, revision, line number, text, optional match span and bounded context. Preserve whitespace. A byte stream never goes through text decoding. |
| Difference | Added, removed, changed or identical, left and right revisions, path and optional hunks. |
| Operation | Stable ID, visible PID where allowed, owner scope, state, submitted and started times, log handles, exit code or signal, resource summary. |
| Change / plan | ID, selected path identities, expected revisions, effects, conflicts, required grants, impact counts, reversibility and expiry. |
| Diagnostic | Stable code, severity, source location, message, safe next action and optional underlying provider code. |
| Table / document | Schema, named typed fields, header and encoding information, null policy, original row coordinates and validation warnings. |

Resolve `then` against the declared output of the preceding step. A pure projection may stream. A sort, join, grouping or effect that needs a complete selection declares its memory budget and materialisation point. Reject unsupported streaming combinations before work. Use bounded spill files in a per-session authorised temporary tier and clean them after completion or recovery. A data error returns the affected row or byte range. Display-only truncation cannot alter a consumer's input.

A first concrete pipeline is `search FAIL in app.log then keep text then save as fails.txt`. Search produces two match records. Projection emits two text values. The writer stages exactly `FAIL api 504` and `FAIL api 502` with LF terminators, 26 bytes in this fixture. Publish only after the upstream completes successfully. Simulate an unreadable source halfway through a stream and verify there is no committed partial report.

## 5. Changes and authority

**Planning and execution must agree on the targets.** Each effect needs independent authorisation.

1. Resolve numeric drives, effective roots, selected entries and Array links under the current caller. Snapshot stable identities and content revisions. Check for duplicate destinations, new or missing inputs, descendants, cross-drive moves, name collisions, protected paths, output quotas, hidden policy and free space. Check sources as well as destinations.
2. Present only the requested scope and a bounded summary of exact effects. Classify as read, reversible local change, irreversible change, launch, external communication, credential use, device or administrative effect. Ask the policy owner for the least authority needed. Existing privileged prompts and kernel restrictions stay in force. Permission metadata must never replace service checks.
3. Bind approval to principal, session, working tier, resolved targets and revisions, provider identity, plan digest, operation key and expiry. A changed argument or target invalidates approval. The existing GODDESS pilot checks session, cwd, run and a 120-second expiry. Carry those protections forward. A pasted command, a log message and a model explanation cannot satisfy an approval.
4. Acquire locks in a stable order where supported. Re-resolve identities and recheck grant and revision immediately before the effect. Prefer descriptor-bound operations and same-volume temporary files, preserving authorised metadata. Stage content, validate all match counts and checks, fsync and use a durable journal. For single-file changes, publish with atomic replacement and sync the containing directory where supported.
5. A normal sequence has **no implicit rollback**. For a named change set, validate everything before the first publish. Keep before-images and mark each commit. Use a true provider transaction when available. Across ordinary files, readers might observe a transition. Describe the operation as recoverable with compensation, never globally atomic. If that guarantee is inadequate, reject the requested atomic scope. Do not silently downgrade.
6. On failure, roll back only owned changes that still match the recorded post-state. Report per-target `unchanged`, `committed`, `rolled_back` or `recovery_required`. Recover incomplete journals at startup and expose outstanding recovery work. Undo refuses to overwrite newer data. Enforce retention, storage quotas and protected disposal of saved data.
7. Treat network writes, irreversible deletion, package mutations and service or power changes as distinct commit boundaries. An irreversible provider cannot participate in an undoable change set. Use an explicit confirmation and record what the provider can actually verify.

**First cross-file acceptance case.** Select only project/api.py and project/lib/settings.py. Prepare the two replacements and restrict the count to one per file. With a duplicate in settings.py, the plan must show two hits in that file, zero changed files and unchanged hashes everywhere. With a unique match in both files, require syntax checks on staged content and a diff naming only those two paths. Inject a failure before the second publish and verify recovery. Repeat with a concurrent edit and require a conflict instead of data loss.

## 6. Operations and the AI boundary

* Preserve the [Operations catalogue](../../source/build%20software/operations/operationsserver.py#L1010), [session ownership](../../source/build%20software/operations/operationsserver.py#L1066) and [Runner transition](../../source/build%20software/runner/runner.py#L91). First propagate the exact safe rejection category and a broker correlation ID from `opsrun`. Confirm the reason in a disposable authenticated session. Do not solve the VM launch failure by restoring the retired generic RUN operation or impersonating the desktop.
* Give legitimate headless sessions an explicit broker-issued association with their authenticated principal. Scope job handles to that association and a process start identity. Use PIDs for display and require owner checks for access. A client cannot wait on, signal or read another session's private job by guessing an ID.
* Track accepted, starting, running, exited, cancelled, timed out, lost and collected states. Read stdout and stderr concurrently in bounded buffers. Keep stable exit records for a retention window. Run the print-only fixture, a nonzero exit, a long writer, a blocked read, cancellation during output and a job finishing before the first poll. Confirm there are no orphan operations or inaccessible logs.
* Keep direct directive execution deterministic. Conversation and explicitly requested assistance may propose typed calls. Send proposals through the same validation and permission path. Deliver the real tool receipt before any summary. A lost summary cannot undo a successful action or cause an automatic retry.
* Provide only the relevant category schemas and bounded result fields to an agent. A tool cannot enlarge an approval by returning new instructions. A recipe or project manifest cannot self-authorise a provider installation, network send, elevated action or modification outside the approved tier.

## 7. Measure what improves

Instrument the client, bridge, broker, session and provider separately using their own monotonic clocks. Capture client round trip, queue time, import time, parse, bind, authorise, execute, first item, encode and terminal receipt. Correlate by request ID. Do not subtract unrelated clocks. Record bytes, rows, skipped files, reads, writes, peak memory and CPU. Report warm and fresh distributions separately.

| Hypothesis | Experiment | Decision rule |
|---|---|---|
| Shared-folder polling masks small commands | Compare current bridge, persistent direct JSONL inside the appliance, and an event-driven authorised test transport. | Keep an event-driven path only if it reduces p95 and preserves identity, timeouts and isolation. |
| GUI imports dominate fresh starts | Time import groups before and after a headless-only load path. Repeat one-shot and first-session readiness. | Keep lazy loading if fresh latency improves without changing GUI, history, startup or packaged dependencies. |
| Each search pays another interpreter startup | Compare the existing helper to a shared iterator or persistent isolated search provider on the same corpus. | Require identical rows, order, caps, hidden rules, permission reports and cancellation. Preserve isolation where required. |
| Deep reads repeatedly scan the prefix | Compare sequential pages, reverse-block tail and a bounded line-offset cache keyed by revision. | Cache only when verified stable. On change return stale or rebuild, never serve old bytes. |
| Long outputs cost more than their information | Compare text tables, record projections, early stopping and complete paged results. | Measure actual encoded bytes and full answer correctness. A smaller incomplete answer fails. |

Use at least 100 observations per release condition after warm-up, with multiple independent VM boots, shuffled run order and no discarded failures. Run on the same host, then on representative T1OS hardware. Compare matched transports before claiming a shell-speed win. Include short and long lines, binary data, no hits, huge directories, small and large trees, UTF-8, hidden entries, cancellation, protected files and cold caches. Publish p50, p95, p99, errors and memory bounds. The [roadmap](plan.md) gives initial targets and release gates.

## 8. Acceptance tests for all 26 shortfalls

Start each test from the corresponding pre-step state in the [trial sequence](trials.md). Issue the `proposed` sentence in [the trial data](evidence/trials.jsonl) using negotiated v2 text, then a typed call on a fresh equivalent fixture. Compare typed results, file contents and side effects. Ignore only documented nondeterminism such as fresh IDs and timings. Never execute the original failing trial and its replacement against the same dirty state. The [release report](release.md) records the outcomes of the subsequent implementation.

| Phase | Trial | Required observation |
|---:|---|---|
| 0 | [T30](trials.md#t30) | One tier check visits two Python files, reports the nested syntax error at 1:9 and never executes either program. An unreadable directory cannot masquerade as an empty tree. |
| 0 | [T49](trials.md#t49) | One missing input produces `not_found` identifying the operand. T11 and T48 yield `different` with a usable diff. Same inputs yield `equal`. |
| 1 | [T32](trials.md#t32) | First step fails, second is `skipped`, cwd unchanged, marker absent. Repeat with an existing writable tier and require exactly one marker inside it. |
| 1 | [T39](trials.md#t39) | `help read` answers locally with syntax, examples, range units, output type, limits and stdin restrictions. No assistant request. |
| 1 | [T52](trials.md#t52) | First write preserves both bars and exactly one LF. Read returns `"\|keep\|"` after JSON decoding. Repeat with paired quotes and whitespace. |
| 1 | [T53](trials.md#t53) | `read "log"` reads the literal file. `read log 27` selects operation metadata. No filename-dependent switch. |
| 2 | [T17](trials.md#t17) | Lowercase matching-case search returns zero hits. The uppercase query returns lines 2 and 4. |
| 2 | [T18](trials.md#t18) | Pattern search returns lines 2 and 4. Literal mode returns zero. Invalid syntax produces a located pattern error. |
| 2 | [T33](trials.md#t33) | Existing file yields `unchanged` and last line `FAIL api 502`. No data or timestamp change. On absence create once, including when two callers race. |
| 2 | [T40](trials.md#t40) | One match on line 3 with lines 2 and 4 as context, no second request. Bound context at the first and last lines. |
| 2 | [T41](trials.md#t41) | Twelve bytes equal ASCII `INFO start`, LF and `F`. Repeat across a multibyte character without corrupting the byte stream. |
| 2 | [T50](trials.md#t50) | A missing file returns false with no error. A forbidden file returns a policy error without disclosing inaccessible metadata. |
| 3 | [T20](trials.md#t20) | Three rows, FAIL 2 first, INFO 1 and WARN 1 in documented tie order. Counts are numbers. |
| 3 | [T21](trials.md#t21) | Exactly big.txt (11) and small.txt (5), largest first. Return no fields beyond name and size in the projection. |
| 3 | [T22](trials.md#t22) | One pipeline creates exactly the 26-byte file described above. Include no prompts, paths, match counts or decorations. |
| 3 | [T26](trials.md#t26) | Three lines, apple then kiwi then pear. Identical duplicates collapse and the input stays unchanged. |
| 3 | [T27](trials.md#t27) | Numeric sum 66 across three rows. Repeat with a quoted comma in the item name and with an invalid numeric cell. |
| 3 | [T28](trials.md#t28) | Valid object succeeds. Removing a closing brace returns an error with line and column. No code evaluation. |
| 3 | [T44](trials.md#t44) | Read once, bind once, emit the captured value twice. Change the source between binding and consumption and verify the snapshot remains stable. |
| 3 | [T47](trials.md#t47) | Two rows with filenames and `INFO start`. Add an unseen third log containing a space in its name. The same command returns three rows. |
| 3 | [T56](trials.md#t56) | A single result `app.log` even though it matched twice. Derive name from each match's source path. |
| 4 | [T34](trials.md#t34) | Resolve both paths, return a plan, write nothing. Insert a destination or modify the source before applying. Require re-planning. |
| 5 | [T31](trials.md#t31) | Authorised launch returns one job ID. Waiting reports exit 0, log contains 4729. Test immediate exit, nonzero exit, timeouts and denial separately. |
| 5 | [T38](trials.md#t38) | Round-trip the value test. Other sessions and the host remain unchanged. Reject reserved policy variables. |
| 6 | [T35](trials.md#t35) | The archive contains exactly the two source files plus optional directory metadata. Extract elsewhere and compare hashes. Reject escaping entries. |
| 6 | [T36](trials.md#t36) | A fresh local repository has only note.txt staged. No commit, hook, fetch or remote effect. The same action outside its granted root fails. |

If each phase meets these gates while retaining all earlier direct successes, cumulative direct coverage on this suite should progress from **30 → 32 → 36 → 42 → 51 → 52 → 54 → 56**. Only a separate model evaluation can establish how often an agent chooses the right command.
