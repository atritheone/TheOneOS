# Brick directive reference

[Start here](README.md) · [Protocol and operation](implementation.md) · [Full machine-readable grammar](catalogue.json)

**235 directives and 82 aliases**. Each example is parsed by the same registry as the shell. Replace sample paths and IDs with your own. Examples show syntax. They can change data, run software or control the operating system.

Ask for `help replace` to see legal endings in order. The JSON catalogue also gives the stable ID, typed arguments, mutual exclusions, limits, error codes and input requirements. Use `list directives available here` to check the current session.

Use `then` to pass a successful result forward. Join independent read-only chains with `also` to receive all their results. For example, `read last 2 from app.log also search FAIL in app.log also hash app.log`.

The last column gives the effect and default result type. A selected format or projection may change the result type. A GUI action requires a graphical session. Some handlers still call the original Brick service with its own permission checks. An installed remote service is required to fetch or publish.

## Contents

* [Help, grammar and receipts](#language) · 11
* [Tiers, files and changes](#files) · 62
* [Rows, fields and values](#records) · 29
* [Operations and environment](#jobs) · 13
* [Python projects](#projects) · 13
* [Archives](#archives) · 4
* [Local repositories and optional transport](#repositories) · 14
* [System services, time and network](#system) · 13
* [The One OS](#native) · 26
* [Recipes](#recipes) · 7
* [System service handlers](#legacy) · 43

<a id="language"></a>

## Help, grammar and receipts

| Directive and aliases | Example | Effect and result |
|---|---|---|
| `check directive` | `check directive "read app.log from 2 to 3"`<br>Check the grammar and connections between steps. This does not inspect the target files. | read · step |
| `explain` | `explain "copy *.log to archive"`<br>Parse a quoted sentence and show its actions, data types, spans and effects without executing them. | read · step |
| `forget receipt for` | `forget receipt for append42 permanently`<br>Retire a completed write key permanently. Reusing it later can repeat the original change. | irreversible · record |
| `help` | `help read`<br>Show the categories, or request the exact grammar, result fields and examples for one action. | read · schema |
| `list directives` | `list directives for files`<br>List canonical names, aliases, result types, effects and availability. Narrow by category or location. | read · schema |
| `read next page of` | `read next page of R9`<br>Continue a paged answer using its cursor or original request ID. Changed inputs invalidate it. | read · record |
| `show last result` | `show last result`<br>Inspect the previous receipt in this session. The original output rows stay separate. | read · record |
| `show limits` | `show limits`<br>Show this session's bounds in bytes, rows, steps and seconds. | read · record |
| `show receipt for` | `show receipt for append42`<br>Inspect the outcome of a durable write key after reconnecting, without repeating the action. | read · record |
| `show request` | `show request R9`<br>Look up a recent receipt by its request ID in this session. | read · record |
| `show requirements for` | `show requirements for run`<br>Inspect one directive's input, service, authority, limits and permitted endings. | read · schema |

<a id="files"></a>

## Tiers, files and changes

| Directive and aliases | Example | Effect and result |
|---|---|---|
| `append bytes to` | `append bytes to image.bin from input`<br>Add verified bytes at the end of the target file. | write · change · preview |
| `append text to` | `append text to app.log from input`<br>Add the attached UTF-8 text exactly at the end, creating the file if absent. | write · change · preview |
| `apply patch` | `apply patch fix.diff to project as a preview`<br>Check unified diff context and affected paths against a tier, then apply the selected edits together. | write · change · preview |
| `apply plan` | `apply plan P7`<br>Apply a preview once within 120 seconds in its original tier. A changed input invalidates it. | write · record |
| `change tier`<br>`ct` | `change tier to saved tier project`<br>Select a working tier, a saved location or an explicit drive. Use return to previous tier to go back. | session · path |
| `check file` | `check file app.log`<br>Test whether a path names a readable regular file. Permission failures are errors. | read · predicate |
| `check path` | `check path settings.json for writing`<br>Test for a file or tier. A missing path yields false and can select an otherwise branch. | read · predicate |
| `check tier` | `check tier build`<br>Test whether a path names a readable tier. Use for writing to check write access too. | read · predicate |
| `compare` | `compare project with reference showing names only`<br>Compare two files or tiers. Equal inputs succeed. Differences fail with code different and retain the diff. | read · difference |
| `convert` | `convert notes.txt to utf8 with windows line endings`<br>Rewrite a UTF-8 text file with a chosen line ending convention. | write · change · preview |
| `copy`<br>`co` | `copy app.log to archive/next.log as a preview`<br>Duplicate an existing file beside it, numbering further copies. Use to for an explicit destination. | write · change · preview |
| `copy tier`<br>`cpt` | `copy tier project to backup as a preview`<br>Copy a tier | write · change · preview |
| `create`<br>`cr` | `create test.txt`<br>Create a new empty file. With if missing, leave an existing file and its timestamp intact. | write · change · preview |
| `create tier`<br>`crt` | `create tier work/inbox/ready with parents`<br>Create a tier. Add with parents for missing ancestors and if missing for a repeatable request. | write · change · preview |
| `delete`<br>`de` | `delete *.tmp as a preview`<br>Put a file in the rubbish | write · change · preview |
| `delete tier`<br>`dt` | `delete tier drafts as a preview`<br>Put a tier in the rubbish | write · change · preview |
| `destroy`<br>`ds` | `destroy old.log permanently`<br>Destroy a file permanently | irreversible · record |
| `destroy tier`<br>`dst` | `destroy tier drafts permanently`<br>Destroy a tier permanently | irreversible · record |
| `discard plan` | `discard plan P7`<br>Drop a preview without applying its changes. | session · record |
| `empty` | `empty permanently`<br>Empty the rubbish | irreversible · record |
| `expose tier`<br>`et` | `expose tier`<br>Open one tier including hidden items | read · path |
| `expose tiers`<br>`ets` | `expose tiers`<br>Show the indented tree including hidden files and tiers. | read · path |
| `follow` | `follow app.log for 30 seconds`<br>Collect new UTF-8 text appended to a file during the given time. | read · line |
| `forget saved tier` | `forget saved tier project`<br>Remove a saved name without changing the tier or its contents. | session · record |
| `format` | `format config.json as json`<br>Validate and indent a JSON document. Duplicate keys are ambiguous and fail validation. | write · change · preview |
| `hash` | `hash app.log`<br>Return the SHA-256 digest of a file, or a path and digest for each file in a recursive selection. | read · digest |
| `insert` | `insert "enabled = true" after line 4 in app.conf`<br>Insert a new line after the numbered line, counting from one. | write · change · preview |
| `list changes` | `list changes in project since yesterday`<br>Inspect private, durable local change records and identify interrupted writes. | read · record |
| `list files` | `list files in src recursively matching "*.py"`<br>List regular files in a tier, in stable order. Recursion and hidden entries are opt-in. | read · path |
| `list tiers` | `list tiers in src recursively matching "*.py"`<br>List child tiers, optionally filtering names or limiting depth. | read · path |
| `move`<br>`mo` | `move notes.txt to archive as a preview`<br>Move a file | write · change · preview |
| `move tier`<br>`mvt` | `move tier project to backup as a preview`<br>Move a tier | write · change · preview |
| `open tier`<br>`ot` | `open tier`<br>Open one tier | read · path |
| `open tiers`<br>`ots` | `open tiers`<br>Show an indented tree with tiers first. Use up to 1 level to show only the immediate children. | read · path |
| `read` | `read app.log from 2 to 3 with numbers`<br>Line and byte ranges start at 1 and include the end. Binary reads return base64. Attach input separately. | read · line |
| `recover changes` | `recover changes`<br>Restore only recorded post-images. Newer edits require review. | write · record |
| `remember this tier as` | `remember this tier as project`<br>Name the working tier for later use in this session. | session · record |
| `remove lines` | `remove lines 10 to 14 from app.conf`<br>Remove an inclusive line range. The original must contain the entire range. | write · change · preview |
| `rename`<br>`re` | `rename draft.txt to final.txt as a preview`<br>Rename a file | write · change · preview |
| `rename files in` | `rename files in reports replacing "draft" with "final" as a preview`<br>Replace the given literal in matching file names in one tier. Check every destination first. | write · change · preview |
| `rename tier`<br>`rt` | `rename tier project to release as a preview`<br>Rename a tier | write · change · preview |
| `replace` | `replace "port = 7001" with "port = 7002" in project matching "*.py" once per file as a preview`<br>Replace a literal once by default. Check every selected file's match count before publishing any edit. | write · change · preview |
| `replace lines` | `replace lines 10 to 14 in app.conf from input`<br>Replace an inclusive line range with attached text. Both line numbers start at one. | write · change · preview |
| `restore id` | `restore id R42 to recovered`<br>Restore an owned rubbish entry to its recorded location or a new destination. | write · record |
| `restore last deletion` | `restore last deletion`<br>Restore the last selection moved to rubbish in this session. | write · record |
| `return to previous tier` | `return to previous tier`<br>Swap the working tier with the previous one in this session. | session · path |
| `save bytes to` | `save bytes to image.bin from input`<br>Write the verified bytes of an upload without text decoding. | write · change · preview |
| `save text to` | `save text to notes.txt from input`<br>Write attached UTF-8 text exactly, without adding a line break. Request replacing to overwrite. | write · change · preview |
| `search`<br>`s` | `search "timeout" in logs with 2 lines around`<br>Literal search ignores case by default. Patterns allow classes, anchors, escapes and dots. One row per matching line. | read · match |
| `search files`<br>`s files` | `search files "*.txt" in work`<br>Find file names recursively by substring or pattern, ignoring case. Use reveal to include hidden entries. | read · path |
| `search names`<br>`s names` | `search names "readme" in project`<br>Find both files and tiers recursively by name. | read · path |
| `search tiers`<br>`s tiers` | `search tiers "settings" in project`<br>Find tier names recursively using a substring or a declared name pattern. | read · path |
| `show change` | `show change C8`<br>Look up a retained change by ID, including paths, state and any recovery conflicts. | read · record |
| `show changes in plan` | `show changes in plan P7`<br>Inspect the selected paths, fingerprints, match counts and available diffs of a live preview. | read · record |
| `show details` | `show details project without counting contents`<br>Show file or tier details | read · path |
| `show saved tiers` | `show saved tiers`<br>List the names and numbered paths remembered by this session. | read · path |
| `sync` | `sync project to backup keeping extra files as a preview`<br>Copy a tier's contents to a destination, updating changed files and keeping extra files there. | write · change · preview |
| `tier`<br>`t` | `tier`<br>Display the current tier | read · path |
| `undo change` | `undo change C8`<br>Compensate a committed local change only while its affected paths still match the published versions. | write · record |
| `watch` | `watch app.log for changes for 2 minutes`<br>Observe changes to one path for a bounded duration and return revisions and presence. | read · event |
| `write` | `write "ready" to a.txt and b.txt and c.txt as lines`<br>With file names and text this creates one LF-terminated line per destination. The one-file editor needs the GUI. | write · change · preview |
| `write in`<br>`wi` | `write in "release ready" test.txt`<br>Append exactly one LF after the supplied text. Quote spaces or punctuation. | write · change · preview |

<a id="records"></a>

## Rows, fields and values

| Directive and aliases | Example | Effect and result |
|---|---|---|
| `append to` | `list files then append to audit.jsonl`<br>Extend a document, validating existing rows and reusing table headers. JSON requires an array. | write · change · preview |
| `average` | `list files then average size`<br>Average numeric values, giving a fraction when the result cannot be represented exactly as a decimal. | read · record |
| `check json` | `check json config.json`<br>Validate JSON without evaluation. Report structural errors with a line and column. | read · predicate |
| `combine with value` | `list files then combine with value previous`<br>Return the incoming rows followed by the rows of a saved value. | read · record |
| `copy to clipboard` | `list files then keep name then copy to clipboard`<br>Send the selected text to the graphical clipboard. | gui · record · GUI |
| `count` | `read events.jsonl as records then where level is "error" then count`<br>Count rows, or count each distinct value of a field in first-seen order. | read · record |
| `forget value` | `forget value names`<br>Release a named snapshot from this session. | session · record |
| `get` | `read config.json as json then get deploy.port`<br>Extract a field or dotted subfield. Quote a name to treat a dot literally. | read · record |
| `group by` | `search FAIL in logs then group by file`<br>Return each distinct key with its count and the complete group of rows. | read · record |
| `join lines with` | `read names.txt then join lines with ", "`<br>Join text or single-field rows with a literal separator. | read · record |
| `join with value` | `read tasks.csv as a table then join with value owners on id`<br>Match rows by a field against a saved value. The saved keys must be unique. | read · record |
| `keep` | `list files in work recursively then sort by size descending then take 2 then keep name and size`<br>Project just the named fields of each incoming row. Separate fields with and. | read · record |
| `maximum` | `list files then maximum size`<br>Return the largest numeric value in the selected field, or null for no rows. | read · record |
| `minimum` | `list files then minimum size`<br>Return the smallest numeric value in the selected field, or null for no rows. | read · record |
| `number lines` | `read names.txt then number lines`<br>Add the field number, starting at one, in the order received. | read · record |
| `omit` | `list files then omit revision`<br>Remove the named fields from each row, reporting an error for absent fields. | read · record |
| `remember as` | `read names.txt then remember as names`<br>Save the complete incoming rows as a session snapshot without rereading the source later. | session · record |
| `remove duplicates` | `search FAIL in archive then keep name then remove duplicates`<br>Keep the first occurrence of each distinct text, row or named field. | read · record |
| `rename field` | `list files then rename field size to bytes`<br>Change a field name on every row. An existing destination name is an error. | read · record |
| `reverse order` | `read app.log then reverse order`<br>Return the incoming rows in reverse order. | read · record |
| `save as` | `search "timeout" in logs then keep text then save as timeouts.txt`<br>Write rows as lines, CSV, TSV, JSON or JSON Lines by suffix. Explicit text and byte reads stay exact. | write · change · preview |
| `show value` | `read unicode.txt as text then remember as greeting then show value greeting twice`<br>Return the saved rows, optionally twice in succession. | read · record |
| `skip` | `list files then skip 5`<br>Discard the first given number of rows and return the rest. | read · record |
| `sort by` | `search "timeout" in logs then count by file then sort by count descending`<br>Keep input order on ties. A following take bounds the number of ranked rows retained. | read · record |
| `split text at` | `read lines.txt then split text at ","`<br>Split each text value at a literal separator and emit one row per part. | read · record |
| `sum` | `read costs.csv as a table then sum credits`<br>Add numeric values in a field. A non-numeric cell fails with its row number. | read · record |
| `take` | `list files then take 5`<br>Return at most this many rows. Compatible readers stop as soon as enough rows arrive. | read · record |
| `trim spaces` | `read names.txt then trim spaces`<br>Strip leading and trailing whitespace from the text of each row. | read · record |
| `where` | `list files then where size exceeds 10 megabytes`<br>Use is, is not, contains, starts with, ends with, matches, exceeds, is below, is before or is after. | read · record |

<a id="jobs"></a>

## Operations and environment

| Directive and aliases | Example | Effect and result |
|---|---|---|
| `cancel request` | `cancel request R9`<br>Interrupt a currently executing request by sending this single directive on the same connection. | stop · record |
| `follow log` | `follow log %1`<br>Follow new operation output until completion or the requested duration. Press Ctrl+S to stop following in Brick. Use read log for earlier output. | read · log |
| `forget environment` | `forget environment BRICK_STUDY`<br>Remove a session value from the environment of future children. | session · record |
| `list operations`<br>`lo` | `list operations started here`<br>List visible operations, optionally limiting results to those started in this session. | read · operation |
| `operation details`<br>`od` | `operation details J4`<br>Inspect a job's identity, state, exit and retained output counts. | read · operation |
| `read its log` | `run software.py behind then wait for it up to 30 seconds then read its log`<br>Use the single operation from the preceding step to return its captured output and errors. | read · log |
| `read log` | `read log J4 last 50 lines`<br>Get separate standard output and error streams for an owned job. Binary output uses base64. | read · log |
| `run`<br>`r` | `run software.py behind`<br>Launch through Operations. Use behind to return an operation ID immediately. The job belongs to this session. | launch · operation |
| `session operations`<br>`sops` | `session operations`<br>List owned jobs with exit codes and bounded output counts. | read · operation |
| `set environment` | `set environment BRICK_STUDY to "test"`<br>Set an allowed BRICK variable for future children of this session. The host environment is unchanged. | session · record |
| `show environment` | `show environment BRICK_STUDY`<br>Show one variable set explicitly by this session. | read · record |
| `stop operation` | `stop operation J4`<br>Stop an owned operation and await its exit. | stop · record |
| `wait for` | `wait for J4 up to 2 minutes`<br>Wait for one owned operation. A wait timeout leaves a background program running. | read · operation |

<a id="projects"></a>

## Python projects

| Directive and aliases | Example | Effect and result |
|---|---|---|
| `build project` | `build project`<br>Launch the selected project's build.py using Runner. Review project code before running it. | launch · build |
| `check project` | `check project`<br>Compile the project's Python sources to report syntax errors without executing them. | read · diagnostic |
| `check syntax` | `check syntax project`<br>Check Python syntax recursively without running code. Extensions ignore case. Use reveal to include hidden files. | read · diagnostic |
| `find definition` | `find definition "syntaxpaths" in project`<br>Find Python definitions and assignments by spelling. This is a lexical search. | read · symbol |
| `find references to` | `find references to "syntaxpaths" in project`<br>Find Python name loads and attribute reads by spelling. Dynamic references may be absent. | read · symbol |
| `format project` | `format project as a preview`<br>Trim trailing spaces and add final newlines only where the Python syntax tree stays identical. | write · record · preview |
| `list tests in` | `list tests in project`<br>List Python test scripts discovered in the selected tier. | read · diagnostic |
| `run tests in` | `run tests in project matching "search" up to 2 minutes`<br>Launch matching Python test scripts through Runner with a shared deadline. | launch · test |
| `show build outputs` | `show build outputs`<br>List files created or changed by the last build observed in this session. | read · record |
| `show dependencies of` | `show dependencies of software.py`<br>List import statements without importing the named modules. | read · diagnostic |
| `show failed tests` | `show failed tests`<br>Return the unsuccessful cases from the most recent test run in this session. | read · record |
| `show outline of` | `show outline of brick.py`<br>Find class and function declarations with source positions using Python's syntax tree. | read · diagnostic |
| `show project` | `show project .`<br>Discover Python sources and the project's supported entry points without running them. | read · diagnostic |

<a id="archives"></a>

## Archives

| Directive and aliases | Example | Effect and result |
|---|---|---|
| `list contents of` | `list contents of logs.tar`<br>Inspect the safe paths and sizes inside a tar or ZIP archive without extracting it. | read · entry |
| `pack` | `pack archive as logs.tar`<br>Create a tar or ZIP archive after checking every selected path. | write · change · preview |
| `unpack` | `unpack project.zip to review as a preview`<br>Validate all paths, file types and sizes before extracting a tar or ZIP archive to a new tier. | write · change · preview |
| `verify` | `verify project.zip`<br>Check all entries and read their contents within the archive limits. | read · entry |

<a id="repositories"></a>

## Local repositories and optional transport

| Directive and aliases | Example | Effect and result |
|---|---|---|
| `commit staged changes in` | `commit staged changes in repo with message "Fix empty reads"`<br>Create a local commit from the index with the supplied message. Nothing is published. | write · record |
| `create branch` | `create branch "fix-read" in repo`<br>Record a local branch pointing at the current commit without switching files. | write · record |
| `fetch updates for` | `fetch updates for repo`<br>Requires an installed remote provider and approval bound to the repository and operation. | remote · record |
| `publish branch` | `publish branch "fix-read" in repo as a preview`<br>Requires an installed remote provider and approval bound to the repository and operation. | remote · record · preview |
| `show branches in` | `show branches in repo`<br>List local branch names and mark the current branch. | read · record |
| `show changes in` | `show changes in repo`<br>Compare the current local commit, staged entries and regular working files. | read · record |
| `show conflicts in` | `show conflicts in repo`<br>Inspect unresolved index stages without attempting to merge them. | read · record |
| `show difference in` | `show difference in repo for src/app.py`<br>Return local differences, optionally for one relative path, within the diff budget. | read · record |
| `show history of` | `show history of src/app.py`<br>Follow the first parent of local commits affecting a selected file or repository. | read · record |
| `show staged changes in` | `show staged changes in repo`<br>List only the changes selected for the next local commit. | read · record |
| `stage` | `stage repo/note.txt`<br>Update one file in a local repository. No commit, hook execution or remote access. | write · record |
| `start repository in` | `start repository in repo`<br>Initialise a local repository with a main branch, creating the selected tier if absent. | write · record |
| `switch to branch` | `switch to branch "fix-read" in repo`<br>Switch to a local branch after checking for local edits and untracked collisions. | write · record |
| `unstage` | `unstage repo/note.txt`<br>Reset a file's staged entry to its committed version, preserving working files. | write · record |

<a id="system"></a>

## System services, time and network

| Directive and aliases | Example | Effect and result |
|---|---|---|
| `calculate` | `calculate "28 + 33 + 5"`<br>Evaluate a bounded arithmetic expression. | read · record |
| `check connection to` | `check connection to "https://example.org" up to 5 seconds`<br>Check the endpoint through system DNS and the applicable TLS checks. | network · record |
| `download` | `download "https://example.org/release.zip" to release.zip`<br>Save a complete, bounded network response to a new file. Existing destinations fail. | network · record |
| `explain access to` | `explain access to project for writing`<br>Explain current access to a path. A later change still checks permission at execution. | read · record |
| `read service log` | `read service log audio last 30 lines`<br>Read recent lines from the service's approved system log. The default is 30 lines. | read · record |
| `receive` | `receive "https://example.org/status" as json up to 10 seconds`<br>Read a bounded HTTP or HTTPS response through the system network provider. Redirects stay on the same origin. | network · record |
| `show current session` | `show current session`<br>Report the authenticated user, working tier and language in use. | read · record |
| `show permissions for` | `show permissions for project`<br>Show the current access mode and effective permissions on a selected path. | read · record |
| `show service` | `show service audio`<br>Report one uniquely named service and its current state. | read · record |
| `show services` | `show services`<br>List the system services reported by Operations and their process IDs. | read · record |
| `show space on drive` | `show space on drive 1`<br>Report total, used and free bytes for a numbered drive. | read · record |
| `show time` | `show time in UTC`<br>Get the current ISO date and time, Unix timestamp and time zone. | read · record |
| `watch system performance` | `watch system performance every 2 seconds for 1 minute`<br>Collect performance snapshots at a specified interval for a bounded period. | read · record |

<a id="native"></a>

## The One OS

| Directive and aliases | Example | Effect and result |
|---|---|---|
| `check python`<br>`cp`, `cpm` | `check python`<br>Check python and added modules | read · record |
| `dns status`<br>`dns` | `dns status`<br>Show the dns mode and servers | read · record |
| `drive details`<br>`dd` | `drive details 1`<br>Show capacity and mount details for one drive | read · record |
| `find python module`<br>`fpm` | `find python module packaging`<br>Find compatible module versions | read · record |
| `firewall status`<br>`fws` | `firewall status`<br>Show the active firewall policy | read · record |
| `list drives`<br>`ld` | `list drives`<br>List t1os drives and availability | read · record |
| `list network interfaces`<br>`lni` | `list network interfaces`<br>List available network interfaces | read · record |
| `list python modules`<br>`lpm` | `list python modules`<br>List installed python modules | read · record |
| `list python updates`<br>`lpu` | `list python updates`<br>List available module updates | read · record |
| `list rubbish`<br>`lr` | `list rubbish`<br>List items in the rubbish | read · record |
| `list software`<br>`lsw` | `list software`<br>List broker-approved software | read · record |
| `list system drivers`<br>`lsd` | `list system drivers`<br>List loaded, skipped and failed drivers | read · record |
| `list wifi networks`<br>`lwn` | `list wifi networks`<br>List the latest wi-fi scan results | read · record |
| `network` | `network`<br>Display network status | read · record |
| `network details`<br>`nd` | `network details`<br>Show the active connection details | read · record |
| `python history`<br>`ph` | `python history`<br>Show python module changes | read · record |
| `python status`<br>`ps` | `python status`<br>Show managed python health | read · record |
| `role` | `role`<br>Display the current system role | read · record |
| `rubbish details`<br>`rd` | `rubbish details R42`<br>Show complete metadata for one rubbish item | read · record |
| `show python module`<br>`spm` | `show python module packaging`<br>Show an installed python module | read · record |
| `software details`<br>`sd` | `software details brick`<br>Show software details and running state | read · record |
| `startup operations`<br>`suo` | `startup operations`<br>List startup operations | read · record |
| `system driver details`<br>`sdd` | `system driver details audio`<br>Show state and recorded driver failure | read · record |
| `system performance`<br>`sp` | `system performance`<br>Show system resource and graphics telemetry | read · record |
| `terminal name`<br>`tn` | `terminal name`<br>Show the current terminal name | read · record |
| `version`<br>`v` | `version`<br>Show the t1os version | read · record |

<a id="recipes"></a>

## Recipes

| Directive and aliases | Example | Effect and result |
|---|---|---|
| `check recipe` | `check recipe "check sources"`<br>Verify an entire saved recipe and list the parameters it expects without running it. | read · record |
| `list recipes` | `list recipes`<br>List private saved recipes with their language versions and source revisions. | read · record |
| `run recipe` | `run recipe "check sources" with folder project`<br>Run a checked recipe in the working tier. Add behind for a run ID or as a preview to inspect effects. | launch · run · preview |
| `save recipe` | `save recipe "check sources" from input`<br>Attach a version 2 recipe as input. Syntax and effects are checked before saving. | write · record |
| `show recorded errors` | `show recorded errors`<br>Return the errors explicitly recorded during a recipe. | read · record |
| `show run` | `show run J4`<br>Get the current state or final result of a recipe run by ID. | read · record |
| `stop run` | `stop run J4`<br>Request cancellation of a recipe run in this session. | stop · record |

<a id="legacy"></a>

## System service handlers

| Directive and aliases | Example | Effect and result |
|---|---|---|
| `add startup operation`<br>`aso` | `add startup operation calculator front`<br>Add broker-approved software at startup | restricted · legacy |
| `apply python lock`<br>`apl` | `apply python lock requirements.toml`<br>Apply an exact module lock | restricted · legacy |
| `architect` | `architect`<br>Change the system role | legacy · legacy · GUI |
| `change master name`<br>`cmn` | `change master name sample`<br>Change the master account name | restricted · legacy · GUI |
| `change master password`<br>`cmp` | `change master password`<br>Change the master account password | restricted · legacy · GUI |
| `change startup operation`<br>`cso` | `change startup operation calculator front`<br>Change startup presentation mode | restricted · legacy |
| `check system` | `check system`<br>Check critical t1os state | legacy · legacy |
| `clear`<br>`cl` | `clear`<br>Clear output | legacy · legacy |
| `clear history`<br>`ch` | `clear history`<br>Erase persisted brick history | restricted · legacy |
| `exit` | `exit`<br>Exit brick | legacy · legacy · GUI |
| `export python lock`<br>`epl` | `export python lock requirements.toml`<br>Export the exact module lock | legacy · legacy |
| `history`<br>`h` | `history`<br>Show recent brick directives | legacy · legacy |
| `install python module`<br>`ipm` | `install python module sample`<br>Install a python module | restricted · legacy |
| `install python wheel`<br>`ipw` | `install python wheel requirements.toml`<br>Install a local python wheel | restricted · legacy |
| `kill`<br>`ko` | `kill %1`<br>Kill one operation | restricted · legacy |
| `log out` | `log out`<br>Log out of t1os | legacy · legacy · GUI |
| `pin python module`<br>`ppm` | `pin python module sample`<br>Hold a module version | restricted · legacy |
| `ping` | `ping example.org`<br>Ping a host | legacy · legacy |
| `play` | `play music.ogg`<br>Play an audio or video file | legacy · legacy · GUI |
| `remove python module`<br>`rpm` | `remove python module sample`<br>Remove a python module | restricted · legacy |
| `remove startup operation`<br>`rso` | `remove startup operation calculator`<br>Remove software from startup | restricted · legacy |
| `repair python modules`<br>`rprm` | `repair python modules`<br>Rebuild modules from their lock | restricted · legacy |
| `restart` | `restart`<br>Restart the terminal | legacy · legacy · GUI |
| `restore` | `restore sample`<br>Restore a file or tier from rubbish | legacy · legacy |
| `restore python modules`<br>`rspm` | `restore python modules`<br>Restore the previous module set | restricted · legacy |
| `reveal` | `reveal`<br>Toggle hidden item display | legacy · legacy |
| `scan wifi`<br>`sw` | `scan wifi`<br>Request a wi-fi network scan | legacy · legacy |
| `set automatic time`<br>`sat` | `set automatic time off`<br>Configure automatic clock sources | restricted · legacy |
| `set date and time`<br>`sdt` | `set date and time 01.01.1 12.00`<br>Set the manual atreyan date and local time | restricted · legacy |
| `set dns automatic`<br>`sda` | `set dns automatic`<br>Obtain dns servers automatically | restricted · legacy |
| `set dns servers`<br>`sds` | `set dns servers 192.0.2.1`<br>Set one or two dns servers | restricted · legacy |
| `set firewall`<br>`sfw` | `set firewall protected`<br>Choose the protected or open firewall policy | restricted · legacy |
| `set network address`<br>`sna` | `set network address automatic`<br>Use automatic or manual network addressing | restricted · legacy |
| `set terminal name`<br>`stn` | `set terminal name sample`<br>Change the terminal hostname | restricted · legacy |
| `set timezone`<br>`stz` | `set timezone Europe/London`<br>Set the system timezone | restricted · legacy |
| `shut down` | `shut down`<br>Shut down the terminal | legacy · legacy · GUI |
| `test` | `test parsing`<br>Run an isolated registered diagnostic | legacy · legacy |
| `time` | `time`<br>Display the current date and time | legacy · legacy |
| `unpin python module`<br>`unpm` | `unpin python module sample`<br>Allow a module to update | restricted · legacy |
| `update python module`<br>`upm` | `update python module sample`<br>Update one python module | restricted · legacy |
| `update python modules`<br>`upms` | `update python modules`<br>Update added python modules | restricted · legacy |
| `use network interface`<br>`uni` | `use network interface automatic`<br>Choose the preferred network interface | restricted · legacy |
| `view` | `view photo.png`<br>View an image inline | legacy · legacy · GUI |

Regenerate both files with `python -B scripts/brick/reference.py`.
