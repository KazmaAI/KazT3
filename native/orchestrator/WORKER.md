# What a delegated worker receives

For people. The helper writes the real texts (`kaz.py`, and `scout.py` for SCOUT); this file only
describes them, and changing it changes nothing. There are three roles: BUILD, CHECK and SCOUT.
(Settings also accept an `audit` role, but nothing starts it yet.)

## 1. The message

The helper gives it as `worker.worker_message`, and the Orchestrator sends it word for word.

BUILD and CHECK:

```
You are ROLE for TASK. Change into FOLDER, read .kaz/brief.md there and follow it exactly.
Write your result to .kaz/result.json in that folder. Do not delegate, commit or push.
Do not ask questions. Reply with one line only: Result written.
```

SCOUT:

```
You are SCOUT. Change into FOLDER, read FOLDER/.kaz/brief.md and follow it exactly. Write your
result to FOLDER/.kaz/result.json. Do not change any project file. Do not delegate, commit or push.
Do not ask questions. Reply with one line only: Result written.
```

## 2. The brief (`FOLDER/.kaz/brief.md`)

**All roles:** the full path of their private copy and an order to work only there, which of the
project's own instruction files at its top level to read (`AGENTS.md`, `CLAUDE.md`, `GEMINI.md`,
`CONTRIBUTING.md`; SCOUT also `README.md`), and the exact shape of the result file.

**BUILD and CHECK:** the task (`id`, `title`, `kind`, `criteria`), the allowed areas and the owner's
decisions.

**BUILD also gets:** the rules (stay in the allowed areas, never weaken tests, no commits, add a
regression test for a fix, run the tests), any earlier work to continue from, the project's
`build_notes` and learned notes, and the open points to resolve.

**CHECK also gets:** the exact candidate commit, the changed files, what the helper verified, and
the diff (cut off when very long). It may run anything, and its changes are thrown away. BUILD's
own account of the work is left out on purpose.

**SCOUT gets:** the draft tasks of this run as data (with what the owner already wrote), the titles
of the other unfinished tasks for dependencies, the protected paths, the size limit of one change,
and why an earlier proposal was refused. It reads only: no installs, builds or file changes.

## 3. The result (`FOLDER/.kaz/result.json`)

One JSON object in UTF-8, at most 200 KB, with exactly these fields.

| Role | Fields |
|---|---|
| BUILD | `summary` (text), `regression_tests` (list of file paths, may be empty), `blocked` (empty text, or why it could not proceed) |
| CHECK | `commit` (the candidate), `verdict` (`PASS`, `FIX` or `HOLD`), `findings` (list of texts, at most 50) |
| SCOUT | `tasks`: one entry per task id, each as below |

`PASS` has no findings; `FIX` and `HOLD` need at least one.

A SCOUT entry has exactly: `coding` (true/false), `reason`, `criteria` (list), `areas` (list),
`tests` (list), `size` (`XS`, `S`, `M`, `L`, `XL`), `split` (empty, or 2 to 6 parts, each `title`,
`criteria`, `areas`), `depends` (list of `{"id", "why"}`), `questions` (list), `confidence`
(`low`, `medium`, `high`), `evidence` (list of files).

A BUILD or CHECK file of any other shape is refused, and the role gets the reason and is asked
again. For SCOUT a wrong outer shape does the same; one bad task entry is refused on its own and
that task can be scouted again. Project files that SCOUT changed are ignored and reported.

## Why it is done this way

- **Full folder path.** A delegated child starts in KazT3's home folder, not in its copy.
- **Instruction files named.** Not every provider loads them from a subfolder on its own.
- **A short message and a file.** The task and findings never pass through the Orchestrator.
- **One-line reply.** T3 copies a child's final reply into the Orchestrator's conversation.
- **No questions.** A question stops the worker until a person answers. SCOUT puts its questions
  in the result, BUILD in `blocked`, CHECK in a `HOLD` verdict.
