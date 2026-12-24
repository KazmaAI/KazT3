# What a delegated worker receives

For people. The helper writes the real texts (`kaz.py`, `audit.py` for AUDIT and `scout.py` for
SCOUT); this file only describes them, and changing it changes nothing. There are four roles:

| Role | Does | Gets |
|---|---|---|
| BUILD | writes the change | a private copy of the project |
| CHECK | reviews it | a fresh private copy at the candidate commit |
| AUDIT | a second, different review of some tasks, after CHECK has passed | another fresh copy at the candidate |
| SCOUT | proposes "done when" and areas for draft tasks | a private copy, to read only |

## 1. The message

The helper gives it as `worker.worker_message`, and the Orchestrator sends it word for word.

BUILD, CHECK and AUDIT:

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
`CONTRIBUTING.md`; SCOUT also `README.md`), that personal instructions, memory and skills loaded
from outside the copy do not count, and the exact shape of the result file.

**BUILD:** the task (`id`, `title`, `kind`, `criteria`), the allowed areas, the owner's decisions,
the rules (stay in the allowed areas, never weaken tests, no commits, run the tests), any earlier
work to continue from, the project's `build_notes` and learned notes, and the open points to
resolve.

**Shared areas** (setting `shared_areas`, for example a changelog folder where each change adds its
own file): when the allowed areas reach one, BUILD's brief says to add only its own new files there.
The gate turns a change or deletion of a file that was already there into a finding, unless the
allowed areas name that very file.

**The regression-test rule**, said in BUILD's brief when the task's kind needs one (by default a
`fix`, in a project with a regression command):

- Add a test that fails before the change and passes after it, in a test file that fits
  `test_paths`, and list that file in `regression_tests`.
- If `regression.match` is set, only those files can be run alone. At least one added or changed
  test file must be one of them and be listed.
- The gate proves it: the listed tests pass on the candidate and fail on the base with the new test
  files added. A change with no such test uses a repair. A change that has a test but a wrong or
  empty list is sent back to fix the list, without using a repair.
- For a kind that needs no such test but could merge without the owner (by default `finish`), the
  gate still tries the listed tests the same way. A test that proves nothing is no finding there;
  the work then simply waits for the owner's merge.
- With `regression.fail_codes` set (`[1]` for pytest), a test that cannot even run on the base, for
  example because it imports at the top what only the change brings, proves nothing: it must fail
  there on an assertion. Without that setting the gate cannot tell the two apart, so CHECK's brief
  asks the reviewer to read the test that is listed as proof.
- Upper and lower case are the same in every path rule (`protected`, areas, `test_paths`): `.ENV`
  is protected by `.env`.
- A changed file that is reached through a linked folder (a junction or symbolic link in the
  working copy) is refused like a link.

**CHECK:** the task, the allowed areas, the owner's decisions, the exact candidate commit, the
changed files, what the helper verified, what BUILD says it could not prove (`not_proven`), and the
diff (cut off when very long). It judges whether the candidate meets the criteria, is correct, stays
within the task and breaks nothing. It may run anything, and its changes are thrown away. BUILD's
own account of the work is left out on purpose.

**AUDIT:** the same facts as CHECK, and why it was called. It is told not to repeat CHECK's review
but to look for what a review of the task alone misses:

- regressions: callers, other features, stored data, settings and other platforms;
- risks outside the criteria: security, permissions, loss of data, concurrency, speed, failure half
  way, upgrade and rollback;
- the tests: would they fail if the behaviour were wrong? (Break the code in the copy and run them.)

Only real findings that matter for this change count; style and wishes do not. AUDIT happens when
the owner asks for it, or, depending on the setting `audit`: `always`; `risk` (the task is marked
risky, or the change touches sensitive files or is larger than a routine change); `never` (only when
asked).

**SCOUT:** the draft tasks of this run as data (with what the owner already wrote), the titles of the
other unfinished tasks for dependencies, the protected paths, the size limit of one change, and why
an earlier proposal was refused. It reads only: no installs, builds or file changes.

## 3. The result (`FOLDER/.kaz/result.json`)

One JSON object in UTF-8, at most 200 KB, with exactly these fields.

| Role | Fields |
|---|---|
| BUILD | `summary` (text), `regression_tests` (list of file paths, may be empty), `blocked` (empty text, or why it could not proceed), and optionally `not_proven` (list of at most 20 short sentences: what it could not test) |
| CHECK, AUDIT | `commit` (the candidate), `verdict` (`PASS`, `FIX` or `HOLD`), `findings` (list of texts, at most 50) |
| SCOUT | `tasks`: an object with one entry per task id, each as below |

```
{"summary": "what you changed and why",
 "regression_tests": ["tests/test_x.py"],
 "not_proven": [],
 "blocked": ""}

{"commit": "<the candidate commit>", "verdict": "PASS", "findings": []}
```

`PASS` has no findings; `FIX` and `HOLD` need at least one. `FIX` goes back to BUILD; `HOLD` waits
for the owner. What BUILD puts in `not_proven` is shown to CHECK, AUDIT and the owner.

A SCOUT entry has exactly: `coding` (true/false), `reason`, `criteria` (list), `areas` (list),
`tests` (list), `size` (`XS`, `S`, `M`, `L`, `XL`), `split` (empty, or 2 to 6 parts, each `title`,
`criteria`, `areas`), `depends` (list of `{"id", "why"}`), `questions` (list), `confidence`
(`low`, `medium`, `high`), `evidence` (list of files).

A BUILD, CHECK or AUDIT file of any other shape is refused, and the role gets the reason and is
asked again; this uses no repair. For SCOUT a wrong outer shape does the same; one bad task entry is
refused on its own and that task can be scouted again. Project files that SCOUT changed are ignored
and reported.

## Why it is done this way

- **Full folder path.** A delegated child starts in KazT3's home folder, not in its copy.
- **Instruction files named.** Not every provider loads them from a subfolder on its own.
- **A short message and a file.** The task and findings never pass through the Orchestrator.
- **One-line reply.** T3 copies a child's final reply into the Orchestrator's conversation.
- **No questions.** A question stops the worker until a person answers. SCOUT puts its questions
  in the result, BUILD in `blocked`, CHECK and AUDIT in a `HOLD` verdict.
