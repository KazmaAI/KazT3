# KazT3 plan of record

Decided with the owner on 23 December 2026. This replaces every earlier plan in this repository.
The product name is KazT3.

## What it is

One Orchestrator session in the owner's T3 desktop runs a task list. It delegates the work to
other providers, shows every handoff, answers any question about the work, and keeps going
when the owner leaves. It is a general tool: a user points it at a project folder and a task
list and starts. Nothing in the code may name a particular project, folder, account or person.

## Parts

| Part | What it does | Files |
|---|---|---|
| Orchestrator | An AI session (Claude, clean profile) that routes only. Never builds or reviews. Reads the record before it answers. | `native/orchestrator/` |
| Workers | Four roles: BUILD, CHECK, AUDIT and SCOUT, started through T3 delegation on other providers, each in a private working copy. | started by the Orchestrator; `native/audit.py`, `native/scout.py` |
| Helper | Deterministic commands the Orchestrator calls. Holds every hard rule. Standard library only. | `native/kaz.py`, `native/delivery.py`, `native/host.py`, `native/cleanup.py`, `native/minimum.py` |
| Tasks | The task list format, validation, selection, and edits (postpone, resume, move). List intake from an existing list. | `native/tasks.py`, `native/intake.py` |
| Record | One local SQLite file with every step. Only the helper writes it. Any agent can report or take over from it. | `native/record.py` |
| Panel | One window: first-run setup wizard, every setting, list migration and analysis, and the list of failures and holds. Never runs work. | `native/panel.py`, `native/panel_logic.py`, `native/kazt3.cmd` |

A seam separates the Orchestrator and helper from how a worker is started. Today that is T3
delegation. Nothing in the helper may depend on T3.

## One home folder

Everything the tool creates lives under one folder the user chooses (`home` in settings):

```
<home>/settings.json     the user's settings
<home>/tasks.csv         the task list the tool runs
<home>/record.db         the record
<home>/notes.md          project notes learned from finished tasks, given to later workers
<home>/work/<task>-r<rev>-<run>/build      BUILD's private working copy
<home>/work/<task>-r<rev>-<run>/review-N   the reviewer's private copy
```

Nothing valuable lives only in a working copy: accepted work is saved into the project's own
Git (`refs/kazt3/<task>-r<rev>`) at the gate. So a working copy is always safe to delete, and
`kaz clean` removes what is finished or dropped and says what it kept and why.

## Install and setup must be smooth

Owner requirement: the product must not fall short at setup. A new user runs one launcher and
a window walks them through everything; nothing requires editing a file by hand.

1. One launcher (`kazt3.cmd`) checks what is needed (Python, Git, T3, signed-in providers) and
   says plainly what is missing and how to get it.
2. First run opens a wizard: choose the project folder (browse), choose or accept the home
   folder, test commands are detected and shown for confirmation, choose a model per role
   from what T3 offers, set the rules and switches with sensible defaults.
3. List migration in the same window: pick an existing list in any supported shape, see the
   blockers report in its three groups, correct rows in place, save the list the tool runs.
4. Orchestrator setup from the window: register the home folder with T3, place the
   Orchestrator's instructions, and show the one step only the user can do (sign-in).
5. Any feature that needs setup gets its setup in this window, with a clear state
   (ready, needs you, not set up) and one button.
6. A log tab shows failures, holds and decisions from the record, newest first.

## How one task flows (Orchestrator-driven)

1. `kaz next` lists what can start now and why the rest cannot.
2. `kaz prepare --task ID` makes the working copy, writes BUILD's instructions to
   `<build>/.kaz/brief.md`, records the step, and prints a short result: run id, folder, role, model.
3. The Orchestrator delegates to BUILD with one line: follow `.kaz/brief.md` in that folder.
   BUILD writes its own result to `<build>/.kaz/result.json` (`summary`, `regression_tests`, `blocked`).
4. `kaz gate --run RUN` reads that result, builds the candidate commit, runs every check, and
   prints either "send back to BUILD" (with the findings already written into a new brief),
   "ready for CHECK" (with the reviewer's folder and brief), or a hold.
5. The Orchestrator delegates to CHECK the same way. CHECK writes `.kaz/result.json`
   (`commit`, `verdict`, `findings`).
6. `kaz verdict --run RUN` decides: verified, back to BUILD, or parked for the owner.

The `.kaz/` folder is never part of a candidate. Run state between commands is kept by the
helper under the run's work folder and in the record, never in the Orchestrator's memory.
The Orchestrator never reads code or diffs; every command prints a short card-ready answer.

## Commands the Orchestrator can call

Each answers with one JSON object. `--settings` may come before or after the command.

| Group | Commands |
|---|---|
| Tasks | `next`, `list`, `prepare --task ID [--reuse RUN] [--force]`, `status [--task ID]`, `history [--task ID] [--limit N] [--kinds A,B] [--since DATE] [--full]` (never `--full` by the Orchestrator), `report [--since DATE]` |
| Runs | `sent --run R --role build\|check\|audit\|scout --ref T`, `failed --run R --role build\|check\|audit\|scout --reason TEXT [--provider-limit]`, `cancelled --run R --role build\|check\|audit\|scout`, `overdue`, `gate --run R`, `verdict --run R` |
| Owner decisions | `decide --run R (--accept-finding N... \| --allow-area PATH... \| --criteria TEXT \| --continue \| --drop \| --audit) --reason TEXT`, `pause [--stop]`, `continue`, `mode [--run-until-blocked \| --single]`, `note TEXT` |
| List | `add --kind fix\|finish\|new [--title TEXT] [--criteria TEXT] [--areas PATH...] [--depends ID...] [--owner-said TEXT] [--id ID] [--after ID \| --before ID]`, `edit ID [--title TEXT] [--kind K] [--criteria TEXT] [--areas PATH...] [--depends ID...] [--owner-said TEXT] [--state ready\|postponed\|decision\|done\|draft] [--order N]`, `import --source FILE [--owner-said TEXT]`, `postpone ID [--until DATE]`, `resume ID`, `move ID --before ID`, `skip ID [--cascade]`, `done ID [--drop-run]` |
| SCOUT | `scout-prepare [--draft LIST] [--tasks ID...] [--max N]`, `scout-review --run R`, `scout-accept --run R [--only ID...] [--except ID...] [--set ID field=value...] [--use-proposal ID[:field]...] [--owner-said TEXT]`, `scout-status [--draft LIST]` |
| Delivery | `batch`, `publish --batch B [--owner-said TEXT]`, `ci --batch B [--rerun]`, `eject --batch B --task ID --reason TEXT`, `rework --task ID [--reason TEXT]`, `merge --batch B [--owner-said TEXT]`, `sync`, `flaky [--since DATE]` |
| Providers | `limit [--provider NAME [--clear]]` |
| Housekeeping | `clean [--dry-run] [--purge-abandoned-older-than DAYS]`, `check`, `doctor`, `detect --project PATH` (setup) |

Owner vocabulary the Orchestrator understands: Start, Yes, Run until blocked, Add a task, Change a
task, Why?, Skip, Resume, Pause, Stop, Continue, Status, List, History.

## Rules

- A task that needs the owner is parked alone. Everything else continues unless it depends on
  the parked task or would change the same areas. A setting (`features_wait_for_fixes`) restores
  the stricter rule where new features wait while any fix is stuck.
- Fix and finish before new. Smaller order first. The owner can postpone, resume and move.
- BUILD and CHECK on different providers. Any change to a candidate cancels earlier verdicts.
  Three repairs at most. A worker never plays two roles on one task and never picks its reviewer.
- A fix needs a test that fails on the base and passes on the candidate.
- Only the gate creates a candidate. Only a candidate that passed gate and review can be published.
- Publishing asks the owner once per batch (setting: per batch, per task, automatic).
  Auto-merge is one switch, off by default, routine fixes only.
- Words the user lists as never-publish must not appear in diffs, messages, branch names or PR text.
- Every Orchestrator message is an update card: task ID and full title, outcome or stage, what
  changed, who acts next, what happens next. For a blocker: cause, one recommended action,
  consequence. Raw ids stay in History.
- No new safety layer unless a real failure on a real task shows it is needed.

## Stages, each proven on a real task

1. The Orchestrator finishes one task: clean profile, instructions, delegation into a private copy, record.
2. Conversation and takeover: status, report, history, postpone, resume, move; a different agent continues from the record.
3. List intake: analyse an existing list, convert it, report blockers, the owner corrects once.
4. Run until blocked: several tasks in parallel, parking, continuing unattended, shifting providers near limits.
5. Delivery: one leading PR per batch, CI once, flaky failures re-run, a failing piece removed.
6. Panel, log, cleanup, merge switch, cost per task.
7. Daily use on the owner's project, then packaging for any user.

## Conventions for builders

- Python standard library only. Readable code with short comments that say why. No project names.
- Every behaviour has an offline test using real Git and synthetic fixtures. Never copy the owner's
  private lists, notes or project content into this repository or its tests.
- Run tests with `py -3.14 -I -B <test file>` from `native/`.
- Do not commit, push, start T3 workers, or change anything outside `native/` unless told to.
- Existing behaviour and its 31 tests in `native/test_kaz.py` must keep passing or be updated with reason.
