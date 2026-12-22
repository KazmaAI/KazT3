# Execution process

This is the intended operating contract. No commands below are installed yet.

## Select

The owner and Coordinator maintain `G:\KazmaMemory\Kazma\LIST.md`. The workflow reads it without editing it. Use a fixture until authorized. Required fields are ID, title, kind, state, order, explicit integer rev, dependencies, affected areas, risk and acceptance criteria. Keep value, impact and effort visible. Missing eligibility information blocks that item.

1. Read the header control and T3 run history. Pause forbids new launches. Stop also requests cancellation of active runs. Recheck before each worker and effect, cancel a launch that races Stop. Never assume cancellation proves termination.
2. If the last generated status refers to missing T3 runs, stop and reconcile before regenerating. Refuse overlapping dispatcher selections. Begin with serial selection.
3. Respect postponement and owner order within tiers. Fixes and unfinished work precede features. Skip unresolved dependencies and conflicts. Continue only demonstrably independent work around holds. Do not treat a pending merge as integrated.
4. Snapshot task criteria and base. Use the run key `<task>/<rev>`. Refuse any active run of that task across revisions. Only an explicit revision increase authorizes a new run after rescope or retry. Check the snapshot before each stage. Changed scope stops the old run. Reordering alone affects the next selection.

## Execute

Use a worker clone with separate disposable worktrees and a gate-only integration clone. Disable accidental pushes. Under a shared Windows account these are operational conventions, not a security boundary. No release credentials in fixtures.

- **BUILD** receives the task, permitted scope, base and criteria. Edit the assigned files and submit the exact run, base and allowed paths. The gate creates the candidate commit. Preserve unsubmitted edits on hold. Record each attempt separately. Never let the builder certify its own result.
- **Gate** matches provider evidence and budget before committing, persists the intent and candidate ID, then checks base ancestry, scope, clean state, protected files, removed tests and private references in commits and diffs. Use a trusted test definition outside the worker tree. A missing commit or required test is a hold. Repeat a failed test once on the same commit. Conflicting results mean flaky, no repair charged.
- **CHECK** receives a fresh thread and clean worktree at the frozen candidate, criteria and gate evidence. No builder conversation. Require PASS, FIX or HOLD with exact commit and findings. Verify HEAD and tracked content again afterward.
- **AUDIT** uses another fresh reviewer when required by owner, task risk, sensitive paths or CHECK. Only raise risk automatically. Security, data, architecture, dependency and migration changes qualify.
- **Repair** returns actionable findings to BUILD. Repeat gate and fresh reviews after every change. Three repairs maximum across all stages. Hold on exhaustion or unclear evidence.

For this pilot use raw replies with strict JSON validation and bind them to completed provider turns. Avoid correction turns. Use native agent results with explicit permission settings and timeouts. Inspect failure using T3 agent.try if supported. A known pre-start refusal may select an authorized fallback. Otherwise look for a valid finished candidate first. Only retry within budget with proven workspace separation and a single gate-controlled promotion path. Hold on unresolved effects. Never replay a publication or deployment blindly. Two consecutive environment failures pause the pipeline.

## Decide and verify

Prepare and test merge commit M with target and candidate as parents in the integration clone. Ask one merge question at a time. Bind approval to M, action, task and revision. Revalidate live criteria, candidate and target immediately before applying. A changed target needs a new tested M and approval. Require a fresh CHECK for a changed candidate, conflict or overlapping target edits. Reuse an unchanged review only under approved policy.

On recovery check the originally approved merge on the trusted target before evaluating current controls. Record an existing effect without writing again. Apply a new change only against the expected previous target. Verify the result in Git. Protected-main delivery must be settled before real use, including tree equality if the host creates a different merge commit. Deployment is separately approved against the actual integrated revision.

Generate STATUS.md from T3. Each card shows task ID and title, role, provider, verdict, evidence, suggested resolution and any single decision needed. No raw transcripts, credentials or internal paths in public changes.
