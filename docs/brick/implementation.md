# Using and integrating Brick

[Overview](README.md) · [All directives](reference.md) · [Measured results](release.md) · [Test guide](../../scripts/brick/README.md)

## Start Brick

| Entry point | How to start | What comes back |
|---|---|---|
| Graphical Brick | Type `help read` at the prompt. | The accepted forms, options and examples for `read`. |
| One-shot process | Pass `execute` and `tier` as two arguments to Brick | A single format 2 JSON document and an exit code. |
| Persistent agent | Start Brick with the process arguments `session` and `--jsonl`. Wait for `ready`, then submit a directive or ask for capabilities with `hello`. | Ordered JSON Lines. The session holds its working tier, snapshots, cursors, previews and jobs. |

All entry points use the same grammar. Remove language selectors and prefixes from scripts. Quote operands containing connector words, such as `read "log"`. A one-shot result uses `items` for rows and `steps` for receipts. Clients expecting format 1 need to update. The GUI removes the old prefix from saved history and omits multiline and recognised sensitive submissions. Avoid placing secrets in displayed text.

A typical graphical session can start like this in an empty writable tier.

```text
create tier project
change tier project
create test.txt
write in "hello" test.txt
read test.txt
copy test.txt to review.txt as a preview
```

Read the preview's destination. To accept it, type `apply plan` followed by the displayed ID. To leave the files as they are, use `discard plan` with the same ID. Plan and change IDs are different.

## Read a sentence

* Use the longest registered unquoted name. `read log J4` selects a job. `read "log"` selects a file. Names and connector words ignore case. Operands retain theirs.
* Quote a whole operand with matching single or double quotes. Double the same quote inside. `create "a""b.txt"` creates a file containing a double quote where the filesystem permits it. Backslashes are ordinary data. Quote spaces in program arguments and any name that could be a connector, modifier or special word.
* Give targets before optional endings. `copy "q1 to q2.csv" to "reports to file" as a preview` has one source and one destination. `run software.py "behind" behind` sends one literal argument and starts a background job.
* A connector or the start of a modifier cannot fill a missing path. `move note to` is incomplete. To name the destination literally, use `move note to "to"`. Quote a program argument that could start a modifier, as in `run report.py "in" "behind"`.
* `1/` is the top of drive 1. Use a numbered absolute path, a relative path or `./` to disambiguate a local name. A tier is a directory. `return to previous tier` swaps locations. `change tier "back"` selects a child with that name.
* `then` passes successful output forward. A false predicate skips its dependent step. `otherwise` handles an immediately preceding false predicate or ordinary failure. Denial, cancellation and a partial result never trigger the fallback. A semicolon or unquoted newline starts an independent sequence, even after failure.
* An entire submission is parsed and checked for incompatible connections, missing attachments and known unavailable providers before execution. Path existence and changing permissions still have to be checked at the step that uses them. A chain has no implicit rollback.
* The last executed step supplies the result rows of a chain. Read the receipt for each step, including skipped work. Preserve a snapshot with `remember as`. A comparison can successfully report `different`. Inspect `equal` in the step before deciding what it means.
* Join independent read-only chains with `also` to receive every chain’s result in order. `then` can connect readers inside each chain. A failed read remains visible in the overall status and other independent reads can still return useful rows. Combining `also` with a write, launch, session change, `otherwise` or semicolon fails before execution. The groups run in order and share one resource budget.

In the window, Tab completes the current directive after `then`, `also`, `otherwise` or a statement boundary. For example, type `read app.log also has` and press Tab to complete `hash`. For an unambiguous file match, Tab quotes the name and doubles any embedded double quotes. A filename such as `note; create marker` stays one operand. Multiple candidates share a prefix or appear as choices. [GUI completion tests](../../scripts/brick/test_completion.py)

Try `check directive 'read "log"'` to inspect how Brick will interpret a sentence without running it.

## Work with files and records

```text
read app.log from 2 to 3 with numbers
read app.log from byte 1 to 12
search "timeout" in logs with 2 lines around
search "5[0-9][0-9]$" in app.log as a pattern
list files in work recursively then sort by size descending then take 2 then keep name and size
search FAIL in app.log then count by file then sort by count descending
read costs.csv as a table then where credits exceeds 5 then sum credits
read events.jsonl as records then where level is "error" then keep text then save as errors.txt
```

Ranges start at one and include both ends. Byte windows return base64 with the starting byte and length. For exact transfer, `read input.bin as bytes then save as output.bin` preserves every byte regardless of the destination suffix. `as text` preserves the UTF-8 text and line endings. Normal line reads strip the terminator. Saving selected text rows as lines appends one LF per row. `write in` also appends one LF.

For deep ranges and numbered tails Brick counts LF boundaries in 64 KiB blocks. On the local POSIX drive it retains counts and up to 32 recently requested positions for each of 16 files. The cache stores offsets only. A different file revision invalidates the entry. Other volumes use a fresh lookup. The initial request for a numbered tail may have to count the entire file. Use an explicit byte window if only the last bytes are needed.

An LF ends a line. Brick removes a preceding CR from the line’s display text. A single CR and Unicode separators within a line remain data. Line edits follow the same coordinates. A file selection followed by `read each as bytes` or `read each as text` keeps the exact stream type when saved. The writer concatenates those parts in selection order without separators.

Use `matching "*.py"` to declare a pattern. Where a directive accepts a wildcard selection, an unquoted wildcard expands only in the final path component. A quoted wildcard is a literal. Hidden entries are opt-in for ordinary listings. `search files`, `search tiers` and `search names` accept `s files`, `s tiers` and `s names` respectively. They match names regardless of case, including when you supply a pattern and scope. For example, `s files *.py in .` finds both `app.py` and `app.PY`. Plain `search word in folder` scans contents. A bare search term finds names. Content search returns one row per matching line and ignores case by default. `matching case` changes that. The bounded pattern grammar accepts character classes, anchors, escaped literals and dots. Repetition, groups and backreferences are unsupported. A binary or undecodable file encountered during a tree search is reported as skipped and can make the result partial.

Use `as json`, `as records` or `as jsonl`, `as csv`, `as tsv`, `as a table` or `as toml` for structured input. JSON arrays produce rows. Scalar values get a `value` field. JSON Lines requires objects. Ambiguous duplicate keys and malformed headers fail. CSV cells start as text. Numeric operations use decimal arithmetic, and an inexact average returns a numerator and denominator. The JSON transport renders non-integral decimal objects as strings to preserve their value. Integer totals remain JSON numbers. Quote a field to read a literal dot in its name. Unquoted dotted fields select nested data.

Record output uses the destination suffix. Appending validates a JSON array, existing JSON Lines or a compatible CSV or TSV header before changing it. Other suffixes write one selected value per line. Use `replacing` explicitly to overwrite. A durable append can carry an operation key.

`ots` and `ets` display an indented tree, grouped by tier and limited to 2,000 displayed entries. Their JSON rows keep the full path, depth and metadata. Use `up to 1 level` for just the immediate entries. `reveal` includes hidden entries in `ots`, name searches and recursive `check syntax`. `ets` always includes hidden entries.

`copy my notes.txt` duplicates that file when the full name exists. Without a destination Brick picks the first free sibling name, starting with `my notes - copy.txt` and then `my notes - copy 2.txt`. Use `copy my to notes.txt` or a structured call with explicit source and destination to request a transfer even when `my notes.txt` exists.

`compare` succeeds for equal inputs. A mismatch returns `failed` with code `different`, sets `equal` to false on the step and retains difference rows unless a summary was requested. This stops a dependent `then` step and can select `otherwise`.

When comparing JSON, a boolean is distinct from a number, even inside an array or object. `1` and `1.00` compare equal. If grouping on a field named `count` would collide with the generated count, rename it first. For instance, use `read data.json as json then rename field count to amount then count by amount`.

## Connect an AI client

Wait for `ready` with `languages` set to `[2]`. The optional `v` field defaults to 2. An unsupported version returns `version_mismatch`. Each line below is one request. Send requests serially unless issuing a control during active work. Read until the terminal event for that ID. Replace example paths, keys and handles with values from the session.

```jsonl
{"v":2,"id":"intro","op":"hello"}
{"id":"place","op":"submit","text":"tier"}
{"v":2,"id":"syntax","op":"submit","text":"help read"}
{"v":2,"id":"suggest","op":"complete","text":"read app.log from 1 to 2 "}
```

A hello supplies the catalogue digest, current tier, capabilities, limits, available families and pending recovery IDs. Cache [the schema](catalogue.json) only while the digest matches. Discover entries with `list directives`. `help` followed by a canonical name or alias gives its exact clauses, result fields, effect, examples and availability. Service availability never guarantees access to a particular file or action.

The next two requests are alternatives for the same read, assuming an existing `app.log`.

```jsonl
{"v":2,"id":"a","op":"submit","text":"read app.log from 2 to 3 with numbers"}
{"v":2,"id":"b","op":"call","call":{"id":"files.read","args":{"path":"app.log","from":2,"to":3,"numbers":true}}}
```

For a structured chain, pass a list of steps. The first link defaults to `start` and subsequent links to `then`. Use an explicit `otherwise` or `;` link where required. Structured values never become executable shell text. Set `wildcard`, `it` or `each` only when the corresponding selection or reference is intended. Literal operands stay literal.

```jsonl
{"v":2,"id":"report","op":"call","key":"report42","call":{"steps":[{"id":"files.search","args":{"term":"FAIL","path":"app.log"}},{"id":"records.keep","args":{"fields":["text"]}},{"id":"records.save_as","args":{"path":"fails.txt"}}]}}
```

### Several answers in one request

These two messages express the same three independent reads.

```jsonl
{"v":2,"id":"summary","op":"submit","text":"read last 2 from app.log also search FAIL in app.log also hash app.log"}
{"v":2,"id":"typed","op":"call","call":{"steps":[{"id":"files.read","args":{"path":"app.log","last":2}},{"link":"also","id":"files.search","args":{"term":"FAIL","path":"app.log"}},{"link":"also","id":"files.hash","args":{"path":"app.log"}}]}}
```

The terminal result has schema `collection.v1`. Each entry in `groups` has the one-based `first_step` and `last_step`, its own `status`, `code`, `schema`, a zero-based `offset` into the complete set of rows and its `rows` count. Empty groups still get receipts. With two matches, the row ranges are 0–1, 2–3 and 4. Each page repeats this same index. Accumulate all pages before slicing by those offsets. A source change in any group invalidates the cursor.

A caller can supply `cwd` as a precondition and `timeout_ms` from 1 to 600000. A mismatched tier fails. The only execution route for v2 frames is `directive`. Unrecognised syntax never falls back to a model. In test guests, use `goddess` followed by a question to request assistance. Proposals require `/approve` and can be declined with `/cancel`.

### Python client

The [standard-library client](../../scripts/brick/client.py) can attach to an authorised pair of buffered binary streams from a fresh session. Put the client module on the importing application's Python path. The caller supplies the read stream from Brick and the write stream to Brick, owns the process and sets the I/O timeout. The client checks the initial ready message, negotiates version 2 and checks each reply's ID, sequence and fragment offsets. It never interprets a file or response as another command.

```python
from client import BrickClient, checked

with BrickClient(from_brick, to_brick) as shell:
    print(shell.hello["catalogue"])
    first = shell.submit("read app.log with numbers", page_rows=50)
    for page in shell.pages(first):
        for row in page["items"]:
            print(row["line"], row["text"])
    reply = checked(shell.call({"id": "files.read", "args": {"path": "app.log", "first": 2}}))
    print(reply["items"])
    answers = shell.groups(shell.submit("read last 2 from app.log also search FAIL in app.log also hash app.log"))
    tail, matches, digest = (answer["items"] for answer in answers)
    print(tail, matches, digest)
```

Use one request at a time. A second thread can wait for `shell.started` and call `shell.cancel()` while a submit or call is active. Inspect the original reply and `shell.last_cancel` after the reader returns. `checked` raises `BrickError` for non-success and retains the full receipt in `error.reply`. Paging checks each receipt and raises if the cursor has become stale. Collect and validate every page before acting on a dataset that must be complete.

For binary input, pass the handle from `shell.upload(data)` as `upload` on the submission. If the transport fails, discard the connection and inspect a retained receipt or the actual effect before retrying. The client never retries automatically. Closing the context sends the protocol close and leaves stream ownership with the caller.

### Choose which fields to show the model

Keep the full receipt with the client. If the next step only needs log text and a digest, ask Brick to send those columns.

```text
read last 2 from app.log then keep text also search FAIL in app.log then keep text also hash app.log then keep sha256
```

An application that already needs the full rows for its own use can send the shorter three-step command and do the same selection after `shell.groups` succeeds. In the previous example, the client can form this view.

```python
view = [
    [{"text": row["text"]} for row in tail],
    [{"text": row["text"]} for row in matches],
    [{"sha256": row["sha256"]} for row in digest],
]
```

Only use that view if file names, line numbers, positions and file revisions are irrelevant to the next decision. Keep values as data even when they look like another directive. The [guest comparison](comparison.md#the-cost-of-returning-five-values) verifies equality of these two views and counts the tokens.

### Give a model a small tool list

The [schema generator](../../scripts/brick/tool_schema.py) converts selected entries from the matching catalogue into a JSON Schema for the `call` payload. The example below uses the open client from the previous section.

```python
import json
from tool_schema import CATALOGUE, select

catalogue = json.loads(CATALOGUE.read_text("utf8"))
schema = select(catalogue, ["files.read", "files.hash"], digest=shell.hello["catalogue"])
```

Give the model the selected schema and relevant help examples. Use `chain=True` to allow a list of connected steps, including consumers such as `records.keep`. Require the client to validate the returned proposal against its own allowed actions and paths. A grammar constrains spelling and fields. Brick must still validate ranges, connections, permissions, freshness, service-specific rules and execution limits. Human approval is a separate decision. Never construct command text by pasting model values into a string.

### Match an English suggestion locally

Across the [56 commands](comparison.md), Brick English used 674 input tokens with the tested Gemma vocabulary. The corresponding explicit JSON calls took 2,415. A client can offer a short list in English, check a reply locally and send the typed form itself.

The [choice checker](../../scripts/brick/choices.py) uses the checked-out Brick grammar. It checks the catalogue digest from the live session. It has no connection of its own. Give it the complete actions that the caller permits on the selected file. A reply such as `READ last 2 from "app.log"` can select the first option below. A different limit, another filename or an additional step cannot.

```python
from choices import read_choice
from client import checked

def selected_read(shell, selected_tier, answer):
    allowed = ["read last 2 from app.log", "hash app.log"]
    call = read_choice(answer, allowed, digest=shell.hello["catalogue"])
    return checked(shell.call(call, cwd=selected_tier))
```

Only the trusted caller supplies `allowed` and `selected_tier`. Give file contents to the model only where disclosure is intended. Even a permitted read can be the wrong choice. In the [offline replay](assessment-results.md#what-a-list-of-approved-reads-allows) two replies selected an allowed read that did not answer the question. If the user already specified which action to take, offer only that action or issue it directly after validation.

The helper raises `ClarificationRequired` for `ASK` and `OutsideRequest` for an unmatched suggestion or catalogue. It returns an action built from the trusted options. The full development checkout is required for local parsing. The standalone stream client still works without it.

### Bind an approved file transfer

The [single-file example](../../scripts/brick/review.py) shows one way to protect a user’s intended destination. The caller obtains the requested action and both names independently. It keeps the connection, approval callback and operation key private. The model gets a choice between the exact typed action and `ASK`. This is useful when the application already has the user’s file selection. A caller with a missing destination should request it before offering a copy.

```python
from review import Transfer

def review_copy(shell, selected_tier, choose, ask_reviewer, operation_key):
    intent = Transfer(selected_tier, "files.copy", "cedar.log", "spare.log")
    proposal = choose(intent.schema())
    review = intent.preview(shell, proposal)
    decision = ask_reviewer(review.request, review.content_sha256, review.digest)
    if decision is None:
        return review.discard()
    return review.apply(decision, key=operation_key)
```

If the model replies in English, the caller can replace `proposal = choose(intent.schema())` with a checked selection. Here `answer` is the model’s text. Keep the same review and decision steps.

```python
from choices import transfer_choice

proposal = transfer_choice(answer, intent, digest=shell.hello["catalogue"])
```

The application supplies `choose` and `ask_reviewer`. The latter displays the action, source, destination and content hash and returns the approved plan digest or `None`. The digest identifies the reviewed plan. A digest alone cannot establish that someone consented. Handle `ClarificationRequired`, `OutsideRequest`, `BrickError` and transport errors without automatically rerunning the proposal. A destination that resolves to an unexpected path fails the check. The server still verifies the live owner, current tier, revisions and plan lifetime on application. A repeated successful key returns its earlier receipt.

This helper is limited to one literal file in a single tier, using `files.copy`, `files.move` or `files.rename`. A program with direct access to Brick’s streams can submit its own calls. Keep those streams with the trusted application.

### Require successful navigation before creating a file

Suppose a user selected the current tier, its child `north` and a new file `cedar.txt`. The words joining the two actions matter.

```text
change tier north then create cedar.txt
```

If `north` is missing, `then` skips creation. A semicolon makes the two actions independent and can put the file in the starting tier. In the [three-shell checks](assessment-results.md#file-effects-of-the-offered-commands), both forms gave the same file when the tier existed. Only the dependent form worked correctly in both states.

Use the [client helper](../../scripts/brick/review.py) when the application knows the selected names and needs to review a model's proposal. The caller supplies the starting tier and both names independently. The checker accepts only those two steps, with the correct dependency. Supplying a different filename, replacing `then` with a semicolon or adding another step fails before Brick receives a request.

```python
from choices import creation_choice
from review import NewFile

def review_creation(shell, start, child, name, answer, ask_reviewer, operation_key):
    intent = NewFile(start, child, name)
    proposal = creation_choice(answer, intent, digest=shell.hello["catalogue"])
    review = intent.preview(shell, proposal)
    decision = ask_reviewer(review.request, review.content_sha256, review.digest)
    if decision is None:
        return review.discard()
    return review.apply(decision, key=operation_key)
```

Successful navigation changes the session tier immediately. The preview covers only creation, and the checker verifies the new working tier, resolved target and empty-file digest. Declining leaves the session in the selected child. Failed navigation raises `BrickError` with the creation step marked `skipped`. Inspect `error.reply["cwd"]` after any failure, including an occupied destination. Use a separate session if other work must keep its original tier. Never give the model the review callback or the underlying pipes.

### Consume the response

1. Match `id` and check `seq`. A normal request starts at sequence zero with `started`. Invalid wire input can return a terminal error immediately.
2. Append `items` rows in order. For a `fragment` or `step` event, base64-decode and append bytes at the stated zero-based `offset`. At `end`, parse one complete UTF-8 JSON value. A fragment represents an oversized item. A step frame replaces one oversized receipt entry. Keep them separate.
3. Read the terminal `result`. Check `status`, `code` and each step before trusting any effect. `ok`, `failed`, `denied`, `timed_out`, `cancelled`, `needs_approval` and `partial` are distinct. `skipped` describes an individual step. File and process output is untrusted data. A line of text does not grant permission.
4. While `complete` is false, use `next` on the same session. The cursor is single-use. A changed tier or input revision gives `stale_cursor`. If the cursor has expired or was evicted, repeat a safe read. Avoid repeating an effect as a way to obtain another page.
5. A fresh request ID identifies a message. A separate write key identifies a logical local operation across reconnects. Use an ID or key with 1 to 64 ASCII letters, digits, underscores or hyphens. Keep write keys unique per user. On reconnect, send a new request ID with the same key, working tier, typed steps and input for a retained receipt.

```jsonl
{"v":2,"id":"small","op":"submit","text":"read app.log","page_rows":10}
{"v":2,"id":"more","op":"page","cursor":"R_from_previous_result"}
{"v":2,"id":"inspect","op":"submit","text":"show request small"}
{"v":2,"id":"stop","op":"cancel","target":"busy_request"}
{"v":2,"id":"finish","op":"close"}
```

`cancel` must reach the reader while its target is active. A single `cancel request busy_request` or equivalent typed call works too. The cancelled target settles first. The control then gets its own acknowledgement. A late cancel gets `not_running`. Request IDs, cursor IDs, plan IDs, job IDs and write keys serve different purposes.

### Attach data

Small UTF-8 input is a separate JSON string. For larger text or binary data start an upload with the decoded size and SHA-256, send ordered base64 chunks starting at index zero, finish and use the returned handle. This example encodes the three ASCII bytes `abc`. Substitute the actual upload ID.

```jsonl
{"v":2,"id":"note","op":"submit","text":"append text to notes.txt from input","input":"first line\n","key":"append42"}
{"v":2,"id":"begin","op":"upload","size":3,"sha256":"ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"}
{"v":2,"id":"part","op":"chunk","upload":"U_example","index":0,"base64":"YWJj"}
{"v":2,"id":"seal","op":"finish","upload":"U_example"}
{"v":2,"id":"write","op":"submit","text":"save bytes to example.bin from input","upload":"U_example"}
```

A digest or ordering error prevents use of an incomplete upload. Do not send a second attachment as `input` when using `upload`. The session's stdin is exclusively for protocol frames.

## Scope, approvals and recovery

A local preview lives for 120 seconds in the creating session and working tier. It carries a digest and the selected source and destination revisions. The writer checks the owner, tier, drive, permissions and revisions again. For `replace`, one literal occurrence is required unless another count or `all` was specified. A tier replacement requires `matching`. `once per file` also checks staged Python syntax on `.py` files. A failed match-count check reports the hits by file and publishes nothing.

A successful local change has a receipt. Use the returned identifier in the following commands, substituting the actual value.

```text
show changes in plan P7
apply plan P7
show change C9
undo change C9
list changes
```

Brick stages file contents beside the destination and publishes one path at a time. The private journal stores original bytes, metadata and transition records. A reader can observe a multi-file change in progress. If publication fails, Brick attempts to reverse its own changes and protects newer edits. `undo change` is itself a checked change. The journal retains up to 128 changes within 96 MiB. Retention is finite. Keep independent backups for valuable data.

On restart, inspect `pending_changes` in the hello or the GUI warning. Recovery requires an explicit `recover changes`. This avoids a background write merely from opening a shell. A reboot can refresh file metadata during login. Recovery only tolerates a changed metadata timestamp across a verified boot boundary when the recorded content, file identity, size, modification time, owner, group, mode and link count still agree. If any affected path is unsafe to restore, inspect the conflict codes with `show change`. Preserve the newer data and reconcile it before retrying.

| Situation | What to do |
|---|---|
| Lost the transport after a keyed write | Use `show receipt for append42`. A duplicate request with the same key and payload returns the recorded answer. |
| `key_conflict` | Inspect the previous operation. The supplied payload differs. |
| `outcome_unknown` | Stop automatic retries. Inspect `list changes`, pending recovery and target hashes. A prepared key alone does not prove what committed. |
| `stale_revision` or `expired_plan` | Read the current version, make a new preview and obtain a fresh approval. |
| `receipt_rows_omitted` | Inspect the step outcomes and repeat a safe read to recover the rows. |
| `key_limit` | Retire only completed keys that clients will never retry. `forget receipt for append42 permanently` removes the retained protection for that key. |

Keys support submissions composed only of reads and local writes, with at least one actual write. Session changes, launches, irreversible effects and remote services use separate lifecycles. Keys are scoped by the logged-in user. Up to 1,024 records fit within a 32 MiB receipt budget. A prepared key with an uncertain outcome cannot be cleared by the ordinary retirement directive. The latest 128 request summaries are also available in the current session.

`delete` and `delete tier` move items to rubbish. `restore last deletion` uses the last deletion in this session. `restore id` accepts a particular owned rubbish identifier. Irreversible forms such as `destroy`, `destroy tier` and `empty` require `permanently`, use existing permissions and provide no undo. An ordinary paste, program output or saved recipe grants no additional authority.

The test-only GODDESS pilot accepts a restricted single-action proposal. The adapter binds the argument vector to a typed call. A write requires a private preview and cannot supply optional modifiers through a literal. Its approval is single-use, scoped to the session, user, working tier, catalogue and selected revisions. The outer pilot also checks the originating run and expiry. Rejection, an expired approval or a changed file prevents dispatch. The pilot tests cover tool routing and approval. The [separate model study](assessment.md) assessed suggestions offline. It never connected the model to the pilot.

## Run, wait and collect

```text
run software.py behind
list operations started here
wait for J4 up to 5 seconds
read log J4
stop operation J4
```

Use the returned job ID in place of `J4`, or the order such as `%1` in the same session. A launch confirms acceptance. A terminal job contains its real exit status. A timeout on `wait for` leaves the job alive. A timeout on a foreground program requests termination. Closing the owning session ends its private work. Use a persistent connection for background work across requests. In a single process request, chain the launch, wait and log read before exiting.

The Operations Server validates the live Brick peer and login, then launches the catalogue Runner under its existing identity. The headless test entry point gets an explicit association only in the developer test image. General-purpose host shell strings are never passed to the new job endpoint. The measured background path accepts a Python file under approved master, software or mounted-volume roots. Catalogue applications continue through their existing handler. The graphical foreground console is interactive. A headless job takes an argument vector, a selected input file or EOF, and separate stdout and stderr.

```text
set environment BRICK_PROJECT to "demo"
run report.py "two words" with input from data.txt saving output to out.txt saving errors to err.txt
forget environment BRICK_PROJECT
```

Child environment names are limited to `BRICK_PROJECT`, `BRICK_STUDY`, `BRICK_TEST`, `BRICK_DATA` and `BRICK_MODE`. A variable lives only in its session. Six program arguments of up to 256 bytes each and 32 KiB of input are supported on the private Runner path. Output files must be new. Each log stream retains up to 256 KiB. Inspect `dropped` and treat a partial log as incomplete. The broker permits eight active jobs and 64 retained job slots. Exited results expire after 300 seconds. A different session cannot take ownership by presenting a job ID.

Use `follow log %1` to follow new output without replaying earlier bytes. A name, PID or job ID also works. Stop with Ctrl+S in the interactive shell, or cancel a JSONL request. The operation keeps running. A duration is optional within the normal request limit. Standalone JSONL requests send first-page items as they arrive, followed by the final receipt and any continuation cursor. One-shot JSON requests return the collected rows together. Use `read log` for previously retained output.

## Repeat work with recipes

Attach a document to `save recipe "check sources" from input`. The saved record includes language version 2 and a source digest. The first line of the document must name the recipe.

```text
recipe check sources
    accept folder as tier
    list files in value folder recursively matching "*.py" then remember as sources
    for each file in value sources up to 4 at once
        check syntax value file
    on failure
        record the error
    end
    show recorded errors
end
```

```text
check recipe "check sources"
run recipe "check sources" with folder project
run recipe "check sources" with folder project behind
show run J4
```

Parameters are declared as `tier`, `file`, `text` or `number`. A declared `value` fills one typed slot. Its contents cannot add a step or enable an option. A recipe has a private working context under its starting tier. It supports checked predicates, bounded repeats, iteration over a saved path selection, `on failure`, `always`, `return`, `return value` and a literal `input` block ending at `end input`. A recorded error makes the run fail. A run may use up to 512 charged steps, eight levels of nesting and 128 entries per loop. Parallel work is limited to four independent readers. Writes run serially.

`run recipe … as a preview` evaluates reads and collects individual previews against the existing tree. It cannot simulate dependencies on files that an earlier preview would create. Recheck before an actual run. Launching programs, arbitrary service calls, nested recipes, irreversible operations and privilege changes are excluded. A recipe is separate from startup Procedures.

## Installed features and boundaries

| Area | Implemented behaviour |
|---|---|
| Python | Recursive syntax checks and lexical syntax-tree queries. Definitions and import statements do not execute code. The formatter trims trailing whitespace only when the parsed tree agrees. Tests run selected Python scripts starting with `test` or ending in `_test.py`, up to 32. Builds use `build.py`. Inspect the code before either launch. |
| Archives | Local `.zip` and uncompressed `.tar`. Entry names, file types, collisions, sizes and destinations are validated before publication. Array shares the ZIP member checks. Extraction rejects links and escaping paths. |
| Repositories | Local regular files, loose objects, a version 2 index, named branches, staging, diffs, commits and first-parent history. A commit uses the session name and a local `@the-one.local` address. Packed, shallow, detached, alternate or unsupported formats can fail explicitly. Avoid concurrent changes by external Git clients during updates. The implementation does not execute repository hooks or filters. |
| Network | `receive`, `check connection to` and `download` use the system DNS and network helpers with bounded responses. URL credentials, fragments and cross-origin redirects are refused. The offline tests used simulated responses. No live Internet transfer was performed in the guest. |
| Remote repositories | No installed transport on the test image. `fetch updates for` and `publish branch` return `provider_unavailable`. A registered remote service can receive a checked local path, branch, commit and preview flag with a scoped approval. Tests use a service double. |
| System | Native drive, software, process, network, driver, rubbish and managed Python records use existing OS state. Forty-three actions call OS services directly with validated arguments. Their stable `legacy.*` IDs identify these handlers. This includes UI, system configuration, managed module changes and service diagnostics. Their original permissions and interaction requirements apply. |

The repository provider follows the [Git object representation](https://git-scm.com/book/en/v2/Git-Internals-Git-Objects), [index format](https://git-scm.com/docs/gitformat-index) and [repository layout](https://git-scm.com/docs/gitrepository-layout). The [interop tests](../../scripts/brick/test_repository.py) independently read Brick's output with Git and verify it with `git fsck --strict`.

## Resource limits and exit codes

| Resource | Default bound |
|---|---|
| Input | 16 KiB per JSONL frame, 8,192 text characters, 256 tokens per step, 64 steps, 16 queued messages and 8,192 IDs per session |
| Output | 32 KiB per encoded data event, 200 rows or about 64 KiB per page. A single larger row travels in fragments. |
| Execution | 100,000 rows or visited entries, 64 MiB of accounted reads, 32 MiB of collected output, 16 MiB per buffered file or individual line and a maximum requested deadline of 600 seconds |
| State | 16 cursors, 300-second retention, 32 simultaneous previews, 8 MiB of saved values and four uploads of 8 MiB each |
| Selection | Up to 4,096 selected paths and 1,024 changes per change set. Plans can require more changes than source files. |

`show limits` and the negotiated hello supply machine values. Streaming consumers can terminate a producer early. Sort, aggregate, change and page boundaries still retain bounded data in memory. A limit failure prevents a dependent write. These are accounting limits, not a cap on total process memory.

If the current tier cannot be expressed on an available drive, Brick returns a structured denial with `cwd` set to `null`. A one-shot v2 result includes `import_ms` for the initial imports and definitions and `setup_ms` for loading the core and opening the session. These timers start after Python reads its entry point.

One-shot format 2 uses exit 0 for success, 1 for an operation failure or partial answer, 2 for an invalid submission before a step runs, 3 for denial, 4 for timeout, 5 for cancellation and 6 for approval required. It cannot continue an oversized answer after process exit. In that case the first page is marked incomplete with `use_session_for_paging`. Check the step receipts before repeating any operation.

## Request latency

The Operations Server broker briefly waits for the terminal event of a small version 2 request. It can return the entire reply in the first exchange. After 30 ms, a longer request can still be polled and cancelled. Keep consuming events until the terminal receipt arrives.

Operations Server also collects resource statistics for the wider OS. It now schedules periodic scans on a single worker. A request for statistics can reuse a recent sample, and an unrelated connection can be accepted during a scan. If the worker cannot start, collection continues in the connection loop. The [timing comparison](measurements.md#operations-server-sampling) separates this change from the experimental VM polling settings. Those settings apply only to the disposable test images.

## Code map

The [Brick entry point](../../source/build%20software/brick/brick.py) owns the console, display and JSONL session. [brickcore](../../source/build%20software/brickcore/) is importable without constructing a window.

| Modules | Responsibility |
|---|---|
| `catalogue`, `guide`, `language` | Names, help, grammar, typed validation, Tab completion and syntax diagnostics |
| `context`, `protocol`, `executor`, `streams` | Session state, roles, request validation, paging, cancellation, receipts and pull-based pipelines |
| `files`, `records`, `changes`, `journal` | Filesystem selection, typed data, previews, staged publication, rollback and restart |
| `jobs`, `broker`, [Operations Server](../../source/build%20software/operations/operationsserver.py) | Authenticated program launch, ownership, I/O and lifecycle |
| `projects`, `archives`, `archivepaths`, `repositories`, `system`, `native`, `recipes` | Typed feature implementations |
| `entry`, `approvals`, `providers` | Existing handlers and GUI, GODDESS proposals and trusted extension interface |

A new service is installed by trusted application code as a `Service` with a version, schemas and availability, authorisation and invocation functions. Select a unique English head, typed slots, result type, effect, description and examples. Registration rejects collisions and checks examples. The provider must validate its own authority, scope, limits, cancellation and side effects. A project file never installs code into the shell. See [provider tests](../../scripts/brick/test_extensions.py).
