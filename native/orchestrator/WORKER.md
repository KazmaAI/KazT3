# What a delegated worker receives

For people. The helper writes the real texts (`kaz.py`); this file only describes them, and
changing it changes nothing. There are two roles, BUILD and CHECK.

## 1. The message

The helper prints it as `worker_message`, and the Orchestrator sends it word for word:

```
You are ROLE for TASK. Change into FOLDER, read .kaz/brief.md there and follow it exactly.
Write your result to .kaz/result.json in that folder. Do not delegate, commit or push.
Do not ask questions. Reply with one line only: Result written.
```

## 2. The brief (`FOLDER/.kaz/brief.md`)

**Both roles:** the full path of their private copy and an order to work only there; which of the
project's own `AGENTS.md`, `CLAUDE.md`, `GEMINI.md` and `CONTRIBUTING.md` to read; the task (ID,
title, kind, acceptance criteria); the allowed areas; the owner's decisions; the exact shape of
the result file.

**BUILD also gets:** the rules (stay in the allowed areas, never weaken tests, no commits, add a
regression test for a fix, run the tests), any earlier work to continue from, the project's
`build_notes` and learned notes, and the open points to resolve.

**CHECK also gets:** the exact candidate commit, the changed files, what the helper verified, and
the diff (cut off when very long). It may run anything, and its changes are thrown away. BUILD's
own account of the work is left out on purpose.

## 3. The result (`FOLDER/.kaz/result.json`)

| Role | Fields, exactly these |
|---|---|
| BUILD | `summary`, `regression_tests` (file paths), `blocked` (empty, or why it could not proceed) |
| CHECK | `commit` (the candidate), `verdict` (`PASS`, `FIX` or `HOLD`), `findings` |

`PASS` has no findings; `FIX` and `HOLD` need at least one. A file of any other shape is refused,
and the role is asked again with the reason added to its brief.

## Why it is done this way

- **Full folder path.** A delegated child starts in KazT3's home folder, not in its copy.
- **Instruction files named.** Not every provider loads them from a subfolder on its own.
- **A short message and a file.** The task and findings never pass through the Orchestrator.
- **One-line reply.** T3 copies a child's final reply into the Orchestrator's conversation.
- **No questions.** A question stops the worker until a person answers.
