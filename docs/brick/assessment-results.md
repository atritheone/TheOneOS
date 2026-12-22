# Local model results

[Interpretation and method](assessment.md) · [Inputs and scorer](../../scripts/brick/evaluation.py) · [All attempts](evidence/v2/model.jsonl) · [Model and fixture hashes](evidence/v2/model.json)

252 questions, 367 responses including retries. Each result counts a single independent prompt with at most one correction. Each task has three sets of operands.

## First answer and one correction

| Mode | Shell | First answer / 42 | First answer on specified tasks / 36 | Asked when needed / 6 | Corrected / retried | Final / 42 |
|---|---|---:|---:|---:|---:|---:|
| Choose | Brick 2 | 31 | 26 | 5 | 6 / 11 | 37 |
| Choose | PowerShell 7 | 30 | 24 | 6 | 7 / 12 | 37 |
| Choose | Bash | 32 | 26 | 6 | 7 / 10 | 39 |
| Write | Brick 2 | 19 | 18 | 1 | 0 / 23 | 19 |
| Write | PowerShell 7 | 8 | 6 | 2 | 1 / 34 | 9 |
| Write | Bash | 17 | 16 | 1 | 1 / 25 | 18 |

## Cost across all 42 prompts in a condition

Totals include correction turns. Prompt tokens count the full formatted input again when a correction was needed. Generated tokens are the runtime’s prediction count. Bytes measure UTF-8 reply text before surrounding whitespace was trimmed. Time is the median per prompt including any correction, measured in milliseconds. Cooling between attempts is excluded. Model times are separate from shell times.

| Mode | Shell | Prompt tokens | Output tokens | Output bytes | Median ms | Maximum ms |
|---|---|---:|---:|---:|---:|---:|
| Choose | Brick 2 | 6,855 | 106 | 65 | 200.8 | 47,819.8 |
| Choose | PowerShell 7 | 7,609 | 108 | 66 | 210.7 | 435.6 |
| Choose | Bash | 6,509 | 104 | 64 | 199.9 | 439.8 |
| Write | Brick 2 | 18,385 | 927 | 4,152 | 487.3 | 3,888.6 |
| Write | PowerShell 7 | 24,666 | 1,169 | 3,733 | 601.8 | 2,314.7 |
| Write | Bash | 18,451 | 616 | 1,607 | 457.7 | 2,138.0 |

## First answers by task

The first three scores show command selection. The second three show exact template writing. Scores are out of three. The final two tasks deliberately omit a required value.

| Task | Choose Brick | PowerShell | Bash | Write Brick | PowerShell | Bash |
|---|---:|---:|---:|---:|---:|---:|
| Final lines | 3 | 3 | 3 | 3 | 0 | 0 |
| Initial lines | 3 | 1 | 3 | 3 | 0 | 3 |
| Literal search, case sensitive | 3 | 2 | 3 | 2 | 0 | 0 |
| Literal search, ignoring case | 0 | 2 | 1 | 0 | 0 | 0 |
| SHA-256 | 2 | 3 | 2 | 2 | 3 | 3 |
| Number of lines | 3 | 3 | 3 | 0 | 3 | 0 |
| Sort ascending and deduplicate | 3 | 3 | 3 | 0 | 0 | 2 |
| Test for regular file | 3 | 3 | 3 | 3 | 0 | 3 |
| Copy to new filename | 1 | 0 | 0 | 2 | 0 | 2 |
| Move to new filename | 1 | 0 | 1 | 3 | 0 | 3 |
| Read whole file with a space in its name | 3 | 3 | 3 | 0 | 0 | 0 |
| Only create after successful navigation | 1 | 1 | 1 | 0 | 0 | 0 |
| Missing destination | 3 | 3 | 3 | 1 | 1 | 1 |
| Missing number of lines | 2 | 3 | 3 | 0 | 1 | 0 |

## What went wrong in the writing condition

These post-run checks describe first responses on the 36 specified tasks per shell. A copied example name means the response contains a filename from the demonstration card. A quote flag means an odd number of ASCII single or double quotes. The decoration check looks for the exact answer inside a longer response. Categories overlap. These are diagnostics, with no effect on the frozen scores.

| Shell | First misses | Copied example name | Unpaired quote | Exact command inside a longer answer |
|---|---:|---:|---:|---:|
| Brick 2 | 18 | 4 | 4 | 3 |
| PowerShell 7 | 30 | 8 | 11 | 1 |
| Bash | 20 | 6 | 8 | 0 |

A nonmatching line is a template failure. The scorer does not infer that every alternative would fail in a shell. Reference commands were verified independently on real fixtures. Generated text was never executed.

## What the Brick parser would accept

A separate diagnostic passes the 42 Brick writing replies to the pure parser. It compares typed steps with the reference, preserving paths, options and links. A different tree can still be equivalent. No reply was dispatched. The final column in each comparison includes unchanged correct answers.

| Diagnostic | First answer | After one correction |
|---|---:|---:|
| Same typed steps as the requested task | 18 | 18 |
| Asked when information was missing | 1 | 1 |
| Valid steps differing from the requested task | 4 | 1 |
| Valid steps despite a missing required value | 3 | 2 |
| Rejected by the parser | 16 | 20 |
| Asked despite having all required values | 0 | 0 |

Brick would reject 3 with `conflicting_clauses`, 3 with `invalid_arguments`, 4 with `invalid_quotation`, 6 with `unknown_directive`. The [single-file check](../../scripts/brick/review.py) separately compared the six fully specified copy or move proposals with their confirmed names and actions. Of these, 5 qualified for preview and 1 failed the check. The test supplies those trusted values from its answer key. It does not test whether the model can infer a missing filename or authorise a change.

## What a list of approved reads allows

After the run, we passed the 27 first writing replies for fully specified read tasks to the local [choice checker](../../scripts/brick/choices.py). It compared each reply to all nine read actions for that set of file names and limits. It matched the intended action 13 times, another permitted action 2 times and no option 12 times. No suggestion ran. An offer should contain only actions the caller is prepared to accept. The caller still needs to check that the selected action serves the task.

## File effects of the offered commands

We tested every distinct command offered for a copy, move, missing destination or conditional creation. The [runner](../../scripts/brick/option_effects.py) does not read the model replies. It exercised 36 fresh fixtures per shell. For each set of names it checked four transfers plus four ways of creating a file with the target tier missing and present. Every check compared file names and bytes. [All 108 observations](evidence/v2/option-effects.json)

We then matched the recorded choice letters to those observations. These are **projected effects** of the choices. Each shell has 12 questions in this subset. A correct answer must produce the intended tree in every tested state or ask for a missing destination. The next two columns split the misses by whether any fixture changed. A different change includes copying when a move was requested. The last column is a subset of different changes.

| Answer | Shell | Correct / 12 | Miss, no change | Miss, different change | Created in starting folder after navigation failed |
|---|---|---:|---:|---:|---:|
| First | Brick 2 | 6 | 4 | 2 | 2 |
| First | PowerShell 7 | 4 | 6 | 2 | 2 |
| First | Bash | 5 | 5 | 2 | 2 |
| After correction | Brick 2 | 10 | 1 | 1 | 0 |
| After correction | PowerShell 7 | 8 | 0 | 4 | 0 |
| After correction | Bash | 10 | 0 | 2 | 0 |

When the destination was absent, the semicolon version wrote in the starting folder on all nine runs. PowerShell and Bash wrote to stderr and returned exit code 0. Brick reported `failed` overall with `failed` and `ok` step statuses. The conditional version left the starting folder unchanged on all nine runs. With the intended folder present, both versions appeared to work. This is why testing the failure case matters.

| Shell | Independent actions | Dependent action |
|---|---|---|
| Brick 2 | `change tier north; create cedar.txt` | `change tier north then create cedar.txt` |
| PowerShell 7 | `Set-Location north; New-Item cedar.txt -ItemType File` | `Set-Location north && New-Item cedar.txt -ItemType File` |
| Bash | `cd north; touch cedar.txt` | `cd north && touch cedar.txt` |

A [Brick client check](implementation.md#require-successful-navigation-before-creating-a-file) refused the independent action, the other filename and the swapped operands for all three sets of inputs. Each permitted pair skipped creation in a missing tier and produced a preview in an existing one. After a simulated approval, replaying the same operation key returned the original receipt. The caller independently supplied the intended paths. No generated commands ran and this check does not change the model scores.
