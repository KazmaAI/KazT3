# How T3 delegates (facts for the Orchestrator)

Read from source at tag `v0.1.17` (`git show v0.1.17:<path>`). Claude behaviour is from
code.claude.com documentation as read on 23 December 2026. Nothing here was run live.

Short paths used below:

| Short | Full path |
|---|---|
| `Service` | `apps/server/src/mcp/OrchestratorMcpService.ts` |
| `tools` | `apps/server/src/mcp/toolkits/orchestrator/tools.ts` |
| `contract` | `packages/contracts/src/orchestratorMcp.ts` |
| `modes` | `apps/server/src/mcp/delegatedTaskModes.ts` |
| `Claude` | `apps/server/src/orchestration-v2/Adapters/ClaudeAdapter.ts` |
| `Codex` | `apps/server/src/orchestration-v2/Adapters/CodexAdapter.ts` |
| `guidance` | `packages/provider-core/src/server/orchestrationInstructions.ts` |

## a. Tools, parameters, results

The MCP server is named `t3-code` (in Claude, `mcp__t3-code__delegate_task`).

| Tool | Parameters | Evidence |
|---|---|---|
| `orchestrator_capabilities` | optional `search`; lists provider instances, models, options, runtime modes | `tools`:80-92 |
| `delegate_task` | `task` (required, up to 120,000 characters), `title`, `role`, `target`, `isolation` `shared`\|`worktree`, `mode` `async`\|`wait`, `timeoutMs` (wait only, at most 45 s), `clientRequestId`, `runtimeMode`, `interactionMode` | `tools`:94-106, `contract`:194-225 |
| `target` | `providerInstanceId`, `driverKind`, `model`, `options` (list of `{id,value}` or an object, e.g. effort), `environmentId` and `projectId` (linked machine only) | `contract`:121-151 |
| `task_status` | `taskId` | `tools`:108-121 |
| `task_cancel` | `taskId`, `reason` | `tools`:123-134 |

`delegate_task` and `task_status` return `taskId`, `childThreadId`, `status`
(`queued`, `starting`, `running`, `waiting`, `completed`, `failed`, `cancelled`, `interrupted`),
`workState`, `providerInstanceId`, `model`, `executedModel`, `options`, `summary` (the child's
final reply), `hasPendingQuestion`, `pendingApproval` (`contract`:272-312).

- There is **no folder, cwd or workspace parameter**.
- Omitted `target` fields are inherited from the parent: same instance, same model
  (`Service`:2036 onward). Always pass `target`.
- `clientRequestId` makes a repeat call return the same task, but only inside one provider
  session: the key includes the session id (`Service`:929-945, `McpSessionRegistry.ts`:125-131).
  After a session restart the same key starts a second child.

## b. Can a child work in an arbitrary folder?

**Not by parameter.** A local child always runs in the parent thread's project
(`Service`:3350-3358). `shared` gives it the parent's own checkout: the child thread copies the
parent's project and folder (`packages/provider-core/src/server/subagentProjection.ts`:55-100).
`worktree` makes a new checkout from the parent's commit (`Service`:3419-3477); it cannot point at
an existing folder.

**Closest supported way (recommended):**

1. Register the tool's home folder `<home>` as a T3 project and run the Orchestrator there.
2. Every child then starts in `<home>`. Tell it the absolute path of its working copy
   (`<home>/work/...`) and to work only inside it.

What must be true: `<home>` is a registered project. It need not be a Git repository
(`docs/user/multi-repo-projects.md`:9). Nothing needs registering per working copy.
Do not use `isolation:"worktree"`. The folder limit is an instruction, not a sandbox.

**Other route (not delegation):** register each working copy with `t3 project add` and start it
with `t3_thread_launch` in that `projectId` (`apps/server/src/mcp/toolkits/project/tools.ts`:163-237).
The child's cwd is then the copy, but it is a top-level thread: no `task_status`, and
`notifyOnCompletion` is best effort and lost on restart (`toolkits/project/handlers.ts`:237-241).
Its `existing_worktree` option only accepts Git worktrees of the project
(`handlers.ts`:121-139), so it does not take KazT3's cloned copies. T3's own guidance also tells
agents not to use it for delegation (`guidance`, second section).

## c. Waking, interruption, limits, nesting

- **Waking.** With `mode:"async"` a finished child starts a new turn in the parent, even if the
  parent's turn had ended (`Service`:3502-3505; `Orchestrator.ts`:2570-2590). The wake message
  carries the child's final reply, up to 16,000 bytes in all, or says to call `task_status`
  (`Orchestrator.ts`:1129-1155). A child's question also wakes the parent
  (`DelegatedTaskQuestionReactor.ts`:195-215).
- **After a restart.** "Continue threads after restarts" is on by default: supported active
  threads resume and waiting parents are notified (`docs/user/updating.md`:22-30). Delegated
  children are left open to settle themselves (`ProviderRuntimeRecoveryService.ts`:324).
- **Stop.** Stop on the parent also stops its delegates (`docs/user/subagents.md`:18). Stopped
  tasks do not report back (`RestartBackgroundNote.ts`:247).
- **Takeover.** Only the thread that delegated a task can check or cancel it (`Service`:2150-2158).
  A new Orchestrator thread must find the child with `t3_thread_list` (child threads are included
  by default and `titleContains` filters, `contract`:415-429, `Service`:4030) and
  `t3_thread_read`, and is not woken by it.
- **Number of children.** No count or depth limit found in the MCP service or contracts
  (**UNVERIFIED** that none exists anywhere; provider usage limits and machine load still apply).
- **Nesting.** A child can call `delegate_task`: the only tools hidden from children are the two
  pull-request watch tools (`McpInvocationContext.ts`:218-222, `toolkits/pullRequests/tools.ts`:504,518).
  Only instructions stop it (`guidance`:39 and our `WORKER.md`).

## d. Permission modes

- A child inherits the parent's mode. Asking for a broader one is refused
  (`modes`:39-56; `docs/user/subagents.md`:19).
- An inherited mode the target provider lacks steps down to a narrower one (`modes`:57-73).
- Modes: `approval-required` (Supervised), `auto-accept-edits`, `auto`, `full-access`.

| Mode | Claude (`Claude`:4043-4090) | Codex (`Codex`:823-880) |
|---|---|---|
| Supervised | asks | `untrusted`, read-only sandbox |
| Auto-accept edits | edits pass, commands ask | `on-request`, workspace-write |
| Auto | classifier, may still ask | `on-request` with auto review, workspace-write |
| Full access | `bypassPermissions` | no approval prompts, no sandbox |

**For unattended BUILD (edit files and run tests) the Orchestrator thread needs Full access.**
In workspace-write modes Codex can write only under the child's cwd (`<home>`) and tracked
folders, and may stop for network or other approvals. Approval requests appear in the parent
thread (`docs/user/permission-modes.md`:14).

## e. Provider instances and a clean profile

- `providerInstances.<id>` = `{driver, displayName, enabled, environment:[{name,value,sensitive}], config}`
  (`packages/contracts/src/providerInstance.ts`:79-87; `settings.ts`:1725). `<id>` starts with a
  letter; letters, digits, `_`, `-`.
- Claude driver is `claudeAgent`. `config` has `binaryPath`, `homePath` (shown as
  "CLAUDE_CONFIG_DIR path"), `launchArgs` (`settings.ts`:854-920). `homePath` sets
  `CLAUDE_CONFIG_DIR` (`apps/server/src/provider/Drivers/ClaudeHome.ts`:48).
- A second Claude account or profile is a supported setup, in Settings → Providers
  (`docs/user/providers-claude.md`:14-25). A thread can only switch between Claude instances that
  share a config folder (same file, :25).
- `launchArgs` may carry `--append-system-prompt-file <file>`; T3 reads it when the session
  opens and appends it to the system prompt (`Claude`:2963-3010, 2893-2915, 15462). A missing
  file is an error, not a silent skip.
- A thread picks its instance in the composer's model picker. A child uses
  `target.providerInstanceId`, otherwise the parent's instance.
- Projects can enable or disable instances (`docs/user/project-settings.md`:13).
- Codex: a separate `CODEX_HOME` gives an isolated instance (`docs/user/providers-codex.md`:16-36).

## f. What each provider loads

**Claude.** T3 passes no `settingSources`, so Claude Code loads user, project and local settings
like the terminal does.

| From | Loaded |
|---|---|
| Profile folder (`CLAUDE_CONFIG_DIR`, else `~/.claude`) | `CLAUDE.md`, `rules/`, `skills/`, `agents/`, `commands/`, `settings.json` (hooks, permissions, plugins), auto memory under `projects/*/memory/`, `.claude.json` (MCP servers) |
| Working folder and every folder above it | `CLAUDE.md`, `.claude/CLAUDE.md`, `CLAUDE.local.md`, `.claude/rules/` |
| Working folder | `.claude/` settings, hooks, skills; `.mcp.json` |
| Same folders, only when no project `CLAUDE.md` exists | `AGENTS.md`, `.claude/AGENTS.md` |
| Subfolders | their `CLAUDE.md`, later, when a file there is read |
| Host or account, whatever the profile | managed policy files and settings; claude.ai MCP connectors when signed in with claude.ai |

Switches: `CLAUDE_CODE_DISABLE_CLAUDE_MDS=1`, `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`,
`ENABLE_CLAUDEAI_MCP_SERVERS=false`, `CLAUDE_CODE_DISABLE_BUNDLED_SKILLS=1`, and the
`claudeMdExcludes` setting.

- **UNVERIFIED:** whether walking upward from a folder under the user's home picks up the
  personal `~/.claude/CLAUDE.md` as a "project" file despite a different profile folder.
- **UNVERIFIED:** whether `CLAUDE_CODE_DISABLE_CLAUDE_MDS` also stops `AGENTS.md` (SETUP.md
  adds `claudeMdExcludes` for it).

**Codex** (developers.openai.com/codex/guides/agents-md): `AGENTS.override.md` or `AGENTS.md` in
`CODEX_HOME` (else `~/.codex`), then one such file per folder from the Git root down to the cwd
(only the cwd if there is no Git root), 32 KiB cap, plus `config.toml`. Codex does **not** load
the instruction files of a subfolder, so a child started in `<home>` does not get the working
copy's `AGENTS.md` unless told to read it. Codex skills and hooks: **UNVERIFIED**.

**A clean Orchestrator profile must not contain:** any `CLAUDE.md`, `rules/`, `skills/`,
`agents/`, `commands/`, plugins, hooks, MCP servers or memory.
**`<home>` and the folders above it must not contain:** `CLAUDE.md`, `CLAUDE.local.md`,
`AGENTS.md`, `.claude/`, `.agents/`, `.mcp.json`. `<home>` must not sit inside a Git repository.

**What T3 itself injects into every thread:**

- Claude: a system-prompt append with runtime info, pull-request linking rules, orchestration
  guidance, background-wait and send-to-user notes, browser and device notes when available
  (`Claude`:2893-2915; `runtimeInstructions.ts`:19-45).
- Codex: the same guidance as extra context entries (`CodexDeveloperInstructions.ts`).
- The `t3-code` MCP server, plus MCP servers added in T3 settings.
- Guidance that **conflicts with a route-only Orchestrator**: "use your native tool" for a
  same-provider subagent (`guidance`:30), "Fix small findings yourself" (`guidance`:37).
  `INSTRUCTIONS.md` overrides both.
- No T3-bundled skills found (**UNVERIFIED**).

## g. Calling `kaz` from a thread

| Mode | `kaz status` from a Claude thread |
|---|---|
| Full access | runs without a prompt |
| Auto | classifier decides; may prompt (**UNVERIFIED**) |
| Auto-accept edits, Supervised | prompts each time unless the profile has an allow rule for that command |

The T3 MCP tools are pre-approved for Claude in all writable modes (`Claude`:3046-3052).
Claude's own deny and ask rules still apply in Full access.

Other things that can stop repeated calls:

1. **Time limits.** Claude's shell default is 2 minutes, ceiling 10. `kaz gate` runs the
   project's tests and can exceed both. Set `BASH_DEFAULT_TIMEOUT_MS` and `BASH_MAX_TIMEOUT_MS`
   on the instance (SETUP.md). Without them, a timed-out command moves to the background, and
   background commands in SDK sessions may be stopped after 30 minutes.
2. **Steering.** A message sent while a command has run over 3 s moves it to the background
   (`docs/user/providers-claude.md`:42). The command goes on; use `t3_background_wait`.
3. **Usage limits.** A Claude limit holds the turn until reset (same file, :43).

## Test live first (cheapest first)

1. **Clean profile.** New thread in `<home>` on the Orchestrator instance, Full access: ask it to
   list the instruction files, memory, skills, hooks and MCP servers it sees; ask it to edit a
   file (must be denied); ask it to run `kaz status` (no prompt). Proves the profile, the
   appended file, the deny rules and the mode.
2. **One delegation to the second provider.** `async` child told to write
   `<home>/work/probe/result.json`; end the turn. Proves the wake, the cwd, write access with no
   approval prompt, and the one-line result. Delete the `probe` folder after.
3. **Long command.** A 12-minute sleep through the Orchestrator's shell, and once more with a
   message sent while it runs. Proves the time limits and `t3_background_wait`.
4. **Restart and takeover.** Restart T3 while a child runs: is the parent woken and does
   `task_status` work? Then from a second thread: `task_status` should be refused and
   `t3_thread_list` should find the child by title.
