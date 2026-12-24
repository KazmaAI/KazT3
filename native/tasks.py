"""KazT3 task list: format, validation, selection and safe edits. Standard library only.

The list is a CSV file the owner can open in a spreadsheet. Nothing here starts work. What is
running, parked or published is recorded elsewhere and passed in as `activity`.

Public API
  load(path), parse(data)              read and validate, giving {id: task}
  validate(tasks)                      raise TaskError listing every problem
  signature(task)                      identity of a task's scope
  ordered(tasks)                       tasks in queue order
  areas_overlap(first, second, shared) could two area lists touch the same files
  in_shared(path, shared)              is a path or area inside a folder where tasks only add files
  eligible(tasks, activity, ...)       what can start now, and why everything else cannot
  overview(tasks, activity, ...)       the same as plain text
  effective_state(task, today)         the state after postpone dates are applied
  TaskFile(path)                       postpone, resume, move, skip, set_state, mark_done, add, edit, append
  next_id(tasks, taken)                a free id that looks like the others in the list
  write_new(path, tasks)               create a list, never over an existing file

Activity (all keys but "stage" are optional):
  {task_id: {"stage": "running" | "parked" | "verified" | "published" | "merged",
             "reason": "what the owner must decide",   # parked; running: what happens there now
             "work": True,                             # parked: unfinished changes exist
             "areas": ["shop/"]}}                      # if the run may touch more than the task says
  running = a worker is on it; parked = stopped for the owner; verified = checked, not yet
  published; published = waiting to be merged; merged = in the project.

Settings used here: "parallel" (default 2), "features_wait_for_fixes" (default false) and
"shared_areas" (default none): folders or patterns where many tasks each add files of their own,
so two tasks that list the same one do not stand in each other's way.
"""
from __future__ import annotations

import argparse
import codecs
import contextlib
import csv
import datetime as dt
import fnmatch
import hashlib
import io
import json
import os
import re
import shutil
import sys
import tempfile
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path

REQUIRED_FIELDS = "id title kind order rev state areas criteria depends risk value impact effort".split()
FIELDS = REQUIRED_FIELDS + ["until", "note"]
KINDS = ("fix", "finish", "new")
STATES = ("ready", "postponed", "decision", "done", "draft")
IMPORTANCE = ("critical", "high", "medium", "low")
STAGES = ("running", "parked", "verified", "published", "merged")
# The owner may change these freely without changing what a task asks for.
NOT_SCOPE = ("order", "value", "impact", "effort", "state", "until", "note")
ID_PATTERN = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,39}")
MAX_BYTES = 2_000_000
MAX_TASKS = 2000
MAX_CELL = 4000
BACKUPS_KEPT = 10


class TaskError(Exception):
    """A problem the owner can act on. `problems` holds one plain sentence each."""

    def __init__(self, *problems):
        self.problems = list(problems)
        super().__init__("\n".join(problems))


class NoList(TaskError):
    """The list's file is not there, which is how every new KazT3 folder starts. `path` is the file that was asked for,
    so a caller can tell the list in use from another file it was given."""

    def __init__(self, path):
        self.path = path
        super().__init__(f"There is no task list yet at {path}.")


def _require(ok, problem):
    if not ok:
        raise TaskError(problem)


# ---------------------------------------------------------------- reading and validation

def parse_date(text):
    """A date written as 2027-01-15, or None."""
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        with contextlib.suppress(ValueError):
            return dt.date.fromisoformat(text)
    return None


def _as_date(value):
    if value is None:
        return dt.date.today()
    if isinstance(value, dt.date):
        return value
    date = parse_date(value)
    _require(date, f"'{value}' is not a date. Write it as 2027-01-15.")
    return date


def unsafe_area(area):
    """True when an area could point outside the project or into Git's own folder."""
    path = area.replace("\\", "/")
    parts = path.split("/")
    return (path.startswith("/") or bool(re.match(r"[A-Za-z]:", path)) or ".." in parts
            or ".git" in parts or not path.strip("./"))


def _row_problems(task):
    if not ID_PATTERN.fullmatch(task["id"]):
        yield (f"the id '{task['id']}' cannot be used. Start with a letter, then letters, digits, "
               "- or _ (for example T001).")
    if not task["title"]:
        yield "the title is empty. Write a short sentence saying what the task is."
    if task["kind"] not in KINDS:
        yield f"kind is '{task['kind']}'. Write fix, finish or new."
    if not re.fullmatch(r"[0-9]{1,8}", task["order"]):
        yield f"order is '{task['order']}'. Write a whole number such as 10."
    if not re.fullmatch(r"[1-9][0-9]{0,6}", task["rev"]):
        yield (f"rev is '{task['rev']}'. Write 1 for a new task and raise it by one when you change "
               "what the task asks for.")
    if task["state"] not in STATES:
        yield f"state is '{task['state']}'. Write one of: {', '.join(STATES)}."
    if task["until"] and not parse_date(task["until"]):
        yield f"until is '{task['until']}'. Write the date as 2027-01-15, or leave it empty."
    for area in task["areas"].split():
        if unsafe_area(area):
            yield f"areas has '{area}'. Name folders or files inside the project, such as shop/ or cart.py."
    long = [name for name, value in task.items() if len(value) > MAX_CELL]
    if long:
        yield f"{', '.join(long)} is longer than {MAX_CELL} characters. Shorten it."


def find_cycle(tasks, start):
    """The chain of prerequisites leading from a task back to itself, or None."""
    stack = [(dep, [start]) for dep in tasks[start]["depends"].split()]
    seen = set()
    while stack:
        key, path = stack.pop()
        if key == start:
            return path + [start]
        if key in tasks and key not in seen:
            seen.add(key)
            stack.extend((dep, path + [key]) for dep in tasks[key]["depends"].split())
    return None


def _dependency_problems(tasks):
    # Drafts are exempt so a freshly converted list can be opened and corrected. A draft never
    # runs, and the same check applies the moment the owner confirms it.
    reported = set()
    for key, task in tasks.items():
        if task["state"] == "draft":
            continue
        for dep in task["depends"].split():
            if dep not in tasks:
                yield f"{key} depends on {dep}, which is not in the list. Correct or remove it in the depends column."
        if key not in reported:
            cycle = find_cycle(tasks, key)
            if cycle:
                reported.update(cycle)
                yield (f"These tasks wait for each other: {' needs '.join(cycle)}. "
                       "Remove one of them from a depends column.")


def validate(tasks):
    """Check a {id: task} mapping, as parse() does for a file."""
    problems = [f"{key}: {text}" for key, task in tasks.items() for text in _row_problems(task)]
    problems += _dependency_problems(tasks)
    if problems:
        raise TaskError(*problems[:20])


def _records(text):
    """Split CSV text into (original text, cells) so untouched rows can be written back exactly."""
    consumed = []

    def lines():
        for line in io.StringIO(text, newline=""):
            consumed.append(line)
            yield line

    try:
        for cells in csv.reader(lines(), strict=True):
            yield "".join(consumed), cells
            consumed.clear()
    except csv.Error as exc:
        raise TaskError(f"The task list is not a readable CSV file near '{''.join(consumed)[:60]}': {exc}. "
                        "Check for a double quote that is opened and not closed.") from None


@dataclass
class _Document:
    bom: bool
    header_raw: str
    header: list
    rows: list  # (original text, cells, task id or None for a blank row)
    tasks: dict


def _read(data):
    _require(len(data) <= MAX_BYTES, "The task list is larger than 2 MB. Move finished tasks to another file.")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise TaskError('The task list is not UTF-8 text. In your spreadsheet, save it as "CSV UTF-8".') from None
    records = _records(text)
    header_raw, header = next(records, ("", []))
    header = [name.strip() for name in header]
    _require(len(header) >= len(REQUIRED_FIELDS) and header == FIELDS[:len(header)],
             "The first row must name these columns, in this order and separated by commas: " + ",".join(FIELDS))
    rows, tasks, seen, problems = [], {}, {}, []
    for number, (raw, cells) in enumerate(records, start=2):
        if not any(cell.strip() for cell in cells):
            rows.append((raw, cells, None))
            continue
        if len(cells) != len(header):
            problems.append(f"Row {number}: has {len(cells)} values for {len(header)} columns. "
                            "Put a value that contains a comma inside double quotes.")
            continue
        task = dict.fromkeys(FIELDS, "")
        task.update((name, cell.strip()) for name, cell in zip(header, cells))
        key = task["id"]
        problems += [f"Row {number} ({key or 'no id'}): {text}" for text in _row_problems(task)]
        if key.casefold() in seen:
            problems.append(f"Row {number}: the id {key} is already used on row {seen[key.casefold()]}. "
                            "Give every task its own id.")
        seen[key.casefold()] = number
        rows.append((raw, cells, key))
        tasks[key] = task
    if len(tasks) > MAX_TASKS:
        problems.append(f"The list has more than {MAX_TASKS} tasks.")
    if not problems:
        problems = list(_dependency_problems(tasks))
    if problems:
        raise TaskError(*problems[:20])
    return _Document(data.startswith(codecs.BOM_UTF8), header_raw, header, rows, tasks)


def parse(data):
    return _read(data).tasks


def _read_bytes(path):
    try:
        return Path(path).read_bytes()
    except FileNotFoundError:
        raise NoList(path) from None
    except OSError as exc:
        raise TaskError(f"The task list cannot be read: {exc}") from None


def load(path):
    return parse(_read_bytes(path))


def signature(task):
    """Identity of a task's scope. A change here means earlier work no longer answers the task."""
    scope = {name: value for name, value in task.items() if name not in NOT_SCOPE}
    return hashlib.sha256(json.dumps(scope, sort_keys=True).encode()).hexdigest()


# ---------------------------------------------------------------- queue order and areas

def _queue_key(task):
    return task["kind"] == "new", int(task["order"]), task["id"]


def _level(value):
    """(the importance a value column starts with or "", the rest of its text)."""
    text = (value or "").strip()
    found = re.match(r"([A-Za-z]+)(?:\s*[·:,;-]\s*|\s*$)", text)
    if found and found[1].lower() in IMPORTANCE:
        return found[1].lower(), text[found.end():].strip()
    return "", text


def importance(task):
    """How important the owner calls a task: critical, high, medium, low, or "" when the list does not say.

    It is the word the value column starts with, as in "High · predictable replies".
    """
    return _level(task.get("value"))[0]


def with_importance(value, level):
    """The value column with another importance, keeping whatever else it says. "" or "none" takes it away."""
    level = "" if level in ("", "none", None) else level
    _require(level in ("", *IMPORTANCE), f"'{level}' is not an importance. Use one of: {', '.join(IMPORTANCE)}, or none.")
    rest = _level(value)[1]
    return " · ".join(part for part in (level.capitalize(), rest) if part)


def ordered(tasks):
    """Fix and finish before new, smaller order first, id breaks ties."""
    return sorted(tasks.values(), key=_queue_key)


def _area(entry):
    """(literal part, is it a pattern). A pattern is only trusted up to its first wildcard.

    Only * and ? are wildcards, as in the helper: a folder may really be called [id].
    """
    path = entry.replace("\\", "/").casefold()
    while path.startswith("./"):
        path = path[2:]
    wildcard = re.search(r"[*?]", path)
    if wildcard:
        return path[:wildcard.start()], True
    return path.rstrip("/"), False


def _entries_overlap(first, second):
    (a, a_pattern), (b, b_pattern) = first, second
    if a_pattern and b_pattern:
        return a.startswith(b) or b.startswith(a)
    if a_pattern:
        a, b, b_pattern = b, a, True
    if b_pattern:
        return a.startswith(b) or b.startswith(a + "/")
    return not a or not b or a == b or a.startswith(b + "/") or b.startswith(a + "/")


def areas_overlap(first, second, shared=()):
    """Whether two lists of areas could touch the same file. When unsure, the answer is yes.

    Meeting only inside a `shared` area does not count: each task adds files of its own there.
    """
    return any(_entries_overlap(_area(a), _area(b)) and not _meet_only_to_add(a, b, shared)
               for a in first for b in second)


def _plain(entry):
    """An area or shared entry in the form in which two of them are compared."""
    path = entry.replace("\\", "/").casefold()
    while path.startswith("./"):
        path = path[2:]
    return path.rstrip("/")


def _fits(path, pattern):
    """Only * and ? are special, as everywhere in the tool."""
    return fnmatch.fnmatchcase(path, pattern.replace("[", "[[]"))


def in_shared(entry, shared):
    """Whether a file, or everything an area entry can reach, lies in a shared area."""
    path, pattern = _area(entry)
    if pattern:  # all it reaches is below the last folder before the first wildcard
        path = path.rpartition("/")[0]
    parts = path.split("/")
    folders = ["/".join(parts[:count]) for count in range(1, len(parts) + 1)]
    return any(_fits(folder, _plain(place)) for place in shared for folder in folders if folder)


def _names_a_file(entry, shared):
    """Whether an area entry inside a shared area points at one thing in it, not at the shared folder itself."""
    path = _plain(entry)
    if _area(entry)[1] or entry.replace("\\", "/").endswith("/"):
        return False
    # A shared entry whose last part has no wildcard is a folder, so fitting it means being that folder.
    return not any(_fits(path, place) for place in map(_plain, shared) if not re.search(r"[*?]", place.rsplit("/", 1)[-1]))


def _meet_only_to_add(first, second, shared):
    if not (in_shared(first, shared) or in_shared(second, shared)):
        return False
    # Naming the same file is the one way in which both may change what is already there.
    return not (_plain(first) == _plain(second) and _names_a_file(first, shared))


# ---------------------------------------------------------------- selection

@dataclass(frozen=True)
class Selection:
    status: dict  # every task id, in queue order -> {"status": code, "reason": sentence}
    start: list   # ids that can start now, in queue order
    resumed: list  # postponed ids whose date has arrived


def is_due(task, today=None):
    """A postponed task returns on its date."""
    date = parse_date(task["until"])
    return task["state"] == "postponed" and date is not None and date <= _as_date(today)


def effective_state(task, today=None):
    return "ready" if is_due(task, today) else task["state"]


def _options(settings):
    parallel = settings.get("parallel", 2)
    wait = settings.get("features_wait_for_fixes", False)
    shared = settings.get("shared_areas", [])
    _require(type(parallel) is int and parallel >= 1, 'The setting "parallel" must be a whole number, 1 or more.')
    _require(type(wait) is bool, 'The setting "features_wait_for_fixes" must be true or false.')
    check_shared(shared)
    return parallel, wait, shared


def check_shared(shared):
    _require(isinstance(shared, list) and all(isinstance(one, str) and not unsafe_area(one) for one in shared),
             'The setting "shared_areas" must be a list of folders or patterns inside the project, such as ["changelog.d/"].')


def _check_activity(activity):
    for key, facts in activity.items():
        _require(isinstance(facts, dict) and facts.get("stage") in STAGES,
                 f"Activity for {key} needs a stage: {', '.join(STAGES)}.")
        _require(isinstance(facts.get("areas", []), list), f"Activity for {key}: areas must be a list.")


def _holds(tasks, activity, resumed):
    """Work that exists outside the project's main line and could collide with a new task."""
    phrases = {"running": "is being worked on", "parked": "has unfinished work waiting for you",
               "verified": "is waiting to be published", "published": "is waiting to be merged"}
    for key, facts in activity.items():
        stage, task = facts["stage"], tasks.get(key)
        if stage == "merged" or (stage != "running" and task and task["state"] == "done"):
            continue
        if stage == "parked":
            # Postponing a parked task is how the owner gets it out of everyone's way.
            set_aside = task and task["state"] == "postponed" and key not in resumed
            if set_aside or not facts.get("work", True):
                continue
        areas = facts.get("areas") or (task["areas"].split() if task else [])
        yield key, areas, phrases[stage]


def _result(status, reason):
    return {"status": status, "reason": reason}


def _own_status(task, facts, resumed):
    """Status decided by the task and its own record, without looking at other tasks."""
    stage = facts["stage"] if facts else None
    if stage == "merged":
        return _result("done", "Done.")
    if stage == "running":
        return _result("running", facts.get("reason") or "A worker is on it now.")
    if task["state"] == "done":
        return _result("done", "Done.")
    if stage == "verified":
        return _result("publish", "Checked and waiting to be published.")
    if stage == "published":
        return _result("merge", "Published and waiting to be merged.")
    if task["state"] == "postponed" and task["id"] not in resumed:
        until = f"until {task['until']}" if task["until"] else "until you resume it"
        return _result("postponed", f"Postponed {until}.")
    if stage == "parked":
        return _result("owner", "Needs you: " + (facts.get("reason") or "it stopped and is waiting for you."))
    if task["state"] == "draft":
        return _result("draft", "Still a draft. Confirm it before it can run.")
    if task["state"] == "decision":
        note = f" Note: {task['note'][:200]}" if task["note"] else ""
        return _result("owner", "Needs your decision." + note)
    missing = [text for field, text in (("criteria", "no acceptance criteria"), ("areas", "no areas it may change"))
               if not task[field].strip()]
    if missing:
        return _result("incomplete", f"Cannot run yet: it has {' and '.join(missing)}.")
    return None


def _describe(key, tasks, status):
    if key not in tasks:
        return "not in the list"
    words = {"running": "in progress", "publish": "waiting to be published", "merge": "waiting to be merged",
             "owner": "needs you", "postponed": "postponed", "draft": "still a draft",
             "incomplete": "missing details"}
    return words.get(status.get(key, {}).get("status"), "not done yet")


def _prerequisites(tasks, roots):
    found, stack = set(), [dep for task in roots for dep in task["depends"].split()]
    while stack:
        key = stack.pop()
        if key in tasks and key not in found:
            found.add(key)
            stack.extend(tasks[key]["depends"].split())
    return found


def eligible(tasks, activity=None, settings=None, today=None, blocked=""):
    """Say for every task whether it can start now and, if not, why.

    `blocked` is a reason why nothing at all can start now, although some tasks are ready for it.
    """
    activity = activity or {}
    _check_activity(activity)
    parallel, features_wait, shared = _options(settings or {})
    today = _as_date(today)
    queue = ordered(tasks)
    resumed = [task["id"] for task in queue if is_due(task, today)]
    done = {task["id"] for task in queue
            if task["state"] == "done" or activity.get(task["id"], {}).get("stage") == "merged"}
    holds = list(_holds(tasks, activity, resumed))

    status = {}
    for task in queue:
        own = _own_status(task, activity.get(task["id"]), resumed)
        if own:
            status[task["id"]] = own

    candidates = []
    for task in queue:
        key, areas = task["id"], task["areas"].split()
        if key in status:
            continue
        pending = [dep for dep in task["depends"].split() if dep not in done]
        if pending:
            listed = ", ".join(f"{dep} ({_describe(dep, tasks, status)})" for dep in pending)
            status[key] = _result("waiting", f"Waits for {listed}.")
            continue
        holder = next(((other, phrase) for other, held, phrase in holds
                       if other != key and areas_overlap(areas, held, shared)), None)
        if holder:
            status[key] = _result("waiting", f"Would change the same files as {holder[0]}, which {holder[1]}.")
            continue
        candidates.append(task)

    if features_wait:
        unfinished = [task for task in queue if task["kind"] != "new" and task["id"] not in done]
        stuck = [task["id"] for task in unfinished
                 if status.get(task["id"], {}).get("status") in ("owner", "incomplete", "waiting")]
        if stuck:
            # A feature that a fix is waiting for must still run, or both would wait forever.
            needed = _prerequisites(tasks, unfinished)
            for task in candidates:
                if task["kind"] == "new" and task["id"] not in needed:
                    status[task["id"]] = _result(
                        "waiting", f"New features wait while {stuck[0]} is stuck (setting features_wait_for_fixes).")
            candidates = [task for task in candidates if task["id"] not in status]

    free = parallel - sum(1 for facts in activity.values() if facts["stage"] == "running")
    chosen = []
    for task in candidates:
        key = task["id"]
        clash = next((other["id"] for other in chosen
                      if areas_overlap(task["areas"].split(), other["areas"].split(), shared)), None)
        if blocked:
            status[key] = _result("queued", blocked)
        elif clash:
            status[key] = _result("queued", f"Would change the same files as {clash}, which starts first.")
        elif len(chosen) >= free:
            status[key] = _result("queued", f"Ready. Waits for a free worker (at most {parallel} at a time).")
        else:
            chosen.append(task)
            returned = f" Its postpone date {task['until']} has arrived." if key in resumed else ""
            status[key] = _result("start", "Can start now." + returned)

    return Selection({task["id"]: status[task["id"]] for task in queue}, [task["id"] for task in chosen], resumed)


def overview(tasks, activity=None, settings=None, today=None, limit=20, blocked=""):
    """A plain summary an assistant can pass on to the owner."""
    picked = eligible(tasks, activity, settings, today, blocked)
    counts = Counter(task["state"] for task in tasks.values())
    summary = ", ".join(f"{counts[state]} {state}" for state in STATES if counts[state])
    lines = [f"Tasks: {len(tasks)}" + (f" ({summary})" if summary else "")]
    if picked.resumed:
        lines.append("Back from postponement by date: " + ", ".join(picked.resumed))
    sections = (("Can start now", ("start",)), ("In progress", ("running", "publish", "merge")),
                ("Needs you", ("owner",)), ("Missing details", ("incomplete",)),
                ("Waiting", ("waiting", "queued")), ("Postponed", ("postponed",)),
                ("Not confirmed yet", ("draft",)))
    for heading, codes in sections:
        ids = [key for key, result in picked.status.items() if result["status"] in codes]
        if not ids and heading not in ("Can start now", "Needs you"):
            continue
        lines += ["", f"{heading} ({len(ids)}):"]
        lines += [f"- {key} {tasks[key]['title']}: {picked.status[key]['reason']}" for key in ids[:limit]]
        if len(ids) > limit:
            lines.append(f"- and {len(ids) - limit} more")
        if not ids:
            lines.append("- nothing")
    return "\n".join(lines)


# ---------------------------------------------------------------- new tasks and places in the queue

def next_id(tasks, taken=()):
    """A free id in the pattern most ids of the list have, such as T014 after T013.

    `taken` are ids that were used before and are no longer in the list: their story must not get mixed up.
    """
    used = {key.casefold() for key in (*tasks, *taken)}
    numbered = [found.groups() for key in tasks if (found := re.fullmatch(r"(.*?)([0-9]+)", key))]
    prefix = Counter(prefix for prefix, _ in numbered).most_common(1)[0][0] if numbered else "T"
    digits = [number for other, number in numbered if other == prefix]
    width = max(map(len, digits), default=3)
    number = max(map(int, digits), default=0) + 1
    while f"{prefix}{number:0{width}}".casefold() in used:
        number += 1
    return f"{prefix}{number:0{width}}"


def _numbers(queue, index, task_id):
    """{id: order} that puts a task at this place of a queue it is not in, changing as few rows as possible."""
    if index == len(queue):
        return {task_id: int(queue[-1]["order"]) + 10 if queue else 10}
    low = int(queue[index - 1]["order"]) if index else -1
    high = int(queue[index]["order"])
    if high - low >= 2:
        return {task_id: (low + high + 1) // 2}
    last = max(low + 1, high)  # no free number between the neighbours, so push the following tasks down
    numbers = {task_id: last}
    for following in queue[index:]:
        if int(following["order"]) > last:
            break
        last += 1
        numbers[following["id"]] = last
    return numbers


# ---------------------------------------------------------------- writing

def safe_cell(value):
    """A spreadsheet runs a cell that starts like a formula, so mark such a cell as text."""
    return "'" + value if value.startswith(("=", "+", "-", "@", "\t", "\r")) else value


def _line(cells, end):
    out = io.StringIO()
    csv.writer(out, lineterminator="\r\n").writerow(cells)
    return out.getvalue()[:-2] + end


def _ending(raw):
    return raw[len(raw.rstrip("\r\n")):]


def _render(tasks):
    text = _line(FIELDS, "\r\n") + "".join(
        _line([safe_cell(task.get(name, "")) for name in FIELDS], "\r\n") for task in tasks)
    return codecs.BOM_UTF8 + text.encode()


def _create(path, data):
    try:
        with open(path, "xb") as stream:
            stream.write(data)
    except FileExistsError:
        raise TaskError(f"{path} already exists. Choose a new file name; nothing was overwritten.") from None
    except OSError as exc:
        raise TaskError(f"{path} cannot be written: {exc}") from None


def write_new(path, tasks):
    """Create a task list from task dicts. Never overwrites."""
    data = _render(tasks)
    parse(data)
    _create(path, data)


@contextlib.contextmanager
def _lock(path):
    """Stops two helpers from saving over each other.

    The operating system holds the lock and frees it when the process ends, however it ends. So a
    lock is never taken from a saver that is only slow, and a crash leaves nothing that blocks.
    """
    lock = path.with_name(path.name + ".lock")
    busy = "Another change to the task list is being saved. Try again in a moment."
    try:
        stream = lock.open("a+b")
    except PermissionError:  # Windows refuses a lock file that another saver is removing right now
        raise TaskError(busy) from None
    except OSError as exc:
        raise TaskError(f"The task list could not be saved: {exc}") from None
    try:
        try:
            if os.name == "nt":
                import msvcrt
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise TaskError(busy) from None
        yield
    finally:
        stream.close()  # closing the file releases the lock
        # Windows refuses to remove a file another saver has open, so tidying up is safe there.
        # Elsewhere the empty file stays: removing it would let two savers lock two different files.
        if os.name == "nt":
            with contextlib.suppress(OSError):
                lock.unlink()


def _backup(path, data):
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    _create(path.with_name(f"{path.name}.{stamp}.bak"), data)
    ours = re.compile(re.escape(path.name) + r"\.\d{8}-\d{6}-\d{6}\.bak")
    copies = sorted(p for p in path.parent.iterdir() if ours.fullmatch(p.name))
    for old in copies[:-BACKUPS_KEPT]:
        old.unlink(missing_ok=True)


def _replace_file(path, data):
    handle, temp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        shutil.copymode(path, temp)
        os.replace(temp, path)
    except OSError as exc:
        raise TaskError(f"The task list could not be saved: {exc}. Close it in other programs and try again.") from None
    finally:
        with contextlib.suppress(OSError):  # keep the reason for the failure, not the cleanup's
            Path(temp).unlink(missing_ok=True)


class TaskFile:
    """A task list opened for editing.

    Every edit checks the whole result, keeps a dated copy of the previous file, and refuses if
    the file changed since it was read. Rows are never reordered and untouched rows keep their
    exact text. Each edit returns the ids it changed.
    """

    def __init__(self, path):
        self.path = Path(path)
        self._open(_read_bytes(self.path))

    def _open(self, data):
        self._data, self._document = data, _read(data)
        self.tasks = self._document.tasks

    def _task(self, task_id):
        _require(task_id in self.tasks, f"There is no task {task_id} in the list.")
        return self.tasks[task_id]

    def _compose(self, updates, replace, added=()):
        document = self._document
        header = document.header
        changed_fields = {name for fields in updates.values() for name, value in fields.items() if value}
        changed_fields |= {name for rows in (*replace.values(), added) for task in rows
                           for name, value in task.items() if value}
        widen = not changed_fields <= set(header)  # an older list without the until and note columns
        if widen:
            header = FIELDS
        default_end = _ending(document.header_raw) or "\r\n"
        parts = [_line(header, _ending(document.header_raw)) if widen else document.header_raw]
        for raw, cells, key in document.rows:
            if key is None:
                parts.append(raw)
            elif key in replace:
                rows = replace[key]
                for index, task in enumerate(rows):
                    end = _ending(raw) if index == len(rows) - 1 else default_end
                    parts.append(_line([safe_cell(task.get(name, "")) for name in header], end))
            elif key in updates or widen:
                fields = updates.get(key, {})
                padded = cells + [""] * (len(header) - len(cells))
                parts.append(_line([safe_cell(fields[name]) if name in fields else cell
                                    for name, cell in zip(header, padded)], _ending(raw)))
            else:
                parts.append(raw)
        if added and not _ending(parts[-1]):
            parts.append(default_end)
        parts += [_line([safe_cell(task.get(name, "")) for name in header], default_end) for task in added]
        return (codecs.BOM_UTF8 if document.bom else b"") + "".join(parts).encode()

    def rewrite(self, updates=None, replace=None, out=None):
        """Change fields of rows ({id: {field: value}}) or replace rows ({id: [task, ...]}).

        With `out`, the result goes to that new file and this list is left as it is.
        """
        updates, replace = updates or {}, replace or {}
        for key in [*updates, *replace]:
            self._task(key)
        for fields in updates.values():
            _require(set(fields) <= set(FIELDS) - {"id"}, "Only the columns of the list can be changed, not the id.")
        updates = {key: {name: value for name, value in fields.items() if value != self.tasks[key][name]}
                   for key, fields in updates.items()}
        updates = {key: fields for key, fields in updates.items() if fields}
        data = self._compose(updates, replace)
        parse(data)
        changed = [*updates, *replace]
        if out is not None:
            _create(out, data)
        else:
            self._save(data)
        return changed

    def _save(self, data):
        if data == self._data:
            return
        with _lock(self.path):
            _require(_read_bytes(self.path) == self._data,
                     "The task list changed after it was read (perhaps saved in a spreadsheet). "
                     "Nothing was written. Read it again and repeat the change.")
            _backup(self.path, self._data)
            _replace_file(self.path, data)
        self._open(data)

    def add(self, task, *, after=None, before=None):
        """Append a new row. Its place in the queue is the end of its kind, or beside another task."""
        task = dict.fromkeys(FIELDS, "") | {"rev": "1", "state": "draft"} | task
        key = task["id"]
        _require(key.casefold() not in {other.casefold() for other in self.tasks}, f"The id {key} is already used in the list.")
        unknown = [dep for dep in task["depends"].split() if dep not in self.tasks]
        _require(not unknown, f"{key} depends on {', '.join(unknown)}, which is not in the list.")
        numbers = self._place_of_new(task, after, before)
        task["order"] = str(numbers.pop(key))
        updates = {other: {"order": str(number)} for other, number in numbers.items()}
        data = self._compose(updates, {}, [task])
        parse(data)
        self._save(data)
        return [key, *updates]

    def append(self, rows):
        """Add complete rows after the last one. Their order numbers are taken as given."""
        if not rows:
            return []
        data = self._compose({}, {}, [dict.fromkeys(FIELDS, "") | row for row in rows])
        parse(data)
        self._save(data)
        return [row["id"] for row in rows]

    def _place_of_new(self, task, after, before):
        queue = [other for other in ordered(self.tasks) if (other["kind"] == "new") == (task["kind"] == "new")]
        anchor = after or before
        if not anchor:
            return _numbers(queue, len(queue), task["id"])
        place = next((n for n, other in enumerate(queue) if other["id"] == self._task(anchor)["id"]), None)
        if place is None and after and task["kind"] == "new":
            return _numbers(queue, 0, task["id"])  # every new feature comes after every fix anyway
        _require(place is not None, "Fixes and unfinished work always come before new features, so this cannot be placed "
                                    f"{'after' if after else 'before'} {anchor}.")
        return _numbers(queue, place + bool(after), task["id"])

    def edit(self, task_id, changes):
        """Change what a task says. Another scope raises its revision, because earlier work no longer answers it."""
        task = self._task(task_id)
        changes = {name: value for name, value in changes.items() if value != task[name]}
        if task["state"] != "draft" and "rev" not in changes and signature(task | changes) != signature(task):
            changes["rev"] = str(int(task["rev"]) + 1)
        return self.rewrite({task_id: changes}) if changes else []

    def set_state(self, task_id, state):
        task = self._task(task_id)
        _require(state in STATES, f"'{state}' is not a state. Use one of: {', '.join(STATES)}.")
        until = task["until"] if state == "postponed" else ""
        return self.rewrite({task_id: {"state": state, "until": until}})

    def mark_done(self, task_id):
        return self.set_state(task_id, "done")

    def _can_postpone(self, task_id):
        state = self._task(task_id)["state"]
        _require(state != "done", f"{task_id} is already done, so it cannot be postponed.")
        _require(state != "draft", f"{task_id} is still a draft and will not run anyway. Confirm it first.")

    def postpone(self, task_id, until=None, today=None):
        """Set aside a task, for good or until a date."""
        self._can_postpone(task_id)
        if until:
            date = _as_date(until)
            _require(date > _as_date(today), f"{date} is not in the future. Choose a later date.")
            _require(self.tasks[task_id]["state"] != "decision",
                     f"{task_id} is waiting for your decision, so it must not return by itself on a date. "
                     "Postpone it without a date, or decide first.")
            until = date.isoformat()
        return self.rewrite({task_id: {"state": "postponed", "until": until or ""}})

    def resume(self, task_id):
        state = self._task(task_id)["state"]
        _require(state == "postponed", f"{task_id} is not postponed; its state is {state}.")
        return self.rewrite({task_id: {"state": "ready", "until": ""}})

    def skip(self, task_id, cascade=False):
        """Postpone a task and, with cascade, everything that needs it."""
        self._can_postpone(task_id)
        targets = [task_id]
        if cascade:
            targets += [key for key, task in self.tasks.items()
                        if key != task_id and task["state"] in ("ready", "decision")
                        and task_id in _prerequisites(self.tasks, [task])]
        return self.rewrite({key: {"state": "postponed", "until": ""} for key in targets})

    def move(self, task_id, before):
        """Place a task just before another one, renumbering as few rows as possible."""
        task, other = self._task(task_id), self._task(before)
        _require(task_id != before, "A task cannot be moved before itself.")
        _require("done" not in (task["state"], other["state"]), "Finished tasks have no place in the queue.")
        _require((task["kind"] == "new") == (other["kind"] == "new"),
                 "Fixes and unfinished work always come before new features, so "
                 f"{task_id} cannot be moved before {before}.")
        queue = [t for t in ordered(self.tasks) if (t["kind"] == "new") == (task["kind"] == "new")
                 and t["state"] != "done" and t["id"] != task_id]
        index = next(i for i, t in enumerate(queue) if t["id"] == before)
        previous = queue[index - 1] if index else None
        if _queue_key(task) < _queue_key(other) and (not previous or _queue_key(previous) < _queue_key(task)):
            return []
        return self.rewrite({key: {"order": str(number)} for key, number in _numbers(queue, index, task_id).items()})


# ---------------------------------------------------------------- command line

def _arguments(argv):
    parser = argparse.ArgumentParser(prog="tasks", description="Read and edit a KazT3 task list.")
    commands = parser.add_subparsers(dest="command", required=True)

    def command(name, help_text, *, task=False):
        sub = commands.add_parser(name, help=help_text)
        sub.add_argument("list", help="the task list CSV file")
        if task:
            sub.add_argument("task", help="task id")
        return sub

    command("check", "check the file for mistakes")
    for name, help_text in (("next", "what can start now, as JSON"), ("overview", "a plain summary")):
        sub = command(name, help_text)
        sub.add_argument("--activity", help="JSON file with what is running, parked or published")
        sub.add_argument("--parallel", type=int, default=2)
        sub.add_argument("--features-wait-for-fixes", action="store_true")
        sub.add_argument("--today", help="pretend today is this date (2027-01-15)")
    command("postpone", "set a task aside", task=True).add_argument("--until", help="date it returns (2027-01-15)")
    command("resume", "bring a postponed task back", task=True)
    command("move", "change the queue order", task=True).add_argument("--before", required=True)
    command("skip", "postpone a task", task=True).add_argument("--cascade", action="store_true",
                                                              help="also everything that needs it")
    command("state", "set a task's state", task=True).add_argument("state", choices=STATES)
    command("done", "mark a task done", task=True)
    return parser.parse_args(argv)


def _run(args):
    if args.command == "check":
        return f"OK: {len(load(args.list))} tasks."
    if args.command in ("next", "overview"):
        activity = {}
        if args.activity:
            try:
                activity = json.loads(Path(args.activity).read_text(encoding="utf-8-sig"))
            except (OSError, ValueError) as exc:
                raise TaskError(f"The activity file cannot be read: {exc}") from None
        settings = {"parallel": args.parallel, "features_wait_for_fixes": args.features_wait_for_fixes}
        if args.command == "overview":
            return overview(load(args.list), activity, settings, args.today)
        picked = eligible(load(args.list), activity, settings, args.today)
        return json.dumps(asdict(picked), ensure_ascii=False, indent=1)
    book = TaskFile(args.list)
    edits = {"postpone": lambda: book.postpone(args.task, args.until),
             "resume": lambda: book.resume(args.task),
             "move": lambda: book.move(args.task, args.before),
             "skip": lambda: book.skip(args.task, args.cascade),
             "state": lambda: book.set_state(args.task, args.state),
             "done": lambda: book.mark_done(args.task)}
    changed = edits[args.command]()
    return "Changed: " + ", ".join(changed) if changed else "Nothing to change."


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    args = _arguments(argv)
    try:
        print(_run(args))
    except NoList as exc:  # here the file was named by hand, so a wrong name is the likely reason
        print(f"There is no file at {exc.path}.", file=sys.stderr)
        return 2
    except TaskError as exc:
        print(exc, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
