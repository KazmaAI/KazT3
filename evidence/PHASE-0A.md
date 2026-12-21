# Phase 0A · Offline control logic passed

**Overall Phase 0 remains incomplete.** T3 v0.1.17 executed 20 distinct keyed workflow runs with synthetic outcomes. No AI workers, real backlog, GitHub operations or production changes. The isolated target refs were local only. See [sanitized run summary](phase0a.json).

| Case | Observed result |
|---|---|
| P1–P3 | Recorded Windows and T3 versions. Disposable settings requested continuation after updates. Local bare remote, two clones and separate worktrees. Native workflow loaded, agent.try present, step.try caught a deliberate failure, zero-duration question timed out, completed key returned its existing ID. |
| A1 | Passing fixture reached an approval that was declined. Two failing test runs on the same candidate, a dirty checkout and a wrong parent each produced the expected separate refusal. |
| A2 | No new commit, a verdict naming the base and a changed HEAD after review all stopped before the merge question. |
| A3 | Initial candidate plus three repair candidates in separate worktrees. One pending decision, then stopped. |
| A4 | Repeated start returned the same run. Three independent tasks reached their stop conditions while it waited. A new revision was refused during an active run. Criteria change, Stop and Pause at a prelaunch barrier prevented launch. This exercises the fixture's selection logic, not a concurrent production dispatcher. |
| A5 | In two trials the step advanced the local ref, then the server died before the checkpoint. Both replays observed the prepared merge already contained. Each history contained one merge. A changed target was rejected. |
| A6 | Candidate, target, criteria, revision and action were changed individually. No stale approval advanced a target. The unchanged positive case integrated once. |
| P5 | Initial and final normal workflows folder file hashes and repository status matched. Three disposable server processes stopped. No new probe events appeared after cleanup. |

Independent Git checks confirmed the target tip, exact parents, one merge and matching candidate tree for each integration. The event log showed 43 matching begin/end pairs, zero unmatched starts and both initial writes before the corresponding server kills. Both replay observations followed restart. All nonintegration targets had zero merges. The three server boots logged that the default bootstrap provider was disabled.

The test uses trusted synthetic Python code, not an OS sandbox. It does not exercise a native agent call, enforce process-level read isolation, test a paid-turn cap, or verify actual worker continuation, model selection, permissions or quota fallback. Worktree base selection was measured using Git, not T3-created agent worktrees. The local gate deliberately accepts a single direct child of the base and a narrow fixture allowlist. The test workflow uses synthetic reviews. It cannot authorize a real merge.

The fixture directory is `%TEMP%\kazt3-0a-rtmzawg6`. Raw logs, app state and runtime settings remain local. The summary includes only case outcomes, timing and local Git evidence.

Next stage requires separate approval for P4, C1 and B1 only. Check whether installed native controls can bound real turns before any dispatch. Stop if the limit cannot be respected. A signed-out provider or absent permission is a blocker, never a reason to copy credentials.

## Offline follow-up · native agent turn count

The original four-step 0B1 plan cannot guarantee four turns. In the installed T3 v0.1.17 server bundle, `apps/server/dist/workflowAgent-Clc14HLG.mjs` (SHA-256 `11a3488be1f4b324b611a9e2b1c48f10b0bcdfb0e8eeb202fc9d073187ba3ef3`), the agent options expose no turn cap. The `agent.try` failure return occurs after the internal retry decision. Workflow-level `resumeAfter: []` does not remove this loop.

An in-memory Node test ran the installed inner and outer agent loops with synthetic start, result, successful interruption and checkpoint functions. Each completed typed turn below omitted the required output. All six expected start counts and outcomes matched.

| Reply mode | Synthetic turn endings | Start calls | Result |
|---|---|---:|---|
| Typed | completed × 3 | 3 | failed |
| Typed | completed twice, failed, completed × 3 | 6 | failed |
| Raw | completed | 1 | done |
| Raw | failed, completed | 2 | done |
| Raw | failed twice | 2 | failed |
| Raw | stopped | 1 | failed |

These counts apply to the workflow loop only. No provider, transport, restart or actual billing behavior was exercised. A raw reply marked done has no authority to advance the gate.

Proposed owner decision for 0B1 only — narrow to Claude BUILD and Codex CHECK. Omit native `returns`, validate the exact JSON and commit locally, and hold on any malformed or missing response. Reserve two starts per role. Require evidence that continuations and other starts cannot exceed the four-turn allowance before dispatch. Stop on uncertain worker termination. Defer the reverse pairing and crash tests. This proposal does not change the acceptance criteria or authorize a trial.
