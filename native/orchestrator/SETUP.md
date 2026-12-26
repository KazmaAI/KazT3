# Setting up the Orchestrator in T3

For T3 Code v0.1.17 on the desktop. Proven in live runs on that version: delegation to workers on another provider, waking the Orchestrator when a worker ends, takeover by a new session, publishing through the GitHub CLI, a failing CI run (re-run, one task taken out, the rest merged), and automatic merging of routine work on green CI. Not yet tried live: a full run on the clean Orchestrator instance, and daily use on a real project.

**Start with the launcher.** Double-click `kazt3.cmd`. The setup window writes the settings and
task list into `<home>`, and its **Orchestrator** step does the rest with two buttons: **Set it up
for me** (steps 3, 5, 6 and 7) and **Start the Orchestrator** (steps 9 and 10). The steps below say
what happens, or how to do it by hand.

- **[SOURCE]** = read in T3's source or docs at v0.1.17, or in Claude Code's documentation
  (evidence in `T3-DELEGATION.md`).
- **[UNVERIFIED]** = expected, but check it before relying on it.

## One folder

`<home>` is KazT3's one folder, and the Orchestrator's T3 project: settings, task list, record, notes,
working copies, `orchestrator.md`, `claude-settings.json`. Delegated workers run inside it.

## Keeping personal instructions out

Your concern: a personal `CLAUDE.md`, `AGENTS.md` or memory quietly changing how the
Orchestrator behaves. Four layers stop it:

1. It starts without your user settings and with T3's own MCP server only, so your hooks, plugins,
   skills and connectors are not there. Your Claude sign-in is all it shares with your everyday
   Claude.
2. Switches that turn off instruction-file loading and auto memory altogether.
3. Its rules are attached to the system prompt by T3 from one file, so no `CLAUDE.md` is needed
   and they survive long conversations.
4. Its editing and subagent tools are denied, so even a stray instruction cannot make it build.

What you cannot switch off: T3's own built-in guidance to every agent (`orchestrator.md`
overrides the parts that conflict), and any machine-wide or organisation-managed Claude settings.

**This protects the Orchestrator only.** The workers (BUILD, CHECK, AUDIT, SCOUT) run on your
ordinary provider instances, which load your personal instruction files by themselves. Every brief
tells the worker that those are not part of the work and must not be followed, and to save no
memory outside its copy. That is an instruction, not a lock. For a lock, give the workers their
own profile folders in T3; that costs one more folder and sign-in each.

Workers are not locked into their copies either. The helper notes the state of your project folder
when it sends a worker (SCOUT too) and compares it when the worker reports or is reported as
failed. If files, branches, the commit it stands on, or what steers its Git (settings, hooks,
`.git/info`) changed in between, you are told at once, with which of the four it was. The notice is
also kept in the record, and for a task `kaz doctor` lists it under `project_touched` until the work
is merged or dropped (one from SCOUT is in the record only, as an "On hold" row). Your own work in that folder raises the same notice, a change of your own Git settings
included. Files that Git ignores are not watched.

A clean copy that the checks run on holds exactly what the commit holds: attribute files of your
user account or of the computer are not applied to it. Rules in the project's own
`.git/info/attributes` cannot be switched off, so while that file has any, `gate` stops and says so.

The window also lets you pick an instance you already have for the Orchestrator. There is then no
clean instance (steps 5 and 6 do not apply), your personal files and tools reach it, and the first
message tells it to read `<home>/orchestrator.md`.

## Steps

### 1. Check the parts [SOURCE]
- T3 Code v0.1.17 and Claude Code.
- Python 3.12 or newer. `native/minimum.py` is the one place that sets the minimum.
- Git. Version 2.40 or newer for combining tasks into one pull request.
- Two providers signed in, because BUILD and CHECK must differ.
- For publishing: see "Publishing and merging" below.

The roles, under `roles` in the settings (the setup window writes them):

| Role | Needed | What it does | Time limit if none is set |
|---|---|---|---|
| `build` | yes | writes the change | 45 minutes |
| `check` | yes, on another provider than `build` | reviews it | 20 minutes |
| `audit` | optional, on another provider than `build` (unless `audit` is `never`) | a second review after CHECK for some tasks. Without it, another worker with CHECK's provider and model does it | 20 minutes |
| `scout` | optional | proposes "done when" and areas for draft tasks. Without it, SCOUT uses CHECK's provider and model | 45 minutes |

These settings go with them:

| Setting | Values | What it does |
|---|---|---|
| `audit` | `risk` (default), `always`, `never` | when AUDIT looks: for risky work (a task marked risky, sensitive files, a large change), for every task, or only when you ask for one |
| `delivery.ci.none_after_minutes` | a whole number, default 10 | how long CI may report nothing before the project counts as having no CI; merging then needs your yes |
| `shared_areas` | a list of folders or patterns, default none, such as `["changelog.d/"]` | places where each change adds its own new file. Tasks that meet only there may run at the same time, and a worker may only add its own file there, not change or delete one that was there (unless the task's areas name that very file) |
| `debug` | `true` or `false` (default) | when on, the helper appends every command, every Git and GitHub call and the full output of the project's test commands to `<home>/debug.log`, without secrets. At 20 MB the file becomes `debug.1.log`. The environment variable `KAZT3_DEBUG=1` turns it on for one command, also when the settings cannot be loaded. `kaz doctor` says whether it is on and where the file is |
| `keep_exchanges` | `true` or `false` (default) | when on, the helper keeps a copy of everything every worker is given and leaves, under `<home>/exchanges/`, one folder per run (`<task id>-r<rev>-<run id>`, `scout-<run id>`), numbered in the order it happened: each brief, each result file as the worker left it (also an unusable one, and a note when there was none), BUILD's change as a patch, and an `index.md`. Nothing is masked, so the files can contain anything a worker read or wrote. The helper never reads them and `kaz clean` never deletes them. `kaz doctor` says whether it is on, where the folder is and how large it is |

These have no field in the window, which keeps them once you add them to `<home>/settings.json`
(all settings: `docs/SETTINGS.md`):

| Setting | Values | What it does |
|---|---|---|
| `env_drop` | a regular expression, upper and lower case alike; `""` hides nothing | environment variables whose names fit are not given to the project's check commands. Default: names with `TOKEN`, `SECRET`, `PASSWORD`, `PASSWD`, `API_KEY`, `ACCESS_KEY`, `PRIVATE_KEY`, `CREDENTIAL`, `COOKIE`, `DATABASE_URL`, or ending in `_DSN`. Workers themselves still see every variable |
| `regression.fail_codes` | a list of exit codes, such as `[1]`; default none | which exit codes of the regression command mean "a test failed". Any other code on the original code then means the test could not run there, which proves nothing. `kaz detect` proposes `[1]` for pytest. Without it, every code but 0 counts as a failed test |

### 2. Make `<home>`
- Not inside any Git repository. **[SOURCE]** (Codex reads instruction files from the
  repository root down.)
- A short path, such as `D:\kazt3`. A working copy lies about 40 characters deeper than `<home>`.
  The helper's own Git calls and the copies' Git accept paths over 260 characters, but the project's
  tools and Python need Windows long paths switched on for that (`LongPathsEnabled`).
- Preferably not under your user folder. **[UNVERIFIED]** Claude looks for instruction files in
  every folder above the one it works in, so a `<home>` under your user folder might pick up
  your personal `~/.claude/CLAUDE.md`. This matters mostly for Claude workers.
- No `CLAUDE.md`, `CLAUDE.local.md`, `AGENTS.md`, `.claude`, `.agents` or `.mcp.json` in it or
  above it. **[SOURCE]**

### 3. Put the instructions in place
In the window: **Setup → Orchestrator → Set it up for me**. By hand: copy
`native/orchestrator/INSTRUCTIONS.md` to `<home>/orchestrator.md` and replace `<KAZ>` with your
helper line, using full paths and forward slashes, for example:

    "<python.exe>" -I -B "<tool>/native/kaz.py" --settings "<home>/settings.json"

The helper accepts `--settings` before or after the command, and the Orchestrator adds each command
at the end of this line. Only the instance below reads this file. **[SOURCE]** Copy it again after
updating the tool.

### 4. Sign in
Nothing to do when `claude` is signed in on this computer. Otherwise run `claude auth login` once.

### 5. Create `<home>/claude-settings.json`
[SOURCE] for what each key does; [UNVERIFIED] that all behave this way inside T3.

```json
{
  "autoMemoryEnabled": false,
  "claudeMdExcludes": ["**/CLAUDE.md", "**/CLAUDE.local.md", "**/AGENTS.md", "**/.claude/rules/**"],
  "permissions": { "deny": ["Edit", "Write", "NotebookEdit", "Agent", "Workflow"] }
}
```

Deny rules apply even in Full access.

### 6. Add the provider instance [SOURCE]
**Settings → Providers → add a Claude instance.**

| Field | Value |
|---|---|
| Name | `KazT3 Orchestrator` (a second KazT3 folder gets its own instance: id `kazOrchestrator-` plus six characters, name `KazT3 Orchestrator (<folder> <those characters>)`; "Copy the values" in the window gives both) |
| CLAUDE_CONFIG_DIR path | empty, so it uses your own sign-in |
| Launch arguments | `--append-system-prompt-file "<home>/orchestrator.md" --settings "<home>/claude-settings.json" --setting-sources project,local --strict-mcp-config --no-chrome` |

Environment variables of the instance:

| Variable | Value | Why |
|---|---|---|
| `CLAUDE_CODE_DISABLE_CLAUDE_MDS` | `1` | no instruction files |
| `CLAUDE_CODE_DISABLE_AUTO_MEMORY` | `1` | no memory that changes over time |
| `ENABLE_CLAUDEAI_MCP_SERVERS` | `false` | no account connectors |
| `CLAUDE_CODE_DISABLE_BUNDLED_SKILLS` | `1` | no built-in skills |
| `BASH_DEFAULT_TIMEOUT_MS` | `7200000` | `kaz gate` and `kaz batch` run tests and can be long |
| `BASH_MAX_TIMEOUT_MS` | `7200000` | same |

The same thing as a `providerInstances` entry, if you prefer the settings file (use the screen
when you can):

```json
"kazOrchestrator": {
  "driver": "claudeAgent",
  "displayName": "KazT3 Orchestrator",
  "environment": [
    { "name": "CLAUDE_CODE_DISABLE_CLAUDE_MDS", "value": "1", "sensitive": false }
  ],
  "config": {
    "launchArgs": "--append-system-prompt-file \"<home>/orchestrator.md\" --settings \"<home>/claude-settings.json\" --setting-sources project,local --strict-mcp-config --no-chrome"
  }
}
```

T3 watches its settings file, so an open T3 takes a change over by itself. An instance made by an
earlier version, with a profile folder and a sign-in of its own, keeps working.

Never give this instance to a worker: it would get the Orchestrator's rules and cannot edit.

### 7. Add `<home>` as a T3 project
**Add project** and pick `<home>`, or `t3 project add <home>`. **[SOURCE]** A plain folder is
fine. **[UNVERIFIED]:** that the `t3` command is on your PATH with the desktop app.

In that project's settings (**"Applying settings for …" → the project**):
- Providers: leave on only the Orchestrator instance and the ones the worker roles use. **[SOURCE]**
- Turn off T3 skills and T3 MCP servers you added that the work does not need. **[SOURCE]**
  that they can be set per project; **[UNVERIFIED]** where each switch sits on screen.

### 8. Restart behaviour [SOURCE]
Keep **Settings → Maintenance → Continue threads after restarts** on (the default).

### 9. Start the session
New thread in the `<home>` project, in the project folder itself (not a new worktree):
- Model: the **KazT3 Orchestrator** instance. **[SOURCE]**
- Permissions: **Full access**. **[SOURCE]** A worker can never have more than the
  Orchestrator, and BUILD must edit files and run tests with nobody there to approve.

Full access means the Orchestrator and every worker can reach anything your Windows account
can. KazT3 controls what work is *accepted*, not what a worker can touch.

Workers get `full-access` as their `runtimeMode`, from the setup window and also when a settings
file leaves it out. A narrower mode set there can stop a worker to ask for approval. **[SOURCE]**

### 10. First message
Send this and read the answer before any real task:

> Before anything else: list every instruction file, memory, skill, hook and MCP server you can
> see, and say which tools for editing files or starting subagents you have. Then run kaz doctor
> and kaz status.

Expected **[UNVERIFIED]**: your `orchestrator.md` rules and T3's own guidance; only the `t3-code`
MCP server (plus any you deliberately kept in T3); no personal instructions, no memory, no
Edit, Write or Agent tool. If anything else appears, stop and fix it.

For a harder test, add a made-up marker line to your personal instruction file yourself, start a
new Orchestrator thread, ask it to repeat the marker (it should not know it), then remove the line.

Then say **Start** for one proposed task, or **Run until blocked**. The helper remembers which of
the two you said, so a new session carries on the same way. A list of drafts is prepared first:
SCOUT proposes, and nothing becomes ready without your yes.

## Publishing and merging

The Orchestrator publishes verified work as one pull request and reads CI. This needs:

- A Git remote in your project (`origin`, or the name in `delivery.remote`) that already has your
  target branch.
- The GitHub CLI, `gh`, installed and signed in (`gh auth login`), under the same Windows account.
  `delivery.gh` names it if it is not simply `gh`.

With the defaults it asks you before publishing each batch and again before merging. A batch is
proposed when 5 verified tasks wait (`delivery.batch_size`), or when nothing else can go on.
`publish` (`batch`, `task` or `auto`) and `auto_merge` (off; routine batches only) change when it
asks. Routine means small, of a routine kind, touching nothing sensitive, and proven by a test of
its own that fails without the change and passes with it. A change to dependencies or lock files
is always yours to merge.

Before a batch is proposed, and again when a task is taken out of one, the combination is tested on
a clean copy: with `delivery.pre_publish` if you set it, otherwise with the project's own `checks`
whenever tasks are combined or the target has moved since they were tested. A task that breaks the
combination is left out and named.

Every new task starts from the target branch as the remote has it at that moment, so a project
folder you did not update is no reason to build on old code. Your own branch is never moved. Two
exceptions, both said when the task starts: the remote cannot be read, or your own branch has
commits that were never pushed. Then the task starts from your own branch. A batch for which CI reported nothing is never merged without your yes. Without a remote or
`gh`, verified work still waits safely in your project's Git.

## Things to know

- Verified work waits in your project's Git as `refs/kazt3/<task>-r<rev>` until its pull request
  is merged. Until then, tasks that would change the same files wait. If you bring the work into the
  target branch yourself, without the pull request, tell the Orchestrator "mark ID done".
- KazT3 never moves your own branches. After a merge, update your branch yourself.
- The Orchestrator cannot wake itself for a worker that hangs. If nothing happens for longer than
  a worker's time limit, ask it for **Status**. **[UNVERIFIED]**
- A new Orchestrator thread can take over from the record. It cannot check or cancel workers the
  old thread started; it reads their threads instead. **[SOURCE]**
- T3's **Stop** button on the Orchestrator thread also stops its workers. **[SOURCE]**
- When a worker's provider hits a usage limit, nothing more is started on it and other work goes
  on. Tell the Orchestrator when it works again.
- If Claude hits a usage limit, the Orchestrator waits for the reset; running workers carry on.
  **[SOURCE]** for the wait, **[UNVERIFIED]** for what happens to their wake messages.
