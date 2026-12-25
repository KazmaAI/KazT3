# Phase 0 · Can native T3 workflows do the job?

**[0A passed offline](../evidence/PHASE-0A.md). [Automatic pairs, defect and crash trials](../evidence/LIVE-PAIR-02.md).** Live results supersede the original experiment estimates below. The [first allocation](../evidence/PHASE-0B1.md) is consumed. All live trials were disposable. No grants carry forward.

## Boundaries and fixture

Use an isolated T3 server, private temporary base directory, loopback port, no browser or scheduler, disposable worker and integration clones and a local bare test remote. No contact with GitHub, Kazma, the real backlog, ordinary T3 server or locked KazLoop allocations. No copying credentials. Stop only verified fixture processes identified by PID and creation time.

Use a tiny Python task with one passing test and one deliberately failing test. Keep trusted test definitions outside worker control. For live crash exercises a probe records run, attempt, worktree, PID, parent, timestamps, heartbeat and termination. Include deliberate holds before and after commit. Observe overlapping writers independently of agent reports.

Use independent worktrees and candidate refs such as `phase0/<run>/<attempt>/<short-commit>`. Check full IDs. A hidden T3 retry may reuse the brief. A branch suffix alone cannot isolate writers. Measure actual workspace paths. Freeze the first valid candidate in gate acceptance order, break simultaneous ties by full ID and ignore late replacements. Verify the integration clone can obtain that exact object.

## 0A · No AI worker turns

P5 comes first. Snapshot the normal workflows folder and repository status without collecting secrets. P1 records Windows, installed T3 version and restart continuation settings. Defer provider checks to P4. P2 verifies fixture separation and the local-only remote. P3 checks installed workflow primitives, typed outcomes, failure handling, timeouts, worktree base selection and reuse of a key after the run ends. Record any native behavior requiring a real agent as untested. Never launch a provider to fill a gap in 0A.

| Test | Required evidence |
|---|---|
| A1 | A clean positive control passes. A failing test, dirty tree and wrong base each fail for the expected reason. |
| A2 | “Done” without a commit, PASS for another commit and a candidate changed after CHECK never reach approval. |
| A3 | Persistent FIX produces exactly three repairs, then one owner question. |
| A4 | Duplicate dispatcher starts produce one run. A second independent task finishes while the first waits. Rescoping stops the old revision without a concurrent replacement. Stop immediately before launch prevents work or cancels the race. |
| A5 | Twice kill only the fixture server after local integration and before acknowledgement. On restart, if M is already contained, record completion. If the target is still the expected old tip, advance it conditionally to M. Otherwise hold as stale. Verify all three branches of the rule and exactly one integration. |
| A6 | Vary candidate, target, criteria and action separately after asking. Reject each stale approval. Accept an unchanged approval once. |

Stop immediately on a failed safety check, especially A1, A2, A5 or A6. Report failures and missing evidence. No automatic escalation to 0B1.

## Original live test plan and bounds

The owner subsequently authorized fixing the automatic handoff, real workers, defect detection and crash recovery. The following table is the original plan. See the live report for actual turns, repeated experiments and limitations.

The pilot keeps the existing 0B1 receipt as history only. Future single-use grants live under the Windows user's LocalAppData in `KazT3/trials`, outside all checkouts. An owner-controlled `grant.json` binds a fresh 32-character lowercase hex ID, the exact Git revision, mode, integer limit and accepted profile inventory digest. The runner exclusively creates the matching .used file before enabling providers. A crash consumes the grant. Never delete or reuse a claim to resume work. This protects against accidental duplicate launches within one account on one machine.

The dedicated profile needs separate sign-ins, applicable hook checks, and reviewed settings, instructions, skills and plugins. No automatic credential import. Its configuration digest must match at launch and at each gate. Profile redirection does not create a Windows security boundary. A hostile worker with the same account remains outside this pilot's threat model.

The proposed next experiment is one Hold-only pair with four reserved starts. A review-only recovery reserves two. Evidence must show the expected completed roles, separate threads, matching replies and no auxiliary generation. Missing telemetry, an unexpected start or a generation stops progression. T3 can initiate work internally before writing telemetry. The local gate cannot enforce an absolute external usage ceiling. Keep live confirmation on hold until that limit can be respected. A planted-defect CHECK and the reversed pairing still need real evidence.

| Stage | Experiments | Planned maximum worker turns |
|---|---|---:|
| 0B1 | P4 confirms isolated provider availability. C1 simulates pre-start refusal with synthetic fallback, no repair consumed. B1 runs Claude BUILD and Codex CHECK, then reversed. Interrupt the gate on the second run. Repeat gate only. Both reach the local question on the same verified candidate for that run. | 4 |
| 0B2 | B3 interrupts the writer after editing but before explicit submission. Preserve the dirty tree on hold. B4 interrupts after the gate commits, before its durable T3 checkpoint. Recover that exact candidate without another BUILD. Both builders in each case, up to 12 turns. B6 times out each builder with synthetic fallback, up to two turns. | 14 |
| 0B3 | Repeat only one unclear crash case if decision-relevant. | 6 |

B2 is folded into B3/B4 coverage and B5 into B1. C2 observes a natural quota event later. Never force exhaustion. Timeout is not proof of quota refusal. No blanket allowance of 24 turns. Count retries, corrections and continuations. T3 may initiate hidden turns. Distinguish agent steps from measured turns. If a stage cannot stay in budget, hold before dispatch and report incomplete.

For each crash require no concurrent writers in one worktree, one frozen eligible candidate or one explicit unresolved decision, no silent stall, at most two extra turns per crash and no surviving workers at end. B4 must recover the gate commit, verify the original submission and evidence, and hold on any mismatch. B6 must prevent the old worker affecting the replacement.

## Report and stop

Capture sanitized run IDs, event times, Git history, step results, worker counts, probe evidence and untested cases. Keep raw server state local. Cancel unfinished fixtures, confirm no heartbeat, repeat P5 and report any difference. List disposable folders before cleanup.

- **GO** requires all applicable checks, including authorized real-agent checks. A stage pass alone never authorizes the next stage.
- **GO with limits** applies only to bounded inefficiency with correct candidates and owner acceptance. Never silently exceed a cap.
- **INCOMPLETE** for missing evidence or exhausted authorization.
- **NO-GO** for persistent shared writers, lost work, unsafe replay or needing another supervisor or database. Allow one small correction with a targeted retest before abandoning the design.

Phase 0 does not certify real merges, deployment, actual quota exhaustion, the full dispatcher, overnight operation or other providers.
