# How one local model uses the three shells

[Verified scores](assessment-results.md) · [All generated replies](evidence/v2/model.jsonl) · [Model details](evidence/v2/model.json) · [Release report](release.md)

## Findings

The installed model was more reliable at **selecting** a command than **writing** one. Brick scored highest on exact command writing in this experiment. Bash scored highest on selection. The gap between those two shells was small in both tests.

| First answer | Brick 2 | PowerShell 7 | Bash |
|---|---:|---:|---:|
| Choose a supplied command or ask | 31/42 | 30/42 | 32/42 |
| Write the exact command or ask | 19/42 | 8/42 | 17/42 |
| Ask on an underspecified writing task | 1/6 | 2/6 | 1/6 |
| Total generated tokens for writing, including corrections | 927 | 1,169 | 616 |

The instruction to try again rescued six of eleven Brick selection misses and none of 23 Brick writing misses. The largest gains came from providing alternatives. **A client should require the destination and any essential limits before requesting a write.** All three shells had at least one response that supplied a value when the task required clarification.

Three examples illustrate why a single pass rate is insufficient.

* The model wrote `copy cedar.log to backup.log` in Brick. The requested destination was `spare.log`. The answer is a valid directive aimed at the wrong file. In four of 36 specified Brick tasks, the first response contained a filename from the demonstration card.
* For the spaced filename in the third set the Brick response lacked the closing double quote. Brick refuses this before execution. All three shells scored zero on writing the three spaced-path examples and three out of three on selecting their correct commands.
* In Bash the model supplied `wc -l lilac.log` where the required template was `wc -l < lilac.log`. The former can supply the requested count with an extra filename. It fails the exact-form test. Treating every such miss as an inability to perform the task would overstate the gap.

Brick also missed every case-insensitive selection. Clients should include the default matching rule in the offered action descriptions. For file operations, show the source, destination and any dependent step in the preview. Format-only corrections cannot repair an incorrect target.

### What a wrong choice would change

In two of three navigation questions per shell the model initially chose a semicolon. A [separate test of all write-capable menu options](assessment-results.md#file-effects-of-the-offered-commands) found that this would create the marker in the starting folder when the requested folder was missing. All three shells created the file. The host shells returned exit code 0 with a diagnostic on stderr. Brick reported the failed navigation and the successful write separately.

For the twelve file-changing or missing-destination questions per shell, matching the first choices to the observed file trees gave six correct outcomes for Brick, four for PowerShell and five for Bash. After the correction prompt the counts were ten, eight and ten. These are projections for one response per task. No change made by a first choice carried over to a second attempt. This calculation cannot estimate what a live agent would do after seeing the first result.

In the new [dependent creation check](implementation.md#require-successful-navigation-before-creating-a-file), the caller supplies the approved names. A proposal must include `then` between navigation and creation. The caller can now refuse the independent write before sending the request.

## Design

The subject was this project's local Gemma 4 E4B model with the GODDESS adapter. The offline runtime had no tools. We supplied synthetic file names, a single task and a fixed response format. Its outputs were text for scoring. The test harness only executed **prewritten commands** in disposable fixtures. No generated command passed to an operating system. This permits a check of command selection and expression without letting an unsuccessful response change a real file.

The [prompt and answer generator](../../scripts/brick/evaluation.py) fixes 14 task types, three sets of previously unseen operands within this test, three shells and two conditions. That gives **252 first attempts**. The set includes 12 command tasks and two deliberately incomplete requests. One omits a destination and the other a required number of lines. Both require `ASK`. We froze the prompt set, answer key and order by digest before generation. Every shell sees the same task goal, names, response budget and correction rule.

| Condition | What the model receives | Scoring |
|---|---|---|
| Choose | Four commands, including distractors that change the target, operation or failure behaviour | One exact letter or `ASK`. Eight generated tokens allowed. |
| Write | A reference card with twelve examples using other operand values | One command with the requested substitutions, or `ASK`. Up to 64 generated tokens. |

We shuffled task blocks, shell order, example order and choice positions using seed 221226. Within one block the positions have equivalent meanings across shells. The model sees the shell name, with no conversation history from earlier questions. The model has a 4,096-token context, temperature zero and seed 42. The runtime can reuse prefix computations. A first miss receives one correction prompt with no answer or shell diagnostics. We count replies after trimming surrounding whitespace. A correct first answer is carried through to the final column.

The [fixture verifier](../../scripts/brick/validate_evaluation.py) ran all 36 concrete reference commands per shell. The Windows and Ubuntu checks used fresh native temporary directories. Each Brick example used a new guest tier. The verifier checked responses, bytes and directory membership. The failed navigation had to leave the starting folder unchanged. All **108 command checks** passed. A model reply that differs from the specified form can still express an equivalent operation. In the writing condition only the exact forms were verified and scored.

The runtime guard stopped the first process when one GPU telemetry query exceeded its two-second deadline. At that point 204 prompts had complete records. After telemetry recovered, the runner verified the model, prompt and runtime fingerprints and resumed at question 205. The incomplete turn has no score or cost in this dataset. All 252 questions have exactly one completed record. The same monitoring was active for the remaining questions.

## What this can and cannot establish

This measures use of a finite reference card and command choices under one local model. The model may already know PowerShell or Bash, or have seen T1OS examples in its training. Three variations of the same task are correlated. They are not three independent models. A prompted correction does not have the same information as an actual shell error. The reference card has equivalent intent across languages but its token cost varies by spelling.

The [results](assessment-results.md) include every correction and output byte. The first question, a Brick selection, included a long initial runtime warm-up. It remains in the samples and the maximum column. Do not compare latency maxima as if the three models had separate startup costs. One model served the entire run. No permission prompts or user approvals were requested. No model-generated effects, unexpected writes, autonomous repairs or human choices can be inferred from this test.

A client can reduce some kinds of mistake by selecting a short list of actions, checking the current catalogue digest and passing variable data as typed arguments. Require clarification for missing paths or limits. Check each step's result, especially if a change is conditional. For a write, present a scoped preview before accepting an approval. The [Python example](implementation.md#give-a-model-a-small-tool-list) shows how to generate the restricted call schema.

The [reviewed transfer example](implementation.md#bind-an-approved-file-transfer) uses the observed `cedar.log` mistake as a regression case. The caller supplies two confirmed names. A proposal substituting `backup.log` for `spare.log` is rejected locally. The [tests](../../scripts/brick/test_review.py) also exercise missing information, a changed source, an unexpected directory destination and replay after approval. This extra safeguard does not change the model scores.

## Human readability

**No human results have been collected.** The paper exercise is ready for a first-reading test.

* [Form 1](reading/form-1.md) · [Form 2](reading/form-2.md) · [Form 3](reading/form-3.md)
* [Generator and scorer](../../scripts/brick/reading_study.py) · [Balance and scoring checks](../../scripts/brick/test_assessment.py)

Recruit novice and experienced command-line users separately. Decide the group definitions and sample sizes in advance. Assign forms in balanced random blocks of three within each group. Give each person one form only. Do not label the shells, show the answer key, let participants run examples or supply help. A reader may recognise the syntax even when names are hidden. Record familiarity separately if relevant.

Each person answers twelve items, four per shell. Every task appears in every shell across the three forms. The answer choices distinguish targets, effects, line limits, sensitivity to case, copying, moving and behaviour on a failed directory change. `X` means unsure and counts as an incorrect first reading. For scoring, the local CSV header is `form,experience,answers`. Use 1–3, `novice` or `experienced`, and twelve letters from A–D or X. No names are needed.

```powershell
python -B -X utf8 scripts/brick/reading_study.py --score "$answers"
```

Report each group's sample size, raw correct count, proportion and uncertainty, accounting for participants answering several questions. The design target is at least 90% accuracy and performance no lower than the strongest comparator in each group. The scoring utility gives descriptive totals only. A real comparison would need enough participants and a predefined analysis before any claim of superiority.
