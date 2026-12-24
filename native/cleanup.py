"""KazT3 cleanup: the `clean` command. After it, only work that is still going on has a folder.

A finished run's folder may hold work that never became part of a candidate. It is saved in the
project's own Git first, under refs/kazt3/abandoned/, so a folder is never kept out of caution.
Commands of kaz.py; see "Command modules" there.
"""
from __future__ import annotations

import secrets
from pathlib import Path

import kaz
from kaz import rec

DELETING = ".deleting"  # marks a folder that clean has begun to remove
ABANDONED = "refs/kazt3/abandoned/"
REWORK = "refs/kazt3/rework/"


def clean(settings, record, dry_run=False, purge_days=None):
    """Delete the folders of finished runs, saving unsaved work in the project's Git first."""
    kaz.require(purge_days is None or purge_days >= 0, "--purge-abandoned-older-than needs a number of days, 0 or more")
    removed, saved, kept = [], [], []
    states = {Path(r["folder"]).name: r for r in record.runs()}
    folders = sorted(p for p in kaz.work_folder(settings, "").glob("*") if p.is_dir() and p.name != kaz.LOCKS)
    for folder in folders:
        name = folder.name.removesuffix(DELETING)
        try:
            if name in states:
                why, ref = clean_run(settings, record, states[name], folder, dry_run)
            else:
                why, ref = clean_other(settings, record, folder, name, dry_run), ""
        except kaz.Busy:
            why, ref = "A command is working on this right now.", ""
        except OSError as exc:
            why, ref = f"It is in use by another program ({exc.strerror}).", ""
        if ref:
            saved.append({"folder": name, "ref": ref})
        if why:
            kept.append({"folder": folder.name, "why": why})
        else:
            removed.append(name)
    answer = {"outcome": f"{'Would remove' if dry_run else 'Removed'} {len(removed)}, kept {len(kept)}.",
              "would_remove" if dry_run else "removed": removed, "kept": kept}
    if saved:
        answer["saved_first"] = saved
        answer["outcome"] += (f" Unsaved changes of {len(saved)} {'would be' if dry_run else 'are'} saved in the project's "
                              "Git. To continue one: kaz prepare --task ID --reuse RUN")
    if purge_days is not None:
        purged = purge(settings, record, purge_days, dry_run)
        answer["saved_work_purged"] = purged
        answer["outcome"] += f" {'Would delete' if dry_run else 'Deleted'} {len(purged)} saved piece(s) of abandoned work."
    if not dry_run:
        forget_rework(settings, states.values())
    return answer | {"who_next": "orchestrator", "next": "Nothing more to do."}


def clean_run(settings, record, state, folder, dry_run):
    """Remove one run's folder. Returns (the reason if it is kept, where unsaved work was put)."""
    task = state["task"]
    with kaz.lock(settings, task["id"]):
        half_deleted = folder.name.endswith(DELETING)
        why, ref = ("", "") if half_deleted else save_or_keep(settings, record, record.run(state["run"]), folder, dry_run)
        if why or dry_run:
            return why, ref
        remove(folder, half_deleted)
        record.write([rec.event("clean", "helper", "Working copy removed", task=task["id"], rev=task["rev"], run=state["run"])])
        return "", ref


def clean_other(settings, record, folder, name, dry_run):
    """A folder of a command module, such as the scout's copy, or something the owner put there."""
    for module in kaz.command_modules()[0].values():
        why = module.keep_folder(settings, record, name) if hasattr(module, "keep_folder") else None
        if why is not None:
            if not why and not dry_run:
                remove(folder, folder.name.endswith(DELETING))
            return why
    return "It does not belong to a run in the record."


def remove(folder, half_deleted):
    # Renaming fails while a program uses the folder, before anything is lost, and marks a
    # half-finished deletion so that the next clean completes it.
    if not half_deleted:
        folder = folder.rename(folder.with_name(folder.name + DELETING))
    kaz.remove_tree(folder)


def save_or_keep(settings, record, state, folder, dry_run):
    if state["stage"] == "parked":
        return "It waits for the owner's decision.", ""
    if state["stage"] not in kaz.FINISHED:
        return "It is still being worked on.", ""
    if not (folder / "build").is_dir():
        return "", ""
    repo, index = kaz.Repo(settings["project"]), folder / f"clean-{secrets.token_hex(3)}"
    try:
        tree = repo.snapshot(state["base"], folder / "build", index)
    except kaz.Hold as exc:
        return f"Its work could not be compared with the project's Git. {exc}", ""
    finally:
        index.unlink(missing_ok=True)
    if is_saved(repo, state, tree):
        return "", ""
    ref = kaz.abandoned_ref(state)
    if not dry_run:
        archive(repo, record, state, tree, ref)
    return "", ref


def is_saved(repo, state, tree):
    commits = [state["base"], repo.resolve(kaz.abandoned_ref(state))]
    if state["ref"] and repo.resolve(state["ref"]) == state["candidate"]:
        commits.append(state["candidate"])
    return tree in [repo.resolve(commit + "^{tree}") for commit in commits if commit]


def archive(repo, record, state, tree, ref):
    task = state["task"]
    message = f"Unfinished: {task['title']}\n\nTask {task['id']} revision {task['rev']}, run {state['run']}. Not reviewed."
    commit = kaz.commit(repo, tree, state["base"], message)
    repo.git("update-ref", ref, commit)
    record.write([rec.event("clean", "helper", f"Unsaved work saved as {ref}", task=task["id"], rev=task["rev"],
                            run=state["run"], data={"ref": ref, "commit": commit})])


def purge(settings, record, days, dry_run):
    """Delete saved abandoned work, going by when it was saved. The commits carry no real date."""
    repo = kaz.Repo(settings["project"])
    saved = {e["data"]["ref"]: e for e in record.events(kinds=("clean",)) if e["data"].get("ref")}
    old = [ref for ref in repo.git("for-each-ref", "--format=%(refname)", ABANDONED).splitlines()
           if ref in saved and rec.age(saved[ref]["time"]) >= days * 86400]
    for ref in old if not dry_run else ():
        event = saved[ref]
        repo.git("update-ref", "-d", ref)
        record.write([rec.event("clean", "owner", f"Saved work {ref} deleted", task=event["task"], rev=event["rev"],
                                run=event["run"], data={"purged": ref})])
    return old


def forget_rework(settings, states):
    """The starting point of work that was sent back is needed only until its run is finished."""
    repo = kaz.Repo(settings["project"])
    finished = {REWORK + state["run"] for state in states if state["stage"] in kaz.FINISHED}
    for ref in repo.git("for-each-ref", "--format=%(refname)", REWORK).splitlines():
        if ref in finished:
            repo.git("update-ref", "-d", ref)


def add_clean(parser):
    parser.add_argument("--dry-run", action="store_true", help="only say what would happen")
    parser.add_argument("--purge-abandoned-older-than", type=int, metavar="DAYS", dest="purge_days",
                        help="also delete saved abandoned work that is older")


def handle_clean(settings, args):
    with kaz.open_record(settings) as record:
        return clean(settings, record, args.dry_run, args.purge_days)


COMMANDS = {"clean": (add_clean, handle_clean)}
HELP = {"clean": "delete working copies no longer needed, saving unsaved work in the project's Git"}
