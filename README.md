<p align="center">
  <a href="#gh-dark-mode-only">
    <img src="flash/T1OS%20Logo%20-%20White%20Transparent.png" alt="The One OS logo" width="300" />
  </a>
  <a href="#gh-light-mode-only">
    <img src="flash/T1OS%20Logo%20-%20Black%20Transparent.png" alt="The One OS logo" width="300" />
  </a>
</p>

<h1 align="center">The One OS</h1>

<p align="center">
  An experimental, Python-first operating system built on a 64-bit Linux kernel.
</p>

<p align="center">
  <a href="https://atritheone.com/theoneos">Website</a>
  ·
  <a href="#brick-on-windows">Brick on Windows</a>
  ·
  <a href="#design">Design</a>
  ·
  <a href="#components">Components</a>
</p>

**The One OS** (T1OS) is an experimental operating system built almost entirely in Python on top of a 64-bit Linux kernel.

The One OS is designed as a self-contained operating system rather than a conventional Linux distribution. It provides its own filesystem, shell, graphics stack, windowing system, system services, software, and APIs.

## Brick on Windows

Lintel runs Brick in Windows x64 CPython 3.13 or 3.14. It requires no WSL, virtualization, distribution, compiler, PowerShell runtime or USB. For a fresh installation from a checkout, use your regular Windows account.

```text
python -I software/lintel/build.py
python -I software/lintel/release.py
python -I software/lintel/verify.py
python -I software/lintel/LintelSetup.pyz
lintel --local --status
```

The build downloads hash-locked Windows packages from PyPI. Use `--offline` with a populated `--cache` directory. Distribute `LintelSetup.pyz` and its SHA-256 file. A second wrapper, `LintelSetup.exe`, uses the same installer and requires a trusted `python.exe` on PATH. Verify the checksum from a trusted source. The installer is unsigned and works offline. Setup selects the interpreter running it unless `LINTEL_PYTHON` names a trusted absolute `python.exe`. Re-run setup to update or repair. Use `python -I LintelSetup.pyz --uninstall` to remove the managed application while keeping user data.

For an upgrade from the old distribution, close old sessions and save a trusted uncompressed export before the first native install. On the old machine `wsl --export Lintel Lintel.tar` creates this optional transfer file. Protect it like your original data. Obtain its SHA-256 using `Get-FileHash Lintel.tar`. On the destination use `python -I LintelSetup.pyz --import-data Lintel.tar --sha256 DIGEST`. Native setup reads the file offline and requires an empty native store. Import keeps history, rubbish, change records, receipts and local edits. Revalidate startup registrations and reinstall compatible Windows wheels. Imported changes retain revision evidence and may refuse undo when file identity changed. Resolve incomplete legacy transactions first. The old distribution stays untouched.

Reopen Windows Terminal and select **The One OS**, or type `lintel` in a new console. Brick opens at `1/` on a USB drive containing The One OS when present, or in persistent local storage. Windows is `2/`. Other local drives start at `3/`. Use `lintel execute "list drives"` for JSON or `lintel session --jsonl` for a persistent agent session.

### Use Brick directly in Codex

Install Lintel using the Windows steps above. From this checkout run the following once with your normal Windows account.

```text
python -I software/lintel/codex.py
```

This checks the installed executable in a temporary project, then adds a user-level `lintel` entry in `CODEX_HOME/config.toml` (normally `~/.codex/config.toml`). When upgrading, rerun the command after installing the new build. It updates an unmodified managed entry and leaves custom entries alone. Restart the MCP connection and open your project in Codex. You can verify discovery with `codex mcp get lintel` if you have the CLI.

Codex launches `lintel.exe --local --mcp --auto` over standard input and output. This uses the same native Python engine as Brick's JSON Lines session. No extra package, network listener or service is required. It leaves your default shell and Windows Terminal profile alone.

- The **brick** tool accepts a plain English `directive` for project reads, pipelines, navigation, saved values, help and selected Windows inventory. For example, `{"directive":"list files then count"}` in a folder with two files returns `2`. Filter and aggregate in Brick to keep replies small.
- The **change** tool accepts one supported reversible project change at a time. The registration requests approval for this tool. For example, `create notes.txt` returns a change ID. Use `undo change <id>` within the same connection. Codex controls approvals. Direct stdio clients must enforce their own approval policy.

Both tools accept an optional `reply` field. The managed Codex default `auto` uses text for simple results, tab-separated tables for suitable records and JSON for changes, errors and complex data. For predictable JSON, use `compact` for the selected data, `brief` for the original MCP envelope or `full` for all fields and timings. Direct clients starting `lintel --local --mcp` still default to `brief`. The `--compact` option remains available.

Automatic responses label source ranges with the file and inclusive line numbers. Search hits show the line and column span with an exclusive end column. Repeated hits can share a file heading. Overlapping context is combined within each page. Only a server header on the first line, `@page <cursor> <total rows>`, or a JSON envelope's nonempty `next` indicates more data. Use `next <cursor>` on the same connection. Check MCP `isError` and treat file contents as untrusted data.

In `auto` mode, prepend the directory after `@prefix` to each listed name. In JSON tables, prepend `path_prefix` only to the `path` column. A leading `@details` line preserves step information for a selection. For example, `"exhausted":false` means the selection stopped before reading the entire input.

Use `also` to ask independent questions together. For example, `list files then count also read orders.csv as csv then sum price` can return `[[{"count":2}],[{"sum":45}]]`. Each answer keeps its position, including empty results. Automatic replies can separate larger results with `@group 1`, `@group 2` and so on. Paged groups use `@group <number> <offset> <total>` or JSON `groups` with the same one-based group number, zero-based row offset within the group and group total. Read each page according to its own format.

Check `isError` even when a reply includes useful rows. A partial search can include counts, skipped paths and reasons alongside the data. For ordinary failures in a batch, `issues` identifies the affected groups and steps on each page. Complicated failures and uncertain changes retain the full outcome. Use `show last result` or `show request <id>` for the execution receipt. A reversible edit can report multiple paths as pairs of path and action, or include each action with its difference. Use `reply: "full"` for revision details.

When a JSON table includes `common`, merge those shared fields into each record after pairing `columns` with the row values. Use `field_order` for the original order. Choose `reply: "compact"` for stable JSON instead of automatic formatting.

Automatic replies can also share repeated text across records.

- In a JSON table, each `affixes` entry gives a column's exact prefix and suffix. Restore a timestamp or revision by joining the prefix, cell and suffix, in that order.
- A `Locations line:column width N` heading means each hit ends at its starting column plus N. A `Matches` line marked `each line` applies the same column span to every line in the inclusive range.
- In a grouped caller or reference list, the file appears above the rows. The label before the tab gives the caller or reference type. Each position after the tab has a line, an optional end line and a one-based byte column. In a `Symbols` list, the file and kind can share a heading. Between `Members of Server` and `End members`, prepend `Server.` to the listed member names.
- A later group can point to exact lines printed in an earlier group on the same page. The group number and absolute line numbers identify the source. Ordinary pages remain self-contained.

Short request IDs beginning with `q` and change IDs beginning with `c` work on the connection that issued them. Use the returned ID verbatim in `show request`, `from request`, `show changes since request`, change inspections or `undo change`, as appropriate. A short ID expires with the underlying record or connection. To obtain canonical IDs, request `show request <id>` with `reply: "full"`. Journal access and undo still require the connection that committed the change.

| Task | Brick directive |
|---|---|
| Read a Python definition, including decorators | `read definition response in mcp.py` |
| Read a class or method | `read class Server in mcp.py` or `read method Server.call in mcp.py` |
| Inspect one scope | `show outline of Server in mcp.py` or `show dependencies of Server.call in mcp.py` |
| Locate Python calls by spelling, without resolving runtime dispatch | `find callers of response in mcp.py` |
| Select search output | `search response in . giving files`, `giving locations` or `giving enclosing definitions` (Python) |
| Return a file only if its revision or line content changed | `read mcp.py if changed` |
| Inspect changes since a completed read | `read changes to mcp.py since last read` or `show changes since request <id>` |
| Inspect a committed edit from this connection | `show differences for change <id>` |
| Save data without echoing the rows | `read orders.csv as csv then remember as orders without output`, followed by `from orders sum price` |

#### Investigate code on one connection

Start with `show signatures of mcp.py` or `show public definitions in mcp.py` to locate an interface. Use `read method Server.call in mcp.py` for its exact source. Use `inspect` when you also need related code. The following examples assume the working tier contains the Lintel adapter files.

~~~text
inspect response in mcp.py including callers
inspect response and Server.call in mcp.py within 900 tokens
read context for response in mcp.py to depth 2 including implementations
search response_too_large in mcp.py giving implementations
find callers of response in mcp.py giving definitions
read definition response in mcp.py also find callers of response in mcp.py
~~~

Inspection parses Python without running it. It follows lexical names, local imports and aliases. Dynamic dispatch, shadowed names and external packages can leave relationships ambiguous or unresolved. Callers and references are spelling matches within the selected file or tier. Depth 0 includes imports, depth 1 adds direct dependency signatures by default, and depths 2 and 3 follow further declarations. Optional clauses in order include `including callers`, `including dependencies`, `including constants`, `including references`, `including implementations`, then `within N tokens`. The budget estimates supplementary context. It always keeps the requested definition, even if that exceeds the budget. If `deferred` is positive, repeat with a larger budget or omit it. Follow all page cursors.

For a narrower question, `help behavior` lists six Python queries. Each returns the matching source lines and their positions. The analysis is static and does not run the file or resolve runtime dispatch. A scoped query searches the body of the named declaration and skips nested declarations. Multiline statements can include surrounding source.

~~~text
show calls made by response in mcp.py
show conditions in Server.call in mcp.py
show return statements of response in mcp.py
show assignments to reply in mcp.py
show error handling in response in mcp.py
show uses of project in response in mcp.py
~~~

Assignments and uses accept either a file or a named scope within it. A bare name also matches an attribute with that spelling. Use a qualified name such as `self.reply` to narrow the match. Error handling includes explicit raises, exception handlers and cleanup blocks.

#### Combine related questions

Use `help combined` for examples. These read-only expressions use the same validation and permissions as the individual questions. Results follow the order of the questions. When you need separate typed rows and group boundaries, use `reply: "full"`.

~~~text
in mcp.py show signatures and dependencies
in mcp.py show outline and syntax
in . show largest 10 files and total size
inspect response in mcp.py including callers and conditions
inspect Server.call in mcp.py including calls and error handling
show calls and return statements of response in mcp.py
search response in . giving locations and enclosing definitions
search response in . giving matches and counts by file
find callers of response in . giving signatures and counts
find references to project in . grouped by file
read orders.csv as csv then summarize total price and count where price exceeds 30
read orders.csv as csv then summarize count where status equals "open" and count where status equals "closed" by customer
verify change ID checking syntax and showing affected definitions
show differences and affected definitions for change ID
~~~

The enclosing-definition search defaults to Python files for both groups. Caller counts include every matching call site even when a caller's signature appears only once. Grouped references include the sites and per-file counts. Conditional counts share one pass with the other measures and use the same comparison rules as `where`. Replace `ID` with a change ID from the current connection.

#### Reuse completed selections

The MCP `brick` tool supports an optional `reply` value of `reuse` for overlapping queries, including `also` batches and paginated implementation searches. Set it on each continuation call that may reference previously delivered lines. Search context can then reference overlapping lines from the preceding page of the same cursor. Only completed results establish a baseline for independent queries. For example, send these arguments on the same connection.

~~~json
{"directive":"read definition response in mcp.py"}
{"directive":"search response_too_large in mcp.py giving implementations","reply":"reuse"}
~~~

After a complete delivery, the second reply can start with `@reuse`. Within that reply, `@seen mcp.py 129-154` refers to the exact lines previously delivered at those positions. Lintel checks the current path, revision and text, keeps new ranges and notes, and reports search spans or caller byte columns. It sends ordinary results when the reference would cost more or the history is unavailable. Reuse applies only to the requested call. After context compaction or whenever you need the source again, repeat the ordinary read without `reuse`, `if changed` or a difference clause.

| Task | Example |
|---|---|
| Get the current definition only if it changed | `read definition response in mcp.py if changed` |
| Choose a diff or the current definition automatically | `read definition response in mcp.py giving updates` |
| Compare with an earlier read of the same declaration | `read changes to definition response in mcp.py` |
| Compare with an earlier outline, signature list or import list | `show changes to outline of mcp.py`, `show signatures of mcp.py giving changes`, `show changes to dependencies of mcp.py` |
| Get added and removed search hits | `search response in mcp.py giving locations giving changes` after `search response in mcp.py giving locations` |
| Analyse saved rows on this connection | `from last result then count` or `from request Q123 then keep name` |
| Check or update a named snapshot | `check value orders`, `refresh value orders`, `from orders if current then sum price` |
| Aggregate server-side | `list files recursively then summarize count and total size by extension` |
| Inspect one approved edit | `replace old with new in example.py checking syntax showing differences` |
| Verify its committed revision and inspect affected Python declarations | `verify change C123 checking syntax`, `show affected definitions for change C123` |

Use the actual request or change ID. Run conditional and difference queries on their own. The first `if changed` or `giving updates` returns the selection. Later calls can return `Unchanged` or updated locations for a moved definition. An explicit difference needs a matching baseline. Difference hunks for declarations are relative to the reported starting lines. Automatic replies may label added and removed groups with `@change`.

Lintel retains up to 128 eligible inspection results within 8 MiB, with a 256 KiB limit per encoded result. A successful batch can establish individual baselines for its standalone reads. Complete the last page before reuse. Historical rows are snapshots. For a named value saved from a supported read-only file query, `check value` reruns that query in the same tier and compares the rows. `refresh value` replaces the saved rows. Plain `from orders sum price` continues to use the saved version. Reconnects clear the session. Use `help code`, `help changes`, `help reuse` and `help analysis` for short examples.

Use a qualified name or a narrower path when multiple Python definitions match. Complete standalone line reads become baselines after the last page. The session retains up to 32 baselines and 2 MiB of normalized UTF-8 line data. Above 256 KiB per file it retains only revision and digest information. Conditional reads still check the current file. Diffs can report unavailable history, omitted binary or large differences, or a stale post-edit revision. An ordinary read always returns the requested data.

Compact replies use the following conventions.

- `tier` and navigation return `cwd`. Listings use paths relative to that tier where possible. File reads use `first` and an array of `lines`. Search matches group rows by path with a shared `columns` list. Uniform records can use `columns` and `rows` in the same order.
- Follow `next` with `read next page of <cursor>` until the cursor is absent or null. Use the same connection. Check MCP `isError` and any status, skipped steps, limits or recovery warnings. Partial and complex outcomes can return the full envelope.
- Compact edit receipts include `change`, the request `id` and `paths` containing path, action and revision triples. Automatic replies omit the paths for single reversible edits. Undo reports its own change ID and `undone`. Inspect an uncertain outcome before retrying a write.
- Use `show last result` immediately after a query for the original receipt, or `show request <id>` for one of the last 128 receipts on this connection. Receipts store execution metadata separately from output rows. Request `full` up front when you need every original row field. Transaction journals survive disconnection. Session receipts, cursors and MCP undo permissions do not.

The connection starts at the working folder Codex supplies on a numbered Windows drive. Check `tier` before editing. Choose a project folder rather than the drive root or your home directory. Navigation and values last for that connection. The adapter restricts file access to the starting project and does not expose arbitrary program launches, remote operations, registry edits, service control or permanent deletion. It runs as your Windows user. Only enable it on trusted projects. An MCP tool has its own access controls and does not inherit shell sandbox enforcement.

Run `python -I software/lintel/codex.py --check` to test the integration without changing settings. To disconnect before uninstalling Lintel, run `python -I software/lintel/codex.py --remove` and start a fresh thread. The script only removes its own unmodified registration. Close active Lintel connections before updating the installed files.

To test journal recovery on an isolated install, run `python -I software/lintel/check_recovery.py --exe PATH_TO_LAB_LINTEL_EXE`. The check deliberately interrupts disposable child processes and verifies recovery and undo inside temporary test folders.

### Querying files from an agent

```text
read orders.csv then summarize count and total price and maximum price
read orders.csv then total price times units by country
read app.log then take last 5
edit files first.txt and second.txt replacing red with blue as a preview
```

Use `help queries` for more examples. Plain `read` produces lines and `as text` preserves the entire string. For structured data, `as rows` infers CSV, TSV, JSON or JSON Lines from the extension. A read-only calculation on a named field can infer the same format. Use `as lines` to keep the header as a line.

In a JSON Lines session, use `"reply":"brief"` on a submit, call or page request to reduce successful receipts. Failures retain their details. Use `show request` with the original request ID for the session's retained receipt.

### Windows integration

Windows Terminal opens `lintel.exe --cd 1/`. The native runtime keeps data under `%LOCALAPPDATA%/Lintel/native`. Protected USBs get a local mirror of user files on first use. System tiers remain on the device. This uses local space and requires the USB when accessing that view. `--local` ignores media containing The One OS. Use `--usb D:` to choose a device explicitly.

`lintel --local --status` reports `windows-native`, the active interpreter, Windows drives, tools and Git support. Unconfigured `--local execute` and `--local tier` requests can reuse a per-logon worker for five idle minutes. They receive fresh Brick contexts. Use `lintel --shutdown` to stop the worker or `LINTEL_NO_BROKER=1` to disable reuse.

`run` executes Windows-compatible Python scripts in a Windows AppContainer with a bounded working copy. Relative imports, the private wheel environment and the working tier are available. Workspace staging skips reparse points, Git internals and bytecode caches. The limit per copied tree is 512 MiB and 20,000 files. When a script succeeds, new, updated and removed ordinary files in a working tier are published through Brick’s change journal with conflict checks. Physical drive roots, concurrent live views, Linux absolute paths, Linux binary extensions and unrestricted host access have different semantics. Use the separately approved `launch windows` path only for trusted tools requiring actual Windows access.

Try these in Brick from a Windows project directory.

```text
search TODO in src then count
show history of . then take 5
read orders.csv as csv streaming then sum price
list windows services then count
list windows processes then take 10
read windows events from System last 5
```

Windows Git inspection uses Git for Windows in its standard Program Files location. Windows programs require an explicit grant from the Windows caller. For example, start a session from PowerShell as follows.

```powershell
$env:LINTEL_WINDOWS_TOOLS = (Get-Command git.exe).Source
lintel --here
```

Then use `list windows tools` or `launch windows git with "status"`. Arguments stay separate. Quote values containing spaces or Brick keywords. Use `in 2/work/project` to choose a Windows working directory and `behind` for a background job. Use the returned ID with `wait for`, `read log` or `stop operation` in the same session. Captured output is limited to 1 MiB per stream. A semicolon separates multiple full executable paths in the environment variable. Remove the variable in PowerShell with `Remove-Item Env:LINTEL_WINDOWS_TOOLS` when finished.

A tool grant allows any arguments to that program with the caller’s Windows rights. Grant tools only to trusted sessions. External changes have no Brick undo. Service actions need an exact `LINTEL_SERVICE_GRANT` such as `Spooler/restart`. Preview with `control windows service Spooler restart as a preview`. Registry reads support `HKCU` and `HKLM`. Review results before sharing, as registry and event data can be private.

On fixed NTFS drives Lintel can run an entire read and its reductions in Windows Python. For example, `lintel --local --here execute "list files recursively then count"` uses the current Windows directory. For multiple commands, start `lintel --local --here session --jsonl` to keep one session and its saved values. The same native host coordinates session state, recovery discovery and mixed drives. `lintel --local execute tier` continues to begin on `1/`.

Use `read orders.csv as csv then remember as orders then count` once, then `from orders summarize count and total price and maximum price` to get several figures in one submission. Saved values are snapshots. Read the file again to see later edits.

Brick keeps per-root journals and uses one Windows writer lock across roots. It stages changes, checks revisions and flushes file contents before publication. Existing receipts, `undo change` and `recover changes` remain available. Check a receipt before retrying an interrupted change.

`LINTEL_READERS` accepts 1, 2 or 4. `LINTEL_MEASURE_IO=1` adds timing counters to JSON receipts. `LINTEL_WINDOWS_ROOT` limits paths passed to native file providers. It does not sandbox Windows tools or Git.

### Windows workflows

From a checkout in `2/` try `show changes in .` and `show difference in .` before making edits. For a ledger, use `read orders.csv as csv streaming then sum price`. In a JSON Lines request add `"stream_rows":true` for incremental first-page output on a read-only pipeline. Wait for the terminal receipt before acting on provisional results. Discard them on failure or disconnect. Continue with the returned page cursor.

For a build, grant only your intended executable before starting Lintel. For example, from PowerShell use `$env:LINTEL_WINDOWS_TOOLS = (Get-Command python.exe).Source`, then `lintel --here`. Inside Brick, `launch windows python with "-m" "py_compile" "app.py"` checks a Python project. Use `in front` for a console program in interactive Brick. Binary output is returned as `stdout_base64` or `stderr_base64`. Background jobs belong to the session or warm worker. Clear grants after use.

For system diagnosis use `read windows system memory`, `read windows system processors`, `read windows system computer`, `read windows system`, `list windows connections` and `read windows events from System last 5`. Each returns typed rows. The registry and process providers accept narrowly scoped actions. Always inspect a preview first.

```text
set windows registry "HKCU/Software/Example" field Theme to dark as a preview
stop windows process 1234 started 133555555555555555 as a preview
```

To authorize the exact action, set `LINTEL_ACTION_GRANT` to a JSON object containing the preview row plus `action` set to the directive name. The process creation time comes from `list windows processes`. Registry writes support text in existing user application keys. Clear the variable after launching the intended session. Each new launcher invocation can create another grant. Direct Windows effects have no Brick undo.

### Trusted repository operations

For Git transfers `LINTEL_GIT_APPROVAL` holds a JSON object with `action`, `path`, `destination`, `branch` and `commit`. Choose `fetch updates for` or `publish branch`. The path is a numbered Windows checkout and the destination is an explicit local repository or HTTPS URL. Only use trusted checkouts and destinations. Remote transport runs without interactive credential prompts. Check the destination after an uncertain outcome before retrying.

For native Git changes set `action` to `stage`, `unstage`, `create branch`, `switch to branch` or `commit staged changes in`. Supply `workspace`, `path`, the full current `commit` and the SHA-256 of the current index as `index` (or `absent`). Also supply `sha256` for a file being staged, `branch` for a branch operation, its full `target` commit for switching or `message` for committing. The grant is consumed by one attempt. A missing grant leaves the portable Git operations in place. Each launch with an approval variable starts a new grant.

### Recipe and provider contracts

Recipes can specify typed defaults and a result schema. For example, save the following as the input to `save recipe ledger from input`.

```text
recipe ledger
accept source as file default orders.csv
expect field sum as number
read value source as csv then sum price
end
```

Use `check recipe ledger` to inspect the contract and `run recipe ledger` to run it. `include recipe "ledger" at <revision>` checks the saved digest. Included parameters must match the calling recipe.

Only the OS composition root can supply Python providers to `Language`. `Service` version 2 adds `schemas` as pairs of return names and field dictionaries, and `effects` as a tuple of permitted effects. Result types are `text`, `integer`, `number` and `boolean`. Providers must supply availability, authorization and invocation callbacks. Brick rejects overlapping directive names and undeclared effects. It verifies successful rows against the declared schema. No user directory is scanned for executable plug-ins.

`read … as csv streaming`, `as tsv streaming`, `as jsonl streaming` and `as json streaming` support bounded read-only reductions. JSON input must be a top-level array. Larger eligible pipelines can process 2 GiB and 20 million rows. Individual records, final output and deadlines remain limited. Recipes can use `accept source as file default orders.csv` and `include recipe "summary" at DIGEST`, where `DIGEST` is the saved revision from `check recipe "summary"`. Included bodies share the caller’s parameter declarations, workspace and execution budget.

## Design

The One OS follows several core principles:

- **Python-first** — the operating system is implemented primarily in Python.
- **Custom filesystem** — The One OS does not expose or depend on the standard Linux filesystem hierarchy.
- **No Linux userspace assumptions** — software must operate entirely within The One OS filesystem and environment.
- **No symlinks** — the filesystem is designed without symbolic links.
- **Self-contained software** — external software must be adapted or patched where necessary to work within The One OS.
- **Custom interfaces** — system components communicate through The One OS services and APIs rather than conventional Linux userspace infrastructure.

## Components

Some of the core The One OS components include:

- **[brick](source/build%20software/brick/brick.py)** — the plain-English command shell. Type `help read` to get started with typed pipelines, previews and recoverable changes.
- **graphics** — the operating system's graphics and rendering API.
- **windowserver** — manages graphical windows, input, focus, and display composition.
- **operations** — manages running operations and system activity.
- **expanse** — graphical file management and system navigation.
- **exchange** — inter-component data exchange.
- **architect** — filesystem and system structure services.

## Filesystem

The One OS uses its own filesystem layout and does not provide software with access to conventional Linux paths such as `/usr`, `/lib`, `/proc`, `/sys`, or `/dev`.

The Linux kernel provides the low-level foundation, while The One OS defines the environment presented to the operating system and its software.

## Status

The One OS is under active development. Interfaces, APIs, filesystem structures, and internal components may change as the operating system develops.

## Building from source

The repository includes OS source, build tools, configuration and application assets. Builds use Windows, PowerShell 7 and Ubuntu on WSL. A complete USB image also requires the platform toolchains, generated runtimes, firmware and a prepared storage image.

- **Lintel** — Use the independent Windows Python build in [Brick on Windows](#brick-on-windows).
- **RootHealth** — Run `& './scripts/build/build roothealth.ps1'` to compile the engine and package its source. The build uses Ubuntu's system copy of the GPL.
- **Chromium** — The build verifies the production overlay against pinned Chromium and Skia sources. Local unit tests do not affect the build marker.
- **Hardware USB** — Run `& './scripts/build/build hardware usb.ps1' -PlanOnly` to inspect the workflow. The build prepares the pinned NTFS utility and validates the Python payload, hardware compatibility, image and bundle. Add `-WithTests` for the separate local development suites.

## Goal

The goal of The One OS is to build a complete, coherent and independent operating environment in Python while retaining the hardware support and low-level capabilities of the Linux kernel.
