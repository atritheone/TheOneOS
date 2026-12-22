# The proposed Brick language

> **Historical design · 22 December 2026.** See the [implemented shell](README.md), [current reference](reference.md) and [new VM results](release.md). Source line numbers below refer to the original checkout.

[Roadmap](plan.md) · [Current registry](current.md) · [Engineering contracts](runtime.md) · [56 worked comparisons](trials.md)

**Original design for Brick 2.** The examples are language specifications. Use the [implemented registry](reference.md) to check exact forms and availability. A client must negotiate the new language before using a new suffix. In version 1 an unknown suffix can become part of a filename.

## The first five minutes

The common case stays short. The user supplies the targets first. Additional words explain an exception, a bound, the desired representation or where the result should go.

```text
create test.txt
write in "release ready" test.txt
read test.txt
run software.py behind
```

A programmer inspecting a failure should be able to narrow the answer without opening a full log or translating flags.

```text
search "timeout" in logs with 2 lines around
search "timeout" in logs then count by file then sort by count descending
search "timeout" in logs then keep text then save as timeouts.txt
```

A change should be easy to read aloud and easy to review.

```text
replace "port = 7001" with "port = 7002" in project matching "*.py" once per file as a preview
show changes in plan P7
apply plan P7
check syntax project
undo change C8
```

P7 and C8 stand for values returned by Brick. The first line only plans. A failed check does not silently undo unrelated work. A user can request a checked change as a unit in a recipe.

## Language rules

1. **Use T1OS words.** A tier is a directory, an operation is a managed process, and rubbish is recoverable storage. Keep `tier`, `change tier`, `open tier`, `expose tier`, `write in`, `run … behind`, `delete` and `destroy`. Keep every unambiguous existing form and alias. Show canonical names in help and receipts. Do not generate a second family of abbreviated names.
2. **Prefer one predictable sentence.** Use `copy source to destination`, `compare left with right` and `replace "old" with "new" in path`. A declared connective is required in new multi-operand forms. Retain the older positional form only when the grammar admits a unique split. Do not decide by testing which file happens to exist. A new modifier follows its operands. Existing `read last`, `replace all` and `search all` remain valid.
3. **Make quotation mean literal.** Preserve token text, quote status and source spans through dispatch. Match only unquoted words against directive names, connectors, special values and wildcards. Single or double quotes delimit a literal. A doubled matching quote inside it means one quote. Backslashes are ordinary data in version 2, and NUL is invalid in paths. Preserve leading and trailing spaces, Unicode, empty text and case. No interpolation or evaluation of file content. Never retry malformed quoting as whitespace.
4. **Names cannot depend on disk contents.** Fold case for unquoted grammar words only. Prefer the longest registered unquoted head. `read log 27` is the job reader. `read "log"` is a file. `create "tier"` is a file. `change tier "back"` selects that child. `return to previous tier` is unconditional history navigation. Keep legacy `change tier back` in compatibility mode. A single path can span ordinary words. Quote connector words, clause-like endings, leading numeric drive lookalikes and ambiguous paths. If more than one parse survives, give the two legal quoted interpretations and do nothing.
5. **Patterns are explicit.** Preserve unquoted legacy wildcards on verbs that already expand them. A quoted path is always literal. `matching "*.py"` takes a pattern by declaration, so quoting here protects the pattern's spelling. Never expand globs inside file content, operation arguments or structured values. Expand once, within a stated root, with a stable ordering and a count before a write. Hidden files stay hidden unless requested. Never infer recursion from `*`.
6. **A chain has a visible policy.** `then` continues after a successful step and binds its result. A failed, denied, cancelled or partial step skips dependent steps. `otherwise` handles the immediately preceding failed step or false predicate. It never catches denial, cancellation or an expired approval. Legacy `;` always starts an independent sequence. Parse and type-check the entire submission before its first effect. An unquoted newline separates independent sequences outside a literal or recipe block. Unknown syntax is a diagnostic, never a guess that authorises a write.
7. **Keep the language small.** Every new action must name an effect, a new data source, a controlled integration or a transformation that cannot already be expressed simply. Prefer a shared clause to another verb. No free-form synonyms, hidden shell strings, flag clusters, implicit remote calls or model-based execution. Users can discover legal completions from exactly the registry that parses them.

### Reading the grammar

This sketch describes the parser. Punctuation here belongs to the notation. A person types the example sentences.

```text
submission  = sequence { separator sequence }
sequence    = branch { "then" branch }
branch      = step [ "otherwise" step ]
step        = registered head + declared slots + allowed trailing clauses
separator   = unquoted semicolon or unquoted top-level newline
slot        = literal | typed value | path | selection | explicit reference
reference   = it | its field | each | value name | plan id | change id | operation id
```

* Separate syntactic parsing from resolving names and permissions. Use a trie of canonical heads and aliases with a bounded lookup. Give each head ordered, typed slots. A quoted token can fill a slot but cannot lengthen the head. Reject extra tokens, duplicate clauses and contradictions such as asking to create only if absent and overwrite existing data.
* Declare clause order per directive from a common template. **Operands → scope → matching rules → bounds → output → execution controls → preview.** Only legal clauses appear in completion. Front and behind are mutually exclusive. `behind` stays last on a simple run. Units, counts and ranges have explicit types. Negative counts, descending ranges, invalid formats and unbounded work in headless mode give an error at the offending span.
* `then` has two uses with the same success rule. A consumer such as `keep` needs the preceding typed stream. A self-contained step such as `create a.txt` uses the resulting working tier. `it` means the immediately preceding single result. `its log` needs an operation or its completed receipt. `each` needs a collection. A missing, plural or incompatible reference is a type error. End-of-chain clears these temporary bindings.
* Successful empty selections and comparisons reporting differences are data. Use predicates to control execution. `check file stamp.txt then read stamp.txt otherwise …` attaches the fallback to the read. A false check skips that branch. Prefer `check file stamp.txt otherwise create stamp.txt` or a recipe `if` block. An unhandled false predicate skips the remaining dependent steps. `if missing` is a direct, idempotent create-if-absent operation and never truncates a file. A failed permission check is never treated as absence.
* `as a preview` plans all effects of its owning action, including wildcard expansion, conflicts, bounds and required approvals. It is invalid on an unplannable provider. A recipe can be previewed as a whole. A later commit must recheck facts. Preview has no external effect.
* Use numeric drive paths such as `1/master/development`, relative paths and `./` for qualification. Do not introduce drive letters, shell expansion of `~`, Unix device paths or symlink assumptions. Resolve T1OS Array links explicitly and return both the displayed and effective targets. Mutations through a link must bind both identities or require an explicit target.

### Difficult inputs that must be fixtures

| User input | Required interpretation |
|---|---|
| `create "notes then archive.txt"` | One file, no chain. |
| `write in "left; right" "draft to keep.txt"` | Append the literal text and one LF. |
| `write in "\|keep\|" bars.txt` | Keep both bars. |
| `replace "all" with "any" in keywords.txt` | Replace a single occurrence of the word all. |
| `copy "q1 to q2.csv" to "reports to file"` | One source and one destination. |
| `read "file with numbers"` | Whole literal filename, no decoration. |
| `run software.py "behind"` | Literal program argument, default execution mode. |
| `run software.py "behind" behind` | The same argument in background mode. |
| `delete "*.txt"` | One literal name. Unquoted `*.txt` is a planned selection. |
| `create "broken` | Unterminated quote. No action and no prose routing. |
| `create a.txt && create b.txt` | Unsupported operator in version 2. Suggest `then`. Allow the literal name when quoted. |
| `read app.log from 9 to 2` | Invalid range. Do not silently turn it into line 9. |
| `read "a""b.txt"` | The path contains a double quote. |
| `read "invoice.csv" then destroy it` | Reject the type mismatch. Text is never promoted to a target. |

## Capability catalogue

The current 105 directives stay in scope. The families below specify the additions and the providers they require. Examples show the canonical form. Each addition ships with a precise result type, limits, typed errors, help, completion, preview policy and a negative test. A provider that is absent must advertise that fact.

### 1 · Find out what is possible

```text
help read
help "run" with examples
list directives
list directives for files
list directives available here
show requirements for run
explain "copy *.log to archive"
check directive "read app.log from 2 to 3"
show last result
show request R9
```

`help` stays a category index. `help read` returns legal sentences, examples, case and quoting rules, result fields, required capabilities, optional clauses, cost bounds and failure codes. `explain` displays the parse, inputs, reads, writes and checks, without launching anything. A directive check validates grammar and types without reading the filesystem. `show request` retrieves an authorised receipt. Discovery pages can be fetched by category or revision.

### 2 · Navigate and select

```text
create tier work/inbox/ready with parents
create app.log if missing
return to previous tier
remember this tier as project
change tier to saved tier project
show saved tiers
forget saved tier project
list files in src recursively matching "*.py" except "vendor/*"
list tiers in src up to 3 levels including hidden
check file app.log
check tier build
check path settings.json for writing
show details project without counting contents
hash app.log
hash project recursively
compare project with reference showing names only
compare config.json with saved.json as json
```

`open` and `expose` retain the familiar display. `list files` and `list tiers` produce path records with kind, name, depth, size, revision and modification time. Expensive metadata such as a digest is lazy. `check file` returns an explicit boolean for existence, separate from permission or I/O errors. `hash` defaults to SHA-256. A tier manifest records relative paths, kinds and hashes in stable order. `compare` yields equal, different, or a distinct failure, plus added, removed and changed entries. Optional output includes context, names only, summary or a saved patch.

### 3 · Read, search and edit

```text
read first 20 from app.log
read app.log from 20 to 50 with numbers
read app.log from byte 1 to 12
read app.log from the end up to 8 kilobytes
read app.log as text
read app.log giving lines
read next page of R9
search "error api" in logs matching case
search "error" in logs as a whole word
search "5[0-9][0-9]$" in app.log as a pattern
search "timeout" in src matching "*.py" with 2 lines around up to 50 matches
search files "*.txt" in work
watch app.log for changes for 2 minutes
follow app.log for 30 seconds
```

Line and byte coordinates are 1-based inclusive. Byte ranges return bytes. Text defaults to UTF-8, with strict decoding for edits. Preserve source newlines, BOM and final newline on modifications. Expose encoding, decode warnings and binary detection. `read last` should scan from the end of a seekable file with encoding-aware block boundaries. `search` defaults to literal case-insensitive content. Keep `exact` as the legacy phrase mode. Request case matching separately. Explicit pattern mode names a bounded regex dialect and rejects unsupported constructs. Return one match record per hit with path, name, line, columns, text, before and after context, matched span and revision. Include scan totals, skipped reasons and continuation state. Bounded watch operations emit events, allow cancellation and handle rotation.

```text
write in "build ready" notes.txt
write "ready" to a.txt and b.txt and c.txt as lines
save text to notes.txt from input
append text to app.log from input
insert "enabled = true" after line 4 in app.conf
replace lines 10 to 14 in app.conf from input
remove lines 10 to 14 from app.conf
replace "old" with "new" in app.conf expecting 1 match
replace all "old" with "new" in src matching "*.py" as a preview
apply patch fix.diff to project as a preview
format config.json as json
convert notes.txt to utf8 with windows line endings
```

`write file` remains the editor action. `write in` remains append-one-line. `write … to … as lines` creates new destinations with a final newline. `save` creates by default, `replacing` explicitly allows replacement, and `append` never truncates. `from input` binds a typed text or byte value carried separately from the directive. It consumes neither the next command nor JSONL stdin. A literal block in a recipe binds the same input. Accept explicit final-newline policy. Preserve the unique-match default. `once per file` requires exactly one match in **every selected file**, so restrict the selection first. Patch application checks paths, base revisions and context, with no silent fuzzy writes.

### 4 · Work with results

```text
read costs.csv as a table then sum credits
read config.json as json then get deploy.port
check json config.json
read events.jsonl as records then where level is "error" then count
read names.txt giving lines then remove duplicates then sort by text
read app.log giving lines then count by first word then sort by count descending
search FAIL in archive then keep name then remove duplicates
search FAIL in app.log then keep text then save as fails.txt
list files in work recursively then sort by size descending then take 2 then keep name and size
list files in archive matching "*.log" then read first 1 from each
list operations then where state is running then keep id and name
list operations then count by state then save as status.json
read unicode.txt as text then remember as greeting then show value greeting twice
```

Use a small, shared set of transformations. These are typed consumers. Neither strings nor result labels become commands. A bare consumer without input returns `input_required`. Bound memory and output at every step.

| Consumer family | Defined behaviour |
|---|---|
| `where size exceeds 10 megabytes`, `where name ends with ".py"`, `where modified is after …` | Type-checked comparisons for numbers, units, text, booleans, dates and null. Support `is`, `is not`, `contains`, `starts with`, `ends with`, `matches`, `exceeds`, `is below` and `is missing`. Chain filters for conjunction. Use explicit groups for alternatives. |
| `keep name and size`, `omit token`, `get deploy.port`, `rename field size to bytes` | Projection, nested lookup and renaming. Quoted field names preserve dots or spaces. A single projected column stays typed. A text column saves as lines unless a format is specified. |
| `sort by size descending`, `reverse order`, `remove duplicates by path`, `take 20`, `skip 20` | Stable order with documented ties. Deduplication keeps first occurrence. Use bounded top-k for sort followed by take. |
| `count`, `count by level`, `sum credits`, `average duration`, `minimum size`, `maximum size` | Exact integer and decimal rules. Missing and invalid cells are reported. Empty count and sum give zero. Empty average has no value. Never round a currency column implicitly. |
| `split text at ","`, `join lines with " "`, `trim spaces`, `keep first word`, `number lines` | Literal text operations retain provenance. CSV parsing handles quoted separators, headers and embedded newlines separately. |
| `join with value owners on id`, `combine with value previous`, `group by file` | Explicit key types, collision policy and cardinality limits. Grouping and sorting declare when they need the complete stream. |
| `save as report.csv`, `save as report.json`, `append to audit.jsonl`, `copy to clipboard` | Use a declared writer, never a pretty-printed table. Extension inference is allowed only when unambiguous. Explicitly acknowledge the output revision. Clipboard requires a graphical grant. |
| `remember as hits`, `show value hits`, `forget value hits` | Immutable session values with sizes and lifetime. A large selection stores a bounded handle with a revision and expiry. No interpolation inside quotes. |

Support plain text, raw bytes, CSV, TSV, JSON, JSON Lines and TOML first. Add XML and YAML only with bounded parsers and explicit data-only modes. Specify missing versus null, duplicate object keys, numeric precision, record ordering, timestamps with zones and display units. Accept typed input from an approved caller or a previous step. Never infer commands from a document.

### 5 · Plan, recover and verify changes

```text
copy app.log to archive/next.log as a preview
move *.txt to archive if unchanged
rename files in reports replacing "draft" with "final" as a preview
sync project to backup keeping extra files as a preview
delete *.tmp as a preview
show changes in plan P7
apply plan P7
discard plan P7
show change C8
undo change C8
restore last deletion
restore id R42 to recovered
list changes in project since yesterday
```

`if unchanged` requires a revision bound by selection or explicit input. No binding means an error. Copy never overwrites by default. Detect case collisions, illegal descendants, insufficient space, stale revisions and cross-drive moves during planning. Keep extras on sync unless deletion is explicit. Operations with a risk of loss disclose target counts, reversibility and approval requirements. `delete` returns rubbish IDs and original paths. `restore` should work from any tier, resolve ambiguity by ID and never silently replace a newer item. `destroy` and `empty` remain distinct, irreversible and excluded from automatic undo.

### 6 · Run software and manage work

```text
run software.py behind
run software.py "two words" behind
run software.py in project with input from input.txt up to 30 seconds
run software.py behind then wait for it up to 30 seconds then read its log
run tests.py saving output to results.txt saving errors to errors.txt
operation details J4
read log J4 last 50 lines
follow log J4 for 20 seconds
wait for J4 up to 2 minutes
stop operation J4
cancel request R9
list operations started here
show environment BRICK_STUDY
set environment BRICK_STUDY to "test"
forget environment BRICK_STUDY
show limits
```

A graphical foreground run still uses the console. In headless mode a noninteractive, approved program can run to completion with distinct stdout, stderr and exit records. `behind` returns after accepted launch, with an operation handle. A launch receipt does not claim program success. Use stable, owner-scoped handles for AI and keep legacy PIDs, names and `%order` for people. Return a choice on ambiguity. `stop operation` requests graceful cancellation. Keep `kill … force` as a separately authorised escalation. Timeouts bound waiting and running independently. A timed-out wait leaves an existing background job alone. A deadline on a newly started foreground execution follows its declared cancellation policy.

Separate session values from a small allowlist of child environment variables. Never inherit a host agent's credentials or accept changes to the execution policy through environment overrides. `run` takes a program identity and an argument vector. It never reconstructs and evaluates a command string. The runner must advertise permitted domains, input modes, argument count and size before launch.

### 7 · Build, test and inspect projects

```text
show project .
find definition "syntaxpaths" in project
find references to "syntaxpaths" in project
show outline of brick.py
show dependencies of software.py
check syntax project
check project
format project as a preview
list tests in project
run tests in project matching "search" up to 2 minutes
show failed tests
build project
show build outputs
export python lock requirements.toml
```

Keep `test parsing` and other registered T1OS diagnostics distinct from `run tests in project`. A project provider maps declared build, format, test and dependency tasks to approved operations and records files, diagnostics, line numbers, affected symbols and exit status. Start with Python syntax and AST-backed definitions. Mark approximate text matches and dynamic references honestly. A tool that does not support the project returns `provider_unavailable`. Reuse the existing managed Python status, module, pin, repair, lock, history and restore directives. Treat a project manifest as untrusted data and authorise execution separately.

### 8 · Repositories, archives and transfer

```text
start repository in repo
show changes in repo
show difference in repo for src/app.py
show staged changes in repo
show history of src/app.py
show branches in repo
create branch "fix-read" in repo
switch to branch "fix-read" in repo
stage repo/note.txt
unstage repo/note.txt
commit staged changes in repo with message "Fix empty reads"
show conflicts in repo
fetch updates for repo
publish branch "fix-read" in repo as a preview
pack archive as logs.tar
pack project as project.zip except "build/*"
list contents of logs.tar
unpack project.zip to review as a preview
verify project.zip
```

Repository support requires a T1OS-compatible implementation. Depend on typed status, diff, history, branch, stage and commit operations. Validate provider-specific names and keep repository paths explicit. Extend later to clone, fetch, merge, resolve, revert, switch and publish with remote and credential capabilities. Local read-only inspection ships first. Preserve untracked files, unrelated staged changes and user edits. Never silently run hooks, filters or repository configuration as instructions. Remote publication is a distinct action outside local undo.

Archive support should share an extracted, tested core with Array's ZIP jobs. Add tar through a provider. Validate paths, links, collisions, quotas, expansion and output location before extraction. A failed extraction must not leave a half-populated destination. Report unpacked paths and verified byte counts.

### 9 · Network and system services

```text
receive "https://example.org/status" as json up to 10 seconds
download "https://example.org/release.zip" to release.zip
check connection to "https://example.org" up to 5 seconds
show services
show service audio
read service log audio last 30 lines
watch system performance every 2 seconds for 1 minute
show space on drive 1
show permissions for project
explain access to project for writing
show current session
show time in UTC
calculate "28 + 33 + 5"
```

Expand `receive` into an approved request provider for status, headers, content type, redirects, bounded response bytes and explicit save targets. Add authenticated upload or submission only through a named connection and a separate external-effects approval. Honour T1OS DNS, TLS and network policy. Supply typed drive, resource, clock, process, service, network and log records from existing brokers. Keep configuration and power actions subject to their existing authority. `calculate` uses bounded arithmetic. Time, duration, size conversion, text encoding and date arithmetic are typed transformations. Future database, document, messaging, media, device and remote workspace providers use the same contracts where installed.

### 10 · Reusable workflows

Single lines should cover routine work. For repeated logic, store a readable recipe with typed inputs, finite iterations and explicit effects. A recipe is a versioned document parsed by Brick. The example below uses the version 2 recipe interpreter.

```text
recipe check sources
    accept folder as tier
    list files in value folder recursively matching "*.py" then remember as sources
    for each file in value sources
        check syntax value file
        on failure
            record the error
        end
    end
    show recorded errors
end
```

```text
list recipes
check recipe "check sources"
run recipe "check sources" with folder project
run recipe "check sources" with folder project behind
show run J4
```

Provide `if … otherwise … end`, `for each … end`, bounded `repeat … times`, `on failure`, `always` cleanup, `return` and named parameters. Record failures rather than treating a handled diagnostic as a pass. A recipe with unhandled or recorded errors fails unless its declared result explicitly permits partial success. Independent reads may use `up to 4 at once` with stable output order. Writes default to serial execution. Recursion, unbounded loops, detached children, automatic privilege changes and arbitrary string evaluation are outside the initial design. Keep recipes distinct from the OS's existing startup Procedures service.

## When to add a directive

A proposal needs a concrete job and a provider. First try existing actions plus typed consumers. Add a verb only when the resulting sentence would be substantially clearer or the system needs a distinct permission, transaction or performance boundary. Give it one canonical English spelling and prove its arguments cannot capture an old command. Every extension must advertise its unavailability as clearly as its capabilities. This is how Brick can cover future tools without growing a new shell dialect for each one.
