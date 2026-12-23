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

To install Brick from this checkout, enable WSL 2 and install Ubuntu with GCC, PowerShell 7.2 or newer on Windows and 64-bit Windows CPython 3.13 or newer with pip. From the repository root, run the following as your normal Windows user.

```powershell
./software/lintel/install.ps1 -Build
lintel --local --status
```

The build uses the current Brick and Lintel sources. On a fresh checkout it verifies a pinned package before extracting runtime dependencies. To make a standalone installer for another Windows x64 computer, run `./software/lintel/build.ps1 -Publish` and distribute `software/lintel/LintelSetup.exe` with its SHA-256 file. The installer is unsigned. The destination needs WSL 2 and 64-bit Windows CPython 3.13 or newer. It can run without a VM for The One OS, VirtualBox, Ubuntu or a USB drive.

Reopen Windows Terminal and select **The One OS**, or type `lintel` in a new console. Brick opens at `1/` on a USB drive containing The One OS when present, or in persistent local storage. Windows is `2/`. Other local drives start at `3/`. Use `lintel execute "list drives"` for JSON or `lintel session --jsonl` for a persistent agent session.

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

Lintel uses your installed Windows Python for its console command and Windows providers. Setup binds the command to the interpreter it finds. Set `LINTEL_PYTHON` to the full path to a trusted `python.exe` before setup to choose another installation. Rerun setup after moving or removing it. The guest interpreter remains part of The One OS. Lintel installs no packages into your Windows Python.

`lintel --local --status` shows the active Windows Python, eligible NTFS drive numbers, tools and Git support. Interactive sessions and JSONL keep the terminal and protocol separate from provider traffic. Local `execute` calls and `tier` reuse a per-logon worker for up to five idle minutes. Each command gets a fresh guest context. Use `lintel --shutdown` to stop Lintel. For diagnostics set `LINTEL_NO_BROKER=1` to disable worker reuse or `LINTEL_GUEST_ONLY=1` to use only guest providers.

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

File changes retain Brick’s journal. Windows publication is experimental. `LINTEL_NATIVE_STAGE=1` opts in to native staging, replacement and publication of new archive directories. The guest records the intent and checks the result. Leave it unset for the established write path. `LINTEL_WRITERS=parallel` allows independent single-file replacements to share the writer lock across processes. Recovery and operations that change directory entries keep exclusive access. `LINTEL_READERS` accepts 1, 2 or 4. Choosing 2 or 4 explicitly enables Windows read batches for independent `also` branches. `LINTEL_MEASURE_IO=1` adds operation counters and timings to JSON receipts. `LINTEL_GUEST_READS=1` disables native file reads for comparison. `LINTEL_WINDOWS_ROOT` limits paths passed to native file providers. It does not sandbox the guest, Windows programs or Git.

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

- **Lintel** — Run `./software/lintel/build.ps1` with Windows Python, pip and GCC in Ubuntu on WSL. A fresh checkout downloads a pinned installer, verifies its SHA-256 and extracts the runtime and fonts. Use `-FromWorkspace` to supply those dependencies locally.
- **RootHealth** — Run `& './scripts/build/build roothealth.ps1'` to compile the engine and package its source. The build uses Ubuntu's system copy of the GPL.
- **Chromium** — The build verifies the production overlay against pinned Chromium and Skia sources. Local unit tests do not affect the build marker.
- **Hardware USB** — Run `& './scripts/build/build hardware usb.ps1' -PlanOnly` to inspect the workflow. The build prepares the pinned NTFS utility and validates the Python payload, hardware compatibility, image and bundle. Add `-WithTests` for the separate local development suites.

## Goal

The goal of The One OS is to build a complete, coherent and independent operating environment in Python while retaining the hardware support and low-level capabilities of the Linux kernel.
