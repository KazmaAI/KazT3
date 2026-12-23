# KazT3 quick start

KazT3 works through your task list with several AI workers. One AI session in the T3 Code app, the
**Orchestrator**, hands out the work. A small helper on your computer holds the rules and keeps a
record of every step. The KazT3 window is where you set things up and look at what happened.

The window never starts work. Work starts when you tell the Orchestrator to.

## What you need

- Windows with Python 3.10 or newer (with "tcl/tk", which the installer includes by default)
- Git
- T3 Code: <https://t3.codes/download>
- Two AI providers, installed and signed in (for example Claude Code and Codex), because the one
  that reviews a change must not be the one that wrote it

There is nothing else to install. The window tells you what is missing and how to get it.

## First run

Double-click `kazt3.cmd`. The window walks you through eight steps:

1. **Check this computer.** What is installed, what is missing.
2. **Your project.** Pick its folder (a Git repository) and the branch work is meant for.
3. **KazT3 folder.** Everything KazT3 creates lives in this one folder, outside your project.
4. **Tests.** KazT3 reads how your project is tested. Check the commands and confirm them.
5. **Workers.** Which provider and model builds, checks and audits.
6. **Rules.** Protected files, words that must never be published, limits and switches.
7. **Task list.** Import the list you have, or start from the example. See what blocks each task
   and fix it in place. Your original list is only read.
8. **Orchestrator.** Buttons do what they safely can. Anything that changes T3 is shown to you
   first. Signing in, and starting the session with Full access, only you can do.

You can close the window at any point after step 3; it carries on where you left off.

**About Full access.** The Orchestrator and its workers need it to edit and test with nobody
watching. It lets them reach anything your Windows account can. KazT3 controls which work is
*accepted*, not what a worker can touch.

## Daily use

In T3, open the Orchestrator session and say what you want:

| You say | It does |
|---|---|
| Start | proposes the next task and waits for your yes |
| Run until blocked | keeps going; parks only what needs you |
| Status, Why?, History | tells you where things stand, from the record |
| Skip, Postpone, Resume, Move | changes the queue |
| Pause, Stop, Continue | holds and releases the work |

Open `kazt3.cmd` when you want to look or change something:

- **Overview:** what can start, what waits and why, what needs you.
- **Tasks:** edit, confirm, reorder, postpone, resume, mark done. A task runs only when its state
  is `ready` and it says when it is done and which folders it may change.
- **Settings:** everything from setup, plus a health check.
- **Log:** failures, holds and decisions, newest first.
- **Cleanup:** removes working copies you no longer need, after showing you which.

## Good to know

- Your KazT3 folder holds `settings.json`, `tasks.csv`, `record.db`, notes and the working copies.
  The one thing kept elsewhere is a one-line note of where that folder is
  (`%APPDATA%\KazT3\home.txt`). The clean Claude profile for the Orchestrator has its own folder.
- You can open `tasks.csv` in a spreadsheet. Save it as "CSV UTF-8". The window keeps dated copies
  of earlier versions beside it.
- Helper commands work from a terminal too, for example
  `kazt3.cmd status --settings "<KazT3 folder>\settings.json"`.
- After updating KazT3, open **Setup → Orchestrator** and copy the instructions again if it says
  they are out of date.
