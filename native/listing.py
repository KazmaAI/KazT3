"""KazT3 listing: adding tasks to the list, and changing what one says, in the owner's words.

The Orchestrator never edits the list by hand. Every row it adds or changes goes through the same
checks as the rest of the list and is kept in the record. Commands of kaz.py; see "Command
modules" there.

  add       append a task the owner wants
  edit      change what a task says, its state or its place, or confirm a draft
  import    append as drafts what another list has and this one lacks
"""
from __future__ import annotations

from pathlib import Path

import intake
import kaz
from kaz import Hold, rec, require, task_list

FIELDS = ("title", "kind", "criteria", "areas", "depends")
ASK_INSTEAD = "The list was not changed. Tell the owner why and ask what they want instead; the same command would be refused again."
SHOWN = 20  # longest list of rows put into an answer
SAID = {"value": "importance"}  # the list keeps the importance in its value column


def one_line(text):
    return " ".join((text or "").split())


def given_fields(args):
    """What the command names, in the form the list keeps it."""
    fields = {name: one_line(getattr(args, name)) for name in ("title", "kind", "criteria") if getattr(args, name) is not None}
    # An empty value, as in --areas "", empties the column.
    if args.areas is not None:
        fields["areas"] = " ".join(dict.fromkeys(kaz.clean_area(area) for area in args.areas if area.strip()))
    if args.depends is not None:
        fields["depends"] = " ".join(dict.fromkeys(key for key in args.depends if key.strip()))
    return fields


def refused(exc):
    return Hold(" ".join(exc.problems), ASK_INSTEAD)


def missing(task):
    return [name for name in ("criteria", "areas") if not task[name]]


def answer(book, key, outcome, changed):
    """Where the task stands now, and the one next step for it."""
    task = book.tasks[key]
    if task["state"] != "draft":
        who, step = "orchestrator", "Run: kaz next"
    elif missing(task):
        who, step = "orchestrator", (f"It is a draft without {' and '.join(missing(task))}. Run: kaz scout-prepare --tasks {key}, or with "
                                     f"the owner's own text: kaz edit {key} --criteria TEXT --areas PATH --owner-said TEXT")
    else:
        who, step = "owner", f"It is a draft. If the owner confirms it as written, run: kaz edit {key} --owner-said TEXT"
    return {"task": key, "title": task["title"], "rev": task["rev"], "state": task["state"], "outcome": outcome, "changed": changed,
            "who_next": who, "next": step}


def note(record, key, words, summary, **data):
    record.write([rec.event("decision", "owner" if words else "orchestrator", summary + (f" Owner's words: {words}" if words else ""),
                            task=key, data={"list": True, "owner_said": words, **data})])


def add(settings, args):
    """A new row at the end of its kind, or beside another task."""
    words, fields = one_line(args.owner_said), given_fields(args)
    require(fields.get("title"), "A task needs a title", "Ask the owner for one sentence saying what the task is.")
    with kaz.open_record(settings) as record, kaz.lock(settings, "_list"):
        book = task_list.TaskFile(settings["tasks"])
        key = args.id or task_list.next_id(book.tasks, {run["task"]["id"] for run in record.runs()})
        # Nothing runs that the owner did not ask for in full: what, when it is done, and where.
        ready = bool(words and fields.get("criteria") and fields.get("areas"))
        if args.importance:
            fields["value"] = task_list.with_importance("", args.importance)
        try:
            changed = book.add(fields | {"id": key, "state": "ready" if ready else "draft"}, after=args.after, before=args.before)
        except task_list.TaskError as exc:
            raise refused(exc) from None
        note(record, key, words, f"Added to the list: {fields['title']}.", added=fields, changed=changed)
        return answer(book, key, f"Added as {key}, " + ("ready to run." if ready else "still a draft."), changed)


def edit(settings, args):
    """Change what a task asks for, its state or its place. A task somebody works on is not changed under their hands."""
    key, words, fields = args.task, one_line(args.owner_said), given_fields(args)
    fields |= {name: value.strip() for name, value in (("state", args.state), ("order", args.order)) if value is not None}
    require(words, "Changing a task needs the owner's words", f"Ask the owner, then add --owner-said TEXT to: kaz edit {key}")
    with kaz.open_record(settings) as record, kaz.lock(settings, key), kaz.lock(settings, "_list"):
        book = task_list.TaskFile(settings["tasks"])
        task = book.tasks.get(key)
        require(task, f"There is no task {key} in the list.", "Run: kaz list, or add it with kaz add --title TEXT --kind KIND "
                                                             "--owner-said TEXT", "orchestrator")
        if args.importance:  # kept in the value column, in front of what it already says
            fields["value"] = task_list.with_importance(task["value"], args.importance)
        reopening = task["state"] == "done" and fields.get("state", "done") != "done"
        found = implied(task, fields, reopening)
        # A wish the list already meets is never refused, whatever runs there are.
        if fields and all(task[name] == value for name, value in (fields | found).items()):
            return answer(book, key, already(record, book.tasks, task), [])
        resumes = goes_on(record, book.tasks, task, fields | found)
        require_allowed(record, book.tasks, task, fields, reopening, resumes)
        fields |= found
        require(fields, f"Nothing to change was named for {key}", f"Name it, such as: kaz edit {key} --criteria TEXT --owner-said TEXT",
                "orchestrator")
        if not resumes:
            return change(record, book, key, fields, words)
    # Setting it back to ready is `resume`: the same answer. Outside the locks, which it takes itself.
    with kaz.open_record(settings) as record:
        return kaz.resume(settings, record, args, f"Resumed. Owner's words: {words}", lambda book: book.edit(key, fields))


def change(record, book, key, fields, words):
    """Write the change to the list and the record, and say where the task stands now."""
    task = book.tasks[key]
    try:
        changed = book.edit(key, fields)
    except task_list.TaskError as exc:
        raise refused(exc) from None
    if not changed:
        return answer(book, key, "The list already says so. Nothing needed doing.", changed)
    note(record, key, words, "Changed in the list: " + ", ".join(SAID.get(name, name) for name in fields) + ".", fields=fields,
         before={name: task[name] for name in fields})
    outcome = f"{key} was changed: {', '.join(SAID.get(name, name) for name in fields if name not in ('rev', 'until'))}."
    if book.tasks[key]["rev"] != task["rev"]:
        outcome += f" It is now revision {book.tasks[key]['rev']}"
        outcome += ", so earlier work on it no longer counts." if record.runs(key) else "."
    return answer(book, key, outcome, changed)


def is_held(record, tasks, run):
    """A started run that waits because of what the list says now. Nobody works on it."""
    return run["run"] in kaz.held_runs(record, tasks)


def already(record, tasks, task):
    """What to say when nothing needs changing."""
    runs = record.runs(task["id"])
    under_way = runs and runs[-1]["stage"] in kaz.WORKING and not is_held(record, tasks, runs[-1])
    if task["state"] == "postponed" and not under_way:  # under way: the owner had it started although postponed
        return f"{task['id']} is already set aside. Nothing needed doing."
    return "The list already says so. Nothing needed doing."


def goes_on(record, tasks, task, fields):
    """Setting a task that has an open run back to ready: the run goes on, as after `resume`."""
    runs = record.runs(task["id"])
    latest = runs[-1] if runs else None
    if not latest or latest["task"]["rev"] != task["rev"] or task["state"] in ("ready", "done"):
        return False
    worker = latest["worker"]
    cancelled = bool(worker) and not worker["ref"] and bool(worker.get("cancelled"))
    only_ready = fields.get("state") == "ready" and set(fields) <= {"state", "until"}
    return only_ready and (latest["stage"] == "parked" or cancelled or is_held(record, tasks, latest))


def require_allowed(record, tasks, task, fields, reopening, resumes):
    """The rules of the list and of the work in progress, before anything is written."""
    key, state, runs = task["id"], fields.get("state"), record.runs(task["id"])
    stage = runs[-1]["stage"] if runs else ""
    held = stage in kaz.WORKING and is_held(record, tasks, runs[-1])
    if state == "done" and task["state"] != "done":
        require(stage not in (*kaz.WORKING, "parked"), f"{key} still has an open run, so it was not marked done.",
                f"If the owner says it is finished without that run, run: kaz done {key} --drop-run")
    if state == "postponed":
        require(stage not in kaz.WORKING or held, f"{key} is being worked on, so the list was not changed.",
                f"To set it aside and have its worker cancelled, run: kaz postpone {key}")
    if state == "ready":
        lacking = missing(task | fields)
        require(not lacking, f"{key} cannot be ready yet: it needs {' and '.join(lacking)}.",
                f"Name what is missing, such as: kaz edit {key} --criteria TEXT --areas PATH --state ready --owner-said TEXT",
                "orchestrator")
    # A run that already waits can be set aside for good, and one that goes on is not changed under anybody's hands.
    if resumes or (held and state == "postponed" and set(fields) <= {"state", "order"}):
        return
    if set(fields) - {"order", "value"}:
        require_free(record, task, held, reopening)
    elif "order" in fields:  # the place in the queue and the importance change nothing about work under way
        require(task["state"] != "done", f"{key} is already done, so its place in the queue does not matter.", "Run: kaz next",
                "orchestrator")


def implied(task, fields, reopening):
    """What follows from the change that was named."""
    found, state = {}, fields.get("state")
    # Giving the missing details, or confirming what is written, is how the owner releases a draft.
    named = {"criteria", "areas"} & set(fields)
    if task["state"] == "draft" and not state and not missing(task | fields) and (not fields or named):
        found["state"] = "ready"
    if state and state != "postponed" and task["until"]:
        found["until"] = ""
    if reopening:  # what was built or merged for the finished task does not count for the reopened one
        found["rev"] = str(int(task["rev"]) + 1)
    return found


def require_free(record, task, held, reopening):
    key, runs = task["id"], record.runs(task["id"])
    require(task["state"] != "done" or reopening, f"{key} is already done.",
            f"To reopen it, run: kaz edit {key} --state ready --owner-said TEXT. Or add what is still wanted as a new task: "
            "kaz add --title TEXT --kind fix --owner-said TEXT", "orchestrator")
    latest = runs[-1] if runs else None
    why = "has an open run that waits, because of what the list says now" if held else "is being worked on"
    require(not latest or latest["stage"] not in kaz.WORKING, f"{key} {why}, so the list was not changed.",
            f"To change what this run must reach: kaz decide --run {latest['run'] if latest else ''} --criteria TEXT --reason TEXT. "
            f"To change the list, first give the run up: kaz decide --run {latest['run'] if latest else ''} --drop --reason TEXT")
    out, batch = kaz.delivery_stages(record).get(latest["run"], ("", "")) if latest else ("", "")
    require(out != "published", f"{key} is in a pull request (batch {batch}), so the list was not changed.",
            "Add what is still wanted as a new task: kaz add --title TEXT --kind fix --owner-said TEXT")


# ---------------------------------------------------------------- another list

def import_list(settings, args):
    """Merge another list into the one in use. Nothing that is in the list already changes."""
    words = one_line(args.owner_said)
    with kaz.open_record(settings) as record, kaz.lock(settings, "_list"):
        try:
            report = intake.merge_into(settings["tasks"], args.source, taken={run["task"]["id"] for run in record.runs()})
        except task_list.TaskError as exc:
            raise Hold(" ".join(exc.problems), "Nothing was imported. Tell the owner why; when the file is right, run the same "
                                               "command again.") from None
        record_import(record, report, Path(args.source), words)
        return import_answer(report, kaz.owner_mode(record))


def record_import(record, report, source, words):
    actor = "owner" if words else "orchestrator"
    said = f" Owner's words: {words}" if words else ""
    added = [row["id"] for row in report["added"]]
    data = {"list": True, "imported_from": str(source.resolve()), "owner_said": words}
    summary = f"Imported {source.name}: {len(added)} added, {len(report['already'])} already in the list.{said}"
    record.write([rec.event("decision", actor, summary, data=data | {"added": added,
                                                                    "already": [row["id"] for row in report["already"]]}),
                  *(rec.event("decision", actor, f"Added to the list as a draft from {source.name}.", task=key, data=data)
                    for key in added)])


def already_line(row):
    note = "Already in the list."
    if row["differs"]:
        note = f"Already in the list. The source's {', '.join(row['differs'])} differ; the list was not changed."
    return {"task": row["id"], "title": row["title"], "note": note}


def import_step(report, mode):
    """(who, the one next step) after an import."""
    if report["need_details"] and mode != "running":
        return "owner", f"The work is {mode}. When the owner lets it go on, run: kaz continue, then: kaz scout-prepare"
    if report["need_details"]:
        return "orchestrator", "Run: kaz scout-prepare"
    if len(report["added"]) > len(report["finished_in_source"]):
        return "owner", "If the owner confirms a new draft as written, run: kaz edit ID --owner-said TEXT"
    return "orchestrator", "Run: kaz next"


def import_answer(report, mode):
    added, already = report["added"], report["already"]
    outcome = f"{len(added)} task(s) added as drafts. {len(already)} already in the list, not changed."
    if report["need_details"]:
        outcome += f" {len(report['need_details'])} draft(s) need details (what is done, and where) before they can run."
    if report["finished_in_source"]:
        outcome += f" The source shows {len(report['finished_in_source'])} of the new ones as finished."
    # Those that differ first, so that a long list does not hide them.
    rows = sorted(already, key=lambda row: not row["differs"])
    answer = {"outcome": outcome, "added": len(added), "already_there": len(already),
              "new_tasks": [{"task": row["id"], "title": row["title"]} for row in added[:SHOWN]],
              "already_in_list": [already_line(row) for row in rows[:SHOWN]]}
    if len(added) > SHOWN or len(already) > SHOWN:
        answer["more"] = "Not all rows are shown; see: kaz list"
    if report["skipped"]:
        answer["not_imported"] = [f"{one['where']} (rows: {one['rows']}): {one['reason']}" for one in report["skipped"][:SHOWN]]
    who, step = import_step(report, mode)
    return answer | {"who_next": who, "next": step}


# ---------------------------------------------------------------- command line

def add_fields(parser, *, new):
    parser.add_argument("--title", metavar="TEXT")
    parser.add_argument("--kind", choices=task_list.KINDS, required=new)
    parser.add_argument("--criteria", metavar="TEXT", help="what can be seen when it is done")
    parser.add_argument("--areas", nargs="+", action="extend", metavar="PATH", help="the folders or files it may change")
    parser.add_argument("--depends", nargs="*", action="extend", metavar="ID", help="tasks that must be done first")
    parser.add_argument("--importance", choices=(*task_list.IMPORTANCE, "none"),
                        help="how important the owner calls it; none takes it away")
    parser.add_argument("--owner-said", metavar="TEXT", help="the owner's words")


def add_add(parser):
    add_fields(parser, new=True)
    parser.add_argument("--id", metavar="ID", help="default: the next free one")
    place = parser.add_mutually_exclusive_group()
    place.add_argument("--after", metavar="ID")
    place.add_argument("--before", metavar="ID")


def add_edit(parser):
    parser.add_argument("task", metavar="ID")
    add_fields(parser, new=False)
    parser.add_argument("--state", choices=task_list.STATES, help="ready needs criteria and areas; reopening a done task raises rev")
    parser.add_argument("--order", metavar="N", help="its number in the queue; smaller comes first")


def add_import(parser):
    parser.add_argument("--source", required=True, metavar="FILE", help="a list in any shape that intake reads")
    parser.add_argument("--owner-said", metavar="TEXT", help="the owner's words")


COMMANDS = {"add": (add_add, add), "edit": (add_edit, edit), "import": (add_import, import_list)}
HELP = {"add": "append a task the owner wants to the list", "edit": "change what a task says, its state or place, or confirm a draft",
        "import": "append as drafts what another list has and this one lacks"}
