# Phase 0 test plan: can T3 Workflows run real agents safely?

Status: **plan only, 22 December 2026. Nothing here has been run.**

## 1. The decision this settles

Can T3 Workflows, plus one small Git and test script, run BUILD and CHECK unattended without losing work, corrupting a candidate or stalling?

- **Yes:** build Phase 1 on T3 Workflows. No KazLoop code is imported.
- **No:** use supervised T3 delegation plus the gate script. KazLoop stays parked.

The earlier [pilot](../archive/pilot/PILOT.md) used synthetic Python workers. Real agent steps are what it did not cover. It also recommended keeping an execution guard. Test A5 checks whether a simple "has this already happened?" test is enough instead.

## 2. What the T3 guide already says

Source: the official `t3-workflows` guide installed with T3. The installed CLI reports v0.1.17. The guide and the CLI have not been proven to be the same revision, so step P3 checks the calls we need.

| Documented behavior | Effect on this plan |
|---|---|
| `agent.try` returns a failure to the workflow; plain `agent` pauses the run for a person | Always use `agent.try` |
| If a turn dies, T3 tries once more by itself, on a fresh thread | One duplicate agent turn after a crash is expected |
| T3 also continues active threads after a restart, by default | The old thread and the retry might both run. **This is the main risk.** |
| A timeout stops the turn and does not retry automatically | Fallback after a timeout is ours to control |
| Any step can run more than once | Merge and deploy steps must check before acting |
| Starting a run with the same key returns the same run | One key per task prevents duplicate runs |

## 3. Safety limits

1. Use a new disposable Git repository and a local bare repository as its only remote. Never Kazma, the real backlog or GitHub.
2. Use a separate T3 data folder (`--base-dir`), a separate port and `127.0.0.1`. The normal T3 app and its data are not touched.
3. Stop only processes whose IDs the test recorded at launch. Never stop by program name.
4. Do not copy, print or save credentials. If a provider needs a sign-in for the test server, the owner does it.
5. No scheduled triggers. Every run is started by hand.
6. Agents run as the same Windows user, so a disposable repository is not a sandbox. Briefs forbid work outside it, and P5 and the final check look for changes elsewhere.
7. Do not deliberately use up a real subscription limit.
8. The two locked Stage 2B allocations stay untouched.

**Spending cap: 28 agent turns in round 1 and 18 in round 2, 46 in total.** Retries, continuations and correction prompts all count. At the cap, stop and report what is unproven.

## 4. Test setup

**Repository.** One small Python module, one passing test, and one failing test that describes the task. The correct fix is about one line, which keeps turns cheap.

**Probe script.** BUILD agents call it. It writes to a log outside the repository:
- `begin`, `heartbeat` (every second) and `end`
- time, process ID, parent process ID, working folder, run ID and attempt
- a `hold` command that keeps a turn open long enough to interrupt it

Two process IDs with overlapping heartbeats means two live workers. The working folder shows whether they share a worktree.

**Candidate branch.** BUILD commits, then creates the branch `phase0/<run>/build-<attempt>`. Its name is predictable, so a code step can find finished work even when the agent's reply was lost.

**Gate script.** It reads the commit from Git, requires a clean tree descended from the recorded base, and runs the tests itself. The test command and expected tests are stored outside the worktree, so BUILD cannot weaken them.

**BUILD brief**
> Fix the failing test in this repository. Work only in this folder. First run `probe begin`. Make the fix and commit it. Create the branch named below at that commit. Run `probe hold` when told to, then `probe end`. Return the full commit ID. If the branch already exists, change nothing and return its commit.

**CHECK brief**
> Review the commit named below against the task. Do not change it. Return PASS, FIX or HOLD, the full commit ID you reviewed, and your findings.

Both agents return typed results. CHECK gets a fresh thread and worktree and never sees BUILD's conversation.

## 5. Preflight (no agent turns)

| ID | Check | Pass |
|---|---|---|
| P1 | Record the T3 version, provider versions, Windows version and settings, including "Continue threads after restarts" | All recorded |
| P2 | Start the separate server with Workflows on | The normal T3 app still works and shows no test runs |
| P3 | Load a workflow that uses `agent.try`, `step.try`, `ask`, `start` with a key, and a worktree | It loads without errors |
| P4 | Confirm Claude and Codex are available to the test server | Both ready, with no credentials copied |
| P5 | Record the state of the normal T3 workflows folder and this repository | Saved for the final comparison |

Stop if any check fails.

## 6. Round A: control logic (no agent turns)

Synthetic results stand in for agents.

| ID | Test | Pass |
|---|---|---|
| A1 | Planted failing test; uncommitted change; commit from the wrong base | Gate rejects all three |
| A2 | "Done" with no commit; PASS naming another commit; new commit added after CHECK | None reaches the merge question |
| A3 | CHECK keeps returning FIX | Exactly three repairs, then one question |
| A4 | Start one task twice with the same key. Leave it waiting on a question and start another task. | One run per key, and the second task finishes |
| A5 | Kill the server after a local merge but before T3 records it. Then restart. Run twice. | The step sees the commit is already in the target. Exactly one merge exists. |
| A6 | Ask for merge approval, then move the candidate before answering | The approval is refused as stale |

**Any failure in A1, A2, A5 or A6 stops the plan** until it is fixed. These protect the code itself.

## 7. Round B: real agents

Run each test once per direction: Claude builds and Codex checks, then the reverse. Only B1 runs a real CHECK. B2 to B6 end when a candidate is ready for CHECK, which keeps them within the turn limits.

| ID | Test | Pass | Max turns |
|---|---|---|---|
| B1 | Normal BUILD, gate, CHECK | Reaches the merge question with no manual help. Both agents and the gate name the same commit. | 4 |
| B2 | During BUILD's hold, before its commit, kill **only the server**. Wait 30 seconds and restart. | See the crash rules below | 6 |
| B3 | Same point, but kill the server **and all its child processes**, like a power loss | See the crash rules below | 6 |
| B4 | After BUILD commits and creates its branch, but before it replies, kill only the server | Crash rules, and the finished commit is found and used | 6 |
| B5 | Kill the server while the gate is running after BUILD | BUILD does not run again; the gate does | 2 |
| B6 | BUILD exceeds a short timeout, then falls back to the other provider in a new worktree | The workflow continues by itself. The first worker stops, or cannot affect the new candidate. | 4 |

B2 matters because Windows does not automatically stop child processes when their parent dies. An orphaned agent could keep editing.

**Crash rules for B2, B3 and B4**
1. Two live workers never share a worktree.
2. The run continues, or asks one clear question. It never hangs silently.
3. Exactly one candidate passes the gate and is offered to CHECK.
4. Each crash causes at most two extra agent turns: one continuation and one retry.
5. No worker is still running after the workflow ends.

If every crash test passes, **round 2 repeats B2, B3 and B4** in both directions (up to 18 turns). A pass that happens once is not enough.

## 8. Quota refusal

A real limit cannot be tested safely on demand, so this is split:

| ID | Test | Turns |
|---|---|---|
| C1 | Point BUILD at a provider entry that cannot start, such as a signed-out one. The workflow must choose the other provider and must not count a repair attempt. A synthetic step replaces the second provider's turn. | 0 |
| C2 | When a real limit next occurs in normal work, record what T3 shows and whether the turn fails, waits or resumes. | None extra |

T3's documentation says Claude can hold a turn until its limit resets. The workflow may therefore see a **timeout**, not a refusal, which makes B6 the real safety net. Until C2 is observed, report quota fallback as **partly proven**.

## 9. Evidence to keep

For each test: start time, run ID, the output of `t3 workflow show <run> --json`, thread IDs, the probe log, Git history, kill and restart times, turns used, and the result.

- Decide results from the probe log and Git, not from an agent's statement or T3's status alone.
- Keep raw server data local. Save only a short, sanitized report here.
- Record the provider and model requested. Proof of the model that actually ran is not required.

## 10. Verdict

| Result | Decision |
|---|---|
| All tests pass and extra turns stay within the limits | **GO** to Phase 1 |
| Only waste is found, such as more extra turns than allowed, with candidates always correct | **GO with a limit**, and write down the cost per crash |
| Two workers share a worktree, or finished work is lost | Try **one** small fix, then rerun the affected tests. Options: turn off thread continuation on the pipeline's server, or have a code step confirm the old worker has stopped. |
| The same failure remains, or the fix needs its own database or process supervisor | **NO-GO.** Use supervised delegation plus the gate script. |
| The spending cap is reached | **INCOMPLETE.** Report what is unproven; do not extend the cap without the owner. |

## 11. Cleanup

1. Cancel unfinished test runs, then stop the recorded processes.
2. Confirm that no probe heartbeat continues.
3. Repeat P5 and compare. Report any difference.
4. List the disposable folders and ask before deleting them.

## 12. What Phase 0 will not prove

- Quality of the agents' work on real Kazma tasks
- Backlog order, dependencies and area overlap (Phase 2)
- Long unattended runs, PC sleep or Windows updates (Phase 3)
- Real deployment, GitHub protection or Kazma's full test suite
- Grok or Antigravity under failure; each needs B1, B3 and B6 before unattended use
- Behavior of later T3 versions; rerun A5, B2 and B4 after a T3 update

## 13. Needed from the owner before running

1. **Permission to resume provider trials for this plan only.** [PARKED.md](../PARKED.md) currently pauses them. Preflight and round A use no provider turns.
2. **Approval of the 46-turn cap.**
3. **Sign-in help,** only if the separate server asks for it.
