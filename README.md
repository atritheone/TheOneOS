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
  <a href="https://atritheone.com/theoneos">Download</a> ·
  <a href="#virtualbox">VirtualBox</a> ·
  <a href="#bootable-usb">Bootable USB</a> ·
  <a href="#first-boot">First boot</a> ·
  <a href="#update-a-t1os-usb">USB update</a> ·
  <a href="#building-from-source">Source</a> ·
  <a href="#brick-on-windows">Brick on Windows</a>
</p>

**The One OS (T1OS)** is an experimental operating system written primarily in Python. It runs on a modified 64-bit Linux kernel and provides its own desktop, shell, filesystem and system services.

## Get Started

For a fresh installation, [download The One OS](https://atritheone.com/theoneos) and extract `The_One_OS_0.32.rar`. Run T1OS in **VirtualBox** or use **USB Flasher** to create a bootable drive. Neither option requires building from source.

Already running 0.32 on USB? [Update to 0.32a](#update-a-t1os-usb) to keep your account and files.

### VirtualBox

1. Open the extracted `.ova` file in VirtualBox, or select **File → Import Appliance** and choose the file.
2. Complete the import. If you want to share files with the host, add a shared tier with **Auto-mount** enabled.
3. Start the imported virtual machine.

### Bootable USB

**Flashing permanently erases the selected USB drive.** Back up anything you need and double-check the target drive.

1. Connect a spare USB drive (up to 256 GiB) to a rear motherboard USB-A port wired directly to the CPU. Use a port rated for at least 5 Gbps, preferably 10 Gbps.
2. On Windows, run **The One OS USB Flasher** as administrator. Select the `.t1os` installer from the full release and the target drive. Confirm erasure and select **Flash The One OS**.
3. When flashing finishes, copy your Polyhedron image to the T1OS USB drive.
4. If you use BitLocker, have your recovery key ready before changing firmware settings. Disable Secure Boot in BIOS/UEFI if enabled.
5. Restart, open the one-time boot menu and select the **first partition** of the flashed USB drive.

### First Boot

Follow the prompts to create your account. T1OS supports one user. On subsequent boots, log in with your username and password.

Open **Brick**, the T1OS shell, and type `help` to list available directives. Try `help read` for a specific command.

### Update a T1OS USB

**The One OS USB Updater** updates system files on an existing T1OS USB while preserving your account and personal files. It cannot update a VirtualBox machine.

1. [Download](https://atritheone.com/theoneos) and extract `The_One_OS_0.32_to_0.32a.rar`. Keep the included updater and its `.t1os` update file together.
2. Connect your T1OS 0.32 USB drive to a Windows PC and run **The One OS USB Updater** as administrator.
3. If no update appears, select **Browse** and choose the `.t1os` file from the update archive.
4. Select the drive showing **T1OS 0.32**, tick the confirmation box and select **Update to 0.32a**. Wait for the update to finish before booting from the USB again.

## Building from Source

<details>
<summary>Developer requirements and USB image build</summary>

Applications use T1OS APIs. The filesystem has no symbolic links or standard Linux paths such as `/usr`, `/proc` and `/dev`. APIs and filesystem layouts may change during development.

The OS build requires Windows, PowerShell 7 and Ubuntu on WSL. A USB image also needs platform toolchains, generated runtimes, firmware and a prepared storage image.

Preview the [USB build](scripts/build/build%20hardware%20usb.ps1) from the repository root.

```powershell
& './scripts/build/build hardware usb.ps1' -PlanOnly
```

Omit `-PlanOnly` to build and validate the image. Add `-WithTests` for local checks.

The Windows utilities are in [software/usb flasher](software/usb%20flasher) and [software/usb updater](software/usb%20updater).

Related builds include [RootHealth](scripts/build/build%20roothealth.ps1) (engine, source bundle and GPL) and [Chromium](scripts/build/build%20chromium%20runtime.ps1) (overlay verified against pinned Chromium and Skia sources).

</details>

## Brick on Windows

**Lintel** is an optional way to run the Brick shell on Windows without booting T1OS. It requires Windows x64 and CPython 3.13, 3.14 or 3.15.

<details>
<summary>Install Lintel and optionally connect it to Codex</summary>

From a fresh clone, run the [setup script](scripts/install%20lintel.ps1) under your regular Windows account. **Moving from WSL?** Read the [migration steps](#lintel-reference) first.

```powershell
& '.\scripts\install lintel.ps1'
```

If scripts are disabled, use `python -I software/lintel/setup.py` from the repository root. Both open the same guide. Fresh installs default to **Lintel with the local Codex plugin**. Choose **Lintel only** to use the executable without Codex. This leaves existing Codex settings untouched. Review the choices, then press **Y** to install, **V** to verify only or **Q** to quit.

Open a new terminal. Run `lintel --local --status` to check the installation, then `lintel --here` to start in your current tier. Run `lintel` for the default drive.

**Lintel Brick Procedures** (`.bpl`) open in Windows Terminal by default when its `wt.exe` alias and `pythonw.exe` are available. Double-click a trusted procedure to run it in its own tier. If another app is already the default, use **Open with**. The window shows an exit code only on failure and waits for a key to close. Use `-NoBpl` or `--no-bpl` to skip or remove the association. The command line always supports `lintel FILE.bpl` and `lintel --help bpl`.

Try these commands in Brick.

```text
help read
list drives
list files recursively then count
search TODO in . giving locations
```

### Writing a Brick Procedure

Unmarked procedures keep the original grammar. Put `require bpl 2` first to use local values, typed result capture, progress, prompts and procedures. Start with the [package check](software/lintel/examples/check-package.bpl), [manifest verifier](software/lintel/examples/verify-files.bpl) and [offline installer](software/lintel/examples/install.bpl). The installed copies are in `app/examples`. Copy that whole tier to a working tier before running those copies.

```text
require bpl 2
accept source as tier default '.'
capture files from list files in value source
let total be count of value files.rows
progress start inspect 'Inspecting files' total value total
for each row file in value files.rows
    capture digest from hash value file.path
    progress advance inspect 1 value file.name
end
progress finish inspect 'Inspection complete'
write value total
```

From a built checkout, try the following in a terminal with the updated Lintel.

```text
lintel --help bpl
lintel --check software/lintel/examples/install.bpl
lintel --describe software/lintel/examples/install.bpl
lintel --events software/lintel/examples/check-package.bpl software/lintel/examples
lintel --plan software/lintel/examples/install.bpl Demo --components "Core with examples"
lintel --desktop software/lintel/examples/install.bpl Demo
```

The installer asks for a destination tier and components, verifies the selected files, shows the changes, then offers verification, cancellation or application. Back revisits prompted choices. Use `--remove` with the same destination and components for removal. Rerun to restore missing files. Modified or unowned files cause a conflict. The sample stages one journalled change for ordinary files named by a trusted `manifest.json` in a single target tier. Its parent must exist. Confirmation only covers that package plan. Keep the change ID to review or undo it.

| Task | BPL 2 |
|---|---|
| Declare options | `accept offline as switch`, `accept count as number minimum 1 maximum 10 default 2`, `accept tags as list` and `accept mode as choice 'Quick' or 'Full' prompt 'Mode' default 'Quick'`. Use `requires NAME` or `excludes NAME` for dependencies. |
| Refer to data | `let n be 0`, `set n to value n plus 1`, `value result.rows[0].name`, `count of value files` and `join path value script_tier and 'data'`. Field names are case-sensitive. Use `parse of` for JSON text and `json of` for serialization. |
| Branch and loop | `if` accepts a Brick predicate or a boolean expression. Use `otherwise if`, `otherwise`, `match` with `case`, `while`, `until`, `repeat`, `for each row`, `continue` and `break`. Close blocks with `end`. |
| Report progress | `progress start ID 'Work' total 4`, `progress advance ID 1 'Copied'`, `progress set ID 3` and `progress finish ID`. Omit the total for an indefinite activity. Append `parent ID` to a child start. Active progress enables measured reads for large copies, hashes and downloads. |
| Communicate | `message heading 'Setup'` sends a human message to the display. `write` emits a line and `emit` emits exact data. `ask name 'Name'`, `choose mode 'Mode' from 'Quick' or 'Full'` and `confirm ok 'Continue?' default false` collect answers. Use `:cancel` at a console prompt. Private answers cannot be printed or passed as ordinary operands. |
| Capture a program | `capture job from run tool with 'arg'` exposes `job.exit`, `job.stdout` and `job.stderr`, or base64 for binary streams. `capture job accepting exits 7 from run tool` additionally accepts exit 7. Program grants still apply. Capture two runs with `behind` and use `await all first and second within 30 seconds into results` or `await any`. |
| Recover | Use `attempt`, `on failure as problem`, `rethrow`, `always` and `end`. `fail 'Reason'` raises an ordinary failure. `cancel` stops with exit 5. Cleanup runs during cooperative unwinding. Previously completed independent writes can remain. |
| Select components | `accept parts as selection 'Core' or 'Examples' prompt 'Parts' default 'Core'` returns a list. Repeat `--parts` for multiple selections. The desktop host also offers Browse for a file, tier or path. |
| Work with time and text | `instant of '2026-01-01T00:00:00Z' plus duration of 90` adds 90 seconds. Use `value path matches '*.bpl'` for case-sensitive wildcards. `encode utf-8 'Hello'` produces base64. `decode utf-8 value data` converts it back. |
| Share logic | `procedure double with x as number returning number`, `return value x times 2`, `end`, then `call double with 4 into result` on separate lines. Use `use procedure double from 'math.bpl' at DIGEST with x as number returning number` for a sibling library. Pin its SHA-256. Libraries can import pinned procedures. The host checks the dependency tree before executing the script. |
| Use a helper | `exchange answer using value payload via run tool with input` sends `{"version":1,"input":...}` on stdin. The helper must return `{"version":1,"rows":[{}]}` with a list of records on stdout. The usual execution policy applies. |

Put host options before the file. `--events` sends JSON Lines to stderr. `--plain` avoids motion. `--quiet` and `--no-progress` control status output. `--unattended` uses supplied answers and defaults. `--answers=FILE` accepts a JSON object keyed by declared parameter names, with command-line arguments taking precedence. Keep private values out of arguments and answer files. `--trace` reports lines. `--debug` pauses at statements. `--budget=N` changes the BPL 2 instruction limit up to 100,000. Use Brick streaming reductions for larger data sets.

Use `--break=LINE` for a breakpoint. Step into, over or out of calls. Locals shows names and types. `await any` stops unfinished members of its group when one succeeds. BPL 2 limits captured rows to 32 MiB of serialized data across the run, including library calls.

Only run trusted procedures. Use `--check` for static checks. `--plan` evaluates read logic, previews supported individual file writes and shows package plans. Other effects are skipped. A skipped capture can leave a plan unresolved. Use `--approve-plan=ID` only for an exact reviewed package. A new review is required if its fingerprint changes. Use `--desktop` only in an interactive Windows session with Python Tk support.

To distribute a procedure without preinstalling Lintel, build the offline installer first. Then run `python -B software/lintel/procedure_bundle.py ENTRY.bpl OUTPUT.exe [INCLUDED_FILES...]`. Use `--installer PATH` to select a particular LintelSetup.pyz. Include every library, manifest and asset explicitly from the entry tier. Choose a new output path. The launcher needs supported Windows Python and checks packaged file digests before running the entry. Verify the publisher separately. A bundle with a modified launcher cannot authenticate itself.

Run `python -B software/lintel/build.py verify --output PATH` with the path to LintelSetup.pyz to check the packaged runtime and installer in a disposable Windows lab.

### Use Brick directly in Codex

The [local plugin](software/lintel/plugin/.codex-plugin/plugin.json) bundles the Brick MCP tool and the [Lintel skill](software/lintel/skills/lintel/SKILL.md). It requires a Codex version with local plugin support. Restart Codex after installation and look for **Lintel** under **The One OS** in Plugins. The listing uses a black T1OS logo on light backgrounds and a white one on dark backgrounds.

**Prefer Lintel for shell operations** optionally adds a section to your global `AGENTS.md`. Codex keeps its built-in editing, search and other dedicated tools. For shell work it uses direct Brick directives or launches the program itself, runs Git directly and explains any PowerShell fallback. The default leaves your instructions unchanged.

To add the plugin later or migrate a managed standalone connection, run

```powershell
lintel --codex --plugin
```

**Codex-controlled access** lets Brick launch programs, run tests and use files outside the project with your Windows rights. The shell sandbox does not automatically constrain MCP. Choose **Project access** during setup for project queries and edits with program and test launches disabled. Reconnect after changes.

Use `tier` only when the working tier is unknown or may have changed. `brick` handles project queries, selected Windows inventory and reversible edits, including `convert FILE to utf8 with windows line endings`. Use `at line N` to require one match on that line. See `help edit`. Codex may prompt for reads because the tool can write.

Use `show change ID paths only` to page through a change or `undo change ID` on the same connection. MCP accepts 131,072 directive characters. For edits, send `save text to FILE from input` or `replace lines 2 to 4 in FILE from input checking syntax` with a separate `input` string of up to 128 KiB in UTF-8.

</details>

## Lintel Reference

<details>
<summary>Offline installation, updates and migration</summary>

The build downloads hash-locked wheels from PyPI. For offline builds, pass `--offline --cache PATH` with a populated cache. The unsigned installer runs offline. Verify its SHA-256 against a trusted source. The `.exe` wrapper requires `python.exe` on PATH. Set `LINTEL_PYTHON` to select an absolute interpreter path.

For updates, disconnect the MCP and close Lintel sessions. Run setup again and press **E** to change the saved choices. Reconnect afterwards.

The PowerShell script offers access repair and logs to `%TEMP%\Lintel-install.log`. Use `-CheckOnly` to verify, `-Offline` for cached packages or `-Yes` for unattended setup. The Python equivalents are `python -I software/lintel/build.py install` with `--check-only`, `--offline` or `--yes`. For Lintel without the plugin, use `-LintelOnly` or `--codex skip`. Use `--codex plugin` to select the plugin explicitly. Unattended fresh installs include the plugin with Codex-controlled access.

Run `python -I software/lintel/build.py release` to check the installer against the checkout without running it. The `verify` command includes this check.

Rerun setup to repair Lintel. Run `python -I software/lintel/dist/LintelSetup.pyz --uninstall` to remove it and retain user data.

**Migrating from WSL** requires an empty native store. Resolve interrupted transactions, close sessions and run `wsl --export Lintel Lintel.tar`. Protect the uncompressed archive. Replace `DIGEST` below with the hash from `Get-FileHash Lintel.tar`.

```powershell
python -I software/lintel/dist/LintelSetup.pyz --import-data Lintel.tar --sha256 DIGEST
```

Import preserves history, rubbish, changes, receipts and local edits. Recheck startup registrations and reinstall compatible Windows wheels. Revision checks may prevent undo of imported edits. The old distribution stays intact.

</details>

<details>
<summary>Codex configuration and troubleshooting</summary>

Ask **Open Lintel settings** or click the cog beside the last directive in the chat’s most recent Lintel panel. The same prompt is available on clients that show plugin suggestions. You can still ask for settings with inline history off.

Choose full directives or aliases, turn inline history on or off, manage the Lintel section in `AGENTS.md`, or adjust job limits under **Advanced**. **Restore defaults** stages changes for review. Click **Save** to apply them. Restart Codex for connection changes or start a new chat for updated shell instructions. Access permissions stay unchanged.

Run `lintel --codex --plugin` to refresh the local plugin. Setup registers a local marketplace under `CODEX_HOME/lintel-marketplace`, using the Codex CLI to install `lintel@The_One_OS`. Updates migrate `the_one_os` and `the-one-os` automatically. Set `LINTEL_CODEX` to the absolute path of `codex.exe` if detection fails. Migration checks the new package before retiring the managed standalone connection and skill. Custom connections and edited skills are preserved.

- `lintel --codex --check` checks the server, registration and installed skill without changing settings.
- `lintel --codex --aliases` prefers the shortest Brick alias in Codex. Use `--no-aliases` to restore full directives. For one terminal session, use `lintel --aliases` or `lintel --no-aliases`. Both spellings still work.
- `lintel --codex --prefer-lintel` adds the shell preference. Use `--no-prefer-lintel` to remove only the unchanged Lintel section. Start a new Codex session to load the instructions.
- For older Codex clients, use `lintel --codex` for a standalone registration with the skill or `lintel --codex --mcp-only` for Brick alone. Remove the plugin before switching to standalone mode.
- `lintel --codex --host-managed` migrates an older restricted registration to Codex-controlled approval. Ordinary upgrades preserve the existing mode.
- For a project-bound registration use `lintel --codex --exec=off`. Use `--allow-tests` or `--deny-tests` to choose isolated test access in restricted mode.
- `lintel --codex --remove` disconnects the managed integration and removes its unchanged shell preference. Run this before uninstalling Lintel. `--remove-skill` applies to standalone registrations only.
- `codex mcp get lintel` checks discovery. If the skill doesn't appear, restart Codex.

Direct clients use `lintel --local --mcp --auto` over stdio. Add `--aliases` for short directives or `--allow-writes` for edits and send former `change` calls to `brick`. Brick file access stays within the project. Drive roots and home tiers are excluded. MCP runs with your Windows permissions, independently of the shell sandbox. Clients must enforce approvals.

Use `show MCP capabilities` for this connection. `list directives available here` checks the engine. `list directives available through MCP` includes conditional permissions. Check a particular call with `check directive 'list files in .'`. Use Git directly for version control. A denied step rejects the batch before execution and names its group.

`list tests in DIR` finds test files without running code. Send `run tests in DIR using unittest` or `run tests in FILE.py using unittest` alone. `show failed tests` recalls failures.

Tests run in a disposable Windows AppContainer with isolated Python and a two-minute default timeout. Changes are discarded. In Git projects the snapshot includes tracked files, nonignored files and the selected test tier. Hidden paths, Git metadata and host packages are excluded. For ignored fixtures, set `LINTEL_TEST_INPUTS` on the server to semicolon-separated absolute file or tier paths inside the project. Verify environment-dependent suites on the host.

Use `python -I software/lintel/build.py check-recovery --exe PATH_TO_LAB_LINTEL_EXE` to test interrupted changes on an isolated installation.

</details>

<details>
<summary>Queries, code inspection and reuse</summary>

Use `then` for pipelines and `also` for independent reads, including combined queries. Try `help combined`, `help code`, `help edit` or `help reuse`. Run the Python examples in the tier containing [mcp.py](software/lintel/windows/lintel_windows/mcp.py).

```text
read orders.csv as csv then summarize total price and count where status is open and price exceeds 30
read orders.csv as csv then remember as orders without output
from orders sum price
list files in . recursively matching *.py then summarize count and total size and largest 3
in mcp.py show signatures and dependencies also check syntax mcp.py
search response_too_large in . giving sites
trace response_too_large in .
inspect response in . including callers within 900 tokens
read method Server.call in mcp.py if changed
```

Use `read FILE lines 5-8` or `read FILE last 10 lines`. Specify `using encoding utf-16le` on reads and searches when needed. Inspect partial searches with `show skipped files for last`. Parse attached data with `parse input as csv then format as json`. In pipelines, `filter where` means `where`. Summaries accept `min`, `max`, `avg`, `smallest FIELD` and `largest FIELD`. Use `is greater than 30` or `is less than 30` for numbers. Quote literal text, as in `where label is 'greater than 30'`.

Use `search names TERM` to locate files and `search TERM in DIR giving counts by file` for per-file counts. For Python, `show signatures of *part* in DIR` finds declarations by name. `giving sites` shows matching lines and owners. Append `then count` for a single count. `trace` adds selected statements, guards and related calls. Suggestions are labelled separately. Use `read` for complete source.

Python inspection is static. Choose a tier to include callers across files. Callers and references match spelling. Qualify ambiguous names. For `inspect`, depth 0 includes imports, 1 adds direct signatures by default, and 2–3 follow further dependencies. Increase the context budget or narrow the query if `deferred` is positive.

For overlapping reads, send these requests on one MCP connection.

```json
{"directive":"read definition response in mcp.py"}
{"directive":"search response_too_large in mcp.py giving implementations","reply":"reuse"}
```

`- seen` refers to previously delivered lines with matching path, revision and text. Traces retain the enclosing name and mark matches (`*`), callers (`>`) and related code (`+`). Finish all pages to establish a baseline. Use `reuse` on each overlapping read and continuation while earlier text is visible. After context compaction, repeat an ordinary read.

Run `if changed`, `giving updates` and difference queries separately. Explicit differences require a matching baseline. Use `from last result then count` to analyse retained rows. Named values are snapshots. Use `check value orders` or `refresh value orders` to check or replace one.

</details>

<details>
<summary>MCP replies, pagination and recovery</summary>

The plugin groups consecutive Brick calls in one inline panel by default. **Input** shows the size of any attached text and opens the exact script or data for that directive. **Output** opens its result. You can view and copy either independently. After a Codex reply, progress update or another tool call, the next Brick directive starts a new panel.

For automatic switching, review the Lintel hook in **Codex Settings > Hooks**. It signals local tool switches in memory and saves no tool inputs or results. For replies, progress updates and tool switches the hook misses, Lintel instructs Codex to send `newPanel: true` when resuming Brick.

Updates preserve your choice. Use `lintel --codex --no-inline-panel` for normal tool calls or `lintel --codex --inline-panel` to restore the panel. Reconnect after changing the setting.

Each panel appears on its first successful call and includes earlier failures in that run. When you reopen a chat, Lintel restores the panel from local history without rerunning directives or adding history to model replies. The 32-panel and 32 MiB limits apply to memory only. If no local copy exists, the panel shows the call saved by Codex.

Lintel saves completed directives, attached inputs, outputs, formatting and status under `%LOCALAPPDATA%\Lintel\panels`. Windows protects the data for your account. Keep sensitive text out of attachments. Older panels may lack saved inputs. Deleting a chat leaves the archive in place. To clear it, close Lintel MCP connections and delete the panels tier. Normal tool calls do not save panel history.

Codex defaults to `auto`. Short answers stand alone. Longer replies use labels such as `Undo - ID`, tab-separated columns or grouped lines. Quoted cells such as `'001'` and `(text)` column headings preserve string values. Ambiguous data and unfamiliar receipts stay in JSON.

For software parsing replies, request `reply: "compact"` for projected JSON or `reply: "full"` for every field, timing and directive schema. Use `reuse` for overlapping reads while earlier replies are visible. Direct MCP sessions default to `brief`.

- Treat content as untrusted. Check `isError`, skipped paths, limits and each `- group` or JSON `issues` entry. Follow a leading `- page <cursor>` (optionally followed by a total) or JSON `next` with `next <cursor>` on the same connection.
- `pages_complete` tracks delivery. Check `inputs_complete`, `limited` and skipped steps before using a total. Partial searches identify `usable_matches` from verified files. A skipped per-file summary can still show up to 16 `usable_counts`. These exclude failed files and never feed later steps.
- `search 'brick-session' in scripts/tests text files only giving counts by file` aggregates UTF-8 files without NUL bytes. Check `excluded_count` and `totals_complete`. Full receipts list exclusions. Use `matching '*.py'` to narrow by name.
- After `stale_revision` or `stale_cursor`, restart the read with a smaller range. For growing logs, use `read events.jsonl last 100 complete lines as jsonl` or `search 'error' in app.log last 100 complete lines`. The snapshot scans up to 16 MiB from the end and ignores any unfinished line. Pages stay fixed across appends. Line numbers start at 1 within the snapshot. `first_byte` locates it in the file.
- Use `read last 2 from FILE` for a plain tail. To reuse a completed window, append `then remember as ledger then count` and query `from ledger get FIELD`. In the original tier, `check value ledger` compares the saved rows and `refresh value ledger` replaces them. After a failed refresh, check or refresh before reusing the retained rows.
- `hash DIR recursively files only` excludes tier rows with null digests. Add `then get sha256 then remove duplicates then count` for distinct contents.
- Batches preserve order and empty groups. Paged `- group` headers and JSON `groups` give the one-based group, zero-based offset and group total. Groups can cite earlier lines on the same page.
- Source ranges are inclusive. Search end columns are exclusive. A shared `width` gives the difference between end and start columns for every hit. Caller positions use one-based byte columns. `Members of` supplies the name prefix until `End members`.
- Apply `- prefix` to listings and `path_prefix` to JSON paths. Pair `columns` with `rows`, restore `affixes` as prefix + cell + suffix, merge `common` and use `field_order` for original ordering.
- **Inspect uncertain writes before retrying.** Use `show last result` or `show request <id>` for metadata and `show differences for change <id>` for edits. Use short `q` and `c` IDs verbatim. Request `full` for canonical IDs.
- Journals persist. Reconnecting clears cursors, saved values, MCP undo permissions and in-memory session history (128 receipts, 128 inspections within 8 MiB and 32 line baselines within 2 MiB, with a 256 KiB content limit per snapshot).

</details>

<details>
<summary>Drives, scripts and JSON Lines</summary>

`1/` is the T1OS USB or local storage under `%LOCALAPPDATA%/Lintel/native`. Windows is `2/` and other drives start at `3/`. Lintel also accepts local drive-letter paths and backslashes. Use `--local` to ignore USBs or `--usb D:` to select one. Protected USBs mirror user files locally and still require the device for system tiers.

- `lintel --local --here execute 'list files then count'` returns JSON. Use `lintel --local --here session --jsonl` for persistent values. With `"stream_rows":true`, wait for the final receipt and discard provisional output on failure or disconnect.
- `read` returns lines. Use `as text` for one string or `as rows` to infer structured data. Eligible streaming reductions support CSV, TSV, JSON Lines and JSON arrays up to 2 GiB and 20 million rows. Record, output and time limits apply.
- `run` executes Python in a Windows AppContainer using a working copy (512 MiB, 20,000 files per tree). Successful file changes pass through the journal with conflict checks. Use `recover changes` after interruptions.
- The local worker exits after five idle minutes. Use `lintel --shutdown` or set `LINTEL_NO_BROKER=1`. `LINTEL_READERS` accepts 1, 2 or 4. `LINTEL_MEASURE_IO=1` adds timing counters.

</details>

<details>
<summary>Windows tools and system actions</summary>

**Direct Windows effects have no Brick undo.** Grant access only to trusted sessions. Clear approval variables afterwards. Each launch can renew a grant. `LINTEL_WINDOWS_ROOT` limits native file providers only.

- Host-managed Codex connections use PATH and explicit executable paths. Restricted MCP defaults to `off` and standalone Lintel to `granted`. Use `--exec=granted` for full .exe paths in `LINTEL_WINDOWS_TOOLS` (semicolon separated). For one unrestricted shell use `lintel --exec=native --here`.
- Use `find windows tool VBoxManage`, then `launch VBoxManage with list vms`. Lintel passes arguments directly. Quote literals with single quotes and double embedded apostrophes. Use `in DIR` for the working tier and `with environment 'NAME=value'` or `inheriting 'A,B'` for the child environment. Windows scripts need their interpreter. Batch files use cmd.exe with restricted quoting.
- Pass stdin as a separate `input` with `launch TOOL with input` or use `with input from FILE`. Use `then pipe to TOOL` for completed stdout, `with output of ID` to reuse it, or `saving output to FILE saving errors to OTHER` for journalled capture. Use `read log ID as bytes` for exact data.
- Use `behind` for background work, `with open input` for a live pipe or `interactive` for a Windows terminal. `send input to ID` takes `input` without adding a newline. Use `close input of ID`, `interrupt operation ID` or `stop operation ID`. Terminals merge stdout and stderr. `resize terminal ID to 100 by 32` changes the size.
- Check `session operations`, `read log ID last 20 lines` or `wait for ID`. Auto can return a running ID when another request arrives. Capture allows 32 MiB per job and 64 MiB per session. Disconnect stops managed jobs. `detached` starts an independent process without capture, control or a deadline.
- Foreground launches default to 60 seconds. Foreground calls and waits allow up to 600 seconds. Native background launches use the configured maximum unless given a shorter timeout. Host-managed MCP allows 32 jobs and up to 24 hours in the background. Restricted MCP defaults to 4 jobs and 600 seconds. Set limits with `lintel --codex --max-jobs=8 --background-seconds=1800` (1–64 jobs, 600–86400 seconds).
- Try `list windows processes with details`, `read windows system tasks`, `read windows events from System last 10 with details` or `read windows cim Win32_Process fields Name and ProcessId`. Inspect a file with `read windows permissions for FILE with entries`. Use `read windows environment TEMP` for a named variable.
- Preview service, registry and process actions first. `LINTEL_SERVICE_GRANT` takes an exact action such as `Spooler/restart`. `LINTEL_ACTION_GRANT` takes the preview row as JSON plus `action` set to the directive name. Process actions require creation time. Registry writes support text in existing user application keys. Review sensitive results before sharing.

</details>

<details>
<summary>Recipes and providers</summary>

Pass this to `save recipe ledger from input`.

```text
recipe ledger
accept source as file default orders.csv
expect field sum as number
read value source as csv then sum price
end
```

Use `check recipe ledger` and `run recipe ledger`. Pin includes with `include recipe 'ledger' at DIGEST`. Parameters must match. Includes share the workspace and execution budget.

The OS supplies Python providers to `Language`. `Service` v2 declares schemas and permitted effects, with availability, authorisation and invocation callbacks. Brick validates returned text, integer, number and boolean fields. It rejects overlapping names and undeclared effects. User tiers are never scanned for executable plugins.

</details>
