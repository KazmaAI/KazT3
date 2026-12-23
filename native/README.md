# KazT3 quick start

KazT3 works through your task list with several AI workers. One AI session in the T3 Code app, the
**Orchestrator**, hands out the work. A small helper on your computer holds the rules and keeps a
record of every step. The KazT3 window is where you set things up and see what happened.

The window never starts work. Work starts when you tell the Orchestrator to.

## Install

You need:

- Windows with Python 3.12 or newer (with "tcl/tk", which the installer includes by default)
- Git (2.40 or newer if you want KazT3 to publish your work)
- T3 Code: <https://t3.codes/download>
- Two AI providers, installed and signed in (for example Claude Code and Codex), because the one
  that reviews a change must not be the one that wrote it
- To publish as pull requests: a GitHub repository set up as a Git remote, and the GitHub CLI
  (<https://cli.github.com>), signed in once with `gh auth login`

Put the KazT3 folder anywhere. There is nothing else to install. Double-click `native\kazt3.cmd`;
the window tells you what is missing and how to get it.

## First run

The window walks you through nine steps:

1. **Check this computer.** What is installed, what is missing.
2. **Your project.** Pick its folder (a Git repository) and the branch work is meant for.
3. **KazT3 folder.** Everything KazT3 creates lives in this one folder, outside your project.
4. **Tests.** KazT3 reads how your project is tested. Check the commands and confirm them.
5. **Workers.** Which provider and model is the Orchestrator, and which build (BUILD), review
   (CHECK) and prepare your list (SCOUT). You can also set each worker's time limit and access.
6. **Rules.** Protected files, words that must never be published, limits and switches.
7. **Delivery.** Where finished work is published and when you are asked. See below.
8. **Task list.** Import the list you have, or start from the example. See what blocks each task
   and fix it in place. Your original list is only read.
9. **Orchestrator.** Buttons do what they safely can. Anything that changes T3 is shown to you
   first. Signing in, and starting the session with Full access, only you can do.

You can close the window at any point after step 3; it carries on where you left off.

**About Full access.** The Orchestrator and its workers need it to edit and test with nobody
watching. It lets them reach anything your Windows account can. KazT3 controls which work is
*accepted*, not what a worker can touch.

## Preparing your list

A task runs only when it says when it is done, names the folders it may change, and its state is
`ready`. An imported list often lacks the first two. You can fill them in yourself on the **Tasks**
tab, or let KazT3 propose them:

1. Tell the Orchestrator **prepare the list**. A read-only worker (SCOUT) reads your project.
2. The Orchestrator gives you the result. The Tasks tab has a button that opens the full proposal.
3. Answer with what you accept and what to change. Only what you approve becomes ready.

What you wrote yourself is kept unless you ask for SCOUT's text instead.

## Daily use

In T3, open the Orchestrator session and say what you want:

| You say | It does |
|---|---|
| Start | proposes the next task and waits for your yes |
| Run until blocked | keeps going; sets aside only what needs you |
| Prepare the list | has SCOUT propose the missing details |
| Publish, Merge | combines verified work and asks you; merges once CI is green |
| Status, Why?, History | tells you where things stand, from the record |
| Skip, Postpone, Resume, Move | changes the queue |
| Pause, Stop, Continue | holds and releases the work |

A task that needs your decision waits alone. The others carry on.

Open `kazt3.cmd` when you want to look or change something:

- **Overview:** what can start, what needs you, the batches and what each waits for, and whether
  work is paused.
- **Tasks:** edit, confirm, reorder, postpone, resume, mark done.
- **Settings:** everything from setup, plus a health check.
- **Log:** filter by task, by kind (failures and holds, decisions, everything) and by date.
- **Reliability:** work that is late or on hold, and CI checks that fail and then pass.
- **Cleanup:** removes working copies you no longer need, after showing you which.

## Delivery

Verified tasks are combined into a **batch** and published as one pull request, so CI runs once for
all of them. On the Delivery step (also in Settings) you choose:

- which Git remote to publish to, and how branch names start;
- when you are asked before publishing: once for each batch, for every task, or never;
- how many tasks a batch holds, and an optional check to run before anything leaves your computer;
- whether routine fixes are merged automatically (off unless you turn it on), and how to merge;
- how many times a failed CI job is run again, and which checks must pass.

Without a Git remote nothing is published; verified work stays saved in your project's Git.
KazT3 never deploys anything. If your project deploys by itself after a merge, keep automatic
merging off.

## Cleaning up

The **Cleanup** tab shows which private working copies can go and why the others stay, then removes
them when you confirm. Accepted work is already saved in your project's Git.

## Uninstall

**Settings → Files and removal** shows the three things KazT3 keeps outside your project:

- a one-line note of where the KazT3 folder is (`%APPDATA%\KazT3\home.txt`);
- the Orchestrator's clean profile folder;
- the copies of T3's settings made before KazT3 added anything to T3.

**Remove KazT3** lists exactly what it will delete before it deletes anything. The note always
goes. The profile folder goes only if you tick it, and only if KazT3 created it. The task list,
record and settings go only if you tick them and confirm a second time; other files of yours in
that folder stay. Your project and T3's settings are never deleted.

Then, by hand: remove the KazT3 project and the KazT3 Orchestrator provider in T3, and delete the
program folder.

## Good to know

- Your KazT3 folder holds `settings.json`, `tasks.csv`, `record.db`, notes and the working copies.
- You can open `tasks.csv` in a spreadsheet. Save it as "CSV UTF-8". The window keeps dated copies
  of earlier versions beside it.
- Helper commands work from a terminal too, for example
  `kazt3.cmd status --settings "<KazT3 folder>\settings.json"`.
- After updating KazT3, open **Setup → Orchestrator** and copy the instructions again if it says
  they are out of date.
