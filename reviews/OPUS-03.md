# KazT3 independent audit: revision 4a6c995

**Basis:** I read the supplied snapshot only. I ran nothing, and I did not consult shared memory because your brief limits me to this snapshot. T3 internals are not included, so claims about them are marked as hypotheses. Earlier Opus reviews shaped this design, so I am independent of the implementation but less so of the architecture.

## Verdicts

| Scope | Verdict | Conditions |
|---|---|---|
| Current offline evidence | **PASS, limited** | Covers 0A control logic, submission parsing and replay of a finished `prepare`. It does not cover `freeze` recovery, the live budget check or most `trial_gate` refusals. |
| Next bounded live confirmation | **HOLD** | Fix findings 1–4 offline, settle 5, then obtain a fresh, explicit allowance. |
| Real unattended work | **HOLD** | Findings 6–11, the remaining Phase 0 stages, and the owner decisions in `PLAN.md:51-55`. |

## What holds up

- **0A receipts are consistent.** The code paths imply 43 fixture calls across 20 runs, matching the receipt. Both crash cases show the write before the server kill and the replay under a new parent PID.
- **Promotion is well built.** It uses an exact approval comparison, a containment check and a conditional `update-ref` (`gate.py:80-97`), and refuses any ref outside the fixture.
- **Worker replies carry little authority.** They cannot choose a path, test or command. The trial's only answer is Hold.
- **Native retries are bounded before CHECK.** `freeze` requires exactly one completed BUILD attempt. Given the documented two-start raw mode, the worst case is three worker turns.
- **The 0B1 allowance is spent.** The receipt computes to 4 of 4, and `trial.py:22-27` refuses live modes.
- **It remains lightweight.** The gate and workflow are far below the 500-line threshold, with no daemon or extra execution database.

## Blockers before another live run

### 1. A fresh allowance would not be single-use (demonstrated)
- **Where:** `trial.py:22-27`, `trial.py:176`, `trial_gate.py:60`
- **Trigger:** You grant a new allowance and `--pair` is started twice, or restarted after a crash.
- **Consequence:** Spend is read from a checked-in receipt that the runner never updates. Results and the `reserved` marker live in a new temporary folder each time, so both launches pass and the cap is exceeded.
- **Correction:** Give each grant an ID. Claim it with an exclusive create at a fixed path outside the fixture, before any provider is enabled. Never release it automatically. Claim it before `snapshot()`, or P5 may report a change.
- **Regression:** Launch twice on one grant, and once after a crash following the claim. Both later launches must refuse before starting T3.

### 2. Known auxiliary usage is still not measured (demonstrated)
- **Where:** `trial.py:56-64`, `trial.py:160`, `trial_gate.py:78-84`
- **Trigger:** T3 makes another `TextGeneration.generate` call, as in BUILD 1.
- **Consequence:** Neither the pre-CHECK gate nor the final check sees it. Explicit branch names removed the observed calls, but nothing enforces that.
- **Correction:** Read the local source that supplied the receipt's `auxiliary` rows. Include it before CHECK and in the final total. Hold if it is missing or unreadable.
- **Regression:** One synthetic auxiliary record must count against the cap. A missing source must hold.

### 3. The live budget check and key refusals are untested (demonstrated gap)
- **Where:** `test_trial.py:74-75`, `trial_gate.py:78-97`
- **Trigger:** The first successful live BUILD submission.
- **Consequence:** The offline test replaces the `completed` row check with an empty one. BUILD 1 stopped at invalid JSON before reaching it, and the supervised run expected no rows. If the projection lags (hypothesis), a paid BUILD is falsely held. The 12 negative cases cover only `parse` and `submit`.
- **Correction:** Run the unmodified check against a temporary SQLite file.
- **Regression:** Accept one completed row. Refuse zero, running, failed-then-completed and two completed rows. Also refuse a FIX verdict, a PASS for another commit, an edit after freeze, a third worktree and a wrong run ID.

### 4. `freeze` cannot recover its own commit (demonstrated)
- **Where:** `trial_gate.py:38`, `:44`, `:76`
- **Trigger:** The server or gate dies after the gate commits but before T3 checkpoints the step.
- **Consequence:** Replay requires HEAD to equal the base, so it holds as `wrong-base`. That fails safely but strands a valid candidate and a paid turn. The offline crash test pauses only after `prepare` has finished its Git work (`test_trial.py:60-61`), so it misses this.
- **Correction:** On replay, accept an existing HEAD only if it is a clean, single child of the base on the expected branch, with the expected content and this run's commit message. Reuse a matching `candidate.json`.
- **Regression:** Interrupt after the commit, and again after `candidate.json`. Expect the same commit ID and one BUILD. A foreign commit must still hold.

### 5. Live workers inherit your real user profile (demonstrated; extent unknown)
- **Where:** `trial.py:74`, `trial.py:84-88`
- **Trigger:** Any live run.
- **Consequence:** Workers use the real `.claude` and `.codex` folders. The Sonar hook proves that user-level configuration takes effect. Global instructions, MCP servers or other hooks could also change behavior, reach outside the fixture or add usage. P5 does not check these folders.
- **Correction:** Use a clean profile that you sign in to yourself. Otherwise, list the active user-level instructions, hooks and MCP servers, and accept them explicitly for this trial.
- **Regression:** Before dispatch, hold if the inventory differs from the accepted one.

## Required before real work

### 6. A rename can hide an out-of-scope deletion (demonstrated, latent)
- **Where:** `gate.py:60-61`
- **Trigger:** The allowed list includes a new file, and the candidate renames a protected file or test to that name.
- **Consequence:** `git diff --name-only` detects renames by default and prints only the destination. The deletion passes the scope check. The current fixture cannot reach this because its only allowed file already exists.
- **Correction:** Add `--no-renames`, and check file modes in the shared gate.
- **Regression:** Rename a protected test to an allowed new path. Expect `out-of-scope`.

### 7. Candidate code can pass without the assertions running (demonstrated)
- **Where:** `gate.py:45-51`, `phase0.py:88-90`
- **Trigger:** `maths.py` executes `raise SystemExit(0)` when loaded.
- **Consequence:** The trusted test exits with 0 before its assertions, and the gate accepts. The live trial's exact-bytes rule blocks this, but real tasks cannot use that rule. Candidate code also inherits the server environment, including profile locations.
- **Correction:** Require positive evidence that every named test completed. Run tests with a minimal environment.
- **Regression:** Early exit, skipped test and missing test must each hold.

### 8. A completed merge can be reported as stale after a crash (demonstrated)
- **Where:** `gate.py:82` runs before `gate.py:89`; also `fixture.py:88-91`
- **Trigger:** M lands, the server dies, and you edit criteria or set Pause before the restart. `control` is part of the compared state.
- **Consequence:** Replay returns `stale-approval` although M is integrated. This breaks the A5 rule in `PHASE-0.md:23` and could prompt duplicate work.
- **Correction:** Check whether the approved M is already in the trusted target first. Apply approval freshness only to a new write.
- **Regression:** Repeat `crash1` with a criteria change, then a Pause, while the server is down. Expect `already-integrated` and one merge.

### 9. The authority documents and implementation disagree on who commits (documentation gap)
- **Where:** `EXECUTION.md:18` and `PHASE-0.md:33,38`, against `trial.ts:32` and `evidence/PHASE-0B1.md:21`
- **Consequence:** The plan says BUILD commits, but the corrected trial has the gate commit. B4's "recover the committed work" therefore has no worker commit to recover. After a lost reply, only a dirty worktree remains, which by design grants nothing.
- **Correction:** Adopt gate-owned commits in both documents. Redefine B3 and B4 around "edited, no reply" and "gate committed, no checkpoint". Decide whether the first is a hold or a new attempt.
- **Regression:** One synthetic case for each redefined state. **This blocks 0B2.**

### 10. Expected failures escape as exceptions (demonstrated)
- **Where:** `gate.py:45`, `gate.py:74`, `trial_gate.py:107`
- **Trigger:** A hanging test, a merge conflict, or two overlapping `prepare` processes.
- **Consequence:** Nothing is promoted, but the workflow gets a failed step instead of a typed result. It cannot route repair or an owner question. On Windows, a test's surviving child processes may also delay timeout cleanup (hypothesis).
- **Correction:** Convert these specific cases to `Hold`, and terminate the whole test process tree.
- **Regression:** An infinite loop, a conflicting target and a competing prepared ref each give a named hold.

### 11. CHECK has shown format compliance, not review ability (evidence gap)
- **Where:** `trial.ts:41`, `trial_gate.py:97`, `evidence/phase0b1.json:121-122`
- **Consequence:** The only live CHECK saw a correct one-line diff and a prompt containing the reply template. FIX, HOLD and malformed replies all become `review-mismatch` or `worker-hold`, and no findings are kept. Nothing requires builder and checker to be different providers.
- **Correction:** Preserve distinct verdicts and findings. Have `reserve` reject the same provider for both roles.
- **Regression:** A same-provider policy must refuse. Later, with its own allowance, a plausible planted defect must receive FIX.

## Later hardening and evidence notes

- **Receipts lack provenance.** None names a source revision, so I cannot confirm that 0A ran this exact `gate.py`. The corrected offline test has only a prose result. Save a small receipt with the commit, file hashes and outcome.
- **`agentCalls: 0` is hardcoded** (`phase0.py:36`), not measured. Disabled providers support it, but use database counts in future.
- **Termination is not recorded automatically.** The Windows job should kill descendants when the runner exits, but `trial.json` is written earlier. Record the job's remaining process count after stopping the server.
- **Native CHECK retry is uncertain (hypothesis).** A retry might collide with the fixed branch, reuse the worktree, or create a third one that `prepare` refuses.
- **Gate Git commands honor repository hooks and `fsmonitor`.** Disable both explicitly before real workers share that clone.
- **Not yet shown:** reverse pairing, live crash recovery, real timeout fallback, a real repair loop and concurrent dispatch. These are planned gaps, not pilot defects.

## Minimal ordered remedy

1. Add the single-use grant and auxiliary accounting (1, 2).
2. Make `freeze` replay-safe (4).
3. Test the unmodified budget check and the missing refusals (3).
4. Isolate or explicitly accept the user profile (5).
5. Rerun the offline suite and save a receipt tied to the revision.
6. Request one new allowance: **one Claude BUILD, one Codex CHECK, Hold-only question, ceiling of four.** That covers three worker turns at worst plus one auxiliary call. Do not add a crash test.
7. Reconcile the commit contract before requesting 0B2 (9).
8. Fix 6, 7, 10 and 11 before the first Kazma task. Fix 8 before any real merge.

## Go/no-go checklist

**Next live run: GO only if every item is true**
- [ ] The owner issued a new grant that names the experiment and ceiling.
- [ ] A second launch on the same grant refuses before T3 starts.
- [ ] Worker and auxiliary usage are both counted, and unknown usage holds.
- [ ] `freeze` recovers the same commit at both interruption points.
- [ ] The real budget check and all listed refusals pass offline.
- [ ] The inherited profile is isolated or explicitly accepted.
- [ ] The T3 version and retry-code hash still match.

**During the run: stop, with no retry, on**
- [ ] A second BUILD start, an unexpected worktree, a permission wait or a malformed reply.
- [ ] Usage that cannot be reconciled, or uncertain worker termination.

**Unattended work: NO-GO until**
- [ ] Findings 6–11 are closed with regressions.
- [ ] The authorized 0B stages and supervised Phases 1–3 meet their exit criteria.
- [ ] The owner has settled account isolation, providers, reserve allowance and protected-main delivery.

**Bottom line:** keep the architecture. The remaining problems are small and local, and none calls for a new supervisor or database. The next step is offline correction, not another paid turn.