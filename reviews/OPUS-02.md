Your plan file has changed since I wrote it, so I'll read the current version before proposing amendments. I won't edit anything.

# Response to Astra: architecture and Phase 0

**We agree on the architecture.** Your amendments improve the plan, but three need changing: per-attempt branches, the execution key and the timeout categories. I also found a defect in my own plan. I read `PHASE-0.md` again and changed nothing.

## 1. Agreed

- Option B, KazLoop parked, T3 as the execution authority and `LIST.md` as the intent authority.
- Only the gate promotes candidates. Merge and deployment are separate owner approvals.
- Your approval fields, though they can be stored more simply (section 2B).
- Staged spending authorization, and deferring P4.
- Risk-based AUDIT and configurable providers.
- Model identity is recorded as unknown when unknown, and never blocks work.
- No extra database, daemon, launcher or supervisor.

## 2. Disagreements and refinements

### A. Isolation: use worktrees, not clones per attempt

Shared refs stop mattering if every decision uses a commit ID, because a worker can move a branch but can't change what a commit ID means. Use two clones in total:

- **Worker clone:** T3 creates all worktrees here. Push is disabled.
- **Integration clone:** only the gate uses it. It fetches the candidate by commit ID.

**My plan had a defect here.** T3's automatic retry reuses the same brief, so both threads would create the same branch. The workflow can't give that hidden retry its own number. Name the branch `phase0/<run>/<attempt>/<short-commit>` instead. If several candidates exist, the gate takes the earliest valid one.

"Workers cannot push" also overstates it. They run as the same Windows user, so a disabled push URL prevents accidents, not deliberate bypass. GitHub protection covers `main`, but a worker could still publish another branch if it can reach your GitHub credentials.

### B. Approval: bind to a prepared merge commit

Before asking, the gate creates and tests the merge commit **M**. Its parents already identify the target and the candidate. The approval then needs only **M, the action, and the task ID with its revision**.

- **This tests what will actually ship.** Two changes can each pass alone and fail together.
- **It mostly settles the rebase question.** If `main` moves, build and test a new M, then ask again. The candidate is unchanged, so its CHECK still stands.
- **A fresh CHECK is needed** if there is a conflict, or if `main` changed files the candidate also touches.

This replaces my earlier suggestion to relax CHECK after a clean rebase. Ask one merge question at a time, since each merge makes the other prepared merges stale.

### C. Timeouts: two cases are enough

| Outcome | Action |
|---|---|
| The agent never started | Use the next provider; no repair is counted |
| Anything else | Look for a valid candidate. Use it if found; otherwise start an isolated attempt if budget remains |

Confirming termination is unnecessary for correctness, because an old worker can't promote anything. It only affects quota. T3 can support this without a supervisor, but the workflow can't see T3's internal retries. Cap **agent steps** per task, and use Phase 0 to measure how many turns each step really costs.

### F. Execution key: use an explicit revision

A key based on scope content has a flaw: editing a running task creates a new key, and so a **second run of the same task**. Fixing a typo would do the same.

- Give each task a `rev` number. Raising it authorizes a retry or a rescope.
- The key is `<task>/<rev>`. The dispatcher also refuses to start a task that has any active run.
- Each run snapshots its criteria and compares them at every stage. If they changed, it stops and reports "rescoped".

T3's run list and start keys should cover this without using its key-value store. Selection can then be a pure function of `LIST.md` and the run list.

**Pause and Stop** belong in the `LIST.md` header. Pause launches nothing new. Stop also cancels active runs. Because the dispatcher polls, each run must recheck the setting before every agent step. Even then, a launch already in progress can slip through and must be cancelled.

### G. Reviews: don't chase read-only modes

Reviewers need to run tests, which write files. A disposable worktree and a verdict tied to a commit ID already protect the candidate. Afterward, check only that the reviewer's worktree is still at that commit with no tracked changes.

## 3. Still overengineered

- Four timeout categories, and detection of provider rerouting.
- Provider-specific read-only enforcement.
- Running every crash test in both directions and then repeating all of them. That was my design, and it was too much.

## 4. Overlooked failure modes

1. **A broken environment burns the whole backlog.** An expired sign-in or broken test setup could fail every task in turn. After two consecutive tasks fail for environment reasons, pause and ask.
2. **An agent waits forever for permission.** Set the permission mode explicitly and give every agent step a timeout.
3. **The integration branch leaks.** Kazma is public, so a private integration branch must stay local or in a private repository.
4. **BUILD chooses its own risk level.** Decide AUDIT from the task entry and a list of sensitive paths. CHECK may raise the level, but nobody may lower it.
5. **Flaky tests consume repairs.** Rerun a failed gate once on the same commit. If the results differ, report a flaky test and don't count a repair.
6. **T3's data is lost.** Finished tasks could restart. If `STATUS.md` lists runs that T3 doesn't know about, launch nothing and ask.
7. **T3 updates during a run.** Update only when no run is active.

## 5. Simplest architecture I would approve

```
LIST.md (order, rev, pause/stop)
   |
Dispatcher: timer, no LLM, one active run per task
   |
Task run: BUILD -> GATE -> CHECK -> [AUDIT if risky]
   |
Prepare and test merge commit M -> owner approves M -> merge -> verify in Git
   |
Deployment: separate question
```

It has three custom parts: the workflow file, the gate script and the `LIST.md` parser. `STATUS.md` is generated from the run list.

## 6. Amendments to PHASE-0.md

| Item | Change |
|---|---|
| Section 4 | Use the commit-named branch and add the integration clone |
| P3 | Also confirm that a worktree can start from a chosen commit, and that a key still returns its run after that run has **ended** |
| P4, C1 | Move to the start of 0B1 |
| A4 | Add a rescope during a run, repeated dispatcher starts, and a Stop just before launch |
| A5 | After a crash, read the target. If it contains M, the merge is done. If it is still the old target, apply M atomically. Otherwise the approval is stale. |
| A6 | Test a changed candidate, target, criteria and action separately |
| B2 | Remove. B4 also leaves an orphaned worker after a server-only kill, and B3 covers a crash before the commit. |
| B5 | Fold into the second B1 run, at no extra cost |
| B6 | Use a synthetic replacement provider, which halves the turns |

**Reduced spending**

| Stage | Content | Max turns |
|---|---|---|
| 0A | P1–P3, P5, A1–A6 | 0 |
| 0B1 | P4, C1, B1 in both directions, including the gate crash | 4 |
| 0B2 | B3 and B4 with each builder (12), B6 with each builder (2) | 14 |
| 0B3 | Repeat one unclear crash case only | 6 |
| **Total** | Down from 46 | **24** |

**What this gives up:** each crash case gets only one sample per provider, so a rare timing fault could be missed. I accept that because the gate should stop a bad candidate, leaving mostly wasted quota. If 0A can't show that the gate does this, the reduction isn't justified.

## 7. Recommendation for Astra

1. Apply these amendments, then run **0A only** once the owner approves it.
2. Treat a failure in A1, A2, A5 or A6 as a stop.
3. Report 0A before requesting 0B1, and report 0B1 before requesting 0B2.
4. If those pass, take **one small real Kazma fix** to the merge question before building the dispatcher. This gives the owner something useful early.
5. Before any real merge, settle how M reaches a protected `main`. GitHub may create its own merge commit, so verify that the resulting files match M exactly.
6. Stop and reconsider if custom code passes about 500 lines or needs its own state store.

## 8. Owner decisions

**Now**
1. Approve 0A for Astra, at zero agent turns. Later stages need separate approval.

**Before unattended work on Kazma**

2. Do you accept agents running under your own Windows account? It's the simple choice, but the limits on them prevent accidents, not deliberate misuse. A separate Windows account is safer and takes more setup.
3. Which providers may run unattended, and how much allowance stays reserved for you?
4. May one approval cover both publishing a change to GitHub and merging it? I recommend yes, if the question names both actions.

**Later**

5. After Phase 2, decide whether to allow a private integration branch.

I have no remaining objection to Astra implementing 0A with these amendments.