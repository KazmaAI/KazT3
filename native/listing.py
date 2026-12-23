"""KazT3 listing: adding a task to the list, and changing what one says, in the owner's words.

The Orchestrator never edits the list by hand. Every row it adds or changes goes through the same
checks as the rest of the list and is kept in the record. Commands of kaz.py; see "Command
modules" there.

  add       append a task the owner wants
  edit      change what a task says, or confirm a draft
"""
from __future__ import annotations

import kaz
from kaz import Hold, rec, require, task_list

FIELDS = ("title", "kind", "criteria", "areas", "depends")
ASK_INSTEAD = "The list was not changed. Tell the owner why and ask what they want instead; the same command would be refused again."


def one_line(text):
    return " ".join((text or "").split())


def given_fields(args):
    """What the command names, in the form the list keeps it."""
    fields = {name: one_line(getattr(args, name)) for name in ("title", "kind", "criteria") if getattr(args, name) is not None}
    if args.areas is not None:
        fields["areas"] = " ".join(dict.fromkeys(map(kaz.clean_area, args.areas)))
    if args.depends is not None:
        fields["depends"] = " ".join(dict.fromkeys(args.depends))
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
        try:
            changed = book.add(fields | {"id": key, "state": "ready" if ready else "draft"}, after=args.after, before=args.before)
        except task_list.TaskError as exc:
            raise refused(exc) from None
        note(record, key, words, f"Added to the list: {fields['title']}.", added=fields, changed=changed)
        return answer(book, key, f"Added as {key}, " + ("ready to run." if ready else "still a draft."), changed)


def edit(settings, args):
    """Change what a task asks for. A task somebody works on is not changed under their hands."""
    key, words, fields = args.task, one_line(args.owner_said), given_fields(args)
    require(words, "Changing a task needs the owner's words", f"Ask the owner, then add --owner-said TEXT to: kaz edit {key}")
    with kaz.open_record(settings) as record, kaz.lock(settings, key), kaz.lock(settings, "_list"):
        book = task_list.TaskFile(settings["tasks"])
        task = book.tasks.get(key)
        require(task, f"There is no task {key} in the list.", "Run: kaz list, or add it with kaz add --title TEXT --kind KIND "
                                                             "--owner-said TEXT", "orchestrator")
        require_free(record, task)
        after = task | fields
        # Giving the missing details, or confirming what is written, is how the owner releases a draft.
        if task["state"] == "draft" and not missing(after) and (not fields or {"criteria", "areas"} & set(fields)):
            fields["state"] = "ready"
        require(fields, f"Nothing to change was named for {key}", f"Name it, such as: kaz edit {key} --criteria TEXT --owner-said TEXT",
                "orchestrator")
        rev = task["rev"]
        try:
            changed = book.edit(key, fields)
        except task_list.TaskError as exc:
            raise refused(exc) from None
        if not changed:
            return answer(book, key, "The list already says so. Nothing needed doing.", changed)
        note(record, key, words, "Changed in the list: " + ", ".join(fields) + ".", fields=fields,
             before={name: task[name] for name in fields})
        outcome = f"{key} was changed: {', '.join(fields)}."
        if book.tasks[key]["rev"] != rev:
            outcome += f" It is now revision {book.tasks[key]['rev']}"
            outcome += ", so earlier work on it no longer counts." if record.runs(key) else "."
        return answer(book, key, outcome, changed)


def require_free(record, task):
    key, runs = task["id"], record.runs(task["id"])
    require(task["state"] != "done", f"{key} is already done.", "Add what is still wanted as a new task: kaz add --title TEXT "
                                                                "--kind fix --owner-said TEXT", "orchestrator")
    latest = runs[-1] if runs else None
    require(not latest or latest["stage"] not in kaz.WORKING, f"{key} is being worked on, so the list was not changed.",
            f"To change what this run must reach: kaz decide --run {latest['run'] if latest else ''} --criteria TEXT --reason TEXT. "
            f"To change the list, first give the run up: kaz decide --run {latest['run'] if latest else ''} --drop --reason TEXT")
    out, batch = kaz.delivery_stages(record).get(latest["run"], ("", "")) if latest else ("", "")
    require(out != "published", f"{key} is in a pull request (batch {batch}), so the list was not changed.",
            "Add what is still wanted as a new task: kaz add --title TEXT --kind fix --owner-said TEXT")


# ---------------------------------------------------------------- command line

def add_fields(parser, *, new):
    parser.add_argument("--title", metavar="TEXT")
    parser.add_argument("--kind", choices=task_list.KINDS, required=new)
    parser.add_argument("--criteria", metavar="TEXT", help="what can be seen when it is done")
    parser.add_argument("--areas", nargs="+", action="extend", metavar="PATH", help="the folders or files it may change")
    parser.add_argument("--depends", nargs="*", action="extend", metavar="ID", help="tasks that must be done first")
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


COMMANDS = {"add": (add_add, add), "edit": (add_edit, edit)}
HELP = {"add": "append a task the owner wants to the list", "edit": "change what a task says, or confirm a draft"}
