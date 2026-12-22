# Lintel

Lintel runs Brick, the shell of The One OS, in its own WSL 2 distribution. The Windows Terminal profile is **The One OS**. The command is `lintel`. The directives, parser, help, JSON protocol and file transactions come from Brick itself.

## Install

1. On **x64 Windows**, install [Windows Terminal](https://learn.microsoft.com/windows/terminal/install) if needed. Check `wsl --status` in PowerShell. If WSL 2 is missing, run `wsl --install --no-distribution` in an administrator PowerShell window, restart Windows when prompted, then run `wsl --update`. See [Microsoft’s WSL commands](https://learn.microsoft.com/windows/wsl/basic-commands).
2. [Download LintelSetup.exe](https://github.com/atritheone/TheOneOS/raw/refs/heads/main/software/lintel/LintelSetup.exe) from this repository. With a local checkout, open `software\lintel\LintelSetup.exe` directly. Run it as the Windows user who will use Brick.
3. Reopen Windows Terminal. Select **The One OS** from the new tab menu. Try `list drives` and `help`. In a new PowerShell or Command Prompt window, `lintel --local --status` should report Brick and a local drive at `1/`.

The installer includes the One OS userland, Python, Fira Code, Brick and a Python client. It works offline once WSL 2 is available. No One OS VM, VirtualBox, Ubuntu distribution, USB, compiler, source tree or system Python installation is needed. Windows Terminal is optional for command-line clients. On a PC with no other WSL distributions, Lintel may become the default distribution for `wsl`. Start Brick with `lintel` or the Windows Terminal profile.

The build is unsigned. Compare the SHA-256 of your download to [the recorded checksum](https://github.com/atritheone/TheOneOS/blob/main/software/lintel/LintelSetup.exe.sha256) from the same revision before running it. The following commands work from the repository root in PowerShell.

```powershell
Set-Location software\lintel
$expected = (Get-Content .\LintelSetup.exe.sha256 -Raw).Split(' ')[0]
if ((Get-FileHash .\LintelSetup.exe -Algorithm SHA256).Hash -ne $expected) { throw 'Checksum mismatch' }
.\LintelSetup.exe --check
if ($LASTEXITCODE -ne 0) { throw 'Package verification failed' }
.\LintelSetup.exe --quiet
```

`--check` verifies the embedded package without installing it. `--quiet` installs without the final pause. Where PowerShell scripts are enabled, `.\install.ps1` checks the hash and installs. The optional `.\tests\verify.ps1` checks the installed launcher and profile against this release. If Windows blocks scripts, use the EXE directly and run `lintel --local --status`. No policy changes are required.

The installer registers a per-user WSL 2 distribution named `Lintel`, publishes a Windows Terminal fragment and makes `lintel.exe` available on your user PATH. It leaves your existing Terminal profile defaults alone.

## First commands

```text
list drives
tier
change tier 1/master/development
create notes.txt
write in "Hello from Brick" notes.txt
read notes.txt
help run
run software.py behind
```

The fixed header shows the current tier, even when you scroll back to output from another drive. Try `ct 2/` to switch to Windows, then `ot` to list its contents. Use `return to previous tier` to go back.

`open tier` (`ot`) and `expose tier` (`et`) display names only, alphabetized within two groups, tiers first and files second. `et` also shows hidden entries. `reveal` toggles hidden entries for `ot`. The JSON commands keep full paths, kinds and sizes.

Use `ots` for an indented tree or `ets` to include hidden entries. Both list tiers before files. Try `ots up to 1 level` or `ets source up to 2 levels`. The display stops at 2,000 entries. JSON callers can page through the full listing.

`copy my notes.txt` duplicates an existing file as `my notes - copy.txt`, then `my notes - copy 2.txt`. To name the destination explicitly, use `copy my notes.txt to archive/notes.txt`. Use `s files *.py in .` to search filenames and `check syntax .` to check Python files recursively. Both recognise mixed-case Python extensions and include hidden sources when `reveal` is active.

After `run software.py behind`, use `follow log %1` to watch new output from the first job in the session. You can also supply its name, PID or job ID. Ctrl+S stops following and leaves the program running. Use `read log %1` for earlier output. A duration such as `for 20 seconds` is optional. The standard ten-minute request limit applies.

Use the mouse wheel or Page Up and Page Down to scroll. Ctrl+Home jumps to the oldest output and Ctrl+End returns to the prompt. Typing also returns to the prompt and keeps any unfinished directive. Hold Shift while dragging to select text in Windows Terminal. Ctrl+L clears the screen and its scrollback.

The interactive shell keeps up to 10,000 rows of output in memory. Closing the shell returns to the previous terminal screen. Piped commands and JSON sessions use ordinary streams.

Tab completes directives and filenames. The up and down arrows recall commands. Right accepts the grey suggestion. Ctrl+C interrupts and Ctrl+D at an empty prompt closes the shell. A leading space leaves a directive out of interactive history.

## Drives

- **1/** uses a detected T1OS drive with the One OS hardware root marker. Without one it uses persistent local One OS storage. Local storage and each USB keep separate histories and change journals.
- **2/** is the drive containing Windows. For example, `2/Users` maps to `C:\Users` when Windows runs on C.
- **3/** and above are other available local drive letters in alphabetical order. The USB has only one number.
- If the USB is read-only for this Windows user, `list drives` shows **local edits**. Lintel mounts the USB as the base and saves changes in this distribution on this PC. These edits survive restarts and reappear with the same volume. They do not travel with the USB.
- Writes to ordinary Windows drives and writable USBs affect real files with your Windows access rights. Brick protects the system tiers on 1/. Test destructive work in a disposable folder.
- Drive numbers are fixed for a session. Close programs and use `lintel --shutdown` before unplugging media. Start Lintel again to refresh the map.

## Run from Windows

```powershell
lintel --status
lintel list drives
lintel --local --cd 1/ tier
lintel --usb D: --cd 1/ tier
lintel --here "open tier"
lintel -e "run test.py"
lintel execute "list drives" | ConvertFrom-Json
lintel session --jsonl
```

Put `--local` or `--usb [D:]` first. The default searches automatically. If multiple One OS drives are present, choose one. Plain commands start in the Windows caller's directory. The Terminal profile, interactive shell, JSON commands and sessions start at 1/. Override with `--here` or `--cd` and a numbered tier or absolute Windows directory. Quote a multi-step directive as a single argument. Program arguments are passed without evaluation by another shell.

Use `lintel --local` to work independently of attached One OS media. `lintel --shutdown` stops all sessions and programs in this Lintel distribution only.

## For agents

`lintel execute "list drives"` returns one JSON result. Check `passed`, `status` and `code` before using `items`. Keep a `lintel session --jsonl` process open for related calls, typed requests, pagination and cancellation. It retains the current tier and avoids a process launch per directive.

`compare` exits with 0 for identical inputs and 1 for differences. For unequal inputs the JSON result has `status` set to `failed` and `code` set to `different`. Inspect the difference rows before calling `checked`. A standalone `follow log` request in a JSONL session streams its first page as data arrives. A one-shot `lintel execute` returns its collected rows at the end.

```python
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(os.environ["LOCALAPPDATA"]) / "Programs/Lintel"))
from client import BrickClient, checked

with subprocess.Popen(
    ["lintel", "--local", "session", "--jsonl"], stdin=subprocess.PIPE, stdout=subprocess.PIPE
) as process:
    with BrickClient(process.stdout, process.stdin) as brick:
        print(checked(brick.submit("list drives"))["items"])
        print(checked(brick.call({"id": "files.tier", "args": {}}))["items"])
    if process.wait(timeout=10):
        raise RuntimeError("Brick session failed")
```

The [Brick guide](https://github.com/atritheone/TheOneOS/blob/main/docs/brick/README.md) covers the language and [client protocol](https://github.com/atritheone/TheOneOS/blob/main/docs/brick/implementation.md). All 235 directives have help. Run `lintel --status` to see which are available in this environment. Services that need the native desktop, hardware or an unconfigured provider can be unavailable. Check `list directives available here` before planning a task. A program you run can change files on mounted drives. Use your usual precautions with untrusted code.

## Updating and troubleshooting

- Finish running jobs and rerun the installer to update the existing Lintel distribution. Your local files, Python packages and USB edits are separate from the bundled system files. Back up important files before updates.
- If `lintel` is missing from an old console, reopen Terminal and try `& "$env:LOCALAPPDATA\Programs\Lintel\bin\lintel.exe" --local --status`. The profile is in `%LOCALAPPDATA%\Microsoft\Windows Terminal\Fragments\Lintel\lintel.json`.
- For WSL startup failures, check `wsl --status` and `wsl --list --verbose`. The `Lintel` distribution must use WSL 2. On a new PC make sure virtualization is enabled. Setup refuses to replace an unrelated distribution or edited profile with the same name. Keep any existing data and resolve the name conflict before trying again.
- `LintelSetup.exe --extract new-folder` unpacks a verified copy for inspection without installing it. [Distribution notices](NOTICES.md) list the runtime components.

## Building from a checkout

Only contributors rebuilding the installer need these tools. Use PowerShell 7.2 or newer, Python 3.13+ on PATH, Visual Studio with x64 C++ build tools and a Windows SDK, the Windows .NET Framework 4.x compiler, and an x86-64 WSL build distribution with GCC and static libc development files. The default build distribution is Ubuntu. Change it with `-BuildDistro`.

From the repository root run the following in PowerShell.

```powershell
python -I -B -X utf8 software/lintel/release.py --inspect
pwsh -File software/lintel/build.ps1
python -I -B -X utf8 software/lintel/tests/test_live.py
```

The first command checks the source manifest, installer hash, included client, profile, notices and logo. It unpacks the installer into temporary storage and reconstructs the tar from the checkout for a byte-for-byte comparison. Without `--inspect`, the check only reads files and also works on Linux. The last command uses the installed launcher and disposable test files. Set `LINTEL_TEST_EXE` to test a separate launcher.

To test the interactive prompt on Windows, install `pywinpty` and `pyte` in a development environment and run `python -B -X utf8 software/lintel/tests/test_terminal.py`. These optional tests use a Windows pseudoterminal to check navigation, scrolling and resizing.

`build.ps1` builds under `environment/software/lintel/Lintel`. In a Git-only checkout the script verifies and extracts the bundled installer for its pinned binary dependencies. All Brick, Lintel and Python manager sources come from the checkout. The repository excludes generated One OS runtime directories. A full OS development workspace can instead supply the same pinned inputs with `-FromWorkspace`.

Use `pwsh -File software/lintel/build.ps1 -Publish` to refresh the downloadable EXE, SHA-256 file and [source manifest](https://github.com/atritheone/TheOneOS/blob/main/software/lintel/LintelSetup.json) together after verification. This writes local files only. Review and commit all three with the source changes. For a local development install use `pwsh -File software/lintel/install.ps1 -Build`.
