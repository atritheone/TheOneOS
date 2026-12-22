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
  ·
  <a href="LICENCE.md">MIT license</a>
</p>

**The One OS** (T1OS) is an experimental operating system built almost entirely in Python on top of a 64-bit Linux kernel.

The One OS is designed as a self-contained operating system rather than a conventional Linux distribution. It provides its own filesystem, shell, graphics stack, windowing system, system services, software, and APIs.

## Brick on Windows

[**Download Lintel for Windows x64**](https://github.com/atritheone/TheOneOS/raw/refs/heads/main/software/lintel/LintelSetup.exe) · [Installation guide](software/lintel/README.md) · [SHA-256](software/lintel/LintelSetup.exe.sha256)

With WSL 2 enabled, run `LintelSetup.exe` as your Windows user. Reopen Windows Terminal and select **The One OS**, or type `lintel` in a new console. The unsigned installer includes Brick, its runtime, the Terminal profile and Fira Code. It works without a One OS VM, VirtualBox, Ubuntu or a USB drive. Run `lintel --local --status` to check the standalone installation.

Brick opens at `1/` on a One OS USB when present, or in persistent local storage. Windows is `2/`. Other local drives start at `3/`. Use `lintel execute "list drives"` for JSON or `lintel session --jsonl` for a persistent agent session.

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

- **[brick](docs/brick/README.md)** — the plain-English command shell. Type `help read` to get started with typed pipelines, previews and recoverable changes.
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

## Local verification

The [Brick verification guide](scripts/brick/README.md) covers the included shell
checks and the comparisons with PowerShell and Bash. The general OS development
test suites and fixtures are kept outside Git. In a workspace with
the local suites installed, test, validation, and audit scripts use content-addressed
incremental execution. See
[scripts/INCREMENTAL TESTING.md](scripts/INCREMENTAL%20TESTING.md).

## Goal

The goal of The One OS is to build a complete, coherent and independent operating environment in Python while retaining the hardware support and low-level capabilities of the Linux kernel.
