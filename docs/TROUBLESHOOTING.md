# When something is wrong

First, two quick looks:

1. Ask the Orchestrator **Why?** or **Status**. It answers from the record.
2. In the window, press **Settings → Run health check**. Anything marked `PROBLEM` comes first.

## Starting

| You see | Do this |
|---|---|
| "KazT3 needs Python, and none was found", or that yours is too old | Install the newest Python from <https://www.python.org/downloads/>, with "py launcher" ticked |
| "This Python cannot open windows" | Run the Python installer again, choose **Modify**, tick "tcl/tk and IDLE" |
| A window that looks different and talks about a "clone" or "lab" | You started `kazt3.cmd` at the top of the repository, which is the first version. Start `native\kazt3.cmd` |
| "There is no task list yet" | Import or create one in **Setup → Task list** |
| "Settings file cannot be read" | The file is missing or has a typing error: often a missing comma or quote, or a single `\` in a path. Write `/` or `\\` |
| A message that names a setting | Correct that entry. [Every setting](SETTINGS.md) says what it accepts |

## The Orchestrator

| You see | Do this |
|---|---|
| "Claude could not authenticate" | Your Claude sign-in has expired. Run `claude auth login` in a terminal, then try again. If your setup is from an earlier version and has a profile folder of its own, run the command below this table |
| It does not know its job, or the window says its instructions are out of date | **Setup → Orchestrator**, press **Set it up for me**, then start a new session |
| It stops at permission questions | Start the session with Full access. The workers need it too: **Settings → Workers** |
| It has been silent for a long time | Ask it for **Status**. Nothing wakes it when a worker hangs |
| The session is lost or too long | Start a new one in the same T3 project. It takes over from the record |

Only for a setup of an earlier version, with its profile folder (**Settings → Files and removal** shows it):

```powershell
$env:CLAUDE_CONFIG_DIR = "<profile folder>"; claude auth login
```

Close that terminal afterwards.

## A task does not start

The **Tasks** tab shows the reason under "Where it stands".

| Reason | Do this |
|---|---|
| Still a draft | Give it "Done when" and areas, then set **State** to ready. Or say **prepare the list** |
| Needs your decision | Decide, then set **State** to ready |
| Waits for another task | That one must be done first: merged, or marked done by you. Publish and merge it, or remove the dependency |
| Would change the same files as another task | It starts when that task is merged or given up. If the other is parked, you can postpone the other |
| You dropped its last run | It does not come back by itself. Ask the Orchestrator to start it again, or postpone it |
| Waits for a free worker | Nothing to do. It starts when another task has finished |
| Nothing starts at all | Look at the top of the **Overview**: the work may be paused, or a provider at its limit |

## A task is parked

The other tasks go on. The Orchestrator tells you the choices and which one it recommends.

| Reason | What it means | Usual answer |
|---|---|---|
| "The reviewer needs the owner's decision" | the reviewer has a question only you can answer | say that the point is fine as it is, or answer it and let BUILD try again |
| "BUILD could not proceed" | BUILD says what is missing | answer in one sentence and let it continue |
| "All 3 repairs were used" | it keeps failing the same tests or review | read the findings in the Log. Make "Done when" clearer, or drop it and split the task |
| "The change is … lines, above the limit" | it is too big | split it, or raise the size limit and continue |
| "The limit of 10 worker starts … was reached" | something keeps failing | find out why in the Log before you let it continue |
| "… is at its limit" | the provider refuses work for now | when it works again, tell the Orchestrator |
| "… left no result file" | the worker keeps ending without an answer | look at its thread in T3, then let it try again |

## A change keeps being sent back

These are sent back to BUILD without asking you. You see them in the Log.

| Finding | If it is not BUILD's fault |
|---|---|
| "Outside the allowed areas" | The areas are too narrow. When it parks, allow the file; and widen the areas of similar tasks |
| "Protected paths must not change" | Take the path out of **Protected files** if this task really must change it |
| "Existing tests were deleted" | KazT3 never accepts this, and a renamed test counts as deleted. Do it yourself on the target branch and push it. Then give this run up and have the task started again |
| "Words that must never be published" | The word may already be in your project, near the change; BUILD cannot fix that. Correct the list |
| "The regression test also passes without your change" | The fault may already be gone, or "Done when" does not describe it |
| "Check … failed" with something missing, such as a module | Checks run on a clean copy, without ignored files such as installed packages. Add an install step as the first check, or use a Python that has them. The command for single tests runs before the checks, so it needs a Python that has them, or a script that installs first |
| "The check … fails in the same way without this change" | The check itself cannot run, or your project was already broken there. Repair the check in **Settings → Tests** or what it needs, then say "continue": the same work is checked again. If the task is meant to repair exactly this, say "continue" too, and BUILD gets it |
| "Check … timed out" | Raise that check's time limit in **Settings → Tests**. For the command for single tests it is [`regression.timeout`](SETTINGS.md#tests) in the file |

## Publishing and CI

| You see | Do this |
|---|---|
| "The project has no Git remote named …" | Choose the right remote in **Settings → Delivery**. If your project has none, add one: `git remote add origin <address>`, then push |
| "… has no branch main to merge into" | Push that branch once yourself |
| "The GitHub CLI could not be started" | Install it from <https://cli.github.com> and run `gh auth login` |
| "The GitHub CLI refused" | The message gives GitHub's reason. If it is about signing in, run `gh auth login`; otherwise fix what it names |
| "Combining tasks needs Git 2.40 or newer" | Update Git |
| "The check before publishing fails on main itself" | The check fails without any of these tasks. Repair your main branch, or the check in the settings |
| "Merging this batch needs the owner's yes" although automatic merging is on | The message says why the batch is not routine. See [what routine means](SETTINGS.md#publishing-and-merging) |
| "No check by CI was reported" | The project has no CI, or it is slow to start. Say whether to merge, or raise the waiting time. If your settings name checks that must pass, they have to run, or be taken out |
| "The pull request is at commit …, not at the batch's" | Wait a minute and try again. If it stays, somebody pushed to KazT3's branch: look at the pull request, close it, and tell the Orchestrator |
| You merged or closed the pull request yourself | Tell the Orchestrator |

## Other messages

| You see | Do this |
|---|---|
| The project folder changed while a worker was at work | The message says what changed. If it was you, all is well. If not, a worker left its private copy. `git status` shows changed files, but not moved branches or changed Git settings |
| "`.git/info/attributes` sets rules that are not part of the project" | Those rules could hide changes from the checks. Remove them, or move them to `.gitattributes` |
| "The task list is not UTF-8 text" | In your spreadsheet, save it as "CSV UTF-8" |
| "The task list could not be saved" | It is open in another program. Close it there |
| "The task list changed after it was read" | It was saved somewhere else at the same moment. Read it again and repeat your change |
| Your own branch does not have the merged work | KazT3 never moves your branches. Run `git pull` |

## Still not clear

Turn on **Settings → Troubleshooting → Write a debug log**, press **Save changes**, let it happen once more, and open the log.
**Keep every task's input and output** shows what a worker was told and what it answered. Both are
explained in the [user guide](../native/README.md#when-something-goes-wrong-the-debug-log). Read
either before you send it to somebody.
