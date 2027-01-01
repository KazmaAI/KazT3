# KazT3 quick start

KazT3 works through your task list with several AI workers. One AI session in the T3 Code app, the
**Orchestrator**, hands out the work and tells you what happened. A small helper on your computer
holds the rules and keeps a record of every step. The KazT3 window is where you set things up and
look at what happened.

More pages: [when something is wrong](../docs/TROUBLESHOOTING.md) ·
[every setting](../docs/SETTINGS.md) · [the commands](../docs/COMMANDS.md) ·
[how it works](../docs/HOW-IT-WORKS.md).

The window never starts work. Work starts when you tell the Orchestrator to.

## Who does what

The Orchestrator only passes work around. It never writes or reviews code. It has four kinds of
workers:

| Worker | What it does |
|---|---|
| **BUILD** | writes the change in its own private copy of your project |
| **CHECK** | reviews that change; it is always a different AI provider from BUILD |
| **AUDIT** | a second review after CHECK, for some tasks: what else could break, and whether the tests prove anything |
| **SCOUT** | reads your project and proposes "done when" and areas for draft tasks; it changes nothing |

You choose when **AUDIT** looks:

- **For risky work** (the default): the task is marked risky, or the change touches sensitive files
  (sign-in, security, dependencies, build, database) or is bigger than a routine change.
- **For every task**: costs one more worker start per task.
- **Never by itself**: only when you ask for it ("have T003 audited").

AUDIT may not use BUILD's provider, unless it is set to never run by itself.

## Install

You need:

- Windows with Python 3.12 or newer (with "tcl/tk", which the installer includes by default)
- Git (2.40 or newer if you want KazT3 to publish your work)
- T3 Code: <https://t3.codes/download>
- Two AI providers, installed and signed in (for example Claude Code and Codex), because the one
  that reviews a change must not be the one that wrote it
- To publish as pull requests: a GitHub repository set up as a Git remote, and the GitHub CLI
  (<https://cli.github.com>), signed in once with `gh auth login`

Put the KazT3 program folder anywhere. There is nothing else to install. Double-click
`native\kazt3.cmd`; the window tells you what is missing and how to get it.

## First run

The window walks you through nine steps:

1. **Check this computer.** What is installed, what is missing.
2. **Your project.** Pick its folder (a Git repository) and the branch work is meant for.
3. **KazT3 folder.** Everything KazT3 creates lives in this one folder, outside your project.
4. **Tests.** KazT3 reads how your project is tested. Check the commands and confirm them.
5. **Workers.** Provider and model for each role, time limits, access, and when AUDIT looks.
6. **Rules.** Protected files, words that must never be published, shared folders, limits and
   switches.
7. **Delivery.** Where finished work is published, when you are asked, and how long to wait for CI.
8. **Task list.** Import the list you have, or start from the example. See what blocks each task
   and fix it in place. Your original list is only read.
9. **Orchestrator.** Two buttons. **Set it up for me** shows what will change in T3 and then does it;
   T3 can stay open. **Start the Orchestrator** opens the session with Full access and sends its
   first message. It uses the Claude sign-in you already have.

You can close the window at any point after step 3; it carries on where you left off.

**Not sure what to enter for Tests, Rules or Delivery?** Copy the prompt on the page
[Fit KazT3 to your project](../docs/FIT-YOUR-PROJECT.md) and send it to an AI agent. It reads your project's own rules,
shows you which settings follow from them, and changes nothing before your yes.

**About Full access.** The Orchestrator and its workers need it to edit and test with nobody
watching. It lets them reach anything your Windows account can. KazT3 controls which work is
*accepted*, not what a worker can touch.

## Your task list

A task runs only when it says **when it is done**, names the **areas** (folders or files) it may
change, and its state is **ready**. Without those it stays a draft.

**Add or change a task** in either of two ways:

- Tell the Orchestrator, for example "Add a task: the export should skip cancelled orders. Done
  when the file has none. It may change the export folder."
- In the window, on the **Tasks** tab: **Add a task…**, or select a task, edit it and press
  **Save changes**.

Either way the change is recorded as your decision. Good to know:

- A draft you give its "done when" and areas in the window stays a draft until you set its
  **State** to ready (or press **Confirm all that are ready** on the Task list step). When you give
  them to the Orchestrator instead, that releases the task.
- Changing what a ready task asks for gives it a new revision, so earlier work on it no longer
  counts.
- A task that is being worked on cannot be changed. Tell the Orchestrator what should be
  different instead.
- **Postpone** sets one task aside, until a date if you like. **Skip** also leaves out the tasks
  that need it. **Resume** brings a task back. **Move up** and **Move down** change the order;
  fixes and unfinished work always come before new features.
- **Mark done** is for work finished without KazT3. If the task is being worked on, you are asked
  first, because that work is then dropped.
- **Save changes** saves everything you changed on the task in one step, including **State** and,
  on the Task list step, **Order**. Emptying a field empties it in the list. To mark done a task
  with unfinished work, change only its State.
- If a change leaves a worker running for nothing, the Overview says at the top that the
  Orchestrator must stop it.

**Adding more tasks later.** On the **Tasks** tab press **Import a list…**, then **Import a list…**
again on the page that opens, and pick a file. Only tasks your list does not have yet are added, as
drafts. Tasks already there are not changed; the window says how many there were and where your
file says something different. **Replace the whole list…** is a separate choice: it takes out every
task and puts the file's list in their place, after asking you (a dated copy of the old list is
kept).

On the Task list step, **Split…** and **Drop** work on drafts only.

**Shared folders.** Some projects have a folder where every change adds its own new file, such as
`changelog.d/`. Name it under **Shared folders** (in Rules, during setup or in Settings). Tasks that
only meet there can then run at the same time, and a worker may only add files there, not change or
delete the ones already present. KazT3 suggests a folder it recognises; nothing is used until you
accept it.

**Preparing drafts.** An imported list often lacks "done when" and areas. You can fill them in
yourself, or:

1. Tell the Orchestrator **prepare the list**. SCOUT reads your project.
2. The Orchestrator gives you the result. The Tasks tab has a button that opens the full proposal.
3. Answer with what you accept and what to change. Only what you approve becomes ready. What you
   wrote yourself is kept unless you ask for SCOUT's text instead.

## Daily use

In T3, open the Orchestrator session and say what you want:

| You say | It does |
|---|---|
| Start | proposes the next task and waits for your yes |
| Run until blocked | keeps going; sets aside only what needs you |
| Add a task, Change a task | writes your words into the list |
| Prepare the list | has SCOUT propose the missing details |
| Have it audited | adds an AUDIT for that task |
| Publish, Merge | combines verified work and asks you; merges when you agree |
| Status, Why?, History, List | tells you where things stand, from the record |
| Skip, Postpone, Resume, Move | changes the queue |
| Pause, Stop, Continue | holds and releases the work |

A task that needs your decision waits alone. The others carry on.

Open `kazt3.cmd` when you want to look or change something:

- **Overview:** whether work is paused, what waits to be published and on what terms, what is open
  and whose move it is, providers at their limit, late workers, batches, and every task.
- **Tasks:** add, edit, confirm, reorder, postpone, resume, skip, mark done.
- **Settings:** everything from setup, plus a health check.
- **Log:** what happened, by task, kind and date; select a line to read all of it, including every
  review finding in full. **Time and cost** shows each worker start, how long it took, whether it
  was late, and totals per provider.
- **Reliability:** what is open, providers at their limit, work that is late or on hold, and CI
  checks that fail and then pass.
- **Cleanup:** removes working copies you no longer need, after showing you which.

### When a provider reaches its limit

The task that hit the limit is set aside, nothing more is started on that provider, and work that
uses other providers goes on. When it works again, tell the Orchestrator, or press **Clear…** on
the Overview or Reliability tab and then tell the Orchestrator so that it carries on.

### When a worker takes too long

Each role has a time limit. It is a reminder and stops no work: a late worker is shown on the
Overview and goes on. The Orchestrator is told to leave it alone until twice the limit, and after
that for as long as files in its copy change or its thread shows something new. Only then does it
count as stuck and is started again. BUILD goes on from the files it had; a reviewer starts anew.

The Orchestrator cannot wake itself for a worker that hangs: if nothing happens for much longer
than the limit, ask it for **Status**.

## Verified is not done

| Word | What it means | Where the work is |
|---|---|---|
| **Verified** | it passed your tests and the independent review (and AUDIT, if one was needed) | saved in your project's Git, not yet in your branch |
| **Published** | it is in a pull request | on your Git remote, waiting for CI and the merge |
| **Done** | the pull request was merged, or you marked the task done | in your target branch |

KazT3 never moves your own branches. After a merge, update your branch yourself. Until verified
work is merged, tasks that would change the same files wait.

## Delivery

Verified tasks are combined into a **batch** and published as one pull request, so CI runs once for
all of them. On the Delivery step (also in Settings) you choose:

- which Git remote to publish to, and how branch names start (the remote must already have your
  target branch). If the project has no remote with the saved name, the first one it has is
  chosen;
- when you are asked before publishing: once for each batch, for every task, or never;
- how many tasks a batch holds, and an optional check to run before anything leaves your computer;
- whether routine fixes are merged automatically (off unless you turn it on), and how to merge.
  Routine means small, touching nothing sensitive, and proven by a test of its own that fails
  without the change and passes with it;
- how many times a failed CI job is run again, and which checks must pass;
- how long to wait for a check to appear (10 minutes unless you change it).

**With CI:** KazT3 waits for the checks. A failed job is run again; if it still fails, the task
that broke it can be taken out of the batch and repaired. When CI is green you are asked whether
to merge, unless automatic merging is on and the batch is routine.

**Without CI:** if no check appears in the time you set, KazT3 says so and asks you. A batch that
no check looked at is merged only with your yes, whatever the settings say.

**Without a Git remote or the GitHub CLI:** nothing is published. Verified work stays saved in your
project's Git.

KazT3 never deploys anything. If your project deploys by itself after a merge, keep automatic
merging off.

## What you will see in the Orchestrator session

The Orchestrator reports in short cards. Each starts with the task, then what changed, who acts
next and what happens next. These two are made-up examples.

An update:

> **T004 — Show the delivery fee before payment — verified**
> The tests and the independent review passed. Nothing for you to do.
> Next: it is published with the next batch. T005 starts now.

A task that needs you:

> **T007 — Leave cancelled orders out of the export — parked, needs you**
> Cause: the reviewer asks whether refunded orders should be left out as well.
> Recommended: if keeping them is fine, accept the point as it is. Otherwise say what should
> happen to refunded orders, and BUILD tries again.
> Other choices: say more exactly when it is done, or give this attempt up.
> Other tasks continue.

Answer in your own words. A bare "Yes" only approves the one thing the card proposed.

## Cleaning up

The **Cleanup** tab shows which private working copies can go and why the others stay, then removes
them when you confirm. Accepted work is already saved in your project's Git, and unsaved work is
saved there before a copy is removed.

## Uninstall

**Settings → Files and removal** shows the three things KazT3 keeps outside your project:

- a one-line note of where the KazT3 folder is (`%APPDATA%\KazT3\home.txt`);
- the Orchestrator's own profile folder, if an earlier version made one;
- the copies of T3's settings made before KazT3 added anything to T3.

**Remove KazT3** lists exactly what it will delete before it deletes anything. The note always
goes. The profile folder goes only if you tick it, and only if KazT3 created it. The task list,
record and settings go only if you tick them and confirm a second time; other files of yours in
that folder stay. Your project and T3's settings are never deleted.

Then, by hand: remove the KazT3 project and the KazT3 Orchestrator provider in T3, and delete the
program folder. The window names the provider to remove.

## When something goes wrong: the debug log

KazT3 can write down every step it takes, so that the cause of a problem can be found afterwards.
It is off unless you turn it on.

- Turn it on with **Settings → Troubleshooting → Write a debug log**, then **Save changes**. In
  the settings file this is `"debug": true`.
- From then on the file `debug.log` in your KazT3 folder gets one line for every helper command
  (when it started, how long it took, how it ended), for every Git and GitHub call (with what Git
  or GitHub said when it failed), and the full output of your project's test commands. An
  unexpected error is written with all its details, also one of the window.
- **Open the debug log** on the same page opens the file.
- For one command only, without changing the settings, set the environment variable
  `KAZT3_DEBUG=1` before you run it. This also works when the settings file itself is the problem.
  If that file cannot be read at all, the log is written beside it and the command is noted by
  its name only, because your words never to publish are then not known. The log is never written
  inside your project.
- No passwords or tokens are written: no environment variables, nothing that was piped into a
  program (the text of a pull request appears only as its length), and anything that looks like a
  token, as well as your "words never to publish", is replaced by `***`. Still read the file
  before you send it to somebody, because the output of your own tests is in it.
- At 20 MB the file is renamed to `debug.1.log`, replacing an earlier one, and a new file is
  started. Cleaning up never deletes either. Turn the switch off again when you are done.

## Keeping every task's input and output

KazT3 deletes a task's working copies when they are no longer needed, and its record keeps only
shortened forms of what the workers were told and what they answered. If you want all of it, turn
this on. It is off unless you do.

- Turn it on with **Settings → Troubleshooting → Keep every task's input and output**, then
  **Save changes**. In the settings file this is `"keep_exchanges": true`.
- From then on the folder `exchanges` in your KazT3 folder gets one folder for each run of a task,
  named like `T001-r1-3f9a2c1b`, and one for each SCOUT run, named like `scout-5d0e77aa`. Inside,
  the files are numbered in the order things happened, so the list of files reads as the story:
  `01-build-brief.md`, `02-build-result.json`, `03-build-change.patch`, `04-check-brief.md`,
  `05-check-result.json`, and `06-build-brief.md` if the work went back for a repair.
  - `…-brief.md` is what the worker was told, exactly as it got it.
  - `…-result.json` is the result file exactly as the worker left it. One that KazT3 could not
    use is kept too, as `…-result.unusable.json` (of a file larger than 1 MB only the first 1 MB,
    and the name says so). When a worker left no result file, a small `…-no-result.txt` says so,
    once for each time the worker was sent, however often KazT3 looked after that.
  - `…-build-change.patch` is BUILD's change. `git apply` puts it on the commit the task started
    from. It is kept whenever BUILD left a change, also when BUILD said it was blocked. Work that
    is identical to an attempt already rejected is not kept a second time.
  - `index.md` lists the files with the time, the worker and what each one is.
  - When you have the same work checked again, nothing new is kept, because no worker was asked.
    If a command stops with an error after it read a result, the next try reads the same file
    and keeps it once more: two equal files in a row mean one result, read twice.
  - The numbers have two digits. A run with more than 99 files goes on with three, and a plain
    listing then sorts those out of place; `index.md` always has the right order.
- **Open the folder** on the same page opens it. On the Tasks tab, **Open its inputs and outputs**
  appears under the table for a selected task that has such a folder, and opens its newest run.
- These files are for you only and are kept as they are. **Nothing is masked: they can contain
  anything a worker read or wrote**, including what your "words never to publish" would hide
  elsewhere. Read them before you send one to somebody.
- KazT3 only writes these files and never reads them, so nothing in them can change what a task
  does. Cleaning up never deletes them and nothing limits their size: delete old folders yourself.
  `doctor` says whether this is on, where the folder is and how large it is.

## Good to know

- Your KazT3 folder holds `settings.json`, `tasks.csv`, `record.db`, notes and the working copies.
- You can open `tasks.csv` in a spreadsheet. Save it as "CSV UTF-8". Dated copies of earlier
  versions are kept beside it.
- Every KazT3 folder has its own Orchestrator provider in T3. The first is called
  "KazT3 Orchestrator" (`kazOrchestrator`); a setup for another project gets one that carries
  its folder's name, and the first stays as it is.
- Helper commands work from a terminal too, for example
  `kazt3.cmd status --settings "<KazT3 folder>\settings.json"`.
- After updating KazT3, open **Setup → Orchestrator** and copy the instructions again if it says
  they are out of date.
