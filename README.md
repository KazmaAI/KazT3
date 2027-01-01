# KazT3

> [!CAUTION]
> ### Kazma T3 is paused.
> **In our own trials, its results were not good enough to release.**

> **PARKED since 27 December 2026.** The results of the first real trial were not good enough, so nobody
> works on KazT3 now. `main` holds the last finished version, and all merged work is in it. One draft is
> open and not finished: [#11](https://github.com/Mubder/KazT3/pull/11), a prompt that fits KazT3 to a
> project. Work starts again only when the owner says so.

**Give it your task list. It works through it with several AI workers, checks every change, and asks
you only when it needs you.**

You talk to one AI session in the [T3 Code](https://t3.codes/download) app, the **Orchestrator**. It
hands each task to one AI provider to build and to a different one to review. A small program on your
computer holds the rules, runs your tests and keeps a record of every step.

![The KazT3 window: what is open, whose move it is, and what waits to be published](docs/images/overview.png)

*Example data.*

## What it does

- Works on **private copies**. KazT3 itself never edits your project's files or moves your branches.
- Accepts a change only after your **tests pass** and a **different provider** has reviewed it. Only you can overrule
  a reviewer.
- A fix must bring a **test that fails without it** and passes with it, once you set the command for
  single tests.
- **Parks only the task that needs you.** The others go on.
- Combines finished tasks into **one pull request**, watches CI, and merges when you say so. Merging
  small, proven fixes by itself is a switch, and it is off.
- Never deploys anything. If your project deploys by itself after a merge, keep that switch off.

## Start

You need Windows, Python 3.12 or newer, Git, T3 Code, and **two** AI providers signed in, such as Claude
Code and Codex. To publish pull requests you also need Git 2.40 or newer and the
[GitHub CLI](https://cli.github.com).

1. Put this folder anywhere on your computer.
2. Double-click **`native\kazt3.cmd`**. The window says what is missing and walks you through the setup.
   The `kazt3.cmd` at the top of this folder is the old first version.
   Not sure what to enter? [Copy a prompt](docs/FIT-YOUR-PROJECT.md) and your AI agent finds the settings that
   follow your project's own rules.
3. Open the Orchestrator session in T3 and say **Start**, or **Run until blocked**.

> **Before you start:** the workers run with full access to your computer, so that they can work with
> nobody watching. KazT3 controls which work is accepted, not what a worker can touch. They also use
> your providers' limits.

## Read more

| Page | For |
|---|---|
| [User guide](native/README.md) | setup, your list, daily use, publishing, removal |
| [Fit KazT3 to your project](docs/FIT-YOUR-PROJECT.md) | a prompt for your AI agent: settings that follow your project's rules |
| [When something is wrong](docs/TROUBLESHOOTING.md) | what a message means and what to do |
| [Every setting](docs/SETTINGS.md) | what each one does, and the columns of the task list |
| [The commands](docs/COMMANDS.md) | using it from a terminal |
| [How it works](docs/HOW-IT-WORKS.md) | the parts, the way of one task, the code |

![The Tasks tab: each task with its kind, importance, state and where it stands](docs/images/tasks.png)

## What else is in this folder

- `native/` is KazT3. Everything else is background.
- [`history/`](history/README.md) has the documents of the first version. Its program is still at the
  top level (`desk.py`, `lab*.py`, `phase0.*`, `trial*` and others), with `examples/` and `templates/`.
- [`reviews/`](reviews/README.md) and `evidence/` hold the audits and the results of earlier trials.

## License

The code is open source under the [MIT License](LICENSE).
