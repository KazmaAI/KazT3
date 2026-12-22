# KazT3

Run approved Kazma maintenance tasks in T3 until work genuinely needs the owner. One workflow per task, a Git and test gate, and short Markdown role instructions. The Coordinator helps the owner plan. Routine routing should require no AI coordinator.

**Automatic handoff passed in both directions on disposable fixtures.** See [live defect and recovery results](evidence/LIVE-PAIR-02.md) and [offline controls](evidence/PHASE-0A.md). No workflow is installed in the normal T3 home.

1. [Plan and decisions](PLAN.md) explains the design and what remains open.
2. [Execution process](EXECUTION.md) defines how tasks, evidence and decisions move.
3. [Phase 0 acceptance plan](PHASE-0.md) defines the next experiment. Its rules supersede earlier proposals.
4. [Evidence and independent Opus reviews](reviews/README.md) preserve why we chose this approach.

Keep this repository private. KazLoop stays parked. No runtime dependency, automatic import or shared execution state.

## Select a worker pair

From PowerShell in this folder, run `.\roles.cmd menu` to choose the pair. All settings commands run locally without calling a provider.

| Command | Effect |
|---|---|
| `.\roles.cmd` | Show the saved choice |
| `.\roles.cmd build opus` | Claude Opus 5.6 builds and Codex Astra 6.3 Medium checks (default) |
| `.\roles.cmd build astra` | Astra builds and Opus checks |
| `.\roles.cmd check opus` | Assign Opus to CHECK and Astra to BUILD |
| `.\roles.cmd swap` | Exchange roles |

The local preference lives in `%LOCALAPPDATA%\KazT3\trials\builder.txt`. Choosing either role sets the other to the independent provider. Gemini is unavailable and selecting it leaves the saved configuration unchanged. The original live receipts refer to Opus 5.5. Opus 5.6 is the new requested model and has not run through this workflow yet.

T3 creates a fresh thread and separate Git worktree for each role. The workflow passes the submitted change, commit and test context to CHECK. Planning conversations stay separate. There is no existing chat selector, GUI or live AUDIT role. Codex BUILD uses native automatic review in its writable workspace. Claude BUILD accepts edits. CHECK uses approval-required mode and is instructed to use no tools.

The fixture runner's `--pair` reads the saved pair. `--reverse` swaps it once without saving. Named crash and review probes retain fixed provider directions for reproducibility. Each live invocation requires an unused external grant with the selected mode, exact revision, profile digest, start limit and exact `roles` object from `roles.assignment(directory, mode)`. Changing preferences does not redirect a running task. Running without arguments performs the offline refusal check only. A preset does not authorize spending or open the real backlog.

## Offline repair verification

The [earlier dedicated-profile trial](evidence/LIVE-PAIR-01.md) records the supervised recovery that motivated the automatic handoff fixes.

See the [Opus follow-up and offline verification](evidence/OPUS-04-RECHECK.md) for the exact revisions, test results and remaining limits.

On Windows, run `py -3.14 -I -B test_repairs.py` for the gate regressions, `py -3.14 -I -B trial.py` for the synthetic refusal and `py -3.14 -I -B test_trial.py` for the interrupted preparation test. Repeat with Python 3.15. The simulated adapter supplies independent SQLite evidence in a separate directory. It never edits the gate or T3's database.

The historical 0B1 allowance is closed. A future trial would need an external, revision-bound grant and dedicated sign-ins. This repository ships neither. See [Phase 0](PHASE-0.md).

To reproduce 0A on Windows with T3 Code Beta, Git and CPython 3.14 installed, run `py -3.14 -I -B phase0.py` from here. The runner creates a new disposable directory, starts and interrupts only its own server, leaves evidence in that directory and exits. Do not install the fixture workflow or run its internal scripts directly. This is a test harness, not a production dispatcher.
