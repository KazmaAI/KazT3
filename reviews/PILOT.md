# T3 Code feasibility pilot · Windows

**Decision — use T3 as a candidate interface and workflow engine. Retain a small independent execution guard. Direct replacement remains on HOLD.**

The installed T3 Code Beta CLI identified itself as v0.1.17. This pilot used the desktop bundle's CLI entry point with a separate T3 home, an isolated environment, loopback binding and no browser. It did not build or run the Git clone. The installed release was not proven identical to the source revision studied earlier. Two complete trials each included two forced server stops and restarts. No real provider credentials, prompts to live models, releases or repository modifications were required.

## Evidence

| Scenario | Observation | Interpretation |
|---|---|---|
| Guide spelling | Six separate Python processes ran BUILD, CHECK, repair, stale review control, recheck and AUDIT once each. The first edit lacked its change note. The repair changed the content digest. A stale digest was rejected. | End-to-end T3 orchestration of external steps works. Worker roles and rules came from the pilot. Reviewers checked unchanged bytes but shared the same OS permissions. |
| Unattended | The server ran without a chat window. Resubmitting the same start key returned the same guide run before and after restart. | A chat can be absent. A running host is still required. |
| Decisions | The merge question survived restart. Answering it and repeating that signal left the separate deploy question pending. The deploy question survived a second restart. Holding it stopped the run. | The T3 question interface is useful. This did not exercise real owner authentication, revocation or release operations. |
| Queue | A custom selector chose a disjoint finish ahead of a new feature while excluding an overlapping fix. | One static example. Global priority, dependency tracking, scope overlap, pause fencing and concurrency remain unproven. |
| Capacity | A synthetic pre-execution refusal triggered one fallback. An explicitly unknown outcome stopped with a single worker start. | Custom policy can express the distinction. No real quota detection or account switching was tested. |
| Lost outcome | The worker appended a line and returned. During a deliberate six-second delay before the T3 step could journal success, the test terminated the T3 server. Restart repeated the external write in both full trials. T3 showed the step as completed. | A keyed workflow start does not guarantee a single external effect. This concerns generic workflow steps, not a demonstrated duplicate call in T3's native agent adapter. |
| Guarded control | The same crash was applied to a second step with an exclusive, flushed local claim before its write. Two worker processes started, one line was written and the workflow stopped for reconciliation. | A small guard can prevent repeat effects. The file is a demonstration only. Worker launch still repeated, so the guard must precede any paid invocation. |

## Recommended boundary

Let T3 collect questions, show progress and call a single controlled entry point. Give the external host sole ownership of action IDs, candidate and scope, budget reservation, independent provider selection, restricted launch, receipts and uncertainty. On replay, return the prior verified receipt or a hold. Never infer a safe resend from an empty result. Keep the same host callable from a CLI without T3. Avoid running two task schedulers.

The next test should replace the disposable claim with the existing KazLoop offline host and count actual mock provider starts across crashes before and after the result commits. Require one provider start, retained pause, stale approval rejection and no release action. Do not open a live gate based on this pilot. Windows child execution and strict model attribution remain separate open questions.

## Local artifacts

- [Workflow](flow.ts), [synthetic workers](worker.py), [runner](run.py), [saved evidence verification](verify.py).
- [Baseline starts](trial-cqyz4yw5/starts.jsonl) and [baseline outcome](trial-cqyz4yw5/final.json).
- [Paired starts](trial-n6m9e8ty/starts.jsonl), [first restart](trial-n6m9e8ty/restart.json), [second checkpoint](trial-n6m9e8ty/second.json) and [final outcome](trial-n6m9e8ty/final.json).
- Run `py -3.14 -I -B verify.py` here to verify saved evidence without starting T3. The runner creates an independent new trial. Earlier setup runs were excluded after correcting server readiness timing and the test harness's marker path. Only the two completed trials above count. Keep the disposable server homes local and share only the sanitized evidence.
