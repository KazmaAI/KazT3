"""KazT3 guidance: what is open right now and the one next step for it, and what to recommend.

The Orchestrator acts only on what an answer tells it, so an answer that says "nothing" without
saying what to do instead leaves it stuck. Every text here names a command that exists and that
will not be refused in the state it is given for. Reads only; decides nothing. Part of kaz.py.
"""
from __future__ import annotations

import re

import kaz
import workers

# How a review shows, after several rounds, that the same place cannot be agreed on or that new places keep coming.
WIDER = ("Each review found the same kind of gap in other files, so the task is wider than one change. Split it, or let BUILD fix "
         "every remaining case in one pass.")


# ---------------------------------------------------------------- one task of the list

def step_for(task, result, facts=None):
    """(who, what to do) about a task in the state that the selection gave it."""
    key, code = task["id"], result["status"]
    missing = [name for name in ("criteria", "areas") if not task[name]]
    fill = f"kaz edit {key} --criteria TEXT --areas PATH --owner-said TEXT"
    if code == "start":
        return "orchestrator", f"Run: kaz prepare --task {key}"
    if code in ("running", "publish", "merge"):
        return "orchestrator", f"Run: kaz status --task {key}"
    if code == "draft" and missing:
        return "orchestrator", f"Run: kaz scout-prepare --tasks {key}"
    if code == "draft":
        return "owner", f"If the owner confirms it as written, run: kaz edit {key} --owner-said TEXT"
    if code == "incomplete":
        return "owner", f"Ask the owner what is missing, then run: {fill}"
    if code == "postponed":
        return "owner", f"When the owner wants it, run: kaz resume {key}"
    if code == "owner" and (facts or {}).get("dropped"):
        return "owner", f"If the owner wants it after all, run: kaz prepare --task {key} --force"
    if code == "owner" and facts:
        return "owner", f"Run: kaz status --task {key}, and tell the owner what it recommends"
    if code == "owner" and missing:
        return "owner", f"Ask the owner to decide and what is missing, then run: {fill}, and: kaz prepare --task {key} --force"
    if code == "owner":
        return "owner", f"If the owner decides to do it as written, run: kaz prepare --task {key} --force. If not now: kaz postpone {key}"
    return "orchestrator", "Run: kaz next"


# ---------------------------------------------------------------- everything that is open

def item(what, who, step, **more):
    """One open thing. follow_up=True: it finishes something and starts nothing, so it is also shown while paused."""
    return {"what": what, "who_next": who, "next": step, **more}


def cancel_item(row, command):
    return item(f"Cancel the {row['role'].upper()} worker of {row['task']} ({row['worker_ref']}) if it is still running.",
                "orchestrator", f"When it has ended, run: {command}")


def run_items(record, held):
    """(what the Orchestrator can do now, workers to wait for) from the runs."""
    now, later = [], []
    for state in record.runs():
        key, worker, run_id = state["task"]["id"], state["worker"], state["run"]
        provider = state["hold"].get("provider") if state["stage"] == "parked" else ""
        if provider and provider not in workers.limited(record):
            now.append(item(f"{key} can go on: {provider} works again.", "orchestrator", workers.continue_step(state)))
        if state["stage"] not in kaz.WORKING or run_id in held:
            continue
        role = state["stage"]
        command = f"kaz {kaz.AFTER[role]} --run {run_id}"
        if state["recheck"] or state["todo"]:
            now.append(item(f"{key} waits for the helper, not for a worker.", "orchestrator", f"Run: {command}", follow_up=True))
        elif worker and not worker["ref"]:
            now.append(item(f"The {role.upper()} worker of {key} has not been started.", "orchestrator",
                            f"Run: kaz status --task {key}, and send its worker_message to {role.upper()}", follow_up=True))
        elif worker:
            later.append(item(f"{role.upper()} is working on {key} ({worker['ref']}).", role, f"When it has ended, run: {command}",
                              follow_up=True))
    return now, later


def owner_items(tasks, facts, picked):
    rows = [(tasks[key], result) for key, result in picked.status.items() if result["status"] in ("owner", "incomplete", "draft")]
    found = []
    for task, result in rows:
        known = facts.get(task["id"], {})
        who, step = step_for(task, result, known)
        if who == "owner":
            # A run that waits for the owner was under way; the rest would start something.
            stopped_work = known.get("stage") == "parked" and not known.get("dropped")
            found.append(item(f"{task['id']} {task['title']}: {result['reason']}", who, step, task=task["id"],
                              **({"follow_up": True} if stopped_work else {})))
    return found


def open_items(settings, record, tasks, facts, picked, waiting):
    """Everything that is open, what can be done now first, then what to wait for, then what the owner must say."""
    now, later = run_items(record, kaz.held_runs(record, tasks))
    owner = []
    idle = not picked.start and not any(one["stage"] == "running" for one in facts.values())
    for one in module_items(settings, record, tasks, waiting, idle):
        (now if one["who_next"] == "orchestrator" and not one.get("look_again_minutes") else
         owner if one["who_next"] == "owner" else later).append(one)
    owner += owner_items(tasks, facts, picked)
    owner += [item(f"{name} is at its limit.", "owner", workers.clear_step(name)) for name in workers.limited(record)]
    return now + later + owner


def module_items(settings, record, tasks, waiting, idle):
    for name, module in kaz.command_modules()[0].items():
        if hasattr(module, "open_items"):
            try:
                yield from module.open_items(settings, record, tasks, waiting, idle)
            except kaz.Hold as exc:  # wrong settings for one module must not hide the rest
                yield item(f"The settings for {name} are wrong: {exc}.", "owner", "The owner corrects them. Then run: kaz check",
                           follow_up=True)


def nothing_open(tasks):
    left = sum(1 for task in tasks.values() if task["state"] != "done")
    if not tasks:
        return "owner", "The list is empty. Ask the owner what to do, then run: kaz add --title TEXT --kind KIND --owner-said TEXT"
    if left:
        return "owner", f"Nothing is open. {left} task(s) are set aside or wait for others; see kaz list. Tell the owner."
    return "owner", "Every task is done. Tell the owner, with: kaz report"


def next_step(tasks, start, items):
    """The one thing to do now."""
    full = next((one for one in items if one.get("batch_full")), None)
    if full:
        return full["who_next"], full["next"]
    if start:
        return "orchestrator", f"Run: kaz prepare --task {start[0]}"
    if not items:
        return nothing_open(tasks)
    first = items[0]
    if first["who_next"] == "owner":
        more = f" {len(items) - 1} more in `open`." if len(items) > 1 else ""
        return "owner", ("Nothing can go on without the owner. Tell them what is in `open`, once. "
                         f"First: {first['what']} {first['next']}.{more}")
    return first["who_next"], f"Nothing new can start. {first['what']} {first['next']}"


def paused_step(items):
    """The one thing to do while nothing new may start."""
    if not items:
        return "owner", ("The owner has paused the work and nothing is under way. Start nothing until they say so and you run: "
                         "kaz continue")
    first = items[0]
    return first["who_next"], f"The owner has paused the work, so start nothing new. Still under way: {first['what']} {first['next']}"


# ---------------------------------------------------------------- a run that waits for the owner

def named_files(findings, names):
    """The project files that findings mention, by path or by the end of a path."""
    words = {word.strip(".,;:()'\"`").replace("\\", "/") for text in findings for word in re.findall(r"[\w./\\\[\]@+-]+", text)}
    found = set()
    for word in words:
        if word in names:
            found.add(word)
        elif "." in word:  # a bare name such as cart.py counts when it is somewhere in the project
            found |= {name for name in names if name.endswith("/" + word)}
    return sorted(found)


def always_new(rounds):
    """Every round names a file that no earlier one named."""
    seen = set()
    for files in rounds:
        if not set(files) - seen:
            return False
        seen |= set(files)
    return len(rounds) > 1


def after_repairs(state):
    """(choice, recommendation) once the repairs are used up, from how the findings developed."""
    rounds = state.get("rounds") or []
    reviews = [one["files"] for one in rounds if one["source"] in kaz.REVIEWED]
    last = " ".join(state["findings"])
    if state["outside"]:
        return "allow", (f"BUILD keeps changing {', '.join(state['outside'][:5])}. If the task needs that, allow it; if not, say so and "
                         "let BUILD try again.")
    if always_new(reviews):
        return "continue", WIDER
    if "identical to an attempt" in last or "No change was made" in last:
        return "criteria", "BUILD makes no progress. Say in one sentence what must be different at the end, as new criteria."
    if state["findings_from"] in kaz.REVIEWED and len(reviews) > 1:
        return "criteria", ("BUILD and the reviewer do not agree about the same place. Say which behaviour is right, as new criteria, or "
                            "accept the points if they do not matter.")
    if state["findings_from"] == "gate":
        return "continue", ("The same hard check keeps failing. If the check itself is right, let BUILD try again with a hint about "
                            "its output.")
    return "continue", "Let BUILD try once more, with one sentence about what matters most."


def recommend(state):
    """(choice, one concrete suggestion) for a parked run."""
    hold = state["hold"]
    if hold.get("provider"):
        return "continue", f"Wait until {hold['provider']} works again, then continue. Nothing is wrong with the work."
    why = hold.get("why")
    if why == "repairs":
        return after_repairs(state)
    if why == "review":
        return ("accept", "If the points are fine as they are, accept them; otherwise answer them and let BUILD continue.")
    if why == "size":
        return "drop", "Drop it and split the task into smaller ones. Continue only after raising the limit in the settings."
    if why == "check":
        return "continue", ("Nothing is wrong with the work as far as KazT3 can tell. Repair the check in Settings, Tests, or what it needs, "
                            "then continue: the same work is checked again. If the task is meant to repair exactly this, continue too.")
    if why == "blocked":
        return "continue", "Answer what BUILD asks or recommends, in one sentence, and let it continue."
    return "continue", "Look at why the worker does not finish, then let it try again."


def options(state):
    """The owner's choices for a parked run, each with the exact command; the recommended one first."""
    start, numbers = f"kaz decide --run {state['run']}", [str(n) for n, _ in kaz.open_findings(state)]
    areas = [path for path in state["outside"] if not re.search(r"\s", path)]
    rows = {"continue": ("Try again with the owner's answer", "--continue"),
            "criteria": ("Say more exactly when it is done", "--criteria TEXT"),
            "allow": ("Allow it to change more places", f"--allow-area {' '.join(areas) or 'PATH'}"),
            "drop": ("Give this run up", "--drop")}
    if state["findings_from"] in kaz.REVIEWED and numbers:
        rows["accept"] = ("Accept the reviewer's points as they are; name fewer numbers to accept only some",
                          f"--accept-finding {' '.join(numbers)}")
    if state["hold"].get("provider"):
        rows = {name: rows[name] for name in ("continue", "drop")}
    wanted = recommend(state)[0]
    ranked = sorted(rows, key=lambda name: name != wanted)
    return [{"choice": rows[name][0], "command": f"{start} {rows[name][1]} --reason TEXT"}
            | ({"recommended": True} if name == wanted else {}) for name in ranked]
