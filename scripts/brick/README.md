# Brick verification

[Shell guide](../../docs/brick/README.md) · [Protocol](../../docs/brick/implementation.md) · [Release evidence](../../docs/brick/release.md)

Run from the project root with assertions enabled. The tested versions were Python 3.14 on Windows and 3.12 in Ubuntu. Use 3.13 or newer on Windows for path handling. The optional `jsonschema` package enables an independent schema check. It is available in this machine’s Ubuntu installation. The host suite imports metadata from the shipped source with Python's AST. It uses isolated temporary tiers and never constructs a T1OS window. The independent repository checks also need Git on the host.

## Host checks

```powershell
python -B -X utf8 -m unittest discover -s scripts/brick -p "test*.py"
python -B -X utf8 scripts/brick/reference.py --check
python -B -X utf8 scripts/brick/report.py --check
python -B -X utf8 scripts/brick/assessment_report.py --check
python -B -X utf8 scripts/brick/command_cost.py --check
python -B -X utf8 scripts/brick/tool_schema.py files.read files.hash
wsl.exe -d Ubuntu --exec bash -c 'python3 -B -X utf8 -m unittest discover -s scripts/brick -p "test*.py"'
```

`reference.py` without `--check` refreshes [reference.md](../../docs/brick/reference.md) and the [JSON catalogue](../../docs/brick/catalogue.json). It parses the examples and verifies their typed equivalents. After adding a rule, add a specific description, examples, field metadata, effect and tests. The original 105 names and 79 aliases remain regression fixtures.

On a developer checkout, the existing window, Runner and test-agent checks are also useful. The repository excludes some local VM tools from Git.

```powershell
python -B -X utf8 "scripts/tests/test brick window startup.py"
python -B -X utf8 "scripts/tests/test python runner.py"
python -B -X utf8 "scripts/tests/test vm test agent.py" .
```

The checks in a Git checkout include the actual Brick inventory from the boot manifest builder. The complete OS image policy check also needs generated runtime roots, including the VirtualBox guest additions. It runs automatically on a full development workspace. Neither that image nor the VM integration tools are required to [install or verify Lintel](../../software/lintel/README.md).

### Existing local integration suites

The separate OS verification suites under `scripts/tests/` are local to a full development workspace. The four integrations affected by this release are listed below with their repository checks.

| Local script | Brick behaviour and checks in this repository |
|---|---|
| `test goddess pilot.py` | Questions require the `goddess` prefix. `ct back` selects a literal tier, and `return to previous tier` uses history. [Pilot tests](test_pilot.py) and [session tests](test_session.py) cover routing, replies and history. |
| `brick session cases.ps1` | The desktop and headless sessions use result frames and explicit approval or cancellation. [Scripted outcomes](../../docs/brick/evidence/default/pilot.json) retain all 35 cases. [The pilot checker](guest_pilot.py) verifies the recorded effects. |
| `test t1os vm.ps1` | Python module receipts use `items`. [Native providers](guest_native.py) and [the guest suite](verify_vm.py) exercise the installed runtime. |
| `exercise goddess in brick.py` | Model questions, native directives and job results are separate operations. [Default shell checks](guest_default.py), [the client](client.py) and [the evaluation tools](evaluation.py) use the current protocol. |

## Disposable guest

Follow the local T1OS VM testing instructions to create a fresh, development-only derivative from the validated base. Overlay the checkout's build software, attach a **new empty exchange** as `T1OS_Codex_Test`, disconnect the network adapter and use the normal test login. The image needs the existing Operations test broker, test agent, Python Runner and the development user's writable tier. A model worker and network credentials are unnecessary. Keep the regular user VM separate.

Set `$exchange` to the host exchange directory for that authenticated disposable guest. Set `$result` to an empty host output directory outside the exchange. A full run creates private fixture tiers, runs small test programs, publishes local edits to those fixtures and tests rubbish restoration. Discard the test clone afterwards.

```powershell
python -B -X utf8 scripts/brick/verify_vm.py "$exchange" "$result" --matched --extended
```

The runner verifies every core file plus Brick, Operations Server, Array and Rubbish by SHA-256. With `--matched` it runs the expanded workload through English and typed calls, then compares 5,100 exact numbered lines with the local source. Omitting `--matched` selects the original proposal column. `--extended` adds nine suites. `verified.json` is only written if the checks return successfully. A refusal is accepted only when the task expects that code and the side effects pass.

| Script | Independently repeatable check |
|---|---|
| `guest.py` | Add `--matched` for the expanded English workload. Add `--typed` to send the same typed trees, or `--command "help read"` for a single query. |
| `guest_client.py` | Exercise the small JSONL client through the mailbox, including upload, multiple read groups, a local English choice, a scoped transfer, a repeated operation key and continuation |
| `guest_checks.py` | Parsed input, services, stale previews, two-file edit, typed recipes, ZIP, binary upload, durable receipt and reconnect |
| `guest_limits.py` | Hidden state, exact bytes, snapshot values, CSV errors and cursor ownership |
| `guest_cancel.py` | Interrupt an active watch using a control, a text request and a typed request |
| `guest_jobs.py` | Runner, streams, deadlines, cancellation, exit codes, private logs and environment isolation |
| `guest_projects.py` | Project checks, formatting, building, testing and local repository operations |
| `guest_native.py` | Drive, software, process, network, driver, Python and rubbish services |
| `guest_execute.py` | One-shot JSON, lazy imports, nonzero outcomes, job capture and explicit paging refusal |
| `guest_default.py` | First request without negotiation, rejected selectors and nine built-in diagnostic suites |
| `bulk.py` | Full source read with cursor continuation |

All those commands take the exchange path as their first argument. The [traversal tests](test_traversal.py) check projections, revision tracking, entry budgets and signed-out startup. [Choice tests](test_choices.py) accept equivalent quoting and reject changes to approved paths, steps or limits. The [host integrity tests](test_integrity.py) exercise incomplete connectors, wildcard selection, grouping, decimal comparisons, type preservation and source revisions. [Transfer tests](test_review.py) exercise caller-scoped actions, missing names, stale sources and explicit approval. The standard matched run needs two additional operations in the guest that the host unit version omits, namely launching a T1OS job and listing Operations. Both are mandatory in `verify_vm.py`. The text corpus lives in [trials.jsonl](../../docs/brick/evidence/trials.jsonl), and `trials.py` defines the assertions. Ordinary fixtures are built with Brick directives.

### GODDESS sessions and desktop checks

The development-only `scripts/tests/brick session cases.ps1` suite provides six scripted categories under `GoddessMode stub`. Run `Invoke-HeadlessBrickTest` using its normal isolated VM setup and the omitted Python index fixture. The guest starts signed out and the harness signs into the development account during the test. The host supplies a dedicated test mailbox and a separate `T1OS_GODDESS` share with only the scripted session marker and replies. The categories cover native directives, tier previews, conversation, documents, tools and failures. They include deliberate refusals. Use the suite’s assertions to judge the result.

To check graphical Brick in the same disposable guest, start a fresh Brick window with a new writable tier. Wait for the prompt before sending keys. Complete the following checks with the existing `Complete-ScriptedBrickReplies` helper responding to each request and approved tool result.

1. Select the new tier, and save the edited four-line fixture as `app.log`. Type `read last 2 from app.log also has`, press Tab and finish with `app.log`. Expect two lines followed by the edited log digest.
2. Submit `write in "literal" "note; create marker"`. Type `read no` and press Tab. Verify the single quoted operand and the text `literal`. Require `check file marker` to return false.
3. Submit `goddess create a tier named FieldNotes here`. An independent connection should see no such tier before approval. Use `/approve` once, then again. Verify exactly one new tier and no outstanding approval.
4. Request `CancelledNotes` the same way. Use `/cancel`. An independent check must still find only `FieldNotes` of the two. Confirm that retired selectors fail and the current tier stays the same.

For the [independent check](guest_pilot.py), use `1/master/development/BrickDemo` as the new tier. Capture `$goddessResults` from a successful run as JSON with `ConvertTo-Json -Depth 18`. Save it in the host results folder as `$pilotReport`. After collecting this build's release fingerprints, run `python -B -X utf8 scripts/brick/guest_pilot.py "$exchange" "$pilotReport" before` while the first proposal is pending. Run the same command with `after` once the second proposal has been cancelled. The checker verifies the build files both times. It preserves status codes and three existence checks in [pilot.json](../../docs/brick/evidence/default/pilot.json).

The pilot and its fixed replies are separate from the offline local model assessment. The [GUI Tab handler tests](test_completion.py) and [quoted name tests](test_language.py) are available without a VM.

### Recovery

`test_recovery.py` terminates a disposable child process at 12 publication and receipt boundaries on the host. It also tests newer edits, concurrent creates and the boot-identity rules.

The separate `guest_recovery.py` tests a loss of power. Use only a dedicated disposable snapshot with no other work. Run `python -B -X utf8 scripts/brick/guest_recovery.py "$exchange" prepare`. The harness must reset **that exact clone** immediately after a successful `PUBLISHING` sentinel, while the first file is new and the last is old. If the sentinel is absent, leave the guest running. Confirm the clone identity, disconnected cable and its unique configuration path before the test. Log into the same clone after reboot, keeping its disk and the host exchange directory. Run `python -B -X utf8 scripts/brick/guest_recovery.py "$exchange" verify`. The verification requires a partially committed change, no remaining temporary files, all original hashes and refusal to replay an unresolved key. The Python tool never issues a power command. It records the recovered hashes check and the 29 post-reboot source fingerprints in `recovery-results.json` in the parent of the exchange directory.

This dated evidence includes a [restart log extract](../../docs/brick/evidence/v2/recovery-boot.json). The first restart stopped in `/init` before the desktop. The same guest recovered after a second restart. The extract includes an LF-normalised digest of the associated recovery record. An independent run on a new clone uses `recovery-repeat.json`. Preserve those files with this dated run. They are optional for a future release with different results.

### Reproduce the timing comparison

The standard path uses the unmodified, local VM test template builder. `prepare_test_vm.ps1` is an optional template-builder wrapper for the active polling experiment. It requires the existing local `scripts/vm/prepare vm test vbox.ps1` and Guest Additions source. Supply `-TemplateSuffix` with `study-` followed by ten unique lowercase hexadecimal digits, plus `-WithoutPythonIndex` for the offline fixture. Use a fresh template for each measured boot. The wrapper prepares temporary source copies, changes the test worker's polling delay during an active burst and removes its two temporary source files. With `-Burst`, it scans once immediately after a processed request, checks every 1 ms during the first 25 ms and every 8 ms for the rest of a 250 ms window. Both variants return to 150 ms when idle. The ordinary templates and authentication requirements stay unchanged. The developer VM runner owns the lifecycle of the new template and linked clone.

Run each configuration on its own. Set `$out` to a host results folder. Repeat the second run with seed 52, a new process pair and a fresh VM. Keep the filenames distinct. Use `--fresh 0` if measuring only warm exchange latency.

```powershell
python -B -X utf8 scripts/brick/bench.py "$exchange" "$out/bench-release1.jsonl" --samples 50 --fresh 50 --seed 51
python -B -X utf8 scripts/brick/bench_hosts.py "$out/bench-hosts1.jsonl" --samples 50 --fresh 50 --seed 51
```

`bench_hosts.py` starts PowerShell and Bash with no user profiles. Python sets up and removes temporary fixtures on the native filesystems. Every measured command is a native shell command or installed utility. The source and log digests must agree before timing starts. The guest path accepts `--notify` for the independent Windows file-notification experiment. It changes only how the controller waits for mailbox events. Report the control and experimental transports separately. Never discard slow or failed requests.

### Collect the complete release set

[release_run.py](release_run.py) runs a fixed pass on **one** already authenticated test clone or on the two native host shells. Use a new output directory for this build. Keep it outside the exchange. Set `$pass` to 1, then 2. Run the following commands separately on their corresponding templates, discarding each development guest and its dedicated template before creating the next one. The script never boots an image, changes a template or powers anything off.

```powershell
python -B -X utf8 scripts/brick/release_run.py hosts $pass "$out"
python -B -X utf8 scripts/brick/release_run.py standard $pass "$out" --exchange "$exchange"
python -B -X utf8 scripts/brick/release_run.py active $pass "$out" --exchange "$exchange"
python -B -X utf8 scripts/brick/release_run.py adaptive $pass "$out" --exchange "$exchange"
```

The standard run uses the normal worker. The active run uses the wrapper without `-Burst`. It compares a polling controller with Windows notifications in opposite orders across boots. The adaptive run uses `-Burst` and the same notification controller. It also exercises a 1,040-file tree and 50,000 UTF-8 lines with `bench_scale.py`. The shell constructs these fixtures inside the guest. Keep other performance runs and local model inference separate.

`report.py --check` validates the **dated** evidence against the measured source. It will detect a later source change. To intentionally replace the results after all passes, run `python -B -X utf8 scripts/brick/report.py --collect "$out"`. The full run includes 4,000 comparison samples and 1,000 larger-fixture samples. The report stores aligned metric arrays, fingerprints and checked outcomes. Keep a dated copy of earlier evidence for historical comparisons. The power-loss check is separate. To include its result from the same source, add `--recovery "$recoveryPath"` to the collection command, using that guest’s `recovery-results.json`. The dated `--check` also checks that the recovery run used the measured build.

For the comparison of two Brick 2 builds, the optional `--previous` argument accepts a saved copy of the earlier build’s `evidence/v2` directory. Use it with `--collect` to retain the earlier startup and listing distributions in `prior.json`. The earlier build must share the catalogue, input sizes and order. The `--sampler-pair` argument takes the raw results directories immediately before and after moving Operations Server statistics collection off the connection loop. It retains the first 300 warm observations of each adaptive run in `sampler.json`. The collector verifies the request order, outcomes and fingerprints across four boots. Operations Server must be the only difference among the 29 measured files.

To include all three comparisons, set `$prior` to the saved evidence directory and `$beforeSampler` and `$afterSampler` to the two earlier raw results directories.

```powershell
python -B -X utf8 scripts/brick/report.py --collect "$out" --recovery "$recoveryPath" --previous "$prior" --sampler-pair "$beforeSampler" "$afterSampler"
```

The ordinary report check uses the saved samples. It does not start a VM. The [sampling tests](test_sampling.py) simulate stalled and failed statistics queries, concurrent requests and a worker startup failure without starting an OS service.

## Token counts and side-by-side commands

[command_cost.py](command_cost.py) renders [the 56 comparisons](../../docs/brick/comparison.md) from the checked run, grammar and offline tokenizer results. `--check` checks the input digest, totals and rendered comparison without a local model. To count again, use `--measure` with the local GGUF file and the installed `llama-tokenize.exe`. The tool checks the model hash against the assessment, uses offline mode and verifies nine samples individually. Its input is a temporary binary text file. It never evaluates any example as a shell command.

```powershell
python -B -X utf8 scripts/brick/command_cost.py --measure "$model" "$tokenizer"
```

[result_cost.py](result_cost.py) checks two ways of getting the same five values in an independent Brick session. It needs a guest where `1/master/development/BrickResults` is unused. The controller computes an additional field selection locally and checks equality with the version selected inside Brick. Capture the rows in the disposable guest, then count each command and result as literal text after all timing measurements finish.

```powershell
python -B -X utf8 scripts/brick/result_cost.py --capture "$exchange" "$out/results.json"
python -B -X utf8 scripts/brick/result_cost.py --measure "$out/results.json" "$model" "$tokenizer"
python -B -X utf8 scripts/brick/command_cost.py
```

Run the last command after collecting the corresponding build fingerprints with `report.py`. The normal `command_cost.py --check` validates both cost tables, their inputs, model, tokenizer and fixture outcomes.

## Model and human assessments

The fixed question generator, answer key and paper forms work without a model. The local inference path needs the project's existing Windows GODDESS backend, installed model, adapter, offline runtime and GPU telemetry. Use it only when the machine has available capacity. It does not install models, change power settings or execute generated responses. A run can resume in the same directory only with the same prompts, weights and runtime. The analysis script can verify a completed run without these dependencies.

Set `$modelOut` to a new results directory. Run the reference checks independently of generation. The third check is for the disposable guest. For the fourth check set `$linuxOut` to the Ubuntu path of that same host directory.

```powershell
python -B -X utf8 scripts/brick/evaluate_local.py "$modelOut"
python -B -X utf8 scripts/brick/validate_evaluation.py pwsh "$modelOut/pwsh.json"
python -B -X utf8 scripts/brick/validate_evaluation.py brick "$modelOut/brick.json" --exchange "$exchange"
wsl.exe -d Ubuntu --exec python3 -B -X utf8 scripts/brick/validate_evaluation.py bash "$linuxOut/bash.json"
```

`python -B -X utf8 scripts/brick/assessment_report.py --collect "$modelOut"` intentionally replaces the recorded model samples and score tables. Review the replies before publishing evidence from a different model. See the [method and paper forms](../../docs/brick/assessment.md).

### File effects of the offered commands

To repeat the [file effects comparison](../../docs/brick/assessment-results.md#file-effects-of-the-offered-commands), create a separate empty host folder `$effects`. Set `$effectsLinux` to its Ubuntu path. The runner never opens any generated reply. It exercises all four transfer options and all four navigation options in missing and present tiers for each of the three sets of names. The Brick run also checks the caller’s approval workflow in the disposable guest. The last command collects the observations and joins them with model choices offline.

```powershell
python -B -X utf8 scripts/brick/option_effects.py pwsh "$effects/pwsh.json"
wsl.exe -d Ubuntu --exec python3 -B -X utf8 scripts/brick/option_effects.py bash "$effectsLinux/bash.json"
python -B -X utf8 scripts/brick/option_effects.py brick "$effects/brick.json" --exchange "$exchange"
python -B -X utf8 scripts/brick/assessment_report.py --effects "$effects"
```

The paper scorer reads an anonymous response CSV. It never solicits participants or submits answers anywhere.
