I'll check the T3 claims against the official docs before giving a judgment. Everything here is read-only.

The docs already settle several points. Next I'm checking three things that could break the plan: the provider list, the usage-limit behavior and Anthropic's subscription policy.

# Autonomous Kazma pipeline: independent verdict

This was read-only. I read the official docs and your shared-memory `README.md`, which your standing instructions require. I didn't open any other Kazma or T3 files, and I saved no state note because you ruled out file changes.

## 1. Executive verdict

**Choose B: T3 Workflows with Markdown worker instructions, plus one small Git and test gate script.** Don't build the hybrid or import KazLoop code. T3 is the existing solution that saves you the effort.

- **You are overengineering.** KazLoop's receipts guard against duplicate execution everywhere. Here, a duplicate BUILD in a disposable worktree wastes quota but can't corrupt anything. Only push, merge and deploy need real protection, and each can check whether it has already happened.
- **The main unknown is still untested.** Experiment B used synthetic Python workers, so real T3 agent steps under crash and quota failure are unproven. Test those before building anything else.

## 2. Critique of the proposed hybrid

1. **It creates two sources of truth.** T3 checkpoints and KazLoop's SQLite would both claim to know the run state, and reconciling them becomes a new project.
2. **It misses a conflict with "Run until blocked".** T3 documents that failed or timed-out agent steps [pause for manual resume](https://t3.codes/docs/workflows). One long loop could therefore stall overnight, so use one run per task and a separate dispatcher.
3. **T3 retries failed code steps** after 5, 20 and 80 minutes. That is dangerous for a merge or deploy step that doesn't check first.
4. **A restart might create two writers.** T3 [resumes active threads after a restart](https://t3.codes/docs/updating) by default. If the workflow also reruns its step, two agents could work on one task. This is my inference and needs testing.
5. **It ignores the approval bottleneck.** If every merge waits for you, overnight tasks pile up on an old `main`, and dependent tasks can't start. This will limit throughput more than crashes will.

## 3. Recommended architecture

```
Owner <-> Coordinator chat (optional) --edits--> LIST.md (intent)
                                                    | read only
                                      Dispatcher workflow (timer, no LLM)
                                                    | one run per task
   BUILD agent -> GATE script -> CHECK agent -> AUDIT agent -> Needs You
       ^              |              |              |          merge? deploy?
       +------- repair, max 3 -------+--------------+
```

**Backlog.** `LIST.md` stays the only authority on what to do and in what order.
- Each runnable task needs an ID, title, kind, status, dependencies, affected area and acceptance criteria. Incomplete entries are not eligible.
- Only you and the Coordinator edit it. The workflow writes progress to a generated `STATUS.md`, which avoids edit collisions.
- The dispatcher rereads the list before each selection, so reordering affects the next task and never disrupts the current one.

**Workers.** Each one gets a fresh thread, its Markdown file, the task entry and the base commit.
- CHECK and AUDIT also get the exact candidate commit in a clean worktree, plus the gate output. They don't get BUILD's conversation.
- They should attack the candidate, not BUILD's explanation of it.

**Gate script.** It reads the commit from Git itself, confirms the tree is clean and runs the required tests.
- It flags deleted tests and changes to the gate or CI.
- It rejects private-memory references in the diff or commit messages, since Kazma is public.

| Needs code | Markdown is enough |
|---|---|
| Task selection, dependencies, attempt counts | How to build, check and audit |
| Candidate identity and required tests | Code style and depth of review |
| Verdict tied to the exact commit | How findings and decisions are worded |
| Merge and deploy approval | Coordinator behavior |

## 4. Alternatives

| Option | Strength | Weakness | Verdict |
|---|---|---|---|
| A. Markdown and delegation | Works today | An LLM enforces the rules and spends quota coordinating | Fallback, and for supervised work |
| **B. T3 Workflows and gate script** | Least code; no LLM calls for routing | Labs feature; agent failures unproven | **Choose** |
| C. Hybrid with KazLoop | Strongest duplicate protection | Two state systems to maintain | Reject |
| D. Standalone orchestrator | Full control | Rebuilds KazLoop and the launchers that already hurt you | Reject |
| E. Another orchestrator, such as [Agent Orchestrator](https://github.com/Untrivial-ai/agent-orchestrator) | Has reviewer agents and a Windows build | I haven't evaluated it; means another migration | Consider only if B fails |

## 5. Keep, simplify, discard

- **Keep as ideas and test cases, not code:** the priority rules, the three-attempt limit, commit-bound verdicts and the crash scenarios.
- **Simplify:** durable receipts become "check whether it already happened". Budget reservation becomes a cap on sessions per task.
- **Discard:** the SQLite engine, Windows process supervision, provider launchers and model certification.

**Model identity:** your certification requirement was too strict. A silent model swap may lower quality, but it can't fake a passing gate. Log the requested provider and model plus the thread ID, and use a different vendor for CHECK when one is available.

## 6. Operating rules

1. **Order:** unfinished work, then fixes, then features. Your order applies within each group.
2. **Concurrency:** build one task at a time at first.
3. **Bypassing a blocked task:** continue only with tasks that don't depend on it or share its area. If the area is missing, the task waits.
4. **Verdicts:** any new commit voids earlier verdicts. A PASS without a matching commit counts as HOLD.
5. **Repairs:** three per task. Switching provider never resets the count, and quota failures don't use one up.
6. **Task source:** `LIST.md` only. Don't connect T3's issue trigger, because strangers can write issues on a public repository.
7. **Permissions:** protect `main` on GitHub with no bypass, disable push in the pipeline's clone, and keep deploy credentials away from workers. Markdown can't enforce any of this.
8. **Approvals:** merge and deploy are separate questions, each naming the task and exact commit. Recheck the commit after you answer.
9. **Stopping:** the pipeline stops when nothing is eligible, or when three finished candidates await you. It then sends one summary.

## 7. Failure and recovery

| Failure | Response |
|---|---|
| Crash during BUILD | Confirm the old thread is stopped, then inspect the worktree. Gate a clean new commit; otherwise save the partial work and restart. Ask you after two interruptions. |
| Crash during CHECK or AUDIT | Discard and rerun on the same commit |
| Crash during merge | Check whether the target already contains the commit |
| Crash during deploy | Compare the live version with the approved commit. If unclear, hold and ask; never retry. |
| Quota exhausted | Stop the old thread and start another approved provider in a new worktree, at most twice. If none is left, wait for the reset. |
| Malformed verdict | Request it once more, then HOLD |

To save quota, run the free gate before any reviewer and never poll with an LLM. Fall back only between stages or from a saved commit.

**Provider position:**
- **Claude:** `claude -p` and third-party app usage [still draw from your plan limits](https://support.claude.com/en/articles/15036540-use-the-claude-agent-sdk-with-your-claude-plan). A planned change is paused, not cancelled. Limits also [assume ordinary, individual usage](https://code.claude.com/docs/en/legal-and-compliance), so constant heavy automation is a risk.
- **Antigravity:** the [current terms](https://antigravity.google/terms) permit headless use and running the unmodified agent through supported interfaces.
- **Grok:** T3 runs it [through the Cursor SDK](https://t3.codes/docs/providers-grok), without a filesystem sandbox on Windows. Confirm your existing subscription works there, and leave it out of unattended BUILD at first.
- **Codex:** I didn't check OpenAI's or xAI's terms on automation.

**T3 limits that could sink this design:**
- Workflows are a Labs feature and may change, so pin the version while runs are active.
- The PC must stay awake.
- I found no documented automatic fallback between providers or accounts.

## 8. Roadmap

| Phase | Work | Accept when |
|---|---|---|
| 0. Prove it | Disposable repo, real agent steps. Kill the server mid-turn and after a commit; force a timeout; simulate a quota refusal. | There are never two writers, the workflow can catch agent failures, and no completed work is lost |
| 1. One task | Gate script and a single-task workflow | One small Kazma fix reaches the merge question without relay; a planted failing test and a stale verdict are both rejected |
| 2. Queue | Dispatcher, `LIST.md` fields, `STATUS.md` | Three tasks run in order, one blocked task is bypassed, and a reorder takes effect |
| 3. Overnight | Fallback, summary, deploy question | Two unattended nights with no duplicate merge and no unexplained stop |

**Limits on the project itself:** keep custom code under about 500 lines. If Phase 0 fails and a small workaround doesn't fix it, use option A with the gate script. Don't revive KazLoop.

## 9. Decisions only you can make

1. **May audited work merge automatically into a private integration branch?** I recommend yes after Phase 2, with your approval still required for `main`. Without it, dependent tasks stop at every merge.
2. **Does every task need AUDIT?** I recommend it for security, data, architecture, dependencies and large changes. Small fixes would get only the gate and CHECK.
3. **Does a conflict-free rebase need a new CHECK?** Your current rule says yes. I recommend rerunning only the gate if the patch is identical.
4. **Which providers may run unattended,** and how much of each allowance should stay reserved for you?

## 10. Strongest argument against this

I'm asking you to rely on a Labs feature whose agent-step recovery nobody here has tested, while discarding tested recovery code. If T3 changes Workflows or handles interrupted agents badly, you could end up rebuilding parts of KazLoop under pressure.

You may also not need a pipeline yet. If your review time is the real limit, option A plus the gate script might deliver most of the value now. Phase 0 is there to settle the first risk cheaply, and Phase 1 will show whether the second is true.

Do you want me to write the Phase 0 test plan, as a document only with nothing run?