# Every setting

The settings are in `settings.json` in your KazT3 folder. The window writes this file, and most
people never open it. Use this page to see what a field does, or to edit the file by hand.

- Close the window before you edit the file by hand; its **Save changes** would overwrite your edit.
- Afterwards, run `kazt3.cmd check --settings "<KazT3 folder>\settings.json"`. It names most
  wrong values. A misspelt name outside `delivery` is ignored without a word, so compare it with this page.
- The window keeps entries it has no field for.
- A complete example: [settings.example.json](../native/settings.example.json).
- Not sure which values suit your project? [Let an AI agent propose them](FIT-YOUR-PROJECT.md).

"Window" says where the field is on the **Settings** tab. "File only" means there is no field.

## Project and folders

| Setting | Default | What it does | Window |
|---|---|---|---|
| `project` | none, required | the folder of your project, a Git repository | Project |
| `target` | `main` | the branch that work starts from and pull requests go to | Project |
| `home` | none, required | the KazT3 folder. It must be outside the project | chosen in setup |
| `tasks` | `tasks.csv` in the KazT3 folder | the task list | set by setup |

## Workers

`roles` has one entry for each worker: `build`, `check`, and optionally `audit` and `scout`. The
window also saves an `orchestrator` entry, which it uses to set up the session in T3.

| In each role | Default | What it does |
|---|---|---|
| `instanceId` | required | the provider, by its id in T3, such as `codex` or `claudeAgent` |
| `model` | required | the model's id |
| `driver` | none | the kind of provider. Two T3 providers with the same `driver` count as one provider |
| `options` | none | choices the provider offers, such as `[{"id": "reasoningEffort", "value": "medium"}]` |
| `runtimeMode` | `full-access` | the access T3 gives it. With any other value a worker can stop at a question nobody is there to answer |
| `timeout` | 45 minutes for BUILD and SCOUT, 20 for CHECK and AUDIT | a reminder: after this the worker is shown as late, but it goes on. See [below](#when-a-worker-is-late). Written like `"1 hour 30 minutes"` |

- BUILD and CHECK must be different providers. So must BUILD and AUDIT, unless `audit` is `never`.
- Without its own entry, AUDIT and SCOUT use CHECK's provider and model.

| Setting | Default | What it does | Window |
|---|---|---|---|
| `audit` | `risk` | when AUDIT looks: `risk` (risky work only), `always`, or `never` (only when you ask) | Workers |

### When a worker is late

The time limit stops nothing. A late worker goes on, and what it hands in counts as always. `overdue`
gives each late worker an advice, which the Orchestrator follows:

- `wait`: it is not yet at twice its limit, or a file in its copy changed in the last 15 minutes. It
  is left alone.
- `look`: neither is so. The Orchestrator reads its thread, and only if nothing new happened there
  either does it cancel the worker and start the role again. BUILD goes on from the files it had; a
  reviewer starts anew. This counts as one of the task's starts (`limits.starts`).

The seconds of a test command under **Tests** are different: a command that takes longer is stopped
and counts as failed. Give it plenty.

## Tests

KazT3 has no tests of its own. Use what your project already has: the check it runs before a push, or the commands
of its CI. Setup looks for that check first (a `prepush` or `ci` script, `make` or `just` target, or a husky hook),
and proposes the usual commands of your tools only when there is none. After that, your project's CI judges the pull request.

| Setting | Default | What it does | Window |
|---|---|---|---|
| `checks` | none | commands every change must pass. See below | Tests |
| `regression` | none | the command that runs single test files, to prove a fix. See below | Tests |
| `test_paths` | none | where tests live. Any task may add or change files there, but not delete tests | Tests |
| `require_regression_for` | `["fix"]` | kinds of task that must bring a test which fails without the change and passes with it: `fix`, `finish`, `new`. Has no effect without `regression` | Tests |
| `build_notes` | empty | text for BUILD about how to work in your project | Tests |
| `env_drop` | names that look like secrets | a regular expression. Matching environment variables are hidden from your test commands; `""` hides none. **Workers still see every variable** | file only |

**One entry of `checks`:**

| Part | Default | Meaning |
|---|---|---|
| `name` | required | the name shown in results |
| `argv` | required | the command as a list, one item for each word. `{python}` stands for the Python that runs KazT3, `{base}` for the commit the work started from |
| `timeout` | 900 | seconds. The window writes 1800 unless you change it |
| `paths` | none | run this check only when the change touches one of these folders or patterns. File only, and lost if you rename the check in the window |

**`regression`:**

| Part | Default | Meaning |
|---|---|---|
| `argv` | required | the command. One item must be exactly `{tests}`; the test files are put there |
| `match` | none | only test files like these can be run by it, such as `["*.py"]` |
| `timeout` | 600 | seconds. File only |
| `fail_codes` | none | exit codes that mean "a test failed", such as `[1]` for pytest. Any other code on the old version then counts as "could not run", which proves nothing. Without it every code but 0 counts as a failed test. File only, though setup fills it in for pytest |

## Rules and limits

| Setting | Default | What it does | Window |
|---|---|---|---|
| `protected` | `[".github/"]` from setup | files no worker may change. A change that touches one goes back to BUILD | Rules |
| `never_publish` | none | words that must not appear in changes, file names, commit messages, branch names or pull requests | Rules |
| `shared_areas` | none | folders where each task adds its own new file, such as `["changelog.d/"]`. Tasks that only meet there can run together. Changing a file that is already there is sent back, unless the task's areas name that very file | Rules |
| `max_changed_lines` | 800 | a bigger change stops and asks you | Rules |
| `limits.repairs` | 3 | how often BUILD may repair a task before it stops and asks you. Your answer starts the count again. The window allows 0 to 3 | Rules |
| `limits.starts` | 10 | how many workers a task may start before it stops and asks you. Your answer starts the count again | Rules |
| `parallel` | 2 | tasks at the same time. Only tasks that change different files run together. The window allows 1 to 8 | Rules |
| `features_wait_for_fixes` | `false` | `true`: new features wait while a fix or unfinished work is stuck, except a feature that this work needs | Rules |
| `diff_in_brief` | 60000 | how many characters of the change are shown to a reviewer directly. The rest is read in the working copy | file only |

**Folders and patterns.** `shop/` means everything in that folder. `*` and `?` make a pattern, such
as `**/test_*.py`, which finds tests in any folder; for tests at the top of the project add `test_*.py`
too. Upper and lower case are the same.

## Publishing and merging

| Setting | Default | What it does | Window |
|---|---|---|---|
| `publish` | `batch` | when you are asked before publishing: `batch` (once for each batch), `task` (for every task), `auto` (never, except for work whose pull request was closed without merging) | Delivery |
| `auto_merge` | `false` | `true`: routine batches are merged without asking, once CI is green | Delivery |

The rest is inside `delivery`. An unknown entry there is refused.

| In `delivery` | Default | What it does | Window |
|---|---|---|---|
| `remote` | `origin` | the Git remote to publish to | Delivery |
| `branch_prefix` | `kazt3/` | how the names of published branches start | Delivery |
| `batch_size` | 5 | most tasks in one pull request. Always 1 when `publish` is `task` | Delivery |
| `pre_publish` | none | `{"argv": [...], "timeout": 1800}`: a check on the combined tasks before anything leaves your computer. Without it, your `checks` are run when tasks are combined or the target has moved | Delivery |
| `merge_method` | `merge` | `merge`, `squash` or `rebase` | Delivery |
| `gh` | `["gh"]` | the command that starts the GitHub CLI | Delivery |
| `routine.max_changed_lines` | 200 | a bigger change is not routine | Delivery |
| `routine.kinds` | `["fix", "finish"]` | kinds of task that can be routine. `new` can only be added in the file, and saving in the window removes it | Delivery |
| `routine.sensitive` | a built-in list | file patterns that are never routine: build, dependency, sign-in, security and database files. A plain name matches a file or folder of that name anywhere. **Your list replaces the built-in one** | file only |
| `ci.rerun_failed` | 1 | how often failed CI jobs are run again before anyone tries to fix them | Delivery |
| `ci.required_checks` | none | names of CI checks that must pass. None means every check | Delivery |
| `ci.none_after_minutes` | 10 | how long to wait for a first check before the project counts as having no CI. Merging then needs your yes | Delivery |

**A task is routine only when all of this is true:** its kind is in `routine.kinds`; it has a test
of its own that fails without the change and passes with it; its risk is empty, `low` or `normal`;
it is not above the line limit; it touches no sensitive file; and it changes no binary file. One
task that is not routine makes the whole batch wait for you.

The same line limit and sensitive files decide when AUDIT looks at `risk`.

## Finding problems

| Setting | Default | What it does | Window |
|---|---|---|---|
| `debug` | `false` | writes every step to `debug.log` | Troubleshooting |
| `keep_exchanges` | `false` | keeps everything each worker is given and leaves, unmasked, in `exchanges` | Troubleshooting |

Both are explained in the [user guide](../native/README.md#when-something-goes-wrong-the-debug-log).

## The task list

`tasks.csv` is a list you can open in a spreadsheet. Save it as "CSV UTF-8". Its columns, in this
order:

| Column | Meaning |
|---|---|
| `id` | such as `T001`: a letter first, then letters, digits, `-` or `_`, up to 40 characters |
| `title` | what the task is |
| `kind` | `fix`, `finish` or `new`. Fixes and unfinished work are always chosen before new features |
| `order` | smaller runs first |
| `rev` | the revision. It goes up when you change what the task asks for in the window or through the Orchestrator. If you change it in a spreadsheet, raise it yourself |
| `state` | `ready`, `draft`, `decision` (waits for you), `postponed` or `done` |
| `areas` | folders or files the task may change, separated by spaces |
| `criteria` | "Done when" |
| `depends` | ids of tasks that must be done first, separated by spaces |
| `risk` | empty, `low` or `normal` is ordinary. Anything else brings in AUDIT (when `audit` is `risk`) and is never routine |
| `value` | starts with the importance: `Critical`, `High`, `Medium` or `Low` |
| `impact`, `effort` | notes for you |
| `until` | for a postponed task, the day it returns: `2027-01-15` |
| `note` | anything you want to remember |

A list can hold up to 2000 tasks and 2 MB.
