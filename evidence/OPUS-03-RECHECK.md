# KazT3 audit recheck · HOLD

**Reviewed revision** `4a6c99554d8807730ac4cfca1b79d5939fb5d39c` on `codex/phase-0b`. [Independent review](../reviews/OPUS-03.md) and [CLI metadata](opus-03.json). Claude Code reported one `claude-opus-5-6` turn. It received a numbered snapshot of all 22 tracked files with the private backlog path replaced. Tools were disabled. Opus assessed the source. Codex ran the checks below in a separate checkout pinned to the same revision.

**Decision.** Keep the native T3 workflow and small Git gate. The current tests support offline fixture behavior. Hold live confirmation and unattended work. No runtime change, new allocation, workflow worker call or publication was part of this audit. The owner requested the Opus audit separately. The four prior 0B1 starts remain accounted for.

## Fresh offline checks

| Command | Result |
|---|---|
| `py -3.14 -I -B phase0.py` | Passed P1–P3, A1–A6 and P5. 20 runs, 43 begin and 43 end events, three server lifetimes. |
| `py -3.14 -I -B trial.py` | Passed C1 with an absent project and a synthetic fallback. |
| `py -3.14 -I -B test_trial.py` and `py -3.15 -I -B test_trial.py` | Both passed. One synthetic BUILD, one synthetic CHECK and two prepare attempts per run. |

For all four new runs the T3 databases had zero provider turns and zero run attempts. Traces showed zero `TextGeneration.generate` events. No fixture processes matched the four directory names after exit. The checkout stayed clean. The four original 0A source files also matched commit `060ab8d`.

## Findings checked against the unmodified code

Additional direct probes used disposable Git repositories, synthetic SQLite rows and the original gate files. These are audit observations, not new permanent regression tests. Numbers refer to the Opus review.

| Finding | Result and interpretation |
|---|---|
| 1 · Reusable allowance | Source confirmed. The current spent receipt blocks live starts. A future unspent receipt could be reused from a new fixture. Repeating reserve inside a single fixture raised FileExistsError. This does not protect two fixtures. No live grant was created. |
| 2 · Auxiliary use | Source confirmed. The runtime counts attempts and provider turns. It does not read the generation traces used in the historical receipt. Reconciliation can detect excess after the fact. A hard cap also needs headroom or prevention before dispatch. |
| 3 · Budget and refusals | The unmodified gate accepted one completed row in each table. Zero, running, failed plus completed, and two completed rows all returned build-turn-budget. **All four holds still wrote the commit and candidate file first.** Move eligibility checks before committing and recheck before CHECK. The original test replaces the row condition. These direct probes fill part of the evidence gap. |
| 4 · Lost freeze checkpoint | Repeating freeze on the same verified submission returned wrong-base. No second commit was created. A safe recovery should bind the run, exact expected parent, branch, tree, allowed paths and receipt. A worker-controlled commit message alone cannot prove who made it. |
| 5 · Profile | Source confirmed. The live runner restores the user profile and both provider homes. P5 measures only the normal workflows directory and repository status. The audit did not enumerate private account settings. |
| 6 · Rename scope | Reproduced in the general gate. Renaming base.txt to allowed.txt and fixing maths.py passed the two-path allowlist. With rename detection disabled Git also listed base.txt. This does not arise with the narrow current one-file policy. |
| 7 · Missing assertions | Reproduced in the general gate. A fixture module exiting with status zero before the test assertions passed acceptance. The current edit submission checks exact bytes, which limits this case. |
| 8 · Recorded outcome after crash | Reproduced at function level. The unchanged replay recognized the existing merge. Changing control to pause or revising criteria then returned stale-approval while the tip still equaled M. Verify the original trusted ref and existing effect first. Always require fresh approval for a new write. |
| 9 · Who commits | Confirmed contract mismatch. Define interrupted edit without submission as a preserved hold. Test gate commit without checkpoint separately. Do this before 0B2. |
| 10 · Exceptions | A conflicting target raised CalledProcessError. Test process tree cleanup and concurrent prepare were not separately exercised. |
| 11 · Independent CHECK | A wrong run, third worktree, dirty checkout, wrong commit and malformed JSON all held. FIX and HOLD both became review-mismatch. A direct prepare call with a matching PASS and a second clean detached worktree succeeded with no CHECK rows. This demonstrates reliance on the workflow caller. It does not show T3 skipped CHECK. Require distinct threads and verified role evidence. Vendor diversity is a separate policy choice. |

One additional observation concerns C1. Calling the fallback classifier directly with “Project permission error after launch” returned synthetic fallback. The workflow also checks for a missing thread, and the current fallback is synthetic. Never use the word “project” as proof of a pre-start refusal for real rerouting.

## Repair order

1. Claim a new allowance once across fixture directories before enabling providers. Test two simultaneous starts, a crash and a restart. Count auxiliary events and hold on missing evidence. Verify what can be bounded before any paid start.
2. Check budget evidence before committing, then recover an interrupted freeze using the same verified object. Test both sides of the candidate receipt write and reject foreign commits.
3. Run the unchanged gate against the full set of SQLite states and review refusals. Cover profile drift, unknown outcomes and pre-start classification. Preserve separate review verdicts.
4. Record the accepted profile boundary and rerun offline on the repaired revision. The next live confirmation remains on hold until these checks pass and a bounded allocation exists.
5. Reconcile the commit contract before 0B2. Close the broader Git, test completion, replay and failure-reporting findings before using the gate on real work.

The audit does not certify live failure recovery, the reversed pairing, real quota behavior, protected-main delivery or unattended operation.
