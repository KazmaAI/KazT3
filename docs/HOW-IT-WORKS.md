# How it works

For anyone who wants to understand KazT3 or change it. To use it, read the
[user guide](../native/README.md) instead.

## The parts

```mermaid
flowchart TB
    You([You]) <-->|plain words| O["Orchestrator<br/>an AI session in T3"]
    You --> W["KazT3 window"]
    O <-->|commands| K["Helper (kaz)<br/>holds every rule"]
    W <-->|commands| K
    O -->|starts through T3| B["BUILD<br/>writes the change"]
    O -->|starts through T3| C["CHECK, AUDIT<br/>review it"]
    O -->|starts through T3| S["SCOUT<br/>prepares drafts"]
    K <--> D[("Task list and record")]
    K <--> G["Your project's Git"]
    K <--> H["GitHub<br/>pull requests and CI"]
```

| Part | What it is |
|---|---|
| **Orchestrator** | an AI session that passes work around. It decides nothing about code and never writes or reviews any |
| **Helper** | an ordinary Python program with no AI in it. Every rule is here and not left to an AI's judgement. It does rely on the Orchestrator to pass on your words truthfully |
| **Workers** | AI sessions, each with one job and a private copy of your project |
| **Window** | setup, settings, and a view of what happened. It never starts work |
| **Record** | a database file in which every step is written |

The Orchestrator asks the helper what to do, does it, and tells the helper how it ended. Because the
state is in the record and not in the Orchestrator's memory, a new session can take over at any time.

## The way of one task

```mermaid
flowchart TD
    R["Ready task"] --> P["Private copy of your project"]
    P --> B["BUILD writes the change"]
    B --> G{"Gate: rules and tests"}
    G -->|fault found| B
    G -->|passed| C{"CHECK: another provider"}
    C -->|fault found| B
    C -->|passed| Q{"Risky?"}
    Q -->|yes| A{"AUDIT"}
    A -->|fault found| B
    A -->|passed| V["Verified"]
    Q -->|no| V
    G & C & A -->|only you can decide| X["Parked: waits for you"]
    X -->|your answer| Y["Goes on where it stopped"]
    V --> T["Batch: one pull request"]
    T --> I{"CI"}
    I -->|green| M["Merged: done"]
    I -->|still failing| B
```

1. **Prepare.** The helper picks work that can start: fixes and unfinished work first, nothing that waits
   for another task, and nothing that would change the same files as open work. It makes a private copy
   from the newest state of your target branch on the remote, or from your own branch if that has commits
   you have not pushed. Push those before you publish.
2. **Build.** BUILD reads its instructions from `.kaz/brief.md` in its copy, makes the change, and
   leaves its answer in `.kaz/result.json`.
3. **Gate.** The helper turns the work into a commit and checks it, the cheap rules first:
   - it is not the same as something already rejected, and not too big (then it is parked and you are asked);
   - it stays in the task's areas and changes no protected file;
   - it deletes no test, brings no links or nested repositories, and no word you forbade;
   - for a fix, if you set a command for single tests, its new test fails on the old code and passes on the new;
   - your test commands pass, run on a clean copy that holds only what is in the commit. The copy is a Git
     repository with your project's history, so a command may ask Git what changed since `{base}`. A command that
     fails in the same way without the change is not BUILD's fault: the task is parked and you are asked.
4. **Review.** CHECK gets that exact commit in a copy of its own and answers `PASS`, `FIX` or `HOLD`.
   It is told what the helper proved and what BUILD said it could not test, but not BUILD's own
   description of its work. AUDIT works the same way.
5. **Repair.** Findings go back to BUILD, three times unless you chose fewer; then you are asked. Every new version goes through the gate
   and the review from the start.
6. **Publish.** Verified tasks are combined into one branch and one pull request, so CI runs once. If CI
   keeps failing, the task that broke it can be taken out and repaired.
7. **Merge.** With your yes; or alone if you turned that on, the batch is routine and CI is green.

## What the helper insists on

- BUILD and its reviewers are never the same provider.
- Only work that passed the gate and the review can be published. Its changes are put on the newest target
  branch as new commits, and tested again if tasks were combined or the target has moved.
- The helper never moves your own branches and never edits your project's files.
- A stuck task is parked alone. The others go on.
- KazT3 never deploys. If your project deploys by itself after a merge, keep automatic merging off.

**What it cannot promise.** Workers run with full access to your computer. They are told to stay in
their copy, and the helper notices and reports when your project folder changes while one is at work,
but it cannot stop them. It controls which work is accepted, not what a worker can touch.

## Where things are kept

In your KazT3 folder:

| File or folder | Holds |
|---|---|
| `settings.json` | [every setting](SETTINGS.md) |
| `tasks.csv` | the task list. Dated copies of earlier versions are beside it |
| `record.db` | every step, never rewritten |
| `notes.md` | what every later BUILD should know about the project |
| `orchestrator.md`, `claude-settings.json` | the Orchestrator's instructions, and Claude's settings for it |
| `work/` | the private copies. Safe to delete with `clean` |
| `scout/` | SCOUT's proposals |
| `setup.json` | how far the setup window got |
| `debug.log`, `exchanges/` | only if you turned them on |

In your project's Git, under names that ordinary Git commands do not show as branches:

| Name | Holds |
|---|---|
| `refs/kazt3/<task>-r<revision>` | work of one task that passed the gate |
| `refs/kazt3/batch/<batch>` | combined work of an open batch |
| `refs/kazt3/target/<branch>` | the remote's newest target branch |
| `refs/kazt3/abandoned/…`, `refs/kazt3/rework/…` | work that was given up or sent back, so that nothing is lost |

## The code

Everything is in `native/`. It uses only Python's standard library.

| File | Does |
|---|---|
| `kaz.py` | the commands, the gate, reviews and decisions |
| `tasks.py`, `listing.py` | the task list, what can start, and changes to it |
| `intake.py` | reads lists of other shapes |
| `delivery.py`, `host.py` | batches, pull requests and CI; Git remote and GitHub |
| `scout.py`, `audit.py` | the SCOUT and AUDIT workers |
| `record.py` | the database |
| `workers.py`, `guidance.py` | providers at their limit; advice for parked tasks |
| `cleanup.py` | deletes working copies |
| `debug.py`, `exchanges.py` | the debug log and the kept inputs and outputs |
| `panel.py`, `panel_logic.py` | the window, and what it does without a screen |
| `orchestrator/` | the instructions: [Orchestrator](../native/orchestrator/INSTRUCTIONS.md), [workers](../native/orchestrator/WORKER.md), [setup in T3](../native/orchestrator/SETUP.md), [how T3 delegates](../native/orchestrator/T3-DELEGATION.md) |

The decisions behind the design are in the [plan of record](../native/PLAN.md).

## Changing the code

The tests use real Git and made-up projects. They need no AI and no T3. From `native/`:

```powershell
py -3 -I -B test_kaz.py
```

There is one test file for each large part: `test_kaz.py`, `test_tasks.py`, `test_intake.py`,
`test_record.py`, `test_scout.py`, `test_delivery.py` and `test_panel.py`. Together they
take about half an hour one after another, and they can run side by side.
