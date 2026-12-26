"""KazT3 delivery: verified tasks, together, into the project's main line.

Several verified candidates become one batch: a chain of commits, one per task, on top of the
target branch, published as one pull request, so CI runs once for all of them. A combination that
no gate tested is checked before it is offered and again after a task leaves it: with the owner's
check before publishing (delivery.pre_publish), else with the project's own checks. A CI check that fails
is run again before anybody tries to fix it, and a task that really fails is taken out without
holding up the others. Commands of kaz.py; see "Command modules" there.

  batch     combine verified tasks and ask the owner
  publish   push the batch and open its pull request
  ci        what CI says about exactly this batch, and what to do about it
  eject     take one task out of a batch and send it back to BUILD
  rework    send a verified task back to BUILD, moved onto the current target branch
  merge     merge the pull request when CI is green and the rules or the owner allow it
  sync      read which pull requests were merged or closed
  flaky     checks that failed and then passed

Everything is built with Git plumbing in the project's repository. The owner's branches, index and
files are never touched. A batch's stage is proposed, published, merged, closed or replaced.
Commands may be repeated: a step that was interrupted is finished by the next command.

A batch that comes up empty is remembered with its reasons and with what they depended on. While
none of that changes, `kaz next` says what is needed and does not ask for the same batch again.
"""
from __future__ import annotations

import contextlib
import re
import secrets

import guidance
import kaz
from host import Host, Remote
from kaz import Hold, rec, require, short, task_list

DEFAULTS = {"remote": "origin", "branch_prefix": "kazt3/", "batch_size": 5, "pre_publish": None, "merge_method": "merge",
            "gh": ["gh"]}
PUBLISH = {"batch": "batch", "per_batch": "batch", "task": "task", "per_task": "task", "auto": "auto", "automatic": "auto"}
ROUTINE = {"max_changed_lines": 200, "kinds": ["fix", "finish"], "sensitive": [
    # how the project is built, tested and shipped
    ".github/", ".circleci/", ".buildkite/", ".gitlab-ci*", "azure-pipelines*", "jenkinsfile*", "dockerfile*", "*.dockerfile",
    "docker-compose*", "compose.y*ml", "makefile", "cmakelists.txt", "*.gradle*", "*.csproj", "*.tf", "*.config.js",
    "*.config.ts", "*.config.mjs", "tsconfig*.json", ".npmrc", ".pre-commit-config.yaml",
    # what it depends on
    "package.json", "package-lock.json", "npm-shrinkwrap.json", "pnpm-lock.yaml", "pnpm-workspace.yaml", "bun.lock*", "*.lock",
    "requirements*.txt", "pyproject.toml", "setup.py", "setup.cfg", "pipfile*", "go.mod", "go.sum", "cargo.toml", "gemfile*",
    "pom.xml", "composer.json",
    # who may do what
    "*auth*", "*login*", "*session*", "*permission*", "*security*", "*secret*", "*password*", "*credential*", "*token*",
    "*crypto*", ".env*", "*.pem", "*.key",
    # stored data
    "*migration*", "*alembic*", "*schema*", "*.sql"]}
CI = {"rerun_failed": 1, "required_checks": [], "none_after_minutes": 10}
LOOK_AGAIN = {"pending": 10, "none": 5, "rerunning": 10}  # minutes
RERUN_PATIENCE = 15 * 60  # seconds until a re-run that shows no sign of life is given up
# How a builder admits that something was not shown to work.
UNPROVEN = re.compile(r"[^.\n]*\b(?:not (?:been )?(?:tested|verified|proven|checked|run|covered)|untested|unverified|"
                      r"(?:could ?n[o']t|cannot|unable to|did ?n[o']t) (?:be )?(?:run|test|verif|check|prove|confirm|reproduce)\w*)"
                      r"\b[^.\n]*", re.I)


# ---------------------------------------------------------------- settings

def options(settings):
    """The delivery settings, complete and checked. `publish` and `auto_merge` at the top level win."""
    given = settings.get("delivery") or {}
    require(isinstance(given, dict), "\"delivery\" in the settings must be an object")
    groups = {"routine": ROUTINE, "ci": CI}
    known(given, {*DEFAULTS, *groups, "publish", "auto_merge"}, "delivery")
    chosen = {**DEFAULTS, **{key: value for key, value in given.items() if key not in groups}}
    for name, defaults in groups.items():
        part = given.get(name) or {}
        require(isinstance(part, dict), f"delivery.{name} must be an object")
        known(part, defaults, f"delivery.{name}")
        chosen[name] = {**defaults, **part}
    publish = settings.get("publish", given.get("publish", "batch"))
    require(publish in PUBLISH, "\"publish\" must be batch, task or auto")
    chosen["publish"] = PUBLISH[publish]
    chosen["auto_merge"] = settings.get("auto_merge", given.get("auto_merge", False))
    check_options(chosen)
    if chosen["publish"] == "task":
        chosen["batch_size"] = 1
    return chosen


def known(given, names, where):
    unknown = sorted(set(given) - set(names))
    require(not unknown, f"{where} in the settings has an unknown entry: {', '.join(unknown)}. It can have: {', '.join(sorted(names))}")


def check_options(chosen):
    def texts(value):
        return isinstance(value, list) and all(isinstance(one, str) and one for one in value)

    def number(value, least):
        return type(value) is int and value >= least

    before, routine, checks = chosen["pre_publish"], chosen["routine"], chosen["ci"]
    for ok, problem in (
            (type(chosen["auto_merge"]) is bool, "\"auto_merge\" must be true or false"),
            (number(chosen["batch_size"], 1), "delivery.batch_size must be a whole number, 1 or more"),
            (chosen["merge_method"] in ("merge", "squash", "rebase"), "delivery.merge_method must be merge, squash or rebase"),
            (isinstance(chosen["remote"], str) and re.fullmatch(r"[A-Za-z0-9_][\w./-]*", chosen["remote"]),
             "delivery.remote must be the name of a Git remote, such as origin"),
            (isinstance(chosen["branch_prefix"], str) and re.fullmatch(r"([A-Za-z0-9_][\w-]*/?)*", chosen["branch_prefix"]),
             "delivery.branch_prefix can have letters, digits, - and _, with single slashes between, such as kazt3/"),
            (texts(chosen["gh"]) and chosen["gh"], "delivery.gh must be a list with the GitHub CLI command"),
            (before is None or (isinstance(before, dict) and texts(before.get("argv")) and before["argv"]),
             "delivery.pre_publish needs an argv list"),
            (number(routine["max_changed_lines"], 0), "delivery.routine.max_changed_lines must be a whole number"),
            (texts(routine["kinds"]) and texts(routine["sensitive"]), "delivery.routine.kinds and sensitive must be lists of texts"),
            (number(checks["rerun_failed"], 0), "delivery.ci.rerun_failed must be a whole number, 0 or more"),
            (number(checks["none_after_minutes"], 0), "delivery.ci.none_after_minutes must be a whole number, 0 or more"),
            (texts(checks["required_checks"]), "delivery.ci.required_checks must be a list of check names")):
        require(ok, problem)


# ---------------------------------------------------------------- combining candidates

def merge_onto(repo, tip, base, candidate):
    """Apply the change base..candidate to another commit. Returns (tree, files that clash).

    With clashes the tree holds both versions between conflict markers.
    """
    try:
        out = repo.git("merge-tree", "--write-tree", "--name-only", "--no-messages", f"--merge-base={base}", tip, candidate,
                       codes=(0, 1))
    except Hold as exc:
        raise Hold(f"{exc} (combining tasks needs Git 2.40 or newer)") from None
    tree, *clashes = out.splitlines()
    return tree, clashes


def leave_out(member, why, next_step, detail="", who="orchestrator", follow_up=False):
    """`follow_up`: the step only closes something, so it may be offered while the work is paused."""
    return {"task": member["task"], "title": member["title"], "rev": member["rev"], "run": member["run"],
            "ref": member.get("ref", ""),
            "candidate": member["candidate"], "why": why, "next": next_step, "who": who, "follow_up": follow_up,
            "detail": detail or why}


def already_there(member, target):
    return leave_out(member, f"Everything it changes is already in {target}.",
                     f"Ask the owner whether to mark it done: kaz done {member['task']}", who="owner", follow_up=True)


def has_change(repo, tip, base, candidate):
    """Whether a commit already holds everything that base..candidate does."""
    tree, clashes = merge_onto(repo, tip, base, candidate)
    return not clashes and tree == repo.git("rev-parse", tip + "^{tree}")


def rework_step(member):
    return f"Run: kaz rework --task {member['task']}. It goes back to BUILD with this reason."


def build_chain(repo, base, target, members):
    """One commit per task on top of base. The same input always gives the same commits.

    Returns (members with their commit, members left out).
    """
    tip, chain, left = base, [], []
    for one in members:
        tree, clashes = merge_onto(repo, tip, one["base"], one["candidate"])
        if clashes:
            files = ", ".join(clashes[:5])
            if not chain or merge_onto(repo, base, one["base"], one["candidate"])[1]:
                left.append(leave_out(one, f"{target} has changed in the same places since this was built: {files}", rework_step(one)))
            else:
                left.append(leave_out(one, f"It changes the same places as an earlier task in this batch: {files}",
                                      "Nothing to do now. It stays verified for a later batch."))
            continue
        if tree == repo.git("rev-parse", tip + "^{tree}"):
            left.append(already_there(one, target) if not chain or has_change(repo, base, one["base"], one["candidate"]) else
                        leave_out(one, "Everything it changes is already in an earlier task of this batch.",
                                  "Nothing to do now. It stays verified until that task is in the project."))
            continue
        message = (f"{' '.join(one['title'].split())}\n\nTask {one['task']} revision {one['rev']}. "
                   "Built, tested and independently reviewed through KazT3.")
        commit = kaz.commit(repo, tree, tip, message)
        chain.append({**one, "before": tip, "commit": commit})
        tip = commit
    return chain, left


def unpublished_commits(settings, chosen, repo, lacking):
    """One sentence when the owner's own target branch has commits that these commits of the remote do not have."""
    target = settings["target"]
    own, known = repo.resolve(f"refs/heads/{target}^{{commit}}"), [commit for commit in lacking if commit]
    count = int(repo.git("rev-list", "--count", own, *[f"^{commit}" for commit in known])) if own and known else 0
    if not count:
        return ""
    return (f"Your own branch {target} has {count} commit(s) that {chosen['remote']} does not have. KazT3 never publishes them: new tasks "
            f"start from them, but a batch is built without them. Push them yourself if they belong to {target}, or move them to "
            "another branch.")


def notes(settings):
    """For check and doctor. Goes by what this computer knows of the remote, so it asks nobody."""
    chosen, repo = options(settings), kaz.Repo(settings["project"])
    text = unpublished_commits(settings, chosen, repo, [repo.resolve(kaz.target_ref(settings)), repo.resolve(
        f"refs/remotes/{chosen['remote']}/{settings['target']}^{{commit}}")])
    return [text] if text else []


def candidates(settings, record, repo):
    """Verified work that can be published, in list order, and verified work that cannot, with the reason."""
    tasks, taken, newest = task_list.load(settings["tasks"]), kaz.delivery_stages(record), {}
    for state in record.runs():
        newest[state["task"]["id"]] = state
    ready, left = [], []
    for task in task_list.ordered(tasks):
        state = newest.get(task["id"])
        if (not state or state["stage"] != "verified" or state["run"] in taken or task["state"] == "done"
                or state["task"]["rev"] != task["rev"]):  # verified for a revision the owner has replaced
            continue
        one = member_of(state)
        held = kaz.held_by_list(state, task)
        if held:
            left.append(leave_out(one, f"It is set aside in the list ({task_list.effective_state(task)}).",
                                  f"When the owner wants it published: kaz resume {task['id']}", who="owner"))
        elif task_list.signature(task) != state["signature"]:
            left.append(leave_out(one, "Its text in the list changed after it was verified.",
                                  "Undo that change in the list, or raise rev there and prepare it again.", who="owner"))
        elif repo.resolve(state["ref"]) != state["candidate"]:
            left.append(leave_out(one, f"Its reference {state['ref']} was moved or removed by something else.",
                                  f"Restore it with git update-ref {state['ref']} {state['candidate']}, or prepare the task again.",
                                  who="owner"))
        else:
            ready.append(one)
    return ready, left


def member_of(state):
    """What a batch keeps about a task, so it can be explained without asking anybody again."""
    task = state["task"]
    accepted = state.get("owner_accepted")
    if accepted is None:  # a run of an earlier version
        accepted = [state["findings"][n - 1] for n in state["accepted"]] if state["findings_from"] == "review" else []
    review = ("The owner accepted what the independent review had raised." if accepted else "An independent review passed.")
    if state.get("audited") and state["audited"] == state["candidate"]:
        review += " So did a separate audit for risks and regressions." if not accepted else " A separate audit followed."
    result = state["last_result"] or {}
    summary = result.get("summary", "")
    proven = [text for text in state["evidence"] if not text.startswith("Only allowed areas")]
    # What BUILD admits. Its wording is searched only when it did not say it in the field for it.
    admitted = result["not_proven"] if "not_proven" in result else UNPROVEN.findall(summary)[:3]
    unproven = [short(text.strip(), 200) for text in admitted]
    unproven += [f"Raised in review, accepted by the owner: {short(text, 200)}" for text in accepted]
    if not proven:
        unproven.insert(0, "No automated test ran for this task.")
    return {"task": task["id"], "title": task["title"], "rev": task["rev"], "run": state["run"], "ref": state["ref"],
            "kind": task["kind"],
            "risk": task.get("risk", ""), "candidate": state["candidate"], "base": state["base"],
            "summary": short(summary), "proven": [*proven, review], "not_proven": unproven}


def is_sensitive(path, patterns):
    """A plain entry is a folder or file name anywhere in the project; with * or ? it is a pattern."""
    path = path.casefold()
    name = path.rsplit("/", 1)[-1]
    for pattern in map(str.casefold, patterns):
        if any(sign in pattern for sign in "*?"):
            if kaz.fits(path, pattern) or kaz.fits(name, pattern):
                return True
        elif f"/{pattern.strip('/')}/" in f"/{path}/":
            return True
    return False


def classify(settings, chosen, repo, chain):
    """Add what each task really changed, and whether that is routine. Rules can only raise it to the owner."""
    rules = chosen["routine"]
    for one in chain:
        change = kaz.read_change(repo, settings, one["before"], one["commit"])
        sensitive = [path for path in change["paths"] if is_sensitive(path, rules["sensitive"])]
        why = [text for wrong, text in (
            (one["kind"] not in rules["kinds"], f"it is of kind {one['kind']}"),
            (not any(text.startswith(kaz.PROVEN_BY_TEST) for text in one["proven"]),
             "no test of its own fails without the change and passes with it"),
            (one["risk"].casefold() not in ("", "low", "normal"), f"its risk is {one['risk']}"),
            (change["lines"] > rules["max_changed_lines"], f"it changes {change['lines']} lines"),
            (sensitive, "it changes " + ", ".join(sensitive[:3])),
            (change["binary"], "it changes binary files: " + ", ".join(change["binary"][:3]))) if wrong]
        one.update(changed=change["paths"], lines=change["lines"], tier="owner" if why else "routine", why_owner=why)
    return chain


def tier_of(members):
    return "owner" if any(one["tier"] == "owner" for one in members) else "routine"


def checks_for(settings, chosen, repo, base, chain):
    """(the commands to run on the combined result, the setting they come from).

    The owner's check before publishing, if there is one. Without it the project's own checks, but only when
    something is published that the gate did not test: a task on another commit than it was built on.
    """
    if chosen["pre_publish"]:
        return [chosen["pre_publish"]], "delivery.pre_publish"
    if not any(one["before"] != one["base"] for one in chain):
        return [], ""
    paths = kaz.read_change(repo, settings, base, chain[-1]["commit"])["paths"]
    return [item for item in settings["checks"]
            if not item.get("paths") or any(kaz.matches(path, item["paths"]) for path in paths)], "checks"


def check_together(settings, chosen, repo, base, chain):
    """Run the check on the combined result. Returns (chain that passes, members left out, whether a check ran)."""
    (specs, setting), results, left = checks_for(settings, chosen, repo, base, chain), {}, []
    if not specs:
        return chain, left, False

    def failure(commit):
        if commit not in results:
            results[commit] = run_on_clean_copy(settings, repo, commit, specs, base)
        return results[commit]

    while chain and failure(chain[-1]["commit"]):
        require(not failure(base), f"The check before publishing fails on {settings['target']} itself, without any of these "
                                   f"tasks: {short(failure(base), 400)}",
                f"No task is at fault. The owner repairs {settings['target']} or the check in the settings ({setting}).")
        # The first commit after which it fails brought the problem in.
        culprit = next(one for one in chain if failure(one["commit"]))
        left.append(leave_out(culprit, "The check before publishing passes without it and fails with it: "
                              + short(failure(culprit["commit"]), 300), rework_step(culprit), failure(culprit["commit"])))
        chain, clashing = build_chain(repo, base, settings["target"], [one for one in chain if one is not culprit])
        left += clashing
    return chain, left, bool(chain)


def run_on_clean_copy(settings, repo, commit, specs, base):
    """Run commands on a clean copy of a commit. What went wrong with the first that fails, or an empty text.

    One command, or a list of them. One of the project's own checks has a name and is given 900 seconds
    unless it says otherwise, as at the gate; the check before publishing is given 1800.
    """
    scratch = kaz.work_folder(settings, f"batch-{secrets.token_hex(3)}")
    try:
        repo.export_with_history(commit, scratch / "copy", scratch / "index")
        for spec in [specs] if isinstance(specs, dict) else specs:
            code, out = kaz.run_command(kaz.expand(spec["argv"], base=base), scratch / "copy",
                                        spec.get("timeout", 900 if spec.get("name") else 1800), settings)
            if code != 0:
                named = f"Check \"{spec['name']}\": " if spec.get("name") else ""
                return f"{named}{'timed out' if code is None else f'exit {code}'}\n{out}"
    finally:
        kaz.discard(scratch)
    return ""


# ---------------------------------------------------------------- one batch

class Batch:
    """A batch's state and its moves. A step that touches the outside is noted first and can be repeated."""

    def __init__(self, settings, record, state):
        self.settings, self.record, self.state = settings, record, state
        self.chosen, self.repo, self.events = options(settings), kaz.Repo(settings["project"]), []
        self.remote = Remote(settings, self.chosen["remote"], self.repo)
        self.host = Host(settings, self.chosen["gh"], self.remote)

    def tell(self, kind, actor, summary, tasks=None, **data):
        """One event per task, so each task's story is complete by itself."""
        data |= {"batch": self.state["batch"]}
        self.events += [rec.event(kind, actor, summary, task=one["task"], rev=one["rev"], run=one["run"], data=data)
                        for one in (self.state["tasks"] if tasks is None else tasks)]

    def tell_once(self, kind, summary, **data):
        """About the batch as a whole."""
        self.events.append(rec.event(kind, "helper", summary, data=data | {"batch": self.state["batch"]}))

    def save(self, flakes=()):
        self.record.write(self.events, batch=self.state, flakes=flakes)
        self.events = []

    def end(self, stage):
        self.state.update(stage=stage, pending=None)
        if self.repo.resolve(self.state["ref"]):
            self.repo.git("update-ref", "-d", self.state["ref"])

    def answer(self, outcome, who, next_step, **more):
        state = self.state
        found = {"batch": state["batch"], "stage": state["stage"], "tier": state["tier"], "outcome": outcome,
                 "tasks": [{"task": one["task"], "title": one["title"], "rev": one["rev"]} for one in state["tasks"]]}
        if state["pr"]:
            found["pull_request"] = state["pr"]["url"]
        return found | more | {"who_next": who, "next": next_step}

    # ------------------------------------------------------------ rules

    def require_public(self, title="", body=""):
        """Nothing that leaves this computer may contain a word the owner never wants to publish."""
        state, span = self.state, f"{self.state['base']}..{self.state['commit']}"
        parts = {"the changes": self.repo.git("diff", "--no-ext-diff", "--no-textconv", state["base"], state["commit"], raw=True)
                 + "\n".join(path for one in state["tasks"] for path in one["changed"]),
                 "a commit message": self.repo.git("log", "--format=%an %ae %B", span),
                 "the branch name": state["branch"], "the pull request": title + "\n" + body}
        for where, text in parts.items():
            found = [word for word in self.settings["never_publish"] if word and word.casefold() in text.casefold()]
            require(not found, f"{where.capitalize()} of batch {state['batch']} contain{'' if where == 'the changes' else 's'} "
                               f"words that must never be published: {', '.join(found)}",
                    "Nothing was published. The owner corrects the title in the list (and raises rev) or the word list in the "
                    "settings; a change in the files goes back with kaz rework --task ID --reason TEXT. Then run: kaz batch")

    def require_open(self, pr):
        require(pr["state"] == "OPEN", f"The pull request is {pr['state'].lower()}.", "Run: kaz sync", "orchestrator")
        require(pr["headRefOid"] == self.state["commit"],
                f"The pull request is at commit {pr['headRefOid'][:10]}, not at the batch's {self.state['commit'][:10]}.",
                "If the batch was changed a moment ago, wait a minute and run the same command again. Otherwise someone else "
                "pushed to its branch: the owner looks at the pull request and closes it, then run: kaz sync")
        require(pr["baseRefName"] == self.settings["target"],
                f"The pull request goes to {pr['baseRefName']}, not to {self.settings['target']}.",
                "The owner corrects its base branch on the pull request's page.")
        return pr

    def live(self):
        """The pull request as it is now, still exactly this batch."""
        require(self.state["stage"] == "published", f"Batch {self.state['batch']} is {self.state['stage']}, not published.",
                "See: kaz status", "orchestrator")
        return self.require_open(self.host.view(self.state["pr"]["number"]))

    # ------------------------------------------------------------ taking a task out

    def finish_pending(self):
        """Complete an eject. Every part looks first whether it is already done."""
        plan, state = self.state["pending"], self.state
        if not plan:
            return
        if state["pr"]:
            now = self.host.view(state["pr"]["number"])["state"]
            require(now == "OPEN" or (now == "CLOSED" and not plan["commit"]), f"The pull request is {now.lower()}.",
                    "Run: kaz sync", "orchestrator")
            self.update_remote(plan, now)
        with kaz.open_run(self.settings, self.record, plan["out"]["run"]) as run:
            send_back(run, plan["finding"], plan["onto"])
        # A plan of an earlier version does not say whether the check ran on what is left, so it is not claimed.
        state.update(tasks=plan["tasks"], commit=plan["commit"] or state["commit"], tier=tier_of(plan["tasks"]), ci=new_ci(),
                     checked=plan.get("checked", False), pending=None)
        if state["pr"]:
            look_later(state, LOOK_AGAIN["pending"])
        if plan["tasks"]:
            self.repo.git("update-ref", state["ref"], state["commit"])
        else:
            self.end("closed")
        self.save()
        if state["pr"] and plan["tasks"]:
            # The text is for readers; the branch is right already, so a refusal here is no reason to stop.
            with contextlib.suppress(Hold):
                self.host.edit(state["pr"]["number"], *pr_text(self))

    def update_remote(self, plan, now):
        branch, old, new = self.state["branch"], self.state["commit"], plan["commit"]
        if not new:  # its only task leaves, and a pull request cannot be empty
            if now == "OPEN":
                self.host.close(self.state["pr"]["number"])
            return
        there = self.remote.tip(branch)
        if there != new:
            require(there == old, f"Branch {branch} on {self.remote.name} is at {there[:10] or 'no commit'}, not at the batch's "
                                  f"{old[:10]}. Something else changed it, so it was left alone.",
                    "The owner looks at the pull request and closes it. Then run: kaz sync")
            self.remote.replace(branch, old, new)
        elif plan.get("pushed"):
            return
        # Kept with the plan and saved at once: the wait for CI counts from this push, also when the rest of the
        # eject is interrupted. A retry that finds the push done without its time takes now, which waits longer.
        plan["pushed"] = self.state["pushed"] = rec.now()
        self.save()


def new_ci():
    return {"state": "", "reruns": 0, "marks": [], "requested": False, "time": "", "suspect": "", "excerpt": ""}


def look_later(state, minutes):
    """Remembers when CI is worth another look, so that `kaz next` can say it to a session that forgot."""
    state["ci"].update(looked=rec.now(), again=minutes)


def minutes_left(state):
    memory = state["ci"]
    return max(0, round(memory.get("again", 0) - rec.age(memory["looked"]) / 60)) if memory.get("looked") else 0


def new_batch_state(record, chosen, target, base, chain):
    commit = chain[-1]["commit"]
    name, number = commit[:8], 1
    while record.batch(name):  # the same content was published once and closed
        number += 1
        name = f"{commit[:8]}-{number}"
    return {"batch": name, "stage": "proposed", "target": target, "base": base, "commit": commit, "tasks": chain,
            "ref": f"refs/kazt3/batch/{name}", "branch": f"{chosen['branch_prefix']}batch-{name}", "tier": tier_of(chain),
            "pushing": False, "ask": "", "checked": False, "approved": "", "published": "", "pr": None, "ci": new_ci(),
            "merge_approved": None, "pending": None, "out": []}


def refresh_target(settings, repo):
    """Before a task starts: ask the remote what was merged since. Returns a note for the owner, or an empty text.

    Nothing of the owner's moves. Without a remote, or without a connection, work starts from the owner's own branch.
    """
    target, kept = settings["target"], kaz.target_ref(settings)
    try:
        chosen = options(settings)
    except Hold as exc:
        return f"The remote was not asked for what is new, because the publishing settings are wrong: {short(str(exc), 200)}"
    own = repo.resolve(f"refs/heads/{target}^{{commit}}")
    try:
        remote = Remote(settings, chosen["remote"], repo)
        if not remote.exists() or not remote.tip(target):
            # What was kept of a remote or branch that is gone must not stay the start of new work.
            if repo.resolve(kept):
                repo.git("update-ref", "-d", kept)
            return ""
        shared = remote.fetch_target()
    except Hold as exc:
        start = ("what the remote had when it was last read" if own and kaz.target_tip(settings, repo) != own else
                 f"the project folder's own {target}")
        return f"The remote could not be read, so this starts from {start}, which may be behind: {short(str(exc), 200)}"
    if own and kaz.target_tip(settings, repo) != shared and repo.git("rev-list", "--count", f"{own}..{shared}") != "0":
        return (f"The project folder's {target} has commits that were never pushed, and the remote has newer ones. This starts "
                f"from the folder's own {target}, without the remote's. The owner brings the two together.")
    return ""


def forward(settings, chosen, repo):
    """The commit to build on: the target branch as the remote has it now.

    The owner's own branch may have commits that were never pushed. They are not ours to publish.
    """
    remote = Remote(settings, chosen["remote"], repo)
    if remote.exists() and remote.tip(settings["target"]):
        return remote.fetch_target()
    return kaz.target_tip(settings, repo)


# ---------------------------------------------------------------- commands

def stopped_by_owner(record):
    if kaz.owner_mode(record) == "stopped":
        return {"stage": "stopped", "outcome": "The owner has stopped the work.", "who_next": "owner",
                "next": "Nothing moves until the owner says so and you run: kaz continue"}
    return None


@contextlib.contextmanager
def delivery(settings):
    """The record, with only one delivery command at work."""
    with kaz.open_record(settings) as record, kaz.lock(settings, "_delivery"):
        yield record


def on_batch(step):
    """A command that moves one batch: respects a stop and finishes an interrupted step first."""
    def handler(settings, args):
        with delivery(settings) as record:
            stopped = stopped_by_owner(record)
            if stopped:
                return stopped | {"batch": args.batch}
            state = record.batch(args.batch)
            require(state, f"There is no batch {args.batch}.", "See: kaz status", "orchestrator")
            batch = Batch(settings, record, state)
            batch.finish_pending()
            return step(batch, args)
    return handler


def batch_command(settings, args):
    with delivery(settings) as record:
        return stopped_by_owner(record) or propose(settings, record)


def propose(settings, record):
    chosen, repo = options(settings), kaz.Repo(settings["project"])
    ready, left = candidates(settings, record, repo)
    if not ready:
        return came_up_empty(settings, record, chosen, repo, left)
    base = forward(settings, chosen, repo)
    own = notes(settings)  # after the look at the remote, so it is about now
    told = {"notes": own} if own else {}
    chain, more = fill(settings, chosen, repo, base, ready)
    left += more
    try:
        chain, more, checked = check_together(settings, chosen, repo, base, chain)
    except Hold as exc:  # nobody can publish these now, so next must not ask for this batch again
        refused = [leave_out(one, short(str(exc), 400), f"{exc.next} Then run: kaz batch", who=exc.who) for one in chain]
        note_left_out(record, refused, standstill(settings, chosen, repo, refused))
        raise
    left += more
    if not chain:
        return came_up_empty(settings, record, chosen, repo, left) | told
    note_left_out(record, left)
    classify(settings, chosen, repo, chain)
    waiting = len(ready) - len(chain) - sum(one["run"] in {r["run"] for r in ready} for one in left)

    proposals = record.batches("proposed")
    same = next((old for old in proposals if old["commit"] == chain[-1]["commit"]), None)
    batch = Batch(settings, record, same or new_batch_state(record, chosen, settings["target"], base, chain))
    batch.state["left_out"] = {one["run"]: one["candidate"] for one in left}  # asking again would give the same
    batch.state.update(tasks=chain, tier=tier_of(chain), checked=checked, ask=closed_before(record, chain))
    # A task that was refused before and fits now gets the event too, which ends that memory.
    if not same or any(standing_refusal(record, one["task"], one["run"]).get("seen") for one in chain):
        batch.tell("batch", "helper", f"Combined in batch {batch.state['batch']} with {len(chain) - 1} other task(s)",
                   commit=batch.state["commit"], base=base, tier=batch.state["tier"])
    repo.git("update-ref", batch.state["ref"], batch.state["commit"])
    batch.save()
    for old in proposals:
        if old is not same:
            replace(Batch(settings, record, old))
    return proposal(batch, left, waiting) | told


def came_up_empty(settings, record, chosen, repo, left):
    """No verified task can be published. Records why, so that next says what is needed, and closes
    the proposals: none of their tasks can be published any more."""
    note_left_out(record, left, standstill(settings, chosen, repo, left))
    closed = []
    for state in record.batches("proposed"):
        close(Batch(settings, record, state), why_gone(state["tasks"], left))
        closed.append(state["batch"])
    answer = nothing_to_batch(left)
    return answer | ({"closed_batches": closed} if closed else {})


def why_gone(members, left):
    """One sentence for each task of a proposal."""
    found = {one["run"]: one["why"] for one in left}
    return " ".join(f"{one['task']}: {found.get(one['run'], 'It is no longer verified and wanted.')}" for one in members)


def close(batch, why):
    batch.state["closed_because"] = why
    batch.tell("closed", "helper", f"Proposed batch {batch.state['batch']} was closed, nothing was published: {short(why)}")
    withdraw(batch, "closed")


def replace(batch):
    withdraw(batch, "replaced")


def withdraw(batch, stage):
    """Give up a proposal. If publishing it was interrupted, its branch must not stay behind."""
    if batch.state["pushing"]:
        with contextlib.suppress(Hold):
            batch.remote.delete(batch.state["branch"], batch.state["commit"])
    batch.end(stage)
    batch.save()


def fill(settings, chosen, repo, base, ready):
    """As many as fit, in list order. One that is left out makes room for the next."""
    size, members = chosen["batch_size"], []
    for one in ready:
        members.append(one)
        chain, left = build_chain(repo, base, settings["target"], members)
        if len(chain) >= size:
            break
    return chain, left


def closed_before(record, chain):
    """The owner closed a pull request with this very work. Then even an automatic setting asks again."""
    for old in reversed(record.batches("closed")):
        same = {one["candidate"] for one in old["tasks"]} & {one["candidate"] for one in chain}
        if same and old["pr"]:
            tasks = ", ".join(one["task"] for one in chain if one["candidate"] in same)
            return f"{tasks} was in pull request {old['pr']['url']}, which was closed without merging."
    return ""


def last_left_out(record, one):
    """Why this very candidate was last left out of a batch, or None."""
    events = [e for e in record.events(task=one["task"], kinds=("left_out",)) if e["run"] == one["run"]
              and e["data"]["candidate"] == one["candidate"]]
    return events[-1]["data"] if events else None


def standing_refusal(record, key, run):
    """What was recorded when a batch last left this run out, or {} when a batch has taken it since."""
    events = [e for e in record.events(task=key, kinds=("left_out", "batch")) if e["run"] == run]
    return events[-1]["data"] if events and events[-1]["kind"] == "left_out" else {}


def circumstances(settings, chosen, repo, tasks, key, ref):
    """What a refusal to publish a task depended on: the target branch, the candidate, the task in the list
    and the check before publishing. Reads this computer only, so that next can compare without asking the remote."""
    target = settings["target"]
    names = (f"refs/heads/{target}", f"refs/remotes/{chosen['remote']}/{target}", kaz.target_ref(settings), ref)
    task = tasks.get(key)
    return {"refs": [repo.resolve(name) for name in names], "check": chosen["pre_publish"] or settings["checks"] or None,
            "list": [task_list.signature(task), task_list.effective_state(task)] if task else []}


def standstill(settings, chosen, repo, left):
    """{run: circumstances} for tasks left out for reasons of their own, not because of what else was in the batch."""
    tasks = task_list.load(settings["tasks"])
    return {one["run"]: circumstances(settings, chosen, repo, tasks, one["task"], one["ref"]) for one in left}


def note_left_out(record, left, seen=()):
    """`seen` is the standstill of those that would be refused again as things are."""
    for one in left:
        data = {key: one[key] for key in ("candidate", "why", "detail", "next", "who", "follow_up")}
        data["seen"] = dict(seen).get(one["run"])
        known = standing_refusal(record, one["task"], one["run"])
        if any(known.get(name) != data[name] for name in ("candidate", "why", "seen")):
            record.write([rec.event("left_out", "helper", short(one["why"]), task=one["task"], rev=one["rev"], run=one["run"],
                                    data=data)])


def still_refused(settings, chosen, repo, record, tasks, waiting):
    """{task: what was recorded} for verified tasks that kaz batch would refuse again, because nothing has changed."""
    found = {}
    for key in waiting:
        state = record.runs(key)[-1]
        data = standing_refusal(record, key, state["run"])
        if data.get("seen") and data["seen"] == circumstances(settings, chosen, repo, tasks, key, state["ref"]):
            found[key] = data
    return found


def shown_left_out(left):
    return [{key: one[key] for key in ("task", "title", "rev", "why", "next")} for one in left]


def nothing_to_batch(left):
    who, step = "orchestrator", "Follow the next step of each task left out." if left else "Run: kaz next"
    if len(left) == 1:
        who, step = left[0]["who"], left[0]["next"]
    return {"stage": "nothing", "outcome": "No verified task can be published now.", "left_out": shown_left_out(left),
            "who_next": who, "next": step}


def proposal(batch, left, waiting):
    state = batch.state
    lines = [{"task": one["task"], "title": one["title"], "rev": one["rev"], "changed": changed_text(one),
              "proven": " ".join(sentence(text) for text in one["proven"]), "not_proven": " ".join(map(sentence, one["not_proven"])),
              "tier": one["tier"]} | ({"why_owner": "; ".join(one["why_owner"])} if one["why_owner"] else {})
             for one in state["tasks"]]
    more = {"tasks": lines} | ({"left_out": shown_left_out(left)} if left else {}) | ({"later": waiting} if waiting else {})
    outcome = (f"{len(lines)} verified task(s) combined on {state['target']}."
               + (" The check before publishing passed on the combination." if state["checked"] else ""))
    command = f"kaz publish --batch {state['batch']}"
    if batch.chosen["publish"] == "auto" and not state["ask"]:
        return batch.answer(outcome, "orchestrator", f"Run: {command}", **more)
    return batch.answer(outcome, "owner", f"Ask the owner the question, word for word. If they agree, run: {command} "
                                          "--owner-said \"THEIR WORDS\"", question=question(state), **more)


def question(state):
    listed = "; ".join(f"{one['task']} {one['title']}" for one in state["tasks"])
    raised = "; ".join(f"{one['task']}: {', '.join(one['why_owner'])}" for one in state["tasks"] if one["why_owner"])
    return (f"{state['ask'] + ' ' if state['ask'] else ''}Publish {len(state['tasks'])} task(s) as one pull request to "
            f"{state['target']}? {listed}." + (f" Not routine: {raised}." if raised else " All routine."))


def sentence(text):
    text = " ".join(text.split())
    return text if text.endswith((".", "!", "?", "…")) else text + "."


def changed_text(one):
    files = ", ".join(one["changed"][:4]) + (f" and {len(one['changed']) - 4} more" if len(one["changed"]) > 4 else "")
    return f"{len(one['changed'])} file(s), {one['lines']} lines: {files}"


# ---------------------------------------------------------------- publish

def harmless(text):
    """Worker text and titles as plain words: no tags, no mention of people, no link to an issue."""
    text = " ".join(text.split()).replace("<", "&lt;")
    return re.sub(r"([@#])(?=\w)", r"\1<!-- -->", text)


def pr_text(batch):
    state, method = batch.state, batch.chosen["merge_method"]
    tasks = state["tasks"]
    title = tasks[0]["title"] if len(tasks) == 1 else f"{len(tasks)} changes: " + "; ".join(one["title"] for one in tasks)
    parts = [f"Prepared by KazT3. Batch {state['batch']}. Each task is one commit. It was built, tested and reviewed on its own "
             "before it was combined here."
             + (" The combined result passed the project's own check before publishing." if state["checked"] else
                " The combined result was not tested before publishing; CI does that.")]
    for one in tasks:
        after = (f"after the merge, `git revert {one['commit'][:12]}`" if method == "merge" else
                 "after the merge, revert its part of the merged change")
        lines = [f"**Changed:** {harmless(changed_text(one))}"]
        if one["summary"]:
            lines.append(f"**Builder's summary:** {harmless(one['summary'])}")
        lines.append(f"**Proven:** {harmless(' '.join(map(sentence, one['proven'])))}")
        if one["not_proven"]:
            lines.append(f"**Not proven:** {harmless(' '.join(map(sentence, one['not_proven'])))}")
        lines.append(f"**To remove it:** before the merge, `kaz eject --batch {state['batch']} --task {one['task']}`; {after}.")
        parts.append(f"## {one['task']} {harmless(one['title'])}\n\n" + "\n".join("- " + line for line in lines))
    return short(title, 200), "\n\n".join(parts) + "\n"


def publish(batch, args):
    state = batch.state
    if state.get("closed_because"):
        refuse_closed(state)
    if state["stage"] != "proposed":
        return already_published(batch)
    # Once the branch is pushed, the target may rightly have the change: sync reads that from the pull request.
    gone = [] if state["pushing"] else unpublishable(batch)
    if len(gone) == len(state["tasks"]):
        note_left_out(batch.record, gone, standstill(batch.settings, batch.chosen, batch.repo, gone))
        close(batch, why_gone(state["tasks"], gone))
        refuse_closed(state)
    refuse_gone(gone)
    approve(batch, args.owner_said or "")
    require_still_verified(batch)
    title, body = pr_text(batch)
    batch.require_public(title, body)
    remote, branch, commit = batch.remote, state["branch"], state["commit"]
    require(remote.exists(), f"The project has no Git remote named {remote.name}.",
            "The owner adds it, or names another one in the settings (delivery.remote).")
    require(remote.tip(state["target"]), f"{remote.name} has no branch {state['target']} to merge into.",
            f"The owner pushes {state['target']} once. Then run the same command again.")
    pr = batch.host.find(branch)  # before the push, so a missing sign-in leaves nothing behind
    there = remote.tip(branch)
    require(there in ("", commit), f"Branch {branch} already exists on {remote.name} at another commit, {there[:10]}. "
                                   "Something else made it, so it was left alone.",
            f"The owner deletes or renames that branch on {remote.name}. Then run the same command again.")
    state["pushing"] = True
    batch.save()  # the approval stays, whatever happens next
    if not there:
        remote.create(branch, commit)
    if not pr or (pr["state"] != "OPEN" and not there):
        batch.host.open_draft(branch, title, body)
        pr = batch.host.find(branch)
        require(pr, "The host accepted the pull request but does not list it yet.",
                "Wait a minute, then run the same command again. It will not open a second one.", "orchestrator")
    state.update(stage="published", published=rec.now(), pr={"number": pr["number"], "url": pr["url"]})
    look_later(state, LOOK_AGAIN["pending"])
    batch.tell("published", "helper", f"Published in batch {state['batch']}: {pr['url']}", url=pr["url"], head=commit, branch=branch)
    batch.save()
    batch.require_open(pr)
    return already_published(batch)


def refuse_closed(state):
    tasks = ", ".join(one["task"] for one in state["tasks"])
    raise Hold(f"{tasks} can no longer be published as proposed, so batch {state['batch']} was closed and nothing was published. "
               f"{state['closed_because']}", "Run: kaz next", "orchestrator")


def already_published(batch):
    state = batch.state
    if state["stage"] == "published":
        return batch.answer(f"{len(state['tasks'])} task(s) are in one pull request. CI decides next.", "orchestrator",
                            f"Look again in {LOOK_AGAIN['pending']} minutes. Run: kaz ci --batch {state['batch']}",
                            head=state["commit"])
    return batch.answer(f"Batch {state['batch']} is {state['stage']}. Nothing was published.", "orchestrator",
                        "Run: kaz next" if state["stage"] == "merged" else "Run: kaz batch")


def approve(batch, words):
    """The owner's yes to publishing, kept in their own words."""
    state, words = batch.state, " ".join(words.split())
    automatic = batch.chosen["publish"] == "auto" and not state["ask"]
    require(words or state["approved"] or automatic, f"Publishing batch {state['batch']} needs the owner's yes.",
            f"Ask the owner: {question(state)} If they agree, run: kaz publish --batch {state['batch']} "
            "--owner-said \"THEIR WORDS\"")
    if words and words != state["approved"]:
        state["approved"] = words
        batch.tell("decision", "owner", f"Publishing batch {state['batch']} approved: {short(words)}", reason=words)


def unverified(batch):
    """The tasks of a proposal that are no longer verified and wanted as they were proposed."""
    ready, left = candidates(batch.settings, batch.record, batch.repo)
    current = {(one["run"], one["candidate"]) for one in ready}
    found = {one["run"]: one for one in left}
    return [found.get(one["run"]) or leave_out(one, "It is no longer verified and wanted.", "Run: kaz batch")
            for one in batch.state["tasks"] if (one["run"], one["candidate"]) not in current]


def unpublishable(batch):
    """The tasks of a proposal that publishing would be wrong for now, as left out."""
    gone = unverified(batch)
    state, target = batch.state, forward(batch.settings, batch.chosen, batch.repo)
    if target != state["base"]:
        lost = {one["run"] for one in gone}
        gone += [already_there(one, state["target"]) for one in state["tasks"]
                 if one["run"] not in lost and has_change(batch.repo, target, one["before"], one["commit"])]
    return gone


def refuse_gone(gone):
    why = " ".join(f"{one['task']}: {one['why']}" for one in gone)
    require(not gone, f"{', '.join(one['task'] for one in gone)} can no longer be published as proposed. {why}",
            "Run kaz batch for a new proposal.", "orchestrator")


def require_still_verified(batch):
    """Between the proposal and the push a task may have been dropped, sent back or changed in the list."""
    refuse_gone(unverified(batch))
    require(batch.repo.resolve(batch.state["ref"]) == batch.state["commit"], f"Reference {batch.state['ref']} was moved.",
            "Run kaz batch for a new proposal.", "orchestrator")


# ---------------------------------------------------------------- ci

def mark(check):
    """Identifies one failure: the same check failing in a later attempt is another one."""
    return f"{check['name']}|{check['run']}|{check['attempt']}"


def ci(batch, args):
    pr = batch.live()
    seen = batch.host.checks(pr["number"], batch.state["commit"], batch.chosen["ci"]["required_checks"])
    batch.require_open(pr | {"headRefOid": seen["head"]})
    if seen["state"] == "red":
        return on_red(batch, seen, again=args.rerun)
    if seen["state"] == "green":
        return on_green(batch, seen)
    remember_ci(batch, seen["state"], "CI is running" if seen["state"] == "pending" else "CI has reported no check yet")
    return no_verdict(batch, seen, pr)


def remember_ci(batch, state, summary, flakes=(), **changes):
    """Records a change of the verdict once, however often it is asked."""
    memory = batch.state["ci"]
    if state != memory["state"] or changes:
        if state != memory["state"]:
            batch.tell_once("ci", f"Batch {batch.state['batch']}: {summary}", head=batch.state["commit"], state=state)
        memory.update(state=state, **changes)
        batch.save(flakes)


def no_verdict(batch, seen, pr):
    state = seen["state"]
    if state == "none":
        return no_checks(batch, pr)
    failed = f" Failed so far: {names(seen['failed'])}." if seen["failed"] else ""
    return ask_later(batch, "pending", f"CI is not finished. Waiting for: {short(', '.join(seen['waiting']))}.{failed}",
                     LOOK_AGAIN["pending"])


def ask_owner(batch, outcome, step, **more):
    """CI cannot go on without the owner. Remembered, so that `kaz next` does not ask for another look meanwhile."""
    batch.state["ci"]["asked_owner"] = outcome
    batch.save()
    return batch.answer(outcome, "owner", step, **more)


def ask_later(batch, state, outcome, minutes, **more):
    look_later(batch.state, minutes)
    batch.state["ci"]["asked_owner"] = ""
    batch.save()
    return batch.answer(outcome, "orchestrator", f"Look again in {minutes} minutes. Run: kaz ci --batch {batch.state['batch']}",
                        ci=state, look_again_minutes=minutes, **more)


def grace_left(batch):
    """Minutes in which it is still normal that CI has reported nothing about the commit."""
    pushed = batch.state.get("pushed") or batch.state["published"]
    return max(0, batch.chosen["ci"]["none_after_minutes"] - rec.age(pushed) / 60)


def no_checks(batch, pr):
    """CI said nothing at all: it has not begun, it cannot, or the project has none."""
    state, required, waited = batch.state, batch.chosen["ci"]["required_checks"], batch.chosen["ci"]["none_after_minutes"]
    if pr.get("mergeable") == "CONFLICTING":
        return ask_owner(batch, f"The pull request conflicts with {state['target']}, which has changed since, so the host may "
                         "not start CI.", "The owner closes the pull request. Then run kaz sync and kaz batch; the "
                         "tasks are combined again on the current branch.", ci="none")
    left = grace_left(batch)
    if left:
        return ask_later(batch, "none", "No check has been reported yet. That is not green.",
                         max(1, min(LOOK_AGAIN["none"], round(left))))
    said = f"No check was reported within {waited} minutes. That is not green."
    if required:
        return ask_owner(batch, f"{said} The settings require: {', '.join(required)}.",
                         f"The owner looks at the pull request and at why CI did not start. Then run: kaz ci --batch {state['batch']}",
                         ci="none")
    return ask_owner(batch, f"{said} The project seems to have no CI.",
                     "Ask the owner whether to merge this without any check by CI. If they agree, run: kaz merge --batch "
                     f"{state['batch']} --owner-said \"THEIR WORDS\". If CI should have run, they look at the pull request, then run: "
                     f"kaz ci --batch {state['batch']}", ci="none")


def names(checks):
    return ", ".join(dict.fromkeys(one["name"] for one in checks))


def for_shell(text):
    """Text from the host inside a command that somebody will run: nothing a shell could act on."""
    return re.sub(r"[^\w ./,:()-]", "", text)


def settle(batch, failed=()):
    """What became of every check that failed on this commit and was run again."""
    still = {one["name"] for one in failed}
    return [row | {"outcome": "failed" if row["name"] in still else "flaky"}
            for row in batch.record.flakes(batch=batch.state["batch"])
            if row["head"] == batch.state["commit"] and row["outcome"] == "pending"]


def on_green(batch, seen):
    flaky = settle(batch)
    remember_ci(batch, "green", "CI is green" + (f"; flaky: {', '.join(row['name'] for row in flaky)}" if flaky else ""), flaky)
    state = batch.state
    said = " after running again: " + ", ".join(row["name"] for row in flaky) if flaky else ""
    more = {"ci": "green", "checks": len(seen["passed"])} | ({"flaky": [row["name"] for row in flaky]} if flaky else {})
    if may_merge_alone(batch):
        return batch.answer(f"CI is green{said}. It is routine and may be merged.", "orchestrator",
                            f"Run: kaz merge --batch {state['batch']}", **more)
    return batch.answer(f"CI is green{said}.", "owner", f"Ask the owner whether to merge. If they agree, run: kaz merge --batch "
                                                        f"{state['batch']} --owner-said \"THEIR WORDS\"", **more)


def on_red(batch, seen, again=False):
    """Run failed jobs again before anybody works on them; after that, find the task to take out."""
    memory, failed = batch.state["ci"], seen["failed"]
    marks = sorted(map(mark, failed))
    if marks == memory["marks"] and memory["state"] == "rerunning":
        if not memory["requested"]:
            return run_again(batch, failed)  # interrupted before the host was asked
        if rec.age(memory["time"]) < RERUN_PATIENCE:
            return rerunning(batch, failed)
    can_rerun = all(one["run"] for one in failed)
    if can_rerun and (again or memory["reruns"] < batch.chosen["ci"]["rerun_failed"]):
        remember_ci(batch, "rerunning", f"CI failed, running again: {names(failed)}",
                    [{"name": name, "batch": batch.state["batch"], "head": batch.state["commit"], "outcome": "pending"}
                     for name in dict.fromkeys(one["name"] for one in failed)],
                    reruns=memory["reruns"] + 1, marks=marks, requested=False, time=rec.now(), suspect="", excerpt="")
        return run_again(batch, failed)
    return on_real_failure(batch, seen, marks, can_rerun)


def run_again(batch, failed):
    for run_id in dict.fromkeys(one["run"] for one in failed):
        batch.host.rerun_failed(run_id)
    batch.state["ci"]["requested"] = True
    batch.save()
    return rerunning(batch, failed)


def rerunning(batch, failed):
    return ask_later(batch, "rerunning", f"CI failed: {names(failed)}. Only the failed jobs run again, before anybody tries to fix them.",
                     LOOK_AGAIN["rerunning"], failed=[one["name"] for one in failed])


def on_real_failure(batch, seen, marks, can_rerun):
    state, memory, failed = batch.state, batch.state["ci"], seen["failed"]
    if memory["state"] != "red" or memory["marks"] != marks:
        logs = {one["name"]: batch.host.failed_log(one) for one in failed[:5]}
        suspect = suspected_task(state["tasks"], [*logs, *logs.values()])
        known = settle(batch, failed)
        noted = {row["name"] for row in known} | {row["name"] for row in batch.record.flakes(batch=state["batch"])
                                                  if row["head"] == state["commit"]}
        new = [{"name": one["name"], "batch": state["batch"], "head": state["commit"], "outcome": "failed"}
               for one in failed if one["name"] not in noted]
        remember_ci(batch, "red", f"CI failed: {names(failed)}", known + new, marks=marks, suspect=suspect, excerpt=excerpt(logs))
    links = [one["url"] for one in failed if one["url"]][:5]
    more = {"ci": "red", "failed": [one["name"] for one in failed]} | ({"links": links} if links else {})
    tried = "also when they ran again" if memory["reruns"] else "and could not be run again" if not can_rerun else "and were not run again"
    outcome = f"CI failed, {tried}: {names(failed)}."
    suspect = memory["suspect"]
    if suspect:
        title = next(one["title"] for one in state["tasks"] if one["task"] == suspect)
        return batch.answer(f"{outcome} Only {suspect} ({title}) changed files that the failure names.", "orchestrator",
                            f"Take it out; the others go on. Run: kaz eject --batch {state['batch']} --task {suspect} "
                            f"--reason \"CI failed: {for_shell(names(failed))}\"", suspect=suspect, **more)
    return ask_owner(batch, f"{outcome} Nothing ties it to one task.",
                     f"Recommended: the owner opens the failed check and says which task to take out. Then run: kaz eject "
                     f"--batch {state['batch']} --task ID --reason TEXT. If the check itself is at fault: kaz ci --batch "
                     f"{state['batch']} --rerun. Other tasks continue.", **more)


def suspected_task(tasks, texts):
    """The only task that changed a file named in the failure, or an empty text."""
    if len(tasks) == 1:
        return tasks[0]["task"]
    text = "\n".join(texts).replace("\\", "/")
    owners = {}
    for one in tasks:
        for path in one["changed"]:
            owners.setdefault(path, set()).add(one["task"])
    named = [who for path, who in owners.items() if len(who) == 1 and is_named(path, text)]
    found = set().union(*named) if named else set()
    return found.pop() if len(found) == 1 else ""


def is_named(path, text):
    forms = [path]
    if path.endswith(".py"):
        forms.append(path.removesuffix(".py").replace("/", "."))  # as Python's own test runner writes it
    # A file at the top of the project must stand alone: every folder may have a README.
    before = r"(?<![\w.-])" if "/" in path else r"(?<![\w./-])"
    return any(re.search(before + re.escape(form) + r"(?![\w-])", text) for form in forms)


def excerpt(logs):
    """The end of what CI printed, for the worker who has to repair it."""
    return "\n".join(f"{name}:\n" + "\n".join(line[-300:] for line in log.splitlines()[-40:])
                     for name, log in logs.items() if log)[-4000:]


# ---------------------------------------------------------------- eject and rework

def send_back(run, finding, onto):
    """Return verified work to BUILD on a newer base. Its working copy starts with the work already in it."""
    state, repo = run.state, run.repo
    if state["stage"] != "verified":
        return  # done before an interruption
    tree, clashes = merge_onto(repo, onto, state["base"], state["candidate"])
    if clashes:
        finding += ("\nThe work was moved onto the current code and clashes with it. Both versions are in the files between "
                    f"conflict markers; resolve every one: {', '.join(clashes[:20])}")
    ref = f"refs/kazt3/rework/{state['run']}"
    start = kaz.commit(repo, tree, onto, f"Earlier work on {run.task['id']}, moved")
    repo.git("update-ref", ref, start)
    state.update(base=onto, restore={"commit": start, "ref": ref}, reuse=None, copied=False)
    run.repair([finding], "delivery")
    run.commit()


def eject(batch, args):
    state, reason = batch.state, " ".join(args.reason.split())
    require(reason, "Say why with --reason")
    one = next((one for one in state["tasks"] if one["task"] == args.task), None)
    if not one and args.task in state["out"]:
        return ejected(batch, args.task)
    require(one, f"{args.task} is not in batch {state['batch']}.", "See: kaz status", "orchestrator")
    require(state["stage"] in ("proposed", "published"), f"Batch {state['batch']} is {state['stage']}.", "Run: kaz next", "orchestrator")
    if state["pr"]:
        batch.live()
        there = batch.remote.tip(state["branch"])
        require(there == state["commit"], f"Branch {state['branch']} on {batch.remote.name} is at {there[:10] or 'no commit'}, not at "
                                          f"the batch's {state['commit'][:10]}. Something else changed it, so it was left alone.",
                "The owner looks at the pull request and closes it. Then run: kaz sync")
    chain, freed = build_chain(batch.repo, state["base"], state["target"], [other for other in state["tasks"] if other is not one])
    try:  # what is left is another combination than the one the check passed on
        chain, failed, checked = check_together(batch.settings, batch.chosen, batch.repo, state["base"], chain)
        freed += failed
    except Hold:  # the check fails on the target itself: no reason to keep a task in, but nothing is claimed
        checked = False
    classify(batch.settings, batch.chosen, batch.repo, chain)
    printed = state["ci"]["excerpt"]
    state["out"].append(args.task)
    state["pending"] = {
        "out": one, "tasks": chain, "commit": chain[-1]["commit"] if chain else "", "checked": checked,
        "onto": forward(batch.settings, batch.chosen, batch.repo),
        "finding": f"Taken out of the pull request: {reason}" + (f"\nWhat CI printed:\n{printed}" if printed else "")}
    batch.tell("ejected", "helper", f"Taken out of batch {state['batch']}: {short(reason)}", [one], reason=reason)
    for other in freed:
        batch.tell("ejected", "helper", f"Left batch {state['batch']} with {args.task}: {other['why']} It stays verified.", [other])
    batch.save()
    batch.finish_pending()
    return ejected(batch, args.task, freed)


def ejected(batch, task_id, freed=()):
    state = batch.state
    run = batch.record.runs(task_id)[-1]
    card = kaz.card(run, kaz.owner_mode(batch.record))
    if not state["tasks"]:
        rest = "It was the only task, so " + ("the pull request was closed." if state["pr"] else "the batch is over.")
    elif state["pr"]:
        rest = f"The same pull request goes on with {len(state['tasks'])} task(s), and CI runs once more."
    else:
        rest = f"The batch goes on with {len(state['tasks'])} task(s)."
    after = (f" Then, in {LOOK_AGAIN['pending']} minutes: kaz ci --batch {state['batch']}" if state["stage"] == "published" else
             " Then run: kaz batch" if state["tasks"] else "")
    more = {"left_out": shown_left_out(freed)} if freed else {}
    return batch.answer(f"{task_id} was taken out. {rest}", card["who_next"], f"For {task_id}, as task_card says: {card['next']}.{after}",
                        task_card=card, **more)


def rework(settings, args):
    """For verified work that no longer fits, before it is in a pull request."""
    with delivery(settings) as record:
        stopped = stopped_by_owner(record)
        if stopped:
            return stopped | {"task": args.task}
        runs = record.runs(args.task)
        require(runs, f"{args.task} has not been started.", "Run: kaz next", "orchestrator")
        out, name = kaz.delivery_stages(record).get(runs[-1]["run"], ("", ""))
        require(not out, f"{args.task} is {out} in batch {name}.",
                f"Run: kaz eject --batch {name} --task {args.task} --reason TEXT" if out == "published" else "Run: kaz next", "orchestrator")
        with kaz.open_run(settings, record, runs[-1]["run"]) as run:
            if run.state["stage"] != "verified":
                return kaz.card(run.state) | {"note": "This task is not verified, so there is nothing to send back."}
            known = last_left_out(record, member_of(run.state))
            finding = " ".join((args.reason or "").split()) or (known or {}).get("detail", "")
            require(finding, "Say with --reason what BUILD must change")
            chosen, repo = options(settings), run.repo
            for state in record.batches("proposed"):
                if any(one["run"] == run.state["run"] for one in state["tasks"]):
                    replace(Batch(settings, record, state))
            send_back(run, f"It could not be published: {finding}", forward(settings, chosen, repo))
            return kaz.card(run.state)


# ---------------------------------------------------------------- merge and sync

def may_merge_alone(batch):
    """The switch, and routine by the rules as they are now as well as when the batch was made."""
    now = classify(batch.settings, batch.chosen, batch.repo, [dict(one) for one in batch.state["tasks"]])
    return batch.chosen["auto_merge"] and batch.state["tier"] == "routine" and tier_of(now) == "routine"


def merge(batch, args):
    state = batch.state
    if state["stage"] == "merged":
        return merged_answer(batch, [])
    pr = batch.live()
    seen = batch.host.checks(pr["number"], state["commit"], batch.chosen["ci"]["required_checks"])
    batch.require_open(pr | {"headRefOid": seen["head"]})
    # A project without CI never gets green. Then only the owner's words will do, given for exactly that.
    unchecked = seen["state"] == "none" and not batch.chosen["ci"]["required_checks"] and not grace_left(batch)
    require(seen["state"] == "green" or unchecked, f"CI is not green for this commit (it is: {seen['state']}).",
            f"Run: kaz ci --batch {state['batch']}", "orchestrator")
    words, before = " ".join((args.owner_said or "").split()), state["merge_approved"] or {}
    approved = words or (before.get("commit") == state["commit"] and before["words"]
                         and (before.get("unchecked") or not unchecked))
    if not approved:
        require(not unchecked, "No check by CI was reported for this batch, so merging it needs the owner's yes, whatever the "
                               "settings say.",
                f"Ask the owner. If they agree, run: kaz merge --batch {state['batch']} --owner-said \"THEIR WORDS\"")
        why = "; ".join(f"{one['task']}: {', '.join(one['why_owner'])}" for one in state["tasks"] if one["why_owner"])
        require(may_merge_alone(batch), "Merging this batch needs the owner's yes."
                + (" Automatic merging is off." if not batch.chosen["auto_merge"] else f" It is not routine: {why or 'the rules changed'}."),
                f"Ask the owner. If they agree, run: kaz merge --batch {state['batch']} --owner-said \"THEIR WORDS\"")
    if words and (words != before.get("words") or before.get("commit") != state["commit"] or unchecked != before.get("unchecked", False)):
        state["merge_approved"] = {"commit": state["commit"], "words": words, "unchecked": unchecked}
        batch.tell("decision", "owner", f"Merging batch {state['batch']} approved{' without any check by CI' if unchecked else ''}: "
                                        f"{short(words)}", reason=words)
        batch.save()
    if pr["isDraft"]:
        batch.host.ready(pr["number"])
    try:
        batch.host.merge(pr["number"], batch.chosen["merge_method"], state["commit"])
    except Hold as exc:
        raise Hold(str(exc), f"Leaving draft may have started more checks. Run: kaz ci --batch {state['batch']}. When it is green, "
                             "run the same merge command again; the approval is kept. If it is refused again, the owner looks at "
                             "the pull request.", "orchestrator") from None
    pr = batch.host.view(pr["number"])
    if pr["state"] != "MERGED":
        return batch.answer("The host accepted the merge and has not finished it.", "orchestrator",
                            f"Look again in {LOOK_AGAIN['none']} minutes. Run: kaz sync")
    return merged_answer(batch, take_merge(batch, pr))


def take_merge(batch, pr):
    """The pull request is merged: finish its tasks. Returns what the owner should know."""
    state, notes = batch.state, []
    if pr["headRefOid"] != state["commit"]:
        notes.append(f"Batch {state['batch']} was merged from commit {pr['headRefOid'][:10]}, which KazT3 did not make. Someone changed "
                     "the pull request; check that all of its tasks are really in it.")
    tip = batch.remote.fetch_target()  # new tasks start from here, also before the owner updates their own branch
    if kaz.target_tip(batch.settings, batch.repo) != tip:
        notes.append(f"Your own branch {state['target']} has commits that {batch.remote.name} does not have, so new tasks start from "
                     "it, without what was just merged. Bring the two together.")
    book = task_list.TaskFile(batch.settings["tasks"])
    for one in state["tasks"]:
        task = book.tasks.get(one["task"])
        if task and task["rev"] == one["rev"]:
            book.mark_done(one["task"])
        else:
            notes.append(f"{one['task']} was merged as revision {one['rev']}. The list "
                         + (f"has revision {task['rev']}, so it was not marked done." if task else "no longer has it."))
    batch.tell("merged", "helper", f"Merged with batch {state['batch']}: {state['pr']['url']}", url=state["pr"]["url"], head=state["commit"])
    state["merged_at"] = rec.now()
    batch.end("merged")
    batch.save()
    return notes


def merged_answer(batch, notes):
    return batch.answer(f"Merged. {len(batch.state['tasks'])} task(s) are done.", "orchestrator",
                        "Run kaz clean, then kaz next. Tasks that waited for these can start.", **({"notes": notes} if notes else {}))


def sync(settings, args):
    """Read the pull requests. Changes only the record and the task list."""
    with delivery(settings) as record:
        results, notes = [], []
        for state in record.batches("published"):
            batch = Batch(settings, record, state)
            try:
                pr = batch.host.view(state["pr"]["number"])
                if pr["state"] == "MERGED":
                    notes += take_merge(batch, pr)
                elif pr["state"] == "CLOSED":
                    take_closing(batch)
            except (Hold, task_list.TaskError) as exc:  # one that cannot be read must not hide the others
                notes.append(f"Batch {state['batch']}: {exc}")
            results.append(batch)
        done = [one["task"] for batch in results if batch.state["stage"] == "merged" for one in batch.state["tasks"]]
        back = [one["task"] for batch in results if batch.state["stage"] == "closed" for one in batch.state["tasks"]]
        waiting = [batch.state["batch"] for batch in results if batch.state["stage"] == "published"]
        answer = {"outcome": f"{len(done)} task(s) merged, {len(back)} returned to verified, {len(waiting)} batch(es) still open.",
                  "merged": done, "returned": back, "open": waiting}
        if notes:
            answer["notes"] = notes
        step = ("Run kaz clean, then kaz next." if done else
                "Ask the owner why the pull request was closed and what should happen to these tasks." if back else
                f"Run: kaz ci --batch {waiting[0]}" if waiting else "Run: kaz next")
        return answer | {"who_next": "owner" if back and not done else "orchestrator", "next": step}


def take_closing(batch):
    url = batch.state["pr"]["url"]
    batch.tell("closed", "helper", f"The pull request was closed without merging: {url}. The task is verified again.", url=url)
    batch.end("closed")
    batch.save()


# ---------------------------------------------------------------- reading

def flaky(settings, args):
    """The checks that cost time, the most often flaky first."""
    with kaz.open_record(settings) as record:
        rows = record.flakes(since=kaz.since_time(args.since))
    found = {}
    for row in rows:
        one = found.setdefault(row["name"], {"check": row["name"], "flaky": 0, "failed": 0, "not_known_yet": 0, "last": ""})
        one[{"pending": "not_known_yet"}.get(row["outcome"], row["outcome"])] += 1
        one["last"] = rec.local_time(row["time"])
    ranked = sorted(found.values(), key=lambda one: (-one["flaky"], -one["failed"], one["check"]))
    count = sum(1 for one in ranked if one["flaky"])
    return {"since": args.since or "the beginning", "outcome": f"{count} check(s) failed and then passed without a change.",
            "checks": ranked, "who_next": "orchestrator", "next": "Tell the owner which check costs the most, if they asked."}


WAITS = {"": ("CI", "ci"), "pending": ("CI", "ci"), "none": ("CI to report a check", "ci"), "rerunning": ("CI, running again", "ci"),
         "green": ("the merge", "merge"), "red": ("a decision about the failed checks", "ci")}


def status(record, since=None):
    """Every open batch, and those merged in the period of a report."""
    lines = []
    for state in record.batches("proposed", "published", "merged"):
        if state["stage"] == "merged" and (since is None or state["merged_at"] < since):
            continue
        shown = {"proposed": "verified"}.get(state["stage"], state["stage"])
        line = {"batch": state["batch"], "stage": state["stage"], "tier": state["tier"],
                "tasks": [{"task": one["task"], "title": one["title"], "rev": one["rev"], "stage": shown} for one in state["tasks"]]}
        if state["pr"]:
            line["pull_request"] = state["pr"]["url"]
        if state["stage"] == "proposed":
            line |= {"waits_for": "publishing", "next": f"Run kaz batch to see the proposal, or: kaz publish --batch {state['batch']}"}
        elif state["stage"] == "published":
            waits, command = WAITS[state["ci"]["state"]]
            line |= {"waits_for": waits, "next": f"Run: kaz {command} --batch {state['batch']}"}
        lines.append(line)
    return {"batches": lines} if lines else {}


def open_items(settings, record, tasks, waiting, idle):
    """What is on its way into the project, and whether it is time for a new batch, for kaz next."""
    chosen = options(settings)
    found = [published_item(Batch(settings, record, state)) for state in record.batches("published")]
    proposed = record.batches("proposed")
    refused = still_refused(settings, chosen, kaz.Repo(settings["project"]), record, tasks, waiting) if waiting else {}
    found += refused_items(refused)
    free = [key for key in waiting if key not in refused]
    if batch_is_due(record, chosen, proposed, free, idle):
        found.append(guidance.item(f"{len(free)} verified task(s) can be published together.", "orchestrator", "Run: kaz batch",
                                   batch_full=len(free) >= chosen["batch_size"]))
        return found
    for state in proposed:
        names = {one["task"] for one in state["tasks"]}
        if set(free) & names:
            found.append(proposed_item(chosen, state))
        elif not set(waiting) & names:  # done, set aside or dropped since: kaz batch closes it
            found.append(guidance.item(f"Nothing in proposed batch {state['batch']} can be published any more.", "orchestrator",
                                       "Run: kaz batch"))
    return found


def refused_items(refused):
    """One item for each reason and step, naming every task it holds."""
    grouped = {}
    for key, data in refused.items():
        grouped.setdefault((data["why"], data["next"], data["who"], data["follow_up"]), []).append(key)
    return [guidance.item(f"{', '.join(keys)} cannot be published: {why}", who, step, **({"follow_up": True} if follow_up else {}))
            for (why, step, who, follow_up), keys in grouped.items()]


def batch_is_due(record, chosen, proposed, waiting, idle):
    """Only a full batch, or whatever there is once nothing else goes on. A proposal is not made again for the same tasks."""
    offered = {one["task"]: one["run"] for state in proposed for one in state["tasks"]}
    size = chosen["batch_size"]
    fresh = [key for key in waiting if key not in offered]
    if not fresh or len([key for key in waiting if key in offered]) >= size:
        return False
    if offered and all(record.runs(key)[-1]["run"] in proposed[-1].get("left_out", {}) for key in fresh):
        return False
    return idle or len(waiting) >= size


def proposed_item(chosen, state):
    publish = f"kaz publish --batch {state['batch']}"
    names = ", ".join(one["task"] for one in state["tasks"])
    if chosen["publish"] == "auto" and not state["ask"]:
        return guidance.item(f"Batch {state['batch']} ({names}) is ready to be published.", "orchestrator", f"Run: {publish}")
    return guidance.item(f"The owner has not answered whether to publish {names}.", "owner",
                         f"If they agree, run: {publish} --owner-said TEXT. To see the question again, run: kaz batch")


def published_item(batch):
    """What is open about a pull request. All of it finishes work, so it is followed up while paused too."""
    state, memory = batch.state, batch.state["ci"]
    names, left, number = ", ".join(one["task"] for one in state["tasks"]), minutes_left(state), f"--batch {state['batch']}"
    look = f"Run: kaz ci {number}"

    def item(what, who, step, **more):
        return guidance.item(what, who, step, follow_up=True, **more)

    if memory["state"] == "green" and may_merge_alone(batch):
        return item(f"CI is green for {names}.", "orchestrator", f"Run: kaz merge {number}")
    if memory["state"] == "green":
        return item(f"CI is green for {names}, and the owner has not said whether to merge.", "owner",
                    f"If they agree, run: kaz merge {number} --owner-said TEXT")
    if memory.get("asked_owner"):
        return item(f"The pull request with {names} waits for the owner: {memory['asked_owner']}", "owner",
                    f"To see what to ask, run: kaz ci {number}")
    if left:
        return item(f"CI is checking {names}.", "orchestrator", f"Look again in {left} minutes. {look}", look_again_minutes=left)
    return item(f"The pull request with {names} is open.", "orchestrator", f"It is time to look at CI. {look}")


def keep_folder(settings, record, name):
    """The combined copy for the check before publishing. It is in use only while a command runs."""
    if not re.fullmatch(r"batch-[0-9a-f]{6}", name):
        return None
    with kaz.lock(settings, "_delivery"):
        return ""


# ---------------------------------------------------------------- command line

def add_nothing(parser):
    pass


def add_batch(parser):
    parser.add_argument("--batch", required=True, metavar="B")


def add_batch_and_words(parser):
    add_batch(parser)
    parser.add_argument("--owner-said", metavar="TEXT", help="the owner's yes, in their words")


def add_ci(parser):
    add_batch(parser)
    parser.add_argument("--rerun", action="store_true", help="the owner wants the failed jobs to run once more")


def add_eject(parser):
    add_batch(parser)
    parser.add_argument("--task", required=True, metavar="ID")
    parser.add_argument("--reason", required=True)


def add_rework(parser):
    parser.add_argument("--task", required=True, metavar="ID")
    parser.add_argument("--reason", help="what must change (default: why kaz batch left it out)")


def add_flaky(parser):
    parser.add_argument("--since", metavar="YYYY-MM-DD")


COMMANDS = {
    "batch": (add_nothing, batch_command),
    "publish": (add_batch_and_words, on_batch(publish)),
    "ci": (add_ci, on_batch(ci)),
    "eject": (add_eject, on_batch(eject)),
    "rework": (add_rework, rework),
    "merge": (add_batch_and_words, on_batch(merge)),
    "sync": (add_nothing, sync),
    "flaky": (add_flaky, flaky),
}
HELP = {
    "batch": "combine verified tasks and ask the owner", "publish": "push a batch and open its pull request",
    "ci": "what CI says about a batch and what to do", "eject": "take one task out of a batch",
    "rework": "send a verified task back to BUILD on the current target", "merge": "merge a batch's pull request",
    "sync": "read which pull requests were merged or closed", "flaky": "checks that failed and then passed",
}


def check_settings(settings):
    options(settings)
