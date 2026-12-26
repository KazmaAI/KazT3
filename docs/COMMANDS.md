# The commands

You do not need these for daily use: you talk to the Orchestrator, and it runs them. They are useful
when you want to look at something from a terminal, or to understand what the Orchestrator did.

From the program folder:

```powershell
.\native\kazt3.cmd status --settings "D:\MyKazT3\settings.json"
```

- Replace the path with your own KazT3 folder. `--settings` works before or after the command.
- Every command prints one JSON answer. In most, `outcome` says what happened, `who_next` whose move it is and
  `next` what to do.
- `kazt3.cmd COMMAND --help` shows the options. In the Orchestrator's texts `kaz` means this helper.
- With no command at all, `kazt3.cmd` opens the window.

**Leave the second half of this page to the Orchestrator while it is working.** Those commands move
work along, and the Orchestrator would not know that you ran them.

## Looking

These change neither your list nor your work.

| Command | Shows |
|---|---|
| `status [--task ID]` | where all work stands, or one task with its choices |
| `next` | what can start now, and why the rest cannot |
| `list` | the whole task list as text |
| `history [--task ID] [--limit N] [--kinds A,B] [--since DATE] [--full]` | what happened. `--full` includes every brief and result |
| `report [--since DATE]` | what was achieved, and the time it took |
| `overdue` | workers over their time limit |
| `limit` | providers at their limit |
| `flaky [--since DATE]` | CI checks that failed and then passed |
| `scout-status [--draft LIST]` | what SCOUT has looked at and what is left |
| `mode` | whether tasks start without asking |
| `clean --dry-run` | which working copies could be deleted |
| `check` | whether the settings and the list are valid |
| `doctor` | the health check: Git, folders, programs, switches |
| `detect --project PATH` | the checks proposed for a project: its own check before a push if it has one, else the usual commands of its tools. Needs no settings |

Dates are written `2027-01-15`.

## Your list

| Command | What it does |
|---|---|
| `add --title TEXT --kind fix\|finish\|new` | adds a task. Also `--criteria`, `--areas`, `--depends`, `--importance`, `--id`, `--after ID` or `--before ID`, `--owner-said` |
| `edit ID --owner-said TEXT` | changes a task. Takes the fields of `add` except `--id`, `--after` and `--before`, and also `--state` and `--order`. A draft that then has criteria and areas becomes ready |
| `import --source FILE` | adds the tasks of another list that yours does not have, as drafts |
| `postpone ID [--until DATE]` | sets a task aside |
| `resume ID` | brings it back |
| `skip ID [--cascade]` | leaves it out; `--cascade` also what needs it |
| `move ID --before ID` | changes the order |
| `done ID [--drop-run]` | marks it finished; `--drop-run` also gives up work in progress |

`--owner-said` holds your words, which are kept in the record. A new task is
`ready` only with criteria, areas and your words; otherwise it is a draft.

## Work in progress

| Command | What it does |
|---|---|
| `pause [--stop]` | starts nothing new; `--stop` also holds everything under way and lists the workers to stop. It does not stop them itself: the Orchestrator does, or you in T3 |
| `continue` | lifts a pause or a stop |
| `mode --run-until-blocked` or `--single` | keep going without asking, or ask before each new task |
| `prepare --task ID [--reuse RUN] [--force]` | starts a task: private copy and instructions for BUILD |
| `sent --run RUN --role ROLE --ref ID` | notes which worker was started |
| `gate --run RUN` | checks BUILD's work |
| `verdict --run RUN` | reads the reviewer's answer |
| `failed --run RUN --role ROLE --reason TEXT [--provider-limit]` | a worker ended without doing its work |
| `cancelled --run RUN --role ROLE` | a worker that had to stop has ended |
| `limit --provider NAME --clear` | a provider works again |
| `note TEXT` | remembers something for every later BUILD, in `notes.md` |

`ROLE` is `build`, `check`, `audit` or `scout`.

**Answering a parked task:** `decide --run RUN --reason TEXT` with exactly one of these:

| Choice | Meaning |
|---|---|
| `--continue` | try again with your answer |
| `--accept-finding N ...` | these points of the reviewer are fine as they are |
| `--allow-area PATH ...` | this run may also change these places |
| `--criteria TEXT` | say more exactly when it is done, for this run only |
| `--drop` | give this run up |

`status --task ID` lists the choices that fit, with the recommended one first.

`decide --run RUN --audit --reason TEXT` is different: it asks for a second review once CHECK has passed,
and also works on running or verified work. A parked task still needs one of the choices above.

## SCOUT

| Command | What it does |
|---|---|
| `scout-prepare [--draft LIST] [--tasks ID ...] [--max N]` | prepares a run over your drafts, 10 at a time unless you say otherwise |
| `scout-review --run RUN` | checks what SCOUT left and writes the proposal |
| `scout-accept --run RUN` | writes the proposal into the list: all of it unless you choose. Tasks become ready only with `--owner-said`; without it they stay drafts. Also `--only`, `--except`, `--set ID field=value`, `--use-proposal ID`, `--owner-said` |

## Publishing and merging

| Command | What it does |
|---|---|
| `batch` | combines verified tasks and gives the question to ask you |
| `publish --batch B [--owner-said TEXT]` | pushes the batch and opens its pull request |
| `ci --batch B [--rerun]` | reads what CI says; runs failed jobs again |
| `merge --batch B [--owner-said TEXT]` | merges the pull request. CI must be green, or the project must have none |
| `eject --batch B --task ID --reason TEXT` | takes one task out of a batch and sends it back to BUILD |
| `rework --task ID [--reason TEXT]` | sends a verified task back to BUILD on the newest target |
| `sync` | reads which pull requests were merged or closed, and updates the list |

Without your words, `publish` and `merge` are refused unless your
[settings](SETTINGS.md#publishing-and-merging) allow them to go ahead alone.

## Cleaning up

| Command | What it does |
|---|---|
| `clean` | deletes working copies no longer needed. Unsaved work is saved in your project's Git first |
| `clean --purge-abandoned-older-than DAYS` | also deletes that saved, given-up work when it is older. **This cannot be undone** |
