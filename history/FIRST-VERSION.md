# KazT3

Run a small CSV backlog in a private Git clone with fresh T3 worker threads. The local dispatcher selects work and waits for each native workflow. No AI coordinator is needed. [Roadmap](ROADMAP.md) · [Migration guide](MIGRATE.md) · [Template](../templates/tasks.csv) · [Results](../evidence/LAB.md).

## Open the desktop window

```powershell
cd "<the KazT3 program folder>"
.\kazt3.cmd gui
```

Select **New clone** to copy a trusted local Git project into a new directory or **Browse** to select an existing KazT3 lab clone. **Migrate…** imports an old list as a separate draft CSV. Double-click a row to edit it, postpone work or change order. Save settings before running. Pause and Resume control the dispatcher. The application never pushes, merges or deploys.

Run `.\kazt3.cmd status` to inspect the connected project without starting workers. With no project selected, create a fresh lab using a new folder. The built-in example includes an unresolved owner decision.

The [desktop workflow demonstration](../evidence/desktop-pc01/README.md) records the separate native T3 run, its reviewed commit and merged draft PR. Its archived files are inactive.

```powershell
.\kazt3.cmd init G:\Scratch\FreshLab
.\kazt3.cmd use --build haiku --check luna --audit luna5 --budget 12
.\kazt3.cmd status
.\kazt3.cmd run
```

Run starts live workers. The budget applies per invocation. The runner reserves headroom for a native retry at each role and checks observed turns and auxiliary generation. It cannot impose an external billing limit. Reopening an unresolved assignment with a bumped revision is a new authorization. Check for old workers and completed work first.

## Requirements and worker choices

- Windows, Git, Python 3.14 with Tk, T3 Code Beta 0.1.17 with its pinned retry module, Sonar CLI and the dedicated Claude and Codex subscription profiles from Phase 0. No automatic credentials import. A fresh machine needs its own setup.
- Choose **Models** in the window to set BUILD, CHECK and AUDIT separately. Select a model and effort, then save. Restore defaults returns to Haiku 4.5, Luna 6 Low and Luna 5.6 Low. Saving starts no workers. JSON changes always require AUDIT.
- Each role uses a different model. Two effort settings for the same model count as one. BUILD needs a separate provider from both reviewers. CHECK and AUDIT can share a provider in separate threads.
- Run `.\kazt3.cmd models` for the local catalog and CLI keys. For example `.\kazt3.cmd use --build astra --check haiku --audit sonnet-medium` saves settings on the connected lab. A star is a conservative opt-in policy for additional selections. Omit the star when entering a key. Confirm the exact selection in the GUI or use `--premium` on the run command.
- The catalog includes Claude Haiku, Sonnet, Opus and Fable, Codex Luna, Astra, Sol and Terra, and Gemini Flash, Helium, Carbon, Neon, Argon and Hydrogen. These are configured choices. Only the original default trio has completed the low-cost lab run. T3 receives the selected options. Receipts must identify the requested model, but effort may not be independently reported.
- Gemini uses T3's Antigravity driver and a separate home. Run `.\kazt3.cmd login-gemini` to sign in interactively. Every selected Gemini ID must appear in that profile's model list before dispatch. Grok Build uses T3's Cursor connection. No verified connection and model list are available for this lab, so it stays disabled.
- There is one active dispatcher per Windows account. Status and settings live under LocalAppData in KazT3/desk. The selected list is the source of task intent. Each project keeps private per-revision receipts locally. Review-only branches appear under kazt3/. Run `git diff main kazt3/L001-r2` inside the current example clone to see the shipping fix.
- The supported scope is a single small Markdown, TXT or JSON file. The host verifies the candidate through a declarative check, then creates a local review branch only after all required verdicts match. It never executes code supplied by the list. Do not connect secrets or a production project.

## Earlier experiments

The following Phase 0 commands operate on the original arithmetic fixture. Its roles and grant format are independent of the desk.

**Automatic handoff passed in both directions on disposable fixtures.** See [live defect and recovery results](../evidence/LIVE-PAIR-02.md) and [offline controls](../evidence/PHASE-0A.md). No workflow is installed in the normal T3 home.

1. [Plan and decisions](PLAN.md) explains the design and what remains open.
2. [Execution process](EXECUTION.md) defines how tasks, evidence and decisions move.
3. [Phase 0 acceptance plan](PHASE-0.md) defines the next experiment. Its rules supersede earlier proposals.
4. [Evidence and independent Opus reviews](../reviews/README.md) preserve why we chose this approach.

Keep this repository private. KazLoop stays parked. No runtime dependency, automatic import or shared execution state.

## Select a Phase 0 worker pair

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

The [earlier dedicated-profile trial](../evidence/LIVE-PAIR-01.md) records the supervised recovery that motivated the automatic handoff fixes.

See the [Opus follow-up and offline verification](../evidence/OPUS-04-RECHECK.md) for the exact revisions, test results and remaining limits.

On Windows, run `py -3.14 -I -B test_repairs.py` for the gate regressions, `py -3.14 -I -B trial.py` for the synthetic refusal and `py -3.14 -I -B test_trial.py` for the interrupted preparation test. Repeat with Python 3.15. The simulated adapter supplies independent SQLite evidence in a separate directory. It never edits the gate or T3's database.

The historical 0B1 allowance is closed. A future trial would need an external, revision-bound grant and dedicated sign-ins. This repository ships neither. See [Phase 0](PHASE-0.md).

To reproduce 0A on Windows with T3 Code Beta, Git and CPython 3.14 installed, run `py -3.14 -I -B phase0.py` from here. The runner creates a new disposable directory, starts and interrupts only its own server, leaves evidence in that directory and exits. Do not install the fixture workflow or run its internal scripts directly. This is a test harness, not a production dispatcher.
