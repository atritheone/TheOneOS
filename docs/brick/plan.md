# Brick · a shell for people and AI

> **Historical design · 22 December 2026.** See the [implemented shell](README.md), [current reference](reference.md) and [new VM results](release.md). Source line numbers below refer to the original checkout.

**Expansion plan · 22 December 2026**

Based on a source audit and 56 matched tasks in The One OS on VirtualBox, PowerShell on Windows and Bash on Ubuntu WSL.

**Keep the short English directives. Make the result of one directive usable by the next.** Brick already has 105 named actions. The next release should make them predictable enough for an agent to work without guessing what happened, retyping output or reading a screen as a database.

Keep the wording of these two directives and repair headless background execution.

```text
create test.txt
run software.py behind
```

The original brief proposed these examples.

```text
search "timeout" in logs with 2 lines around
search "timeout" in logs then count by file then sort by count descending
search FAIL in app.log then keep text then save as fails.txt
change tier project then run tests.py behind
replace "port = 7001" with "port = 7002" in project matching "*.py" once per file as a preview
```

**These five examples require Brick 2.** Do not issue them to version 1. Today's Brick can treat a new modifier as part of a filename.

| Read | Purpose |
|---|---|
| [Field study](field-study.md) | How Brick works, measured response times, defects, a real source-reading task and a two-file edit |
| [All 56 comparisons](trials.md) | Exact commands in each shell, stage counts, outcomes and suggested English forms |
| [Current directive reference](current.md) | Every registered name, usage, alias, headless restriction and linked handler |
| [Proposed language and directive families](directives.md) | Grammar, worked examples, composition and future integrations |
| [Implementation contracts](runtime.md) | Module boundaries, structured events, transactions, authority and profiling |
| [Machine-readable trials](evidence/trials.jsonl) · [probes](evidence/probes.jsonl) · [timings](evidence/timings.jsonl) | Inputs, result excerpts, assertions to reproduce and samples to compare future builds against |

## The decision

In headless mode Brick completed **30 tasks directly and six with workarounds**. The other **20** exposed gaps. PowerShell achieved all 56 and Bash achieved 55 with the installed tools. The comparison covers this chosen workload. The guest reported 0.32a while the checkout version file read 0.33. Brick, Search and Operations Server on the guest had the same SHA-256 digests as the workspace files.

On the 30 direct tasks Brick used **53 written stages**, against PowerShell's 61 and Bash's 56. Its 1,302 input characters were close to Bash's 1,273 and shorter than PowerShell's 2,018. A single directive can show a numbered range, refuse an ambiguous edit or preflight a wildcard copy. Keep those behaviours.

The limit was what an agent could **reliably do next**.

* `create` with no filename returned success. A failed `change tier` followed by a semicolon did not stop the next write. `read "log"` selected a different directive. Fix these before adding more overlapping phrases.
* Only one of 97 per-directive results in the matched trials carried nonempty data or items. The wildcard copy already gives a useful example. Most answers had to be recovered from text.
* A request for 5,100 source lines lost the beginning in one-shot mode and both ends in the session. A verified workaround took 51 requests and 7.72 seconds. Agents need exact ranges and explicit continuations.
* A warm tail, search and digest in one request took 135 ms median through the VM bridge, versus 2.3 ms and 3.7 ms through the PowerShell and Bash pipes. The bridge has a polling delay. Measure direct guest execution separately before claiming an engine speed difference.
* `run software.py behind` failed in the authenticated test appliance. The broker's reason was hidden. Session `wait for` is blocked and the one-shot implementation raised a name error. Graphical execution was outside this study.

### What to borrow

| From | Adopt | Brick expression |
|---|---|---|
| PowerShell | Records with named fields, discoverable parameters, projection, grouping and an actual preview of supported changes | `list files in work recursively then sort by size descending then take 2` |
| Bash and its tools | Cheap chaining, bounded streams, byte I/O, conditionals, job control and independent program composition | `run tests.py behind then wait for it up to 30 seconds then read its log` |
| The One OS | Tiers, explicit drives, recoverable deletion, scoped services, Runner, managed Python and preflighted batch operations | `delete old.log then restore last deletion` |

The proposed advantage is a **single readable operation with enforceable conditions and a verifiable receipt**. For example, an agent can select ten files, require exactly one replacement per file, review paths and differences, commit only against those versions, verify syntax and recover after failure. That combines work which currently takes custom logic, extra checks and several round trips.

## Delivery order

The phases follow technical dependencies. The table assigns each affected trial to a first delivery milestone. Direct successes stay in the regression set. Phase 0 fixes legacy behaviour where safe and builds adapters for the new contract. New syntax activates only after phase 1 negotiation.

| Phase | Deliver | Trials and exit check |
|---|---|---|
| **0 · Trust existing results** | Fix argument failures, recursive syntax checks, one-shot wait, launch error propagation, comparison outcomes and silent clipping. Distinguish data from display. | T11, 30, 48, 49. A bad nested file is located, all five missing-argument cases fail, a difference is distinguishable from faulty input, and no result can claim completeness after loss. |
| **1 · One language** | Shared parser and registry for GUI, CLI, JSONL and approved calls. Explicit route, strict quoting, `then`, targeted help and versioned typed events. | T09, 24, 32, 39, 52, 53. A missing tier leaves no marker. Quoted operands round-trip. A chain cannot switch to prose because its destination does not exist yet. |
| **2 · Work with files at scale** | Exact pages, byte and line windows, input blocks, parents, idempotent creation, file checks, explicit patterns, context and hash results. | T02, 04, 07, 17, 18, 33, 40, 41, 50, 54, 55. One logical read streams all 5,100 lines or supplies a valid cursor. Repeated create preserves contents. |
| **3 · Compose data** | Typed consumers, pipeline limits, scalar and session values, record projection, sorting, grouping, CSV, JSON, saving and per-item reads. | T20, 21, 22, 26, 27, 28, 44, 47, 56. Return 66, a ranked file list and an exact two-line output file without agent-side parsing or retyping. |
| **4 · Make changes reviewable** | Previews, operation keys, scoped approval, revision checks, durable change sets, undo, patches and rubbish IDs. | T25, 34 and the two-file experiment. A duplicate in the second file leaves both unchanged. A stale approval cannot apply. |
| **5 · Finish the job lifecycle** | Authenticated headless launch, input/output capture, stable operation IDs, deadlines, stop, wait, logs and constrained environment values. Start broker investigation in phase 0. | T31, 38. Run the exact behind example, collect 4729 and a true exit status, time out and cancel without leaking children or data between sessions. |
| **6 · Integrate tools** | Typed project, archive and repository providers, then network, services, approved remote operations and reusable recipes. | T35, 36 and new provider tests. Round-trip a local archive and stage one file locally. Missing providers report unavailability. No external effects are needed for acceptance. |

Twenty other trials protect features already working well. The [26 acceptance tests](runtime.md#8-acceptance-tests-for-all-26-shortfalls) describe how to close every gap and workaround. Some planned forms depend on earlier mechanisms such as `then`. Each phase requires tests of the resulting data and side effects.

## First changes to make

1. **Add failing tests before changing behaviour.** Freeze the [105-directive inventory](current.md), add negative controls from the [probes](evidence/probes.jsonl), and replay T30, T32, T49, T52 and T53 in a disposable clone. Keep existing parsing, files, rubbish, search, operations, development, dogfood, integrated and directive diagnostics. They passed the baseline, including all 29 checks in `test directives`.
2. **Repair narrow defects.** Move `return found` back into [syntaxpaths](../../source/build%20software/brick/brick.py#L20128). Remove the stray log-follow block in [waitfor](../../source/build%20software/brick/brick.py#L18252). Return explicit invalid-argument results in the handlers. Preserve the real broker category at [opsrun](../../source/build%20software/brick/brick.py#L6428). Test denial separately from an unavailable service. Never relax the launcher policy to pass a test.
3. **Separate records from rendering.** Start with `read`, `search`, `show details`, `compare`, `replace`, `create` and `copy`. Add a per-step sink and result builder. Keep the existing GUI renderer and v1 serializer as adapters. Test an output line that looks like an error, a true error with no display text, a 9,015-byte read and the 5,100-line sample.
4. **Ship one useful end-to-end example.** Implement `search FAIL in app.log then keep text then save as fails.txt` through the new parser, typed search stream and safe writer. In the fixture the result must be exactly 26 bytes with LF endings. If the source becomes unreadable or the destination changes, leave the prior file intact. This tests the architecture before expanding the catalogue.
5. **Measure each boundary.** Add parse, bind, service, first-item and final-result timings and benchmark a direct guest session separate from the current bridge. Prioritise whichever cost the trace identifies. Re-run all matched tasks at each release.

## How to know Brick is better

These were the original acceptance targets.

| Dimension | Gate for claiming an improvement |
|---|---|
| Correctness | All 56 matched tasks direct on a fully provisioned system, including negative controls. No false successes, silent clipping, unintended writes, duplicate commits or leaked operations. Every existing directive and alias has positive, invalid-input and capability tests. |
| Human readability | In a blinded study, ask people to predict effects, targets and failure behaviour before running a command. Aim for at least 90% correct on first reading and no lower accuracy than the best comparator. Include novice and experienced groups. |
| AI use | Hold tools, permissions, fixtures, model and context budget constant. Randomise shell order. Include unfamiliar tasks and malformed inputs. Measure first-attempt correctness, repairs, approvals, output bytes, model tokens, time and unrequested effects over repeated independent trials. Require better verified completion or equal completion with lower cost than both baselines. |
| Speed | Initial objectives for the direct guest path are p95 below 10 ms for a warm small read, below 50 ms to the first page of the measured source search and below 250 ms for a fresh location query. Target p95 below 50 ms for a small end-to-end warm request on a revised test bridge. Revisit after direct instrumentation. Beat each matched baseline on measured workloads before claiming the fastest shell. |
| Recovery | Kill a writer at every journal boundary, replay an operation key, alter a selected file during approval and interrupt a running child. Verify final hashes, exact receipts, isolation and recovery on reboot. |
| Expansion | No new provider may require a bespoke parser, a raw host shell, a new privilege shortcut or a tool-specific text scraper. It supplies a schema, examples, limits, typed results, permission checks and independent provider tests. |

## Migration and limits

Keep `execute` format 1 and JSONL version 1 available during migration. Provide a read-only checker that compares old and new parse trees and flags changed meanings. Offer a quoting repair, never auto-run it. Upgrade the shipped examples, autocomplete, history replay, tests and GODDESS only after parity. Require explicit language selection for persisted recipes. Keep a compatibility switch until the regression corpus is clean and the rollback path has been exercised.

No finite list can cover every future AI task. The durable scope is the existing OS operations, a small set of composable transformations and a controlled way for installed software to expose new capabilities. The [release report](release.md) records which of these targets the subsequent implementation met.
