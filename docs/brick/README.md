# Brick

**A plain-English shell for people and software on The One OS**

Implementation and VM results · 22 December 2026

Brick understands **235 directives** and keeps all 105 original directive names and 79 original aliases. Three additional aliases, `s files`, `s tiers` and `s names`, select the corresponding name searches. The full set of 56 comparison tasks passed through both the English and structured interfaces on the authenticated VirtualBox test image. The suite includes six expected refusals and two comparisons where different inputs must return a failure with the differences.

## Try it

On Windows, [install Lintel](../../software/lintel/README.md) and select **The One OS** in Windows Terminal. You can also call `lintel execute "list drives"` for JSON.

Open Brick in a writable tier and start with an unused file name. All directives are available immediately, subject to your permissions and the current session.

```text
create test.txt
write in "hello" test.txt
read test.txt
```

Given a Python file called `software.py`, the original background form works unchanged.

```text
run software.py behind
```

To wait and collect its output in one request, start the program with this form.

```text
run software.py behind then wait for it up to 30 seconds then read its log
```

Use `then` to pass a result forward. This example writes only the matching lines to a new file.

```text
search FAIL in app.log then keep text then save as fails.txt
```

Use `also` to bring back the results of several independent reads at once. This gives you the last two lines, the matching lines and the digest in order.

```text
read last 2 from app.log also search FAIL in app.log also hash app.log
```

Inspect a change without applying it.

```text
replace "port = 7001" with "port = 7002" in project matching "*.py" once per file as a preview
```

Brick checks each selected file before returning a plan. Inspect the paths, match counts and differences. Type `apply plan` followed by the returned plan ID to apply it once. A changed input invalidates the plan. A committed local edit returns a change ID for `undo change`.

For help, try `help read`, `list directives for files` or `show limits`. Press Tab for completions. A one-shot call such as `brick execute "help read"` returns one JSON document.

## Start an AI session

Launch Brick with the existing process arguments `session` and `--jsonl`. Wait for `ready` and send one JSON object per line. The optional first request retrieves the catalogue digest and available features. The second asks for the working tier. The third returns the accepted forms of `read`.

```jsonl
{"v":2,"id":"hello","op":"hello"}
{"id":"place","op":"submit","text":"tier"}
{"v":2,"id":"guide","op":"submit","text":"help read"}
```

Read through the terminal event for each ID, then check its status and completeness. The [Python client](implementation.md#python-client) handles events, uploads and paging. Give the model only the choices it needs. Keep the full receipt in the caller, and [select fields](implementation.md#choose-which-fields-to-show-the-model) for the next decision. Require a reviewed preview for changes that need approval.

## Read the implementation

| I want to… | Open |
|---|---|
| Compare all 56 commands, including their token counts | [Brick, PowerShell and Bash side by side](comparison.md) |
| Look up a directive or find an example | [Directive reference](reference.md) |
| Build an AI client, recover a change or write a recipe | [Language, protocol and operating limits](implementation.md) |
| Connect a client over existing binary pipes | [Python client](../../scripts/brick/client.py) · [Examples](implementation.md#python-client) |
| Match English suggestions to allowed reads before sending them | [Choice checker](../../scripts/brick/choices.py) · [Example](implementation.md#match-an-english-suggestion-locally) |
| Protect the intended source and destination of an AI proposal | [Reviewed transfer](implementation.md#bind-an-approved-file-transfer) · [Example code](../../scripts/brick/review.py) |
| Prevent a write in the wrong tier after failed navigation | [Dependent creation](implementation.md#require-successful-navigation-before-creating-a-file) · [Test across all three shells](assessment-results.md#file-effects-of-the-offered-commands) |
| See results, timings, failures and trade-offs | [Release report](release.md) |
| Explore all 56 tasks offline | [Interactive comparison](media/brick-shell-trials.html) · Open the HTML file from your checkout to switch tasks and see each original result. |
| Compare command counts and timing distributions | [Measurements and exact commands](measurements.md) |
| See the local model experiment | [Command selection and writing](assessment.md) |
| Check Tab completion, approval and cancellation | [Proposed change](evidence/default/proposal.png) · [Observed result](evidence/default/approval.png) · [Independent checks](evidence/default/pilot.json) |
| See the actual graphical shell | [Fresh Brick window](media/brick-default.png) · [Retired selectors rejected](media/brick-retired-selectors.png) |
| Run the verification | [Test guide](../../scripts/brick/README.md) |
| Load schemas and evaluate results programmatically | [Catalogue](catalogue.json) · [Matched tasks](evidence/default/trials.jsonl) · [Verified source hashes](evidence/default/verified.json) |
| Review code | [Core](../../source/build%20software/brickcore/) · [Shell](../../source/build%20software/brick/brick.py) · [Operations Server](../../source/build%20software/operations/operationsserver.py) |

## What changed from the field study

The original shell completed 30 tasks directly and six after a workaround. The remaining 20 exposed gaps. The revised shell completed the same 56 outcomes directly in the VM. PowerShell achieved 56 and Bash on Ubuntu WSL achieved 55 with the installed tools. These are results on a fixed workload. They do not establish a general speed or usability ranking.

Across the 56 attempts Brick used **56 submissions, 97 written stages and 2,562 characters**, including the log input. PowerShell used 113 stages and 3,656 characters. Bash used 99 and 2,221. Checking every destination before a wildcard copy took three stages in Brick, seven in PowerShell and five in Bash. Data transformations sometimes took more stages in Brick. The host shells were faster through their local pipes.

With the [local Gemma tokenizer](comparison.md#command-cost-for-an-ai), the English inputs used 674 tokens, PowerShell 1,146 and Bash 824. Explicit Brick call objects used 2,415. These counts include the log data and exclude tool descriptions, responses and model retries. In a [separate response test](comparison.md#the-cost-of-returning-five-values), the same four log lines and digest took 352 tokens with the full row metadata or 109 after selecting the required fields.

The code is in this checkout. The validation used disposable, network-disconnected guest clones with the checkout's build files overlaid on the validated base image. It did not install an update into the normal VM. All entry points use one grammar. The older language and its selector have been removed. The stock image has no authenticated repository transport for publishing or fetching.

## Original study and design

The following dated documents preserve the original observations and proposals. Use the reference and implementation guide above for current behaviour.

* [Expansion plan and phases](plan.md) · [Baseline field study](field-study.md) · [Original 56 comparisons](trials.md)
* [Original 105 directives](current.md) · [Language design](directives.md) · [Runtime design and 26 acceptance cases](runtime.md)
* [Original trials](evidence/trials.jsonl) · [Probes](evidence/probes.jsonl) · [Timings](evidence/timings.jsonl) · [Fixture definitions](evidence/fixtures.json)
