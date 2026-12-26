"""KazT3 workers: which provider is at its limit, who is over time, and how long each worker took.

All of it is read from the record, so it is true for any session. Part of kaz.py, and the home of
one command; see "Command modules" there.

  limit     the providers that are at their limit; --clear when one works again
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path

import kaz
import record as rec


# ---------------------------------------------------------------- providers at their limit

def limited(record):
    """{provider: {"since", "reason"}} for every provider that refused work and has not worked since.

    A limit ends when somebody says so (kaz limit --clear, kaz decide --continue) or when a worker
    that was started after it leaves a usable result. One that was already at work proves nothing.
    """
    found = {}
    for event in record.events(kinds=("failed", "limit", "received")):
        data = event["data"]
        provider = data.get("providerInstanceId")
        if event["kind"] == "failed" and data.get("provider_limit"):
            found[provider] = {"since": event["time"], "reason": data.get("reason", "")}
        elif event["kind"] == "limit":
            found.pop(provider, None)
        elif provider in found and data.get("result") and data.get("started", "") > found[provider]["since"]:
            del found[provider]
    return found


def works_again(provider, who="owner"):
    """The event that ends a limit."""
    return rec.event("limit", who, f"{provider} can work again", data={"providerInstanceId": provider, "cleared": True})


def clear_step(provider):
    return f"When {provider} can work again, run: kaz limit --provider {provider} --clear"


def why_no_build(settings, record):
    """Why no new task can start, or an empty text. Every task starts with BUILD."""
    provider = settings["roles"]["build"]["instanceId"]
    found = limited(record).get(provider)
    return found and (f"Ready, but BUILD works on {provider}, which has been at its limit since "
                      f"{rec.local_time(found['since'])}.") or ""


def waiting_runs(record, provider):
    """Runs that were parked only because this provider could not work."""
    return [r for r in record.runs() if r["stage"] == "parked" and r["hold"].get("provider") == provider]


def limit_command(settings, args):
    with kaz.open_record(settings) as record:
        found, provider = limited(record), args.provider
        kaz.require(provider or not args.clear, "Name the provider with --provider", "See which are at their limit: kaz limit",
                    "orchestrator")
        if not args.clear:
            shown = [{"provider": name, "since": rec.local_time(one["since"]), "reason": kaz.short(one["reason"])}
                     for name, one in found.items() if provider in (None, name)]
            return {"provider_limits": shown, "outcome": f"{len(shown)} provider(s) at their limit.", "who_next": "orchestrator",
                    "next": clear_step(shown[0]["provider"]) if shown else "Run: kaz next"}
        if provider in found:
            record.write([works_again(provider)])
        waiting = waiting_runs(record, provider)
        outcome = (f"{provider} counts as working again." if provider in found else
                   f"{provider} was not at its limit. Nothing needed doing.")
        answer = {"provider_limits": sorted(set(found) - {provider}), "outcome": outcome,
                  "waiting": [{"task": r["task"]["id"], "title": r["task"]["title"], "run": r["run"]} for r in waiting]}
        step = continue_step(waiting[0]) if waiting else "Run: kaz next"
        return answer | {"who_next": "orchestrator", "next": step}


def continue_step(state):
    return (f"{state['task']['id']} waited only for {state['hold']['provider']}. Run: kaz decide --run {state['run']} --continue "
            f"--reason \"{state['hold']['provider']} works again\"")


# ---------------------------------------------------------------- time

def spent(worker):
    """When a worker started and ended, or {} when nobody noted its start with `kaz sent`.

    Its result file tells when it ended, because the Orchestrator may ask much later.
    """
    if not worker.get("sent_at"):
        return {}
    start, end = datetime.fromisoformat(worker["sent_at"]), datetime.now(timezone.utc)
    try:
        written = (Path(worker.get("folder", "")) / kaz.DESK / kaz.RESULT).stat().st_mtime
        end = max(start, min(end, datetime.fromtimestamp(written, timezone.utc)))
    except OSError:
        pass  # it left nothing, so now is the best that is known
    return {"started": worker["sent_at"], "ended": end.isoformat(timespec="milliseconds"),
            "minutes": int((end - start).total_seconds() // 60)}


def over_time(worker, minutes):
    return minutes > 0 and minutes * 60 >= kaz.seconds(worker.get("timeout", "")) > 0


def report_of(role, worker):
    """What an event about a worker's end keeps: who it was and how long it took."""
    return {"role": role, "providerInstanceId": worker["providerInstanceId"], "timeout": worker.get("timeout", ""), **spent(worker)}


def late_report(role, worker):
    """A note about a worker that has just reported, or an empty text."""
    minutes = spent(worker).get("minutes", 0)
    return f"{role.upper()} took {minutes} minutes; its limit is {worker['timeout']}." if over_time(worker, minutes) else ""


QUIET = 15  # minutes without a changed file before a late worker may be taken for stuck


def quiet_minutes(folder):
    """Minutes since anything changed in a worker's folder, or None when that cannot be told."""
    newest = 0
    for place, _, names in os.walk(folder or ""):  # an unreadable folder is left out
        for path in (place, *(os.path.join(place, name) for name in names)):
            try:
                newest = max(newest, os.lstat(path).st_mtime)
            except OSError:
                pass  # removed while this looked
    return max(0, int((datetime.now(timezone.utc).timestamp() - newest) // 60)) if newest else None


def late_advice(worker, minutes):
    """Whether a late worker must be left alone. The limit is a reminder: being late alone never ends one.

    It is left alone until twice its limit, and after that for as long as files in its folder change.
    """
    if minutes * 60 < 2 * kaz.seconds(worker["timeout"]):
        return {"advice": "wait"}  # without reading its folder, which can be large
    quiet = quiet_minutes(worker.get("folder"))
    if quiet is None:
        return {"advice": "look"}
    return {"advice": "wait" if quiet < QUIET else "look", "last_file_change_minutes_ago": quiet}


def overdue(record):
    """Workers that are still out although their role's time is over. Nothing stops them for that."""
    out = [({"task": state["task"]["id"], "title": state["task"]["title"], "rev": state["task"]["rev"], "run": state["run"],
             "stage": state["stage"]}, state["worker"]) for state in record.runs()
           if state["stage"] in kaz.WORKING and state["worker"]]
    out += [({"task": role.upper(), "run": run_id, "stage": role}, worker)
            for (role, run_id), worker in kaz.module_workers(record).items()]
    late = [(row, worker, spent(worker).get("minutes", 0)) for row, worker in out]
    return [row | {"worker_ref": worker["ref"], "minutes": minutes, "timeout": worker["timeout"], **late_advice(worker, minutes)}
            for row, worker, minutes in late if over_time(worker, minutes)]


def late_note(rows):
    """The same as one short text for answers that are about something else, or an empty text."""
    return " ".join(f"{row['stage'].upper()} of {row['task']} has been out for {row['minutes']} minutes; its limit is "
                    f"{row['timeout']}." if row["task"] != row["stage"].upper() else
                    f"{row['task']} has been out for {row['minutes']} minutes; its limit is {row['timeout']}." for row in rows)


def times(record, start=None):
    """{task: [one row per worker start]}, so that the owner sees where the time went.

    A start is counted from `kaz sent`; without one, from the moment the instructions were written.
    """
    found, current = {}, {}
    for event in record.events(since=start, kinds=("sent", "worker", "received", "failed", "decision", "parked")):
        data = event["data"]
        key = event["run"] or data.get("scout")
        kind, role = event["kind"], data.get("role") or ("scout" if data.get("scout") else "")
        row = current.get(key)
        if kind == "sent" and not data.get("update") or kind == "worker" and data.get("restart"):
            if row:
                close(row, event["time"], "replaced")
            row = {"ref": data.get("ref", "") if kind == "worker" else "", "role": role,
                   "provider": data.get("providerInstanceId", "not known"), "from": event["time"],
                   "limit": timeout_in(data) or (row or {}).get("limit", ""), "result": "still out"}
            current[key] = row
            found.setdefault(event["task"], []).append(row)
        elif kind == "worker" and row:
            if data.get("cancelled") and data.get("ref") != row.get("ref"):
                pass  # an earlier worker, which something else had already replaced
            elif data.get("cancelled"):
                close(row, data.get("ended") or event["time"], "cancelled")
                current.pop(key)
            else:
                row.update({"from": event["time"], "ref": data.get("ref", "")})
        elif row and (kind in ("failed", "parked") or kind == "received" and (data.get("result") or data.get("problem"))):
            row["from"] = data.get("started") or row["from"]
            close(row, data.get("ended") or event["time"], {"failed": "failed", "parked": "gave up"}.get(kind)
                  or ("reported" if data.get("result") else "unusable result"))
            current.pop(key)
        elif row and kind == "decision" and data.get("dropped"):
            close(row, event["time"], "dropped")
            current.pop(key)
    return {task: [shown(row) for row in rows] for task, rows in found.items()}


def timeout_in(data):
    """The time limit an event names, for a run of the helper or of a command module."""
    return data.get("timeout") or ((data.get("state") or {}).get("worker") or {}).get("timeout", "")


def close(row, time, result):
    row.update(to=time, result=result)


def shown(row):
    end = datetime.fromisoformat(row["to"]) if "to" in row else datetime.now(timezone.utc)
    minutes = max(0, int((end - datetime.fromisoformat(row["from"])).total_seconds() // 60))
    late = over_time({"timeout": row["limit"]}, minutes)
    return {"role": row["role"], "provider": row["provider"], "started": rec.local_time(row["from"]), "minutes": minutes,
            "result": row["result"]} | ({"late": f"its limit is {row['limit']}"} if late else {})


# ---------------------------------------------------------------- command line

def add_limit(parser):
    parser.add_argument("--provider", metavar="NAME", help="the provider as the settings name it (instanceId)")
    parser.add_argument("--clear", action="store_true", help="it can work again")


COMMANDS = {"limit": (add_limit, limit_command)}
HELP = {"limit": "which providers are at their limit; --clear when one works again"}
