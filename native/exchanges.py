"""KazT3 exchanges: a copy of everything a worker was given and everything it left, for the owner to read.

Off unless the settings say "keep_exchanges": true. Then each brief, each result file and each change
of BUILD is copied to <home>/exchanges/<run>/, numbered in the order things happened, with an index.md
that says what each file is. Working copies are deleted by `kaz clean`; these copies are not.

The files are kept as they are, with nothing masked: they can hold anything a worker read or wrote.
They stay on this computer and are only ever written. Nothing in the helper reads one back, so none
can influence a run. Standard library only, and nothing of kaz.py is used here.
"""
from __future__ import annotations

import os
import re
from datetime import datetime
from pathlib import Path

NAME, INDEX = "exchanges", "index.md"
LIMIT = 1024 * 1024  # bytes; of an unusable result that is larger, only this much is kept
SUMMARY = 100  # characters of a result's summary in the index
NUMBERED = re.compile(r"(\d+)-")

_folder = None  # <home>/exchanges; None while the switch is off


def on():
    return _folder is not None


def folder_in(home):
    return Path(home) / NAME


def configure(settings):
    """After the settings were read: on or off as they say."""
    global _folder
    try:
        _folder = folder_in(settings["home"]) if settings.get("keep_exchanges") is True else None
    except Exception:  # noqa: BLE001  keeping copies is an extra and must not stop a command
        _folder = None


def stop():
    global _folder
    _folder = None


def task_run(task, run_id):
    """The folder name of a task's run: the same as its working folder, so the two are easy to match."""
    return f"{task['id']}-r{task['rev']}-{run_id}"


def scout_run(run_id):
    return f"scout-{run_id}"


def brief(run, title, role, text):
    """The instructions exactly as the worker gets them."""
    if on():
        _keep(run, title, role, "brief.md", lambda: text.encode("utf-8"), f"the instructions given to {role.upper()}")


def result(run, title, role, raw, problem=None, about=""):
    """What the worker left. `raw` is what was read of its result file, or None when there was nothing to read;
    `problem` is why the helper could not use it; `about` is the verdict or the summary of one it could use."""
    if not on():
        return
    who, now = role.upper(), _now()
    if raw is None and not problem:
        return _keep(run, title, role, "no-result.txt", (f"{who} left no result file. First looked for it at {now}.\n"
                      "This is noted once, however often it was looked for after that.\n").encode(),
                     "no result file was there")
    if raw is None:
        return _keep(run, title, role, "result.unusable.txt",
                     f"{who}'s result file was not read: {problem}. Looked at it at {now}.\n".encode("utf-8", "replace"),
                     f"a result that was not read: {_line(problem)}")
    if not problem:
        return _keep(run, title, role, "result.json", raw, f"the result {who} left: {_line(about)[:SUMMARY]}")
    name = "result.unusable.json"
    if len(raw) > LIMIT:
        raw, name = raw[:LIMIT], "result.unusable.first-1MB.json"
    _keep(run, title, role, name, raw, f"a result the helper could not use: {_line(problem)}")


def change(run, title, patch):
    """BUILD's change as a patch from the base to the candidate. `patch` makes it, and is only called when it is kept."""
    if on():
        _keep(run, title, "build", "change.patch", patch, "BUILD's change as a patch: git apply puts it on the base")


def size(folder):
    """(how many runs have a folder, bytes of everything kept). Names and sizes only: no file is opened."""
    runs = total = 0
    try:
        for entry in os.scandir(folder):
            runs += entry.is_dir(follow_symlinks=False)
        for path, _, files in os.walk(folder):
            for name in files:
                try:
                    total += os.lstat(os.path.join(path, name)).st_size
                except OSError:
                    pass
    except OSError:
        pass
    return runs, total


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _line(text):
    return " ".join(str(text or "").split())


def _keep(run, title, role, name, data, what):
    """Write one numbered file and its line in the index. Never fails: a copy must not break or change a command."""
    try:
        if Path(run).name != run:  # a run's name is never a path
            return
        folder = _folder / run
        folder.mkdir(parents=True, exist_ok=True)
        data = data() if callable(data) else data
        # One command at a time works on a run, so the next number is free. Should something else have taken it,
        # the file is not overwritten: the number after it is used.
        number = max((int(found[1]) for found in map(NUMBERED.match, os.listdir(folder)) if found), default=0) + 1
        for number in range(number, number + 20):
            path = folder / f"{number:02d}-{role}-{name}"
            try:
                with path.open("xb") as stream:
                    stream.write(data)
                break
            except FileExistsError:
                continue
        else:
            return
        _note(folder, run, title, f"- {_now()}  {role.upper():<5}  {path.name}  {what}\n")
    except Exception:  # noqa: BLE001  a full disk, a read-only folder, a brief that is no text: the work goes on
        pass


def _note(folder, run, title, line):
    """The index is only added to, never read: what it says cannot come back into the helper."""
    index = folder / INDEX
    start = "" if index.exists() else (
        f"# {_line(title)}\n\nRun {run}. What KazT3 gave each worker and what each one left, in the order it happened.\n"
        "Kept as it was, with nothing masked, because \"keep_exchanges\" is on. KazT3 never reads these files.\n\n")
    with index.open("a", encoding="utf-8", errors="replace", newline="\n") as stream:
        stream.write(start + line)
