# Project plan

## Objective

The owner's command is **Run until blocked**. Complete eligible work without asking the owner to forward messages. A single blocked task should not stall independent work. Do not trade correctness for throughput.

## Architecture

```text
Owner ↔ optional Coordinator → LIST.md
                                 ↓
                      T3 dispatcher (no LLM)
                                 ↓
                one keyed workflow per task revision
                                 ↓
             BUILD → Git/test gate → CHECK → optional AUDIT
               ↑                       │             │
               └────────── fixes ──────┴─────────────┘
                                 ↓
                 prepare and test merge candidate M
                                 ↓
                   owner decision → verify result
                                 ↓
                      separate deployment decision
```

| Authority | Owns |
|---|---|
| Owner and Coordinator | Intent, order, scope, dependencies and run controls in the private backlog. Only the owner approves release actions. |
| T3 | Workflow state, threads, waits, retries, decisions and run history. Generated STATUS.md is a report. |
| Git and the gate | Actual candidate, base, tests, integration and verification of the result. |
| Astra | Implementation and measured evidence after authorization. |
| Opus | Independent design review. No automatic paid review calls. |

Keep custom code to a workflow, a gate and eventually a backlog parser. Use Markdown for worker guidance. Reconsider the design around 500 lines of custom logic or if it needs a new daemon, supervisor, launcher or execution database. Reuse ideas and individual proven helpers only after identifying a concrete need. Do not revive KazLoop.

## Milestones

**Next up is Stage 1.** The owner deferred abandoned-session reconciliation until the basic workflow has handled real work. Keep refusing to reopen unsubmitted edits. No additional live fixture rounds are planned.

Start with a single approved fix. K024 is a candidate if the current main branch and K009 leave a genuine guide spelling issue. Reconcile the joined PR first and respect the product pause. Limit the first run to one outstanding page plus its required change note. Replace the hard-coded arithmetic submission and checks with the pinned task, allowed files and trusted documentation checks. Use the saved worker pair, separate threads, and a fresh independent verdict on the exact candidate. Stop at the owner decision. If the issue is already fixed, skip it.

| Stage | Exit criterion |
|---|---|
| 0A | Prove local controls with no worker turns. Stop and report. |
| 0B1 | Normal real BUILD and CHECK both ways, plus a gate interruption. Separate approval. |
| 0B2 | Measure real interruption and timeout behavior. Separate approval. |
| 0B3 | Repeat one ambiguous crash case only if the result changes a decision. |
| 1 | Take one small authorized Kazma fix through independent review to the merge question before building the dispatcher. Then revisit abandoned sessions before unattended use. |
| 2 | Demonstrate priority, reordering, dependency checks, safe hold bypass, simultaneous starts, rescope, Pause and Stop on a fixture. |
| 3 | Two supervised overnight windows with no duplicate integration, unexplained stall or lost decision. |

If T3 cannot recover safely after one small remedy, retain supervised delegation plus the gate. No new platform project.

## Decisions still reserved for the owner

Before unattended use, decide Windows account isolation, permitted providers and reserve allowance, risk thresholds and whether requested-model-only evidence is acceptable. Record actual model as unknown when unavailable. Surface conflicting evidence. No exception to the parked project's strict trials is implied.

Before publication, decide whether one explicit question may cover both publishing and merging. Default to separate decisions. Deployment always needs its own approval. After Phase 2 consider local or genuinely private integration for dependent work. Never assume a branch on a public remote is private.
