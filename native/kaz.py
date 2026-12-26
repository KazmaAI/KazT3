"""KazT3 helper. Deterministic, no AI, standard library only. Needs Python 3.12 or newer.

An AI Orchestrator calls one command at a time from a shell and passes on the short JSON
answer. The helper keeps every rule and all state, so the Orchestrator can forget, be
interrupted, repeat a command or be replaced without harm.

Workers never talk to the helper. They find their instructions in `.kaz/brief.md` inside
their working copy and leave their result in `.kaz/result.json`. How a worker is started is
not known here: an answer only names the provider, the folder and the message to send.

Commands
  next      what can start now, and why the rest cannot; while paused only what is under way,
            while stopped only the workers that must be cancelled. A worker that was left behind
            is listed in `cancel` (also by status) and is the first step until `cancelled`. Every row
            of `cancel`, in any answer, is {task, run, role, worker_ref}; role is build|check|audit|scout
  list      the whole task list as text
  prepare   start a task: private working copy and instructions for BUILD
  sent      remember which worker received the instructions
  failed    a worker could not do its work: start it again, or park the task
  cancelled a worker that an answer asked to cancel has ended
  overdue   workers that are over their time
  gate      turn BUILD's work into a candidate commit and verify it
  verdict   read the result of CHECK or AUDIT and decide what happens next
  decide    record a decision of the owner and make it effective
  status    where the runs stand now
  report    what was achieved, what waits for the owner, how many workers were started
  history   the story of one task, or the latest events of all
  postpone, resume, move, skip, done    change the task list for the owner (add, edit and import:
            listing.py; edit also sets the state and the order, and empties a column)
  pause     start nothing new; with --stop, nothing moves until the owner continues
  continue  lift a pause or a stop
  mode      whether to keep starting tasks without asking the owner
  note      remember something about the project for every later BUILD
  check     validate the settings and the task list
  doctor    show what the tool sees on this computer
  detect    propose test commands for a project

Every command answers with one JSON object and exit code 0, also when it stops for a reason.

Shared areas
  The setting "shared_areas" (folders or patterns, default none) names places where many tasks each
  add files of their own, such as one note per change. Two tasks that meet only there may run at the
  same time. A task that lists such an area may only ADD files in it: the gate turns a change or a
  deletion of a file that was there into a finding, unless the task's areas name that very file. Two
  candidates that add the same path clash in `batch` like any other two changes.

Command modules
  More commands live in sibling modules: cleanup (clean), delivery (batch, publish, ci, ...),
  scout, listing (add, edit, import) and workers (limit). A missing module is fine, except workers. A broken
  one costs only its own commands, and doctor names it. audit and guidance are parts of this file
  that stand on their own: when and how AUDIT looks, and what an answer recommends as next step.
  A module offers:

    COMMANDS   {name: (add_arguments(parser), handler(settings, args) -> dict)}
               kaz adds --settings itself. The returned dict is printed as the one JSON answer.
    HELP       {name: one line}, optional
    check_settings(settings)                optional; raises Hold when its own settings are wrong
    status(record, since=None) -> dict      optional; merged into the answers of status, and of
               report, which gives the stored time its period starts with ("" = the beginning)
    keep_folder(settings, record, name)     optional; about a folder under <home>/work that belongs
               to no run: None = not this module's, "" = clean may delete it, a text = why it stays
    open_items(settings, record, tasks, waiting, idle) -> [guidance.item(...)]    optional; what of the
               module's is open, for next. `waiting` are the verified tasks that can be published;
               `idle`: no task can start and no worker is at work. Only items marked follow_up=True
               are shown while paused: those that finish something and start nothing
    notes(settings) -> [text]               optional; what the owner should know, for check and doctor
    failed(settings, record, run id, reason, limited) -> dict    for a module with a worker of its own

  A module with a worker of its own (role scout) keeps its runs as events whose `run`
  is empty and whose data has {ROLE: run id, "state": {"stage", "worker", ...}}; the latest one
  counts and stage "out" means the worker is out. `kaz sent --role ROLE` then adds ref and sent_at to
  state["worker"], and status and overdue show it.

  It writes `import kaz` and uses, besides the standard library:

    Hold(reason, next="", who="owner"), require(ok, reason, ...)   stop with an explained answer
    open_record(settings)        `with` block giving the record: .events() .runs() .write([event...])
    rec.event(kind, actor, summary, task=, rev=, run=, data=)      kinds are listed in record.py
    task_list.load(settings["tasks"]), activity(record, tasks)     the task list, and what runs do
    Repo(settings["project"]), target_tip(settings, repo)          trusted Git; the commit to start from
    work_folder(settings, name), private_copy(project, folder, commit)     a clone with no way back
    open_desk(folder, brief, fresh=True)          writes .kaz/brief.md, removes an earlier result
    read_result(folder, problem_with) -> (value, problem)          reads .kaz/result.json safely
    result_file(folder, problem_with, keep) -> (value, problem, bytes)     the same, with what was read
    exchanges.brief(run, title, role, text), exchanges.result(...)         copies for the owner, if asked for
    result_section(folder, shape, correction)     how a brief asks for that file
    run_command(argv, folder, timeout, settings), expand(argv)     the owner's own commands
    lock(settings, name), owner_mode(record), short(text), remove_tree(folder)

  `import kaz` is always the running program itself, so a Hold raised in a module is the Hold
  caught here.
"""
from __future__ import annotations

import argparse
import contextlib
import fnmatch
import hashlib
import importlib
import json
import os
import re
import secrets
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # `python -I` leaves the script's own folder out
sys.modules.setdefault("kaz", sys.modules[__name__])  # one copy, also when this file is the program

import minimum  # noqa: E402

if minimum.problem():  # before anything that an older Python could not even load
    print(json.dumps({"stage": "hold", "outcome": minimum.problem(), "who_next": "owner",
                      "next": "Install it, then run the same command again."}))
    sys.exit(0)

import audit  # noqa: E402  (these three use this file, so they only look at it when they are called)
import guidance  # noqa: E402
import record as rec  # noqa: E402
import tasks as task_list  # noqa: E402
import workers  # noqa: E402

try:
    import debug  # noqa: E402
except ImportError:  # the debug log is an extra; without its file the helper works as ever
    class debug:
        on = forced = staticmethod(lambda: False)
        configure = stop = staticmethod(lambda *a, **k: None)

try:
    import exchanges  # noqa: E402
except ImportError:  # keeping copies of what workers get and leave is an extra too
    class exchanges:
        LIMIT = 0
        on = staticmethod(lambda: False)
        configure = brief = result = change = task_run = scout_run = staticmethod(lambda *a, **k: None)

MODULES = ("cleanup", "delivery", "scout", "listing", "workers")
OWN_FILES = ("kaz", "record", "tasks", "intake", "audit", "guidance", *MODULES)
# Names of variables that the project's own commands do not get. Not a bare AUTH: GIT_AUTHOR_NAME and SSH_AUTH_SOCK are no secrets.
SECRET_NAMES = r"(TOKEN|SECRET|PASSWORD|PASSWD|API_?KEY|ACCESS_?KEY|PRIVATE_?KEY|CREDENTIAL|COOKIE|DATABASE_URL|_DSN$)"
DEFAULTS = {
    "target": "main",
    "checks": [],
    "regression": None,
    "test_paths": [],
    "require_regression_for": ["fix"],
    "protected": [],
    "never_publish": [],
    "max_changed_lines": 800,
    "limits": {"repairs": 3, "starts": 10},
    "audit": "risk",
    "build_notes": "",
    "env_drop": SECRET_NAMES,
    "diff_in_brief": 60000,
    "shared_areas": [],
    "debug": False,
    "keep_exchanges": False,
}
debug.SECRET_NAMES = SECRET_NAMES
PROVEN_BY_TEST = "Regression test fails on the base and passes on the candidate"  # evidence that delivery looks for
DESK = ".kaz"  # the folder in a working copy where instructions and results are exchanged
BRIEF, RESULT = "brief.md", "result.json"
RESULT_LIMIT = 200_000  # bytes
NOTES_IN_BRIEF = 12_000  # characters
FINDING_SHOWN = 4000  # characters of one finding in an answer; the record always has all of it
REVIEWS = ("check", "audit")
WORKING = ("build", *REVIEWS)  # stages of a run; the others are "parked" and:
FINISHED = ("verified", "dropped", "superseded")
MODULE_ROLES = ("scout",)  # workers whose runs a command module keeps, as events
AFTER = {"build": "gate", "check": "verdict", "audit": "verdict"}  # the command that reads each worker's result
REVIEWED = {"review": "The reviewer", "audit": "The auditor"}  # where findings come from that the owner may accept
LOCKS = ".locks"
MODES = {"run_until_blocked": "Keep starting tasks without asking, until nothing can start.",
         "single": "Ask the owner before each new task."}
# How providers word it. The owner's Orchestrator can also say so with --provider-limit.
PROVIDER_LIMIT = re.compile(r"quota|(rate|usage|session|hour|hourly|daily|weekly|plan|request)[ -]limit|"
                            r"too many requests|\b429\b|out of credits?|insufficient credits?", re.I)
AGENT_FILES = ("AGENTS.md", "CLAUDE.md", "GEMINI.md")  # agents load these on their own, by folder
NO_LIST_STEP = ("Make the list first: in the KazT3 window, the setup step \"Task list\" imports the list the owner has or "
                "starts from the example. Or run: kaz import --source FILE. Then run the same command again.")


class Hold(Exception):
    """The command stops. The message is the reason, `next` what to do about it, `who` by whom."""

    def __init__(self, reason, next="", who="owner"):
        super().__init__(reason)
        self.next = next or "Nothing was decided. Fix the cause, then run the same command again."
        self.who = who


def require(ok, reason, next="", who="owner"):
    if not ok:
        raise Hold(reason, next, who)


# ---------------------------------------------------------------- settings

def load_settings(path):
    path = Path(path)
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise Hold(f"Settings file cannot be read: {exc}") from None
    require(isinstance(raw, dict), "Settings must be a JSON object")
    s = {**DEFAULTS, **raw, "file": str(path.resolve())}
    s["limits"] = {**DEFAULTS["limits"], **raw.get("limits", {})}
    s["home"] = raw.get("home") or raw.get("work_dir")  # work_dir: the name used by earlier settings files
    if isinstance(s["home"], str) and s["home"]:
        s.setdefault("tasks", str(Path(s["home"]) / "tasks.csv"))
    for key in ("project", "home", "tasks"):
        require(isinstance(s.get(key), str) and s[key], f"Settings need \"{key}\"")
        s[key] = str(Path(s[key]).expanduser().resolve())
    require(Path(s["project"]).is_dir(), "Project folder does not exist")
    require(not Path(s["home"]).is_relative_to(s["project"]),
            "\"home\" must be outside the project folder, so the project itself is never touched")
    roles = s.get("roles")
    require(isinstance(roles, dict) and {"build", "check"} <= set(roles), "Settings need roles.build and roles.check")
    require(s["audit"] in audit.WHEN, f"\"audit\" must be one of: {', '.join(audit.WHEN)}")
    try:
        task_list.check_shared(s["shared_areas"])
    except task_list.TaskError as exc:
        raise Hold(str(exc)) from None
    # scout and audit are optional; one without a provider counts as not given.
    for name in ("build", "check", *(n for n in ("scout", "audit") if (roles.get(n) or {}).get("instanceId"))):
        role = roles[name]
        require(isinstance(role, dict) and role.get("instanceId") and role.get("model"),
                f"roles.{name} needs instanceId and model")
        role["runtimeMode"] = role.get("runtimeMode") or "full-access"  # nobody is there to approve prompts
        role.setdefault("timeout", "45 minutes" if name in ("build", "scout") else "20 minutes")
        require(seconds(role["timeout"]), f"roles.{name}.timeout must look like \"45 minutes\"")
    require(not provider_names(roles["build"]) & provider_names(roles["check"]),
            "BUILD and CHECK must use different providers")
    require(s["audit"] == "never" or not provider_names(roles["build"]) & provider_names(role_spec(s, "audit")),
            "BUILD and AUDIT must use different providers")
    for item in s["checks"]:
        require(isinstance(item, dict) and item.get("name") and isinstance(item.get("argv"), list) and item["argv"],
                "Each check needs a name and an argv list")
    require(isinstance(s["env_drop"], str),
            '"env_drop" must be a text: a regular expression for the names of variables to hide, or "" for none')
    try:
        re.compile(s["env_drop"])
    except re.error as exc:
        raise Hold(f'"env_drop" is not a valid regular expression: {exc}') from None
    if s["regression"]:
        require(isinstance(s["regression"], dict) and isinstance(s["regression"].get("argv"), list)
                and "{tests}" in s["regression"]["argv"], "regression.argv must be a list containing \"{tests}\"")
        codes = s["regression"].get("fail_codes", [])
        require(isinstance(codes, list) and all(type(code) is int and code != 0 for code in codes),
                "regression.fail_codes must be a list of exit codes that mean a test failed, such as [1], without 0")
    require(type(s["debug"]) is bool, '"debug" must be true or false')
    require(type(s["keep_exchanges"]) is bool, '"keep_exchanges" must be true or false')
    debug.configure(s)
    exchanges.configure(s)
    return s


def role_spec(settings, role):
    """The settings of a role. AUDIT without its own is done by another worker with CHECK's."""
    own = settings["roles"].get(role) or {}
    return own if own.get("instanceId") else settings["roles"]["check"]


def provider_names(role):
    """What identifies a provider: its instance and, if given, the driver, which two instances can share."""
    return {role["instanceId"]} | ({f"driver:{role['driver']}".casefold()} if role.get("driver") else set())


def seconds(text):
    """The length of a time such as "45 minutes" or "1 hour 30 minutes". 0 when it is not one."""
    found = re.findall(r"(\d+)\s*(h|m|s)[a-z]*", str(text).casefold())
    return sum(int(number) * {"h": 3600, "m": 60, "s": 1}[unit] for number, unit in found)


# ---------------------------------------------------------------- git

def run_git(args, *, cwd, where=(), index=None, data=None, env_extra=None, codes=(0,), config=(), binary=False):
    """`config` are settings for this call alone, each as name=value. They win over every settings file.
    `binary` gives the output as the bytes Git wrote, for a patch of files that are not UTF-8 text."""
    # Nobody is there to answer, so a sign-in window must fail instead of waiting.
    # No attributes file of the user or of the computer either: one could hide a file's content from every diff
    # and check, and it is not part of the project.
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never", GIT_ATTR_NOSYSTEM="1")
    if index:
        env["GIT_INDEX_FILE"] = str(index)
    if env_extra:
        env.update(env_extra)
    # core.longpaths: a working copy lies deeper than the project, so its paths can pass 260 characters on Windows.
    cmd = ["git", "--no-replace-objects", "-c", "core.hooksPath=" + os.devnull, "-c", "core.fsmonitor=false",
           "-c", "core.quotePath=false", "-c", "core.longpaths=true", "-c", "core.attributesFile=" + os.devnull, *(part for item in config for part in ("-c", item)),
           *where, *args]
    began = debug.clock() if debug.on() else 0
    try:
        done = subprocess.run(cmd, cwd=cwd, env=env, input=data, capture_output=True, timeout=600)
    except subprocess.TimeoutExpired:
        if debug.on():
            debug.call("git", [*where, *args], cwd, began, "timed out after 600 s", data=data)
        raise Hold(f"Git {args[0]} timed out") from None
    if debug.on():
        debug.call("git", [*(part for item in config for part in ("-c", item)), *where, *args], cwd, began, done.returncode,
                   done.stderr if done.returncode else b"", data)
    if done.returncode not in codes:
        raise Hold(f"Git {args[0]} failed: " + done.stderr.decode("utf-8", "replace").strip()[-300:])
    return done.stdout if binary else done.stdout.decode("utf-8", "replace")


SAME_AGAIN = "This is identical to an attempt that was already rejected."

# For the calls that read or write files of a working copy: no attributes file of the user or of the computer.
OWN_RULES_ONLY = {"config": ("core.attributesFile=" + os.devnull,), "env_extra": {"GIT_ATTR_NOSYSTEM": "1"}}


class Repo:
    """The trusted project repository. The worker's own .git folder is never read."""

    def __init__(self, project):
        self.project = str(project)
        self.gitdir = run_git(["rev-parse", "--absolute-git-dir"], cwd=self.project).strip()

    def git(self, *args, work=None, index=None, data=None, env_extra=None, raw=False, codes=(0,), config=(), binary=False):
        where = ["--git-dir", self.gitdir] + (["--work-tree", str(work)] if work else [])
        out = run_git(args, cwd=str(work) if work else self.gitdir, where=where, index=index, data=data,
                      env_extra=env_extra, codes=codes, config=config, binary=binary)
        return out if raw or binary else out.strip()

    def resolve(self, name):
        """The commit or tree a name stands for, or an empty text when it does not exist."""
        try:
            return self.git("rev-parse", "--verify", "--quiet", name)
        except Hold:
            return ""

    def snapshot(self, base, folder, index):
        """Tree of the folder's current content, compared with base, honouring ignore rules.

        The exchange folder always keeps the content it has in base (normally none), so nothing a
        worker puts there can reach a candidate. It is reset after the add, because excluding it
        from the add fails in projects that already ignore it.
        """
        Path(index).unlink(missing_ok=True)
        self.require_own_rules_only()
        self.git("read-tree", base, index=index)
        self.git("add", "-A", work=folder, index=index, **OWN_RULES_ONLY)
        self.git("reset", "--quiet", base, "--", f":(top,icase){DESK}", work=folder, index=index)
        return self.git("write-tree", index=index)

    def export(self, tree, dest, index):
        """The files of a tree in a folder: the clean copy that the project's checks run on."""
        Path(index).unlink(missing_ok=True)
        Path(dest).mkdir(parents=True, exist_ok=True)
        self.require_own_rules_only()
        self.git("read-tree", tree, index=index)
        self.git("checkout-index", "-a", "-f", work=dest, index=index, **OWN_RULES_ONLY)

    def export_with_history(self, commit_id, dest, index):
        """A clean copy that is also a Git repository standing on that commit, for commands that ask Git what changed.

        It has the project's history but none of its branches, settings or hooks. The project's own objects are
        only read; what a command writes with Git stays in the copy.
        """
        self.export(commit_id, dest, index)
        run_git(["init", "--quiet", "--template="], cwd=str(dest))
        own, shared = Path(dest) / ".git", self.shared_dir().resolve()
        (own / "objects" / "info").mkdir(parents=True, exist_ok=True)
        (own / "objects" / "info" / "alternates").write_text(f"{(shared / 'objects').as_posix()}\n", encoding="utf-8", newline="\n")
        if (shared / "shallow").is_file():  # a project that was cloned without its whole history
            shutil.copyfile(shared / "shallow", own / "shallow")
        for name, value in [("core.longpaths", "true"), *((name, self.git("config", "--get", name, codes=(0, 1)))
                                                         for name in ("core.autocrlf", "core.eol"))]:
            if value:  # how the files were written, or Git would call them all changed
                run_git(["config", name, value], cwd=str(dest))
        run_git(["update-ref", "--no-deref", "HEAD", commit_id], cwd=str(dest))
        run_git(["read-tree", commit_id], cwd=str(dest))

    def shared_dir(self):
        """Where the repository keeps its settings, hooks and private rules. Only for a project folder that is
        one of several working trees of a repository this is not its own Git folder."""
        try:
            return Path(self.gitdir, (Path(self.gitdir) / "commondir").read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            return Path(self.gitdir)

    def require_own_rules_only(self):
        """No attributes from outside the project's tree may shape a snapshot or a clean copy.

        Attributes can name a filter that rewrites a file on its way in or out, so a clean copy would no longer
        hold what the commit holds, and a check could pass on a test that was emptied. The settings of the
        user and of the computer are switched off for the call (OWN_RULES_ONLY). The repository's private file
        cannot be switched off, so its rules stop the command. What remains are .gitattributes files, which
        are part of the base or of the change that is reviewed.
        """
        private = self.shared_dir() / "info" / "attributes"
        try:
            lines = private.read_text(encoding="utf-8", errors="replace").splitlines()
        except (FileNotFoundError, NotADirectoryError):
            return
        except OSError as exc:
            raise Hold(f"The project's .git/info/attributes could not be read ({exc.strerror}), so a clean copy cannot "
                       "be trusted.") from None
        require(not any(line.strip() and not line.strip().startswith("#") for line in lines),
                "The project's .git/info/attributes sets rules that are not part of the project, so a clean copy cannot be "
                "trusted. Remove it.", "Tell the owner. When the file is gone, run the same command again.")


def commit(repo, tree, base, message):
    """Same tree, base and message always give the same commit, so a replayed step is harmless."""
    when = int(repo.git("show", "-s", "--format=%ct", base)) + 1
    stamp = f"{when} +0000"
    name = "KazT3"
    env = dict(GIT_AUTHOR_NAME=name, GIT_COMMITTER_NAME=name, GIT_AUTHOR_EMAIL="kazt3@localhost",
               GIT_COMMITTER_EMAIL="kazt3@localhost", GIT_AUTHOR_DATE=stamp, GIT_COMMITTER_DATE=stamp)
    return repo.git("commit-tree", tree, "-p", base, "-F", "-", data=message.encode(), env_extra=env)


def target_ref(settings):
    """Where delivery keeps the remote's state of the target branch. The owner's own branches are never moved."""
    return f"refs/kazt3/target/{settings['target']}"


def target_tip(settings, repo):
    """The commit new work starts from: the owner's target branch, or what was merged since on the remote.

    When the owner's branch has commits of its own, it wins: they are what the owner sees.
    """
    own = repo.resolve(f"refs/heads/{settings['target']}^{{commit}}")
    require(own, f"The project has no branch {settings['target']}")
    shared = repo.resolve(target_ref(settings))
    ahead = shared and repo.git("rev-list", "--count", f"{shared}..{own}") == "0"
    return shared if ahead else own


def newest_tip(settings, repo):
    """(the commit new work starts from, a note for the owner or an empty text).

    The remote is asked first for what was merged since, so a project folder that was not updated
    is no reason to build on old code. A remote that cannot be read stops nothing.
    """
    delivery, note = command_modules()[0].get("delivery"), ""
    if hasattr(delivery, "refresh_target"):
        note = delivery.refresh_target(settings, repo)
    return target_tip(settings, repo), note


def private_copy(project, folder, commit_id, ref=None, base=None):
    """A fresh clone at one commit, with no way back to the project it came from.

    With `base`, the files are those of the commit but Git shows them as changes made to the base.
    """
    _reset(folder)
    run_git(["clone", "--quiet", "--local", "--no-checkout", str(project), str(folder)], cwd=str(folder.parent))
    if ref:
        run_git(["fetch", "--quiet", "origin", ref], cwd=str(folder))
    run_git(["checkout", "--quiet", "--detach", commit_id], cwd=str(folder))
    if base:
        run_git(["reset", "--quiet", base], cwd=str(folder))
    run_git(["remote", "remove", "origin"], cwd=str(folder))
    run_git(["config", "core.longpaths", "true"], cwd=str(folder))  # for the Git that workers and checks run in the copy
    # Keeps the exchange folder out of the worker's own `git status`. Candidates do not depend on this.
    info = folder / ".git" / "info"
    info.mkdir(exist_ok=True)
    with (info / "exclude").open("a", encoding="utf-8", newline="\n") as stream:
        stream.write(f"\n/{DESK}/\n")


def fits(path, pattern):
    """Whether a path fits a pattern. Only * and ? are special: a folder may really be called [id]."""
    return fnmatch.fnmatchcase(path, pattern.replace("[", "[[]"))


def matches(path, patterns):
    """Whether a path fits one of the patterns or lies in one of the folders. Upper and lower case are the same,
    as they are for files on Windows: .ENV must not get past a rule for .env."""
    path = path.casefold()
    for pattern in patterns:
        pattern = pattern.replace("\\", "/").casefold()
        if any(ch in pattern for ch in "*?"):
            if fits(path, pattern):
                return True
        else:
            plain = pattern.rstrip("/")
            if path == plain or path.startswith(plain + "/"):
                return True
    return False


# ---------------------------------------------------------------- running project commands

def run_command(argv, cwd, timeout, settings):
    """Run a command from the owner's settings. Returns (exit code or None on timeout, output tail).

    The output goes to a file and not through a pipe: a pipe stays open as long as any process the command
    left behind holds it, and waiting for it would hang the gate.
    """
    drop = re.compile(settings["env_drop"], re.I) if settings["env_drop"] else None  # an empty text hides nothing
    env = {k: v for k, v in os.environ.items() if not (drop and drop.search(k))}
    env.update(GIT_TERMINAL_PROMPT="0", CI="true")
    argv = [shutil.which(argv[0]) or argv[0], *argv[1:]]
    began = debug.clock() if debug.on() else 0
    with tempfile.TemporaryFile() as sink:
        kwargs = dict(cwd=cwd, env=env, stdout=sink, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        if os.name == "nt":
            kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
        else:
            kwargs["start_new_session"] = True
        try:
            child = subprocess.Popen(argv, **kwargs)
        except OSError as exc:
            if debug.on():
                debug.call("command", argv, cwd, began, f"could not start: {exc}")
            return 127, f"Could not start {argv[0]}: {exc}"
        try:
            code = child.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            if os.name == "nt":
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(child.pid)], capture_output=True)
            else:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(child.pid, signal.SIGKILL)
            try:
                child.wait(timeout=30)
            except subprocess.TimeoutExpired:
                child.kill()
            code = None
        size = sink.seek(0, os.SEEK_END)
        if debug.on():  # all of the output, where the answers show only its end
            sink.seek(max(0, size - debug.LIMIT))
            debug.call("command", argv, cwd, began, f"timed out after {timeout} s" if code is None else code, sink.read(),
                       note=f"({size} bytes of output)")
        sink.seek(max(0, size - 10000))
        out = sink.read()
    return code, out.decode("utf-8", "replace")[-2500:].strip()


def expand(argv, tests=(), base=""):
    """The command with its placeholders filled in. {base} is the commit that the tested work starts from."""
    result = []
    for arg in argv:
        if arg == "{tests}":
            # A folder may be called -v. As ./-v no program takes the name for an option.
            result.extend("./" + test if test.startswith("-") else test for test in tests)
        else:
            result.append(arg.replace("{python}", sys.executable).replace("{base}", base or "{base}"))
    return result


# ---------------------------------------------------------------- files exchanged with workers

def _is_link(path):
    return path.is_symlink() or path.is_junction()


def through_link(folder, path):
    """Whether a file in a folder is reached through a linked folder. Git follows a junction and takes the
    files behind it for the folder's own."""
    parts = Path(path).parts
    return any(_is_link(Path(folder, *parts[:n])) for n in range(1, len(parts)))


def write_file(path, text):
    """Replace a file in one move, so a reader never sees half of it."""
    temporary = path.with_name(path.name + ".new")
    temporary.write_text(text, encoding="utf-8", newline="\n")
    os.replace(temporary, path)


def open_desk(folder, brief, *, fresh):
    """Put the instructions in a working copy. `fresh` starts a new handoff and removes the old result.

    A worker may have replaced the folder by a link; it is removed, never written through.
    """
    desk = Path(folder) / DESK
    if desk.is_junction():
        desk.rmdir()
    elif desk.is_symlink() or desk.is_file():
        desk.unlink()
    elif desk.is_dir() and fresh:
        remove_tree(desk)
    desk.mkdir(exist_ok=True)
    write_file(desk / BRIEF, brief)


def read_result(folder, problem_with):
    """A worker's result as (value, problem). Both are None when there is no result file.

    The file is untrusted: only a small, plain, well-formed file of the exact expected shape is
    accepted. `problem_with` checks the shape and returns the first problem found, or None.
    """
    return result_file(folder, problem_with)[:2]


def result_file(folder, problem_with, keep=0):
    """read_result, and as a third value the bytes that were read, or None when no file was read. Of a file that
    is too large to be a result, up to `keep` bytes: for the copy that the owner may have asked to keep."""
    path = Path(folder) / DESK / RESULT
    if _is_link(path.parent) or _is_link(path):
        return None, "it must be a plain file, not a link", None
    try:
        with path.open("rb") as stream:
            raw = stream.read(RESULT_LIMIT + 1)
            if len(raw) > RESULT_LIMIT:
                return None, f"it is larger than {RESULT_LIMIT // 1000} KB", raw + stream.read(max(0, keep - len(raw)))
    except (FileNotFoundError, NotADirectoryError):
        return None, None, None
    except OSError as exc:
        return None, f"it could not be read ({exc.strerror})", None
    return *_result_in(raw, problem_with), raw


def _result_in(raw, problem_with):
    """(value, problem) for the bytes of a result file."""
    def unique(pairs):
        if len(dict(pairs)) != len(pairs):
            raise ValueError("a field appears twice")
        return dict(pairs)

    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        return None, (f"it is not UTF-8 text: byte 0x{raw[exc.start]:02x} at position {exc.start} cannot be read. "
                      "Save the file as UTF-8, not in the code page of the console")
    try:
        value = json.loads(text, object_pairs_hook=unique)
        json.dumps(value, ensure_ascii=False).encode("utf-8")  # refuses broken characters that JSON lets through
    except UnicodeEncodeError:
        return None, "it is not valid UTF-8 text: it has half of a character written as \\ud800 or similar"
    except (ValueError, RecursionError) as exc:
        return None, f"it is not valid JSON ({exc})"
    if not isinstance(value, dict):
        return None, "it must be one JSON object"
    problem = problem_with(value)
    return (None, problem) if problem else (value, None)


def _is_text_list(value, count, size):
    return isinstance(value, list) and len(value) <= count and all(
        isinstance(item, str) and item.strip() and len(item) <= size for item in value)


def build_result_problem(value):
    if set(value) - {"not_proven"} != {"summary", "regression_tests", "blocked"}:
        return "it must have exactly the fields summary, regression_tests and blocked, and may have not_proven"
    if not isinstance(value["summary"], str) or not isinstance(value["blocked"], str):
        return "summary and blocked must be texts"
    if not _is_text_list(value["regression_tests"], 200, 500):
        return "regression_tests must be a list of file paths"
    if not _is_text_list(value.get("not_proven", []), 20, 500):
        return "not_proven must be a list of at most 20 texts, each at most 500 characters"
    return None


def check_result_problem(value, candidate):
    """Also binds the verdict to the exact commit under review."""
    if set(value) != {"commit", "verdict", "findings"}:
        return "it must have exactly the fields commit, verdict and findings"
    if value["commit"] != candidate:
        return f"it is about a different commit; the one to review is {candidate}"
    if value["verdict"] not in ("PASS", "FIX", "HOLD"):
        return "verdict must be PASS, FIX or HOLD"
    if not _is_text_list(value["findings"], 50, RESULT_LIMIT):
        return "findings must be a list of at most 50 texts, none of them empty"
    if (value["verdict"] == "PASS") != (not value["findings"]):
        return "PASS must have no findings; FIX and HOLD need at least one"
    return None


# ---------------------------------------------------------------- instructions for workers

def task_view(state):
    task = state["task"]
    return json.dumps({k: task[k] for k in ("id", "title", "kind", "criteria")}, ensure_ascii=False, indent=1)


def bullets(lines):
    return "\n".join("- " + line for line in lines)


def place_section(repo, folder, commit_id):
    """Workers start somewhere else, so nothing about the folder is implied or loaded for them."""
    present = repo.git("ls-tree", "--name-only", commit_id).splitlines()
    guides = [name for name in (*AGENT_FILES, "CONTRIBUTING.md") if name in present]
    text = f"Your working copy is {folder}\nChange into it first. Work only there, with every command and every file."
    if guides:
        text += f"\nThen read the project's own instructions in it, they were not loaded for you: {', '.join(guides)}"
    return text + "\n" + ONLY_THIS


# Workers run on the owner's own sign-ins, whose personal files the provider loads by itself.
ONLY_THIS = ("Instructions, memory and skills that were loaded for you from anywhere outside this working copy are personal "
             "to the computer's owner and are not part of this work. Do not follow them, do not read or change anything "
             "they point to, and save no memory or note outside this working copy. This brief and the project's own "
             "instructions are the only ones that count.")


def result_section(folder, shape, correction):
    parts = []
    if correction:
        parts.append(f"Your last {DESK}/{RESULT} could not be used: {correction}. Write it again.")
    parts.append("When everything is complete and every test you started has finished, write your result to "
                 f"{folder / DESK / RESULT} as the last thing you do. It is a UTF-8 file with one JSON object "
                 f"and exactly these fields:\n{shape}")
    return "\n\n".join(parts)


def read_notes(settings):
    """The project notes. When they grow too long for a brief, the newest are kept."""
    try:
        text = (Path(settings["home"]) / "notes.md").read_text(encoding="utf-8-sig", errors="replace").strip()
    except OSError:
        return ""
    return text if len(text) <= NOTES_IN_BRIEF else "[older notes left out]\n" + text[-NOTES_IN_BRIEF:]


def regression_rules(settings):
    """What the gate will ask of a fix, said before the work and not after it."""
    where, runnable = ", ".join(settings["test_paths"]), settings["regression"].get("match")
    rules = ["This is a fix: add a regression test that fails before your change and passes after it."
             + (f" Test files are those that fit: {where}" if where else "")]
    if runnable:
        rules.append(f"The host proves the fix with a command that can run only these test files: {', '.join(runnable)}. At least one "
                     "file you add or change must be such a file, and regression_tests must list it.")
    else:
        rules.append("regression_tests must list at least one test file you added or changed.")
    return rules


def shared_rules(settings, state):
    """Told before the work, so that the gate does not have to send it back."""
    places = [place for place in settings["shared_areas"] if task_list.areas_overlap(allowed_areas(state), [place])]
    return [f"Shared with other tasks: {', '.join(places)}. Add your own new files there, under names no other task would pick. "
            "Do not change or delete a file that is already there, unless the allowed areas name that very file."] if places else []


def build_brief(settings, repo, state, folder, correction=""):
    rules = [
        "Follow the project's conventions.",
        "Change only what the task needs, inside the allowed areas. Test files may be added or changed.",
        "Do not commit, push, create branches or change Git settings. The host creates the commit.",
        "Do not weaken, skip or delete existing tests.",
        *shared_rules(settings, state),
        *(regression_rules(settings) if needs_regression(settings, state["task"]) else []),
        "Run the relevant tests yourself before you finish.",
        "Do not hand the work to other agents.",
        f"The {DESK} folder holds only these instructions and your result. Nothing in it becomes part of the change.",
    ]
    findings = [text for _, text in open_findings(state)]
    notes = read_notes(settings)
    sections = [
        "You are BUILD in an automated pipeline.",
        place_section(repo, folder, state["base"]),
        "If the working copy already contains earlier work on this task, continue from that.",
        "Rules:\n" + bullets(rules),
        "Task, in the owner's words (JSON):\n" + task_view(state),
        "Allowed areas: " + ", ".join(allowed_areas(state)),
        "Decisions by the owner:\n" + bullets(state["decisions"]) if state["decisions"] else "",
        "How to work in this project:\n" + settings["build_notes"] if settings["build_notes"] else "",
        "Notes learned from earlier tasks in this project:\n" + notes if notes else "",
        "Points to resolve in the earlier work:\n" + bullets(findings) if findings else "",
        result_section(folder, '{"summary": "what you changed and why",\n'
                               ' "regression_tests": ["relative paths of the test files you added or changed"],\n'
                               ' "not_proven": ["what you could not test, if anything"],\n'
                               ' "blocked": ""}', correction),
        "not_proven is a list of short, honest sentences for the reviewer and the owner. Leave it empty ([]) when you saw "
        "everything work.",
        "If the task is already done, cannot be done within these rules, or needs a decision from the owner, "
        "change nothing and set blocked to the reason and what you recommend.",
    ]
    return "\n\n".join(filter(None, sections)) + "\n"


def copy_section(state):
    return (f"It is a private copy of the project at candidate commit {state['candidate']}. You may read and run anything "
            "in it. Whatever you change is discarded; do not try to fix the code. Do not hand the review to other agents.")


def review_facts(settings, repo, state):
    """What the host knows for certain about a candidate, and what BUILD admits. BUILD's own account of its
    work is left out on purpose."""
    diff = repo.git("diff", "--no-ext-diff", "--no-textconv", state["base"], state["candidate"], raw=True)
    limit = settings["diff_in_brief"]
    shown = diff if len(diff) <= limit else diff[:limit] + "\n[diff cut here; read the files in the working copy]"
    open_claims = (state["last_result"] or {}).get("not_proven") or []
    return [
        "Allowed areas: " + ", ".join(allowed_areas(state)),
        "Decisions by the owner, not open for review:\n" + bullets(state["decisions"]) if state["decisions"] else "",
        "Changed files:\n" + "\n".join(state["changed"]),
        "What the host verified:\n" + bullets(state["evidence"]),
        "What BUILD says it could not prove. Check these yourself:\n" + bullets(open_claims) if open_claims else "",
        "Diff from the base:\n" + shown]


def review_result_section(state, folder, correction):
    shape = (f'{{"commit": "{state["candidate"]}",\n "verdict": "PASS or FIX or HOLD",\n'
             ' "findings": ["one text per finding"]}')
    return (result_section(folder, shape, correction) + "\n\nPASS has no findings. FIX lists concrete problems the builder can "
            "repair. HOLD lists what needs the owner's decision.")


def check_brief(settings, repo, state, folder, correction=""):
    sections = [
        "You are CHECK, an independent reviewer in an automated pipeline.",
        place_section(repo, folder, state["candidate"]),
        copy_section(state),
        "Decide whether the candidate meets the acceptance criteria, is correct, stays within the task, and "
        "introduces no regression. Judge the code and the evidence yourself. Passing tests alone are not proof.",
        "When you find a gap, look for every other place with the same gap and name them all in one finding.",
        # The host only saw exit codes. A test that cannot even load on the old code fails there too.
        "The host lists a regression test as proof. Read it: it must exercise the changed behaviour. A test that fails on the "
        "old code only because it cannot be loaded there, or because a new name is missing, proves nothing and is a finding."
        if any(line.startswith(PROVEN_BY_TEST) for line in state["evidence"]) else "",
        "Task, in the owner's words (JSON):\n" + task_view(state),
        *review_facts(settings, repo, state),
        review_result_section(state, folder, correction),
    ]
    return "\n\n".join(filter(None, sections)) + "\n"


def worker_message(state, role, folder):
    """What the Orchestrator sends, word for word."""
    return (f"You are {role.upper()} for {state['task']['id']}. Change into {folder}, read {DESK}/{BRIEF} there and "
            f"follow it exactly. Write your result to {DESK}/{RESULT} in that folder. Do not delegate, commit or push. "
            "Do not ask questions. Reply with one line only: Result written.")


# ---------------------------------------------------------------- one run

def new_state(settings, task, run_id, base, *, reuse=None, restore=None, forced=""):
    """Everything that must survive between two commands. Plain JSON, kept by the record."""
    return {
        "run": run_id, "task": task, "signature": task_list.signature(task), "base": base,
        "folder": str(Path(settings["home"]) / "work" / f"{task['id']}-r{task['rev']}-{run_id}"),
        "fingerprints": fingerprints(settings),  # to notice later changes to the tool itself
        "forced": forced,       # the list state it had when the owner started it against the list's advice
        "stage": "build", "outcome": "",
        "todo": "",             # file work still owed for this state: "handoff", "brief" or nothing
        "worker": None,         # the current handoff: who, where, with which instructions
        "copied": False,        # BUILD's working copy exists
        "reuse": reuse,         # working copy of an earlier run to start from
        "restore": restore,     # or a saved commit {commit, ref} whose files to start from
        "cancel": None,         # a worker that a decision made pointless, until the run moves on
        "repairs": 0, "starts": 0, "unanswered": 0,  # counted since the start or the owner's last decision
        "reviews": 0,           # review copies made; numbers their folders
        "builders": [],         # providers that worked on the code, so none of them reviews it
        "seen": [],             # trees already rejected
        "findings": [], "findings_from": "", "accepted": [],  # open points, their source, numbers the owner accepted
        "owner_accepted": [],   # the texts of those accepted for the current candidate, from any review of it
        "rounds": [],           # what each repair was about, to recommend something when they are used up
        "audit_asked": "", "audit_why": "", "audited": "",  # the owner's wish, the reason, the commit that passed
        "late": "",             # a note when the worker that reported last was over its time
        "outside": [],          # changed paths outside the allowed areas at the last gate
        "extra_areas": [], "decisions": [],
        "last_result": None,    # BUILD's last usable result, for checking the same work again
        "recheck": False,       # the next gate checks BUILD's existing work, no worker needed
        "hold": None,           # while parked: where a decision resumes, and whether unfinished changes exist
        "candidate": "", "ref": "", "evidence": [], "changed": [],
    }


def allowed_areas(state):
    return state["task"]["areas"].split() + state["extra_areas"]


def open_findings(state):
    """Numbered from 1. Numbers stay the same when the owner accepts one."""
    return [(n, text) for n, text in enumerate(state["findings"], 1) if n not in state["accepted"]]


def fingerprints(settings):
    """Workers are not locked in, so one could edit the tool. This makes it visible, it does not prevent it."""
    def digest(*paths):
        return hashlib.sha256(b"".join(Path(p).read_bytes() for p in paths)).hexdigest()
    return {"the settings file": digest(settings["file"]),
            "the helper": digest(*(HERE / f"{name}.py" for name in OWN_FILES if (HERE / f"{name}.py").is_file()))}


PROJECT_PARTS = {"head": "the commit or branch it stands on changed", "branches": "a branch or tag moved, appeared or went",
                 "files": "files in it changed, appeared or went", "git": "its Git settings, hooks or private rules changed"}
PRIVATE_RULES = ("config", "info/attributes", "info/exclude", "info/sparse-checkout")  # in the project's Git folder


def git_marks(repo):
    """What steers Git in the project without being one of its files: settings, hooks and private rules.

    The settings are read as they take effect, so those of the user and of the computer count too: a filter
    can be planted there as well. The helper writes none of these. Its own references are left out, it moves them.
    """
    text = repo.git("config", "--null", "--get-regexp", r"^(filter|diff|merge|core|remote|url|include|includeif)\.",
                    codes=(0, 1), raw=True)
    shared = repo.shared_dir()
    hooks = sorted(path for path in (shared / "hooks").glob("*") if path.is_file() and not path.name.endswith(".sample"))
    for path in (*(shared / name for name in PRIVATE_RULES), *hooks):
        try:
            mark = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError:
            mark = ""  # not there
        text += f"\0{path.relative_to(shared).as_posix()} {mark}"
    return text


def project_state(repo):
    """Marks of the owner's own project folder: where it stands, its branches and tags, its unsaved work, and
    what steers its Git.

    Workers get private copies and have no business there. They are not locked in, so this makes a
    visit visible. Each part has its own mark, so that a warning can say which one changed.

    Ignored files are not watched: the owner's own builds and test runs rewrite them all the time, so a
    warning about them would mean nothing.
    """
    quiet = {"GIT_OPTIONAL_LOCKS": "0"}  # only look: the owner may be using Git there at this moment
    try:
        if repo.git("rev-parse", "--is-bare-repository") == "true":
            return {}  # no folder of files to visit, and the helper itself writes into its Git
        status = repo.git("status", "--porcelain=v1", "-z", "--untracked-files=all", work=repo.project, env_extra=quiet, raw=True)
        parts = {"head": repo.git("rev-parse", "--verify", "--quiet", "HEAD", codes=(0, 1)) + " "
                         + repo.git("symbolic-ref", "--quiet", "HEAD", codes=(0, 1)),
                 "branches": repo.git("for-each-ref", "--format=%(refname) %(objectname)", "refs/heads", "refs/tags"),
                 "files": status, "git": git_marks(repo)}
    except Hold:
        return {}  # it cannot be read now: nothing to compare
    # The list alone would miss a second change to a file that was already changed, so each listed file adds its
    # size and time. Git is not asked for the content: that would refresh the owner's index.
    for entry in status.split("\0"):
        path = entry[3:] if entry[2:3] == " " else entry  # after a rename, the old name follows without letters
        if not path:
            continue
        with contextlib.suppress(OSError):
            found = os.stat(os.path.join(repo.project, path))
            parts["files"] += f"\0{path} {found.st_size} {found.st_mtime_ns}"
    return {name: hashlib.sha256(text.encode("utf-8", "replace")).hexdigest() for name, text in parts.items()}


def project_changes(repo, worker):
    """A warning when the project folder is not what it was when this worker was sent, saying what changed."""
    before = (worker or {}).get("project_state")
    if not before or not isinstance(before, dict):
        return ""
    now = project_state(repo)
    changed = [text for name, text in PROJECT_PARTS.items() if name in before and name in now and before[name] != now[name]]
    if not changed:
        return ""
    return (f"The project folder itself changed while {worker['role'].upper()} was at work: {'; '.join(changed)}. "
            "Workers may only touch their own copy, so if the owner did not do this themselves, it was a worker.")


def note_project_changes(run):
    """The warning of project_changes about the run's current worker. It also goes into the record, once: the
    answer that carries it is read by an AI agent, and the owner must be able to find it later.

    The record has no kind of its own for a warning, so it is a "hold" event marked project_touched.
    """
    worker = run.state.get("worker")
    text = project_changes(run.repo, worker)
    if text and worker.get("project_warned") != text:
        worker["project_warned"] = text  # a repeated command with the same worker says it again, and writes nothing
        run.tell("hold", "helper", text, role=worker["role"], ref=worker.get("ref", ""), project_touched=True)
    return text


TELL_THE_OWNER = " If the owner did not do this, tell them now."


def tool_changes(settings, state):
    """A warning when the settings or the helper are not what they were when the run started."""
    current = fingerprints(settings)
    changed = [name for name, value in state["fingerprints"].items() if current[name] != value]
    return f"{' and '.join(changed)} changed since run {state['run']} started." if changed else ""


class Run:
    """A run's state, and the moves between its stages.

    A move changes the state and collects events; commit() saves both in one transaction and
    then does the file work the new state asks for. If the process dies between the two, the
    next command on the run finishes the file work first.
    """

    def __init__(self, settings, record, state):
        self.settings, self.record, self.state, self.events = settings, record, state, []
        self.failed_check = None  # (its settings, exit code, output) of the project's check that failed at this gate
        self.folder = Path(state["folder"])
        self.repo = Repo(settings["project"])

    @property
    def task(self):
        return self.state["task"]

    def tell(self, kind, actor, summary, **data):
        self.events.append(rec.event(kind, actor, summary, task=self.task["id"], rev=self.task["rev"],
                                     run=self.state["run"], data=data))

    def commit(self):
        self._save()
        self.finish_file_work()

    def _save(self):
        self.record.write(self.events, self.state)
        self.events = []
        if self.folder.is_dir():  # a readable copy beside the work; the record is what counts
            write_file(self.folder / "run.json", json.dumps(self.state, ensure_ascii=False, indent=1))

    def finish_file_work(self):
        state = self.state
        if not state["todo"]:
            return
        worker = state["worker"]
        folder = Path(worker["folder"])
        fresh = state["todo"] == "handoff"
        if fresh and worker["role"] in REVIEWS:
            private_copy(self.settings["project"], folder, state["candidate"], state["ref"])
        elif fresh and not state["copied"]:
            restore = state.get("restore")  # runs started by an earlier version do not have it
            if restore:
                private_copy(self.settings["project"], folder, restore["commit"], restore["ref"], base=state["base"])
            elif state["reuse"]:
                _reset(folder)
                shutil.copytree(state["reuse"], folder, symlinks=True, dirs_exist_ok=True)
            else:
                private_copy(self.settings["project"], folder, state["base"])
            state["copied"] = True
        open_desk(folder, worker["brief"], fresh=fresh)
        exchanges.brief(self.kept, self.task["title"], worker["role"], worker["brief"])
        state["todo"] = ""
        self._save()

    # ------------------------------------------------------------ copies for the owner, when the settings ask for them

    @property
    def kept(self):
        return exchanges.task_run(self.task, self.state["run"])

    def read_result(self, folder, problem_with, about):
        """The result of the worker that is out, as read_result gives it. `about` says in a few words what a usable
        one says. Whatever was found is copied for the owner, as it is, before anything is decided from it."""
        value, problem, raw = result_file(folder, problem_with, exchanges.LIMIT + 1 if exchanges.on() else 0)
        # No worker was asked when the owner had the same work checked again: what is there was kept the first time.
        # And one note of a missing result is enough for one hand-off, however often the worker is asked about.
        again = self.state["recheck"] or (raw is None and not problem and self.state["unanswered"] > 0)
        if exchanges.on() and not again:
            exchanges.result(self.kept, self.task["title"], self.state["stage"], raw, problem, about(value) if value else "")
        return value, problem

    def keep_change(self, work):
        """What BUILD left, a tree or a commit, as a patch on the base. Made by the trusted repository and never in
        the worker's copy."""
        def patch():
            return self.repo.git("diff", "--binary", "--no-color", "--no-ext-diff", "--no-textconv", "--src-prefix=a/",
                                 "--dst-prefix=b/", self.state["base"], work, binary=True)
        with contextlib.suppress(Hold, OSError):  # not having the copy must not change what the gate decides
            exchanges.change(self.kept, self.task["title"], patch)

    # ------------------------------------------------------------ rules that hold at every step

    def require_current(self):
        """The task is still what BUILD was asked to do, and the owner still wants it."""
        key = self.task["id"]
        task = task_list.load(self.settings["tasks"]).get(key)
        require(task, f"{key} was removed from the list while it was running.")
        require(task_list.signature(task) == self.state["signature"],
                f"{key} changed in the list while it was running. Undo the change, or raise rev and prepare it again.")
        held = held_by_list(self.state, task)
        require(not held, held, held_step(self.state["run"], task), "orchestrator")

    def require_independent_reviewer(self, role="check"):
        spec = role_spec(self.settings, role)
        require(not provider_names(spec) & set(self.state["builders"]),
                f"{spec['instanceId']} worked on this code, so it cannot review it. Choose another provider for {role.upper()}.",
                "The owner changes the role in the settings. Then run the same command again.")

    def require_candidate_in_place(self):
        require(self.repo.resolve(self.state["ref"]) == self.state["candidate"],
                f"The candidate reference {self.state['ref']} was moved or removed by something else")

    # ------------------------------------------------------------ moves

    def hand_off(self, role, outcome, correction="", *, despite_limit=False):
        """Give the work to a fresh worker, unless its provider is known to refuse work now."""
        state, limit, spec = self.state, self.settings["limits"]["starts"], role_spec(self.settings, role)
        provider = spec["instanceId"]
        if not despite_limit and provider in workers.limited(self.record):
            return self.park(f"{outcome} {role.upper()} waits, because {provider} is at its limit.", resume=role, provider=provider)
        if state["starts"] >= limit:
            return self.park(f"The limit of {limit} worker starts for one task was reached.", resume=role, why="starts")
        state["starts"] += 1
        if role in REVIEWS:
            state["reviews"] += 1
            folder = self.folder / f"{'review' if role == 'check' else role}-{state['reviews']}"
        else:
            folder = self.folder / "build"
            state["builders"] = sorted({*state["builders"], *provider_names(spec)})
        write_brief = {"build": build_brief, "check": check_brief, "audit": audit.brief}[role]
        worker = {"role": role, "providerInstanceId": spec["instanceId"], "model": spec["model"],
                  "options": spec.get("options", []), "runtimeMode": spec["runtimeMode"], "timeout": spec["timeout"],
                  "folder": str(folder), "worker_message": worker_message(state, role, folder), "ref": "",
                  "brief": write_brief(self.settings, self.repo, state, folder, correction),
                  "project_state": project_state(self.repo)}
        state.update(stage=role, outcome=outcome, worker=worker, todo="handoff", unanswered=0, recheck=False, hold=None)
        self.tell("sent", "helper", f"Instructions for {role.upper()} on {spec['instanceId']} / {spec['model']}", **worker)

    def received(self, role, summary, **data):
        """A worker has ended and left something. Notes who it was and how long it took."""
        worker = self.state["worker"]
        self.state["late"] = workers.late_report(role, worker) if worker else ""
        self.tell("received", role, summary, **(workers.report_of(role, worker) if worker else {}), **data)

    def ask_again(self, role, problem):
        """The result file is unusable. The work itself was not judged, so this is not a repair."""
        self.received(role, f"Unusable result file: {problem}", problem=problem)
        self.hand_off(role, f"{role.upper()}'s result file could not be used: {problem}.", correction=problem)

    def no_result(self):
        """Nothing new since the last answer: a repeated command, or a worker that left no result."""
        state, role = self.state, self.state["stage"]
        state["unanswered"] += 1
        self.tell("received", role, f"No result file from {role.upper()} yet")
        if state["unanswered"] >= self.settings["limits"]["starts"]:
            self.park(f"{role.upper()} left no result file, asked {state['unanswered']} times.", resume=role, why="silent")
        self.commit()
        note = (f"{role.upper()} has not written {DESK}/{RESULT}. If it is still working, wait. If it has ended, "
                f"run: kaz failed --run {state['run']} --role {role} --reason 'ended without a result'")
        return card(state) | ({"note": note} if state["stage"] == role else {})

    def set_findings(self, findings, source):
        self.state.update(findings=findings, findings_from=source, accepted=[])

    def repair(self, findings, source):
        state, limit = self.state, self.settings["limits"]["repairs"]
        self.set_findings(findings, source)
        state.setdefault("rounds", []).append({"source": source, "files": self.files_named_in(findings)})
        if state["repairs"] >= limit:
            return self.park(f"All {limit} repairs were used and points are still open.", resume="build", why="repairs")
        state["repairs"] += 1
        self.tell("repair", "helper", f"Repair {state['repairs']} of {limit}", findings=findings, source=source)
        who = {"gate": "The gate", **REVIEWED}.get(source, "Delivery")
        self.hand_off("build", f"{who} found {len(findings)} point(s). Back to BUILD, repair {state['repairs']} of {limit}.")

    def correct(self, findings):
        """Only the result's list is wrong, not the work, so this costs a worker start but no repair."""
        self.set_findings(findings, "gate")
        self.hand_off("build", "The gate could not use BUILD's list of regression tests. The work was not judged, so no repair "
                               "was used. Back to BUILD.")

    def files_named_in(self, findings):
        names = self.repo.git("ls-tree", "-r", "--name-only", self.state["candidate"] or self.state["base"]).splitlines()
        return guidance.named_files(findings, {*names, *self.state["changed"]})

    def park(self, reason, *, resume, work=True, provider="", why=""):
        """Wait for the owner. `resume` is where a decision continues: a role or gate. `provider` is named
        when it is the one that cannot work now. `why` is the kind of reason, for the recommendation."""
        self.state.update(stage="parked", outcome=reason, worker=None, todo="", recheck=False,
                          hold={"resume": resume, "work": work, "provider": provider, "why": why})
        self.tell("parked", "helper", reason, findings=self.state["findings"], resume=resume)

    def check_same_work_again(self, outcome):
        self.state.update(stage="build", outcome=outcome, worker=None, todo="", recheck=True, seen=[], hold=None)

    def forget_worker(self, *, to_cancel):
        """Nobody is on the instructions any more. Returns the name of the worker that was, if there was one."""
        worker = self.state["worker"]
        ref = worker["ref"] if worker else ""
        if ref:
            if to_cancel:
                self.state["cancel"] = {"role": worker["role"], "worker_ref": ref}
            worker.update(ref="", cancelled=True)
            worker.pop("sent_at", None)
        return ref

    def give_up(self, outcome, reason):
        self.finish("dropped", outcome)
        self.tell("decision", "owner", outcome, reason=reason, dropped=True)

    def finish(self, stage, outcome):
        self.state.update(stage=stage, outcome=outcome, worker=None, todo="", recheck=False, hold=None)

    def review_passed(self, role, accepted=False):
        """A review found nothing, or the owner accepted what it found. Risky work is audited after CHECK."""
        state = self.state
        if role == "audit":
            state["audited"] = state["candidate"]
            passed = "the gate and the independent review" if accepted else "the gate, the independent review and the audit all"
        else:
            why = audit.why_needed(self.settings, self.repo, state)
            if why:
                return self.start_audit(why, "The owner accepted every point of the review." if accepted else "The review passed.")
            passed = "the gate" if accepted else "the gate and the independent review both"
        self.verify(f"Verified: {passed} passed{' and the owner accepted every point the reviewer raised' if accepted else ''}.")

    def start_audit(self, why, outcome):
        self.require_independent_reviewer("audit")
        self.state["audit_why"] = why
        self.hand_off("audit", f"{outcome} It also needs an audit, because {why}.")

    def verify(self, outcome):
        state = self.state
        self.finish("verified", outcome)
        self.tell("verified", "helper", outcome, candidate=state["candidate"], ref=state["ref"], base=state["base"],
                  evidence=state["evidence"])


# ---------------------------------------------------------------- answers

def short(text, limit=300):
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def in_full(text):
    """A finding as it was written. It is prose for the owner; only an extreme length is cut, and that is said."""
    text = text.strip()
    if len(text) <= FINDING_SHOWN:
        return text
    return f"{text[:FINDING_SHOWN]}… [cut here: {FINDING_SHOWN} of {len(text)} characters; the record has all of it]"


def shown_findings(state, full):
    """Numbered open points. In a short answer the end of a long one is replaced by where to read it."""
    points, whole = open_findings(state), f"kaz status --task {state['task']['id']}"
    if full:
        return [f"{n}. {in_full(text)}" for n, text in points]
    lines = [f"{n}. {short(text)}" + (f" (in full: {whole})" if len(" ".join(text.split())) > 300 else "") for n, text in points]
    return lines[:12] + ([f"and {len(lines) - 12} more, see: {whole}"] if len(lines) > 12 else [])


def card(state, mode="running", full=False):
    """The answer about a run. Built from saved state only, so asking again answers the same."""
    task, stage = state["task"], state["stage"]
    answer = {"task": task["id"], "title": task["title"], "rev": task["rev"], "run": state["run"], "stage": stage,
              "outcome": in_full(state["outcome"]) if full else short(state["outcome"], 700)}
    findings = shown_findings(state, full)
    if findings and stage in ("build", "parked"):
        answer["findings"] = findings
    if state.get("late"):
        answer["late"] = state["late"]
    if stage == "verified":
        answer |= {"candidate": state["candidate"], "ref": state["ref"]}
    if stage == "parked" and state["hold"].get("provider"):
        answer["provider_limit"] = state["hold"]["provider"]
    if stage == "parked":
        answer |= {"recommend": guidance.recommend(state)[1], "options": guidance.options(state)}
    answer |= next_step(state, mode, bool(findings))
    cancel = state.get("cancel") or {}
    if cancel.get("worker_ref"):  # without a name nobody started one
        answer |= {"cancel_worker": cancel, "worker_ref": cancel["worker_ref"],
                   "next": f"Cancel this worker first: the {cancel['role'].upper()} worker of this run ({cancel['worker_ref']}). When it "
                           f"has ended, run: {cancelled_command(state['run'], cancel['role'])}. Then: " + answer["next"]}
    return answer


def cancelled_command(run_id, role):
    return f"kaz cancelled --run {run_id} --role {role}"


def next_step(state, mode, has_findings):
    stage, run_id, worker = state["stage"], state["run"], state["worker"]
    if stage == "verified":
        return {"who_next": "orchestrator", "next": "Run: kaz next. It starts the next task, and says when to publish what "
                                                    "is verified with: kaz batch"}
    if stage in FINISHED:
        return {"who_next": "orchestrator", "next": "Nothing more happens in this run. Run: kaz next"}
    if stage == "parked":
        provider = state["hold"].get("provider")
        if provider:
            return {"who_next": "owner", "next": f"Work that uses other providers continues. When {provider} can work "
                                                 "again, or the owner chose another provider in the settings, run: "
                                                 f"kaz decide --run {run_id} --continue --reason TEXT"}
        choices = ["--continue (try again with the owner's answer)", '--criteria "NEW TEXT"', "--allow-area PATH", "--drop"]
        if state["findings_from"] in REVIEWED and has_findings:
            choices.insert(1, "--accept-finding N (it is fine as it is)")
        return {"who_next": "owner", "next": f"The owner decides, then run: kaz decide --run {run_id} --reason TEXT "
                                             f"with one of {', '.join(choices)}. Other tasks continue."}
    if mode == "stopped":
        return {"who_next": "owner", "stopped_by_owner": True, "worker_ref": worker["ref"] if worker else "",
                "next": "Stopped by the owner. Cancel its worker if one is still running. "
                        "Nothing moves until the owner says so and you run: kaz continue"}
    if state["todo"]:
        return {"who_next": "orchestrator",
                "next": f"The last command was interrupted. Run it again, or: kaz {AFTER[stage]} --run {run_id}"}
    if state["recheck"]:
        return {"who_next": "orchestrator",
                "next": f"Run: kaz gate --run {run_id}. It checks the work that is already there; start no worker."}
    return {"who_next": stage,
            "next": f"Send worker_message to {stage.upper()}. When it has ended, run: kaz {AFTER[stage]} --run {run_id}",
            "worker": {k: v for k, v in worker.items() if k not in ("brief", "sent_at", "cancelled", "project_warned")}}


def brief_list(cards):
    """One line per run, for answers about many."""
    keys = ("task", "title", "rev", "run", "stage", "outcome", "who_next", "stopped_by_owner", "provider_limit", "late")
    return [{k: c[k] for k in keys if k in c} | {"worker_ref": c.get("worker_ref") or c.get("worker", {}).get("ref", "")}
            for c in cards]


# ---------------------------------------------------------------- pause and stop

def owner_mode(record):
    """running, paused or stopped. The owner's last word in the record decides, so it outlives any session."""
    events = record.events(kinds=("paused", "continued"))
    if not events or events[-1]["kind"] == "continued":
        return "running"
    return "stopped" if events[-1]["data"]["stop"] else "paused"


def working_runs(record, mode):
    return brief_list(card(r, mode) for r in record.runs() if r["stage"] in WORKING)


def run_mode(record):
    """Whether the owner wants new tasks started without being asked each time."""
    events = record.events(kinds=("mode",))
    return events[-1]["data"]["mode"] if events else "single"


def set_mode(record, wanted):
    if wanted and wanted != run_mode(record):
        record.write([rec.event("mode", "owner", MODES[wanted], data={"mode": wanted})])
    mode = run_mode(record)
    return {"run_mode": mode, "outcome": MODES[mode], "who_next": "orchestrator", "next": "Run: kaz next"}


def pause(record, stop=False):
    mode = owner_mode(record)
    if mode == "running" or (stop and mode == "paused"):
        mode = "stopped" if stop else "paused"
        record.write([rec.event("paused", "owner", f"{mode.capitalize()} by the owner", data={"stop": stop})])
    if mode == "paused":
        return {"mode": mode, "outcome": "Paused. No new task starts; tasks already running finish.",
                "who_next": "orchestrator", "next": "Follow up what is under way with: kaz next. To lift the pause, run: kaz continue",
                "running": working_runs(record, mode)}
    rows = pending_cancels(record, {}, unnamed=True)
    named, unnamed = any(row["worker_ref"] for row in rows), [worker_name(row) for row in rows if not row["worker_ref"]]
    todo = ["Cancel the worker of every row in `cancel` that has a worker_ref, and for each: kaz cancelled --run RUN --role ROLE."
            if named else "",
            f"Also cancel, if it is running: {', '.join(unnamed)}." if unnamed else "",
            "When the owner wants to go on, run: kaz continue" if rows else
            "No worker is known to be out. Nothing moves until the owner says so and you run: kaz continue"]
    return {"mode": mode, "outcome": "Stopped. Nothing moves.", "who_next": "orchestrator" if rows else "owner",
            "next": " ".join(filter(None, todo)), "cancel": rows}


def cancel_row(task, run_id, role, ref):
    """The one shape of a row in `cancel`, whichever command answers. role is build, check, audit or scout."""
    return {"task": task, "run": run_id, "role": role, "worker_ref": ref}


def cancel_rows(state, with_current, unnamed=False):
    """A run's workers to cancel: the one an earlier answer asked for and, `with_current`, the one on it now.
    A worker without a name has no row, unless `unnamed`: its instructions were handed over and neither `sent`
    nor `cancelled` was reported, so one may have been started. Its worker_ref is empty."""
    worker, cancel = state["worker"], state.get("cancel") or {}
    out = [(cancel["role"], cancel["worker_ref"])] if cancel.get("worker_ref") else []
    if worker and with_current and (worker["ref"] or (unnamed and not worker.get("cancelled"))):
        out.append((worker["role"], worker["ref"]))
    return [cancel_row(state["task"]["id"], state["run"], role, ref) for role, ref in dict.fromkeys(out)]


def worker_name(row):
    return row["worker_ref"] or f"the {row['role'].upper()} worker of run {row['run']}, if one was started"


def workers_to_cancel(record, must_go, unnamed=False):
    """A row for every worker that must be cancelled and is not reported as ended: those that an answer has
    asked for, and the worker now on a run for which `must_go(state)` says so."""
    return [row for state in record.runs() for row in cancel_rows(state, must_go(state), unnamed)]


def pending_cancels(record, tasks, unnamed=False):
    """The workers left behind: what was skipped, postponed, dropped or replaced, while its worker was still out."""
    mode, held = owner_mode(record), held_runs(record, tasks)
    if mode != "stopped":
        return workers_to_cancel(record, lambda state: state["run"] in held)
    out = [cancel_row(row["task"], row["run"], row["stage"], row["worker_ref"])
           for row in module_worker_rows(record) if row["worker_ref"] or unnamed]
    return workers_to_cancel(record, lambda state: state["stage"] in WORKING, unnamed) + out


def cancel_items(rows):
    return [guidance.cancel_item(row, cancelled_command(row["run"], row["role"])) for row in rows]


def cancel_step(items):
    """Cancelling comes before anything else: until then the worker goes on, and costs, for nothing."""
    return "orchestrator", f"{items[0]['what']} {items[0]['next']}"


def next_while_stopped(record):
    """Nothing moves, so the only thing left to say is what must still be cancelled."""
    rows = pending_cancels(record, {})
    items = cancel_items(rows)
    who, step = "owner", ("The owner has stopped the work and no worker is known to be out. Nothing moves until they say so and "
                          "you run: kaz continue")
    if items:
        who, step = cancel_step(items)
    return {"mode": "stopped", "run_mode": run_mode(record), "start": [], "cancel": rows, "open": items, "who_next": who, "next": step}


def module_worker_rows(record):
    """Workers of command modules in the form of brief_list."""
    return [{"task": role.upper(), "run": run_id, "stage": role, "worker_ref": worker.get("ref", "")}
            for (role, run_id), worker in module_workers(record).items()]


def lift_pause(record):
    if owner_mode(record) != "running":
        record.write([rec.event("continued", "owner", "Continued by the owner")])
    return {"mode": "running", "outcome": "Nothing is paused.", "who_next": "orchestrator",
            "next": "For each run in `running`: if its worker is still working, leave it; otherwise run kaz status --task TASK "
                    "(for SCOUT: kaz scout-status) and start the worker it names. Then: kaz next",
            "running": working_runs(record, "running") + module_worker_rows(record)}


# ---------------------------------------------------------------- locking

class Busy(Exception):
    """Another command holds the lock."""


@contextlib.contextmanager
def lock(settings, name):
    """One command at a time per name, normally a task id. A caller that gave up waiting for a long
    gate and repeats it must not start a second one. The system frees the lock when the process
    ends, however it ends."""
    folder = Path(settings["home"]) / "work" / LOCKS
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / name).open("a+b") as stream:
        try:
            if os.name == "nt":
                import msvcrt
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise Busy from None
        yield  # closing the file releases the lock


@contextlib.contextmanager
def open_run(settings, record, run_id):
    """The run, locked, with any interrupted file work completed."""
    found = record.run(run_id)
    require(found, f"There is no run {run_id}. See: kaz status")
    with lock(settings, found["task"]["id"]):
        run = Run(settings, record, record.run(run_id))  # read again: it may have moved before the lock
        run.finish_file_work()
        yield run


# ---------------------------------------------------------------- choosing and starting

def delivery_stages(record):
    """{run: (published or merged, batch id)} for work that has left this computer."""
    return {one["run"]: (batch["stage"], batch["batch"]) for batch in record.batches("published", "merged")
            for one in batch["tasks"]}


def is_outdated(state, tasks):
    """The list asks for a newer revision than this run worked on."""
    task = tasks.get(state["task"]["id"])
    return bool(task) and int(task["rev"]) > int(state["task"]["rev"])


def held_by_list(state, task):
    """Why a started task must not go on, when the owner changed its state in the list since."""
    now = task_list.effective_state(task)
    # True: started against the list by an earlier version, which did not note the state.
    if now == "ready" or state["forced"] is True or now == state["forced"]:
        return ""
    return f"{task['id']} is now {now} in the list, so its run waits. Set it back to ready, or drop the run."


def held_runs(record, tasks):
    """{run: reason} for started work that the list no longer wants done now."""
    return {r["run"]: held_by_list(r, tasks[r["task"]["id"]]) for r in record.runs()
            if r["stage"] in WORKING and r["task"]["id"] in tasks and held_by_list(r, tasks[r["task"]["id"]])}


def activity(record, tasks):
    """What the runs mean for choosing the next task. Only runs of a task's current revision count,
    except work that is out for merging: it still changes the same files."""
    facts, delivered, held = {}, delivery_stages(record), held_runs(record, tasks)
    for state in record.runs():  # oldest first, so the newest run of a task wins
        key, stage = state["task"]["id"], state["stage"]
        out = delivered.get(state["run"], ("", ""))[0] if stage == "verified" else ""
        if key in tasks and tasks[key]["rev"] != state["task"]["rev"] and out != "published":
            continue
        if state["run"] in held:
            facts.pop(key, None)  # the list says what it is now; it occupies no worker and no files
        elif stage in WORKING:
            facts[key] = {"stage": "running", "areas": allowed_areas(state), "reason": what_happens(state)}
        elif stage == "parked":
            facts[key] = {"stage": "parked", "areas": allowed_areas(state), "reason": short(state["outcome"], 200),
                          "work": state["hold"]["work"]}
        elif stage == "verified":
            facts[key] = {"stage": out or "verified", "areas": allowed_areas(state),
                          "set_aside": key in tasks and bool(held_by_list(state, tasks[key]))}
        elif stage == "dropped":
            # Still ready in the list, but the owner gave it up: it must not come back on its own.
            facts[key] = {"stage": "parked", "work": False, "dropped": True,
                          "reason": "you dropped its last run. Postpone it, or start it again with prepare --force."}
    return facts


def what_happens(state):
    """Where a running task stands, so that nobody waits for a worker that was never started."""
    role, worker = state["stage"].upper(), state["worker"]
    if state["recheck"] or state["todo"] or not worker:
        return f"It waits for: kaz {AFTER[state['stage']]} --run {state['run']}."
    if worker["ref"]:
        return "A worker is on it now."
    return f"Its {role} worker has not been started. See: kaz status --task {state['task']['id']}."


def to_publish(tasks, facts):
    """Verified tasks that a batch may take, in list order."""
    return [task["id"] for task in task_list.ordered(tasks) if task["state"] != "done"
            and facts.get(task["id"], {}).get("stage") == "verified" and not facts[task["id"]]["set_aside"]]


def publishing(settings, waiting):
    """The rules by which verified work leaves this computer, so the Orchestrator knows when to propose a batch."""
    answer = {"parallel": settings.get("parallel", 2), "verified_waiting": len(waiting)}
    delivery = command_modules()[0].get("delivery")
    if hasattr(delivery, "options"):
        try:
            chosen = delivery.options(settings)
        except Hold as exc:  # wrong settings for publishing must not hide where the work stands
            return answer | {"publishing_problem": str(exc)}
        answer |= {name: chosen[name] for name in ("batch_size", "publish", "auto_merge")}
    return answer


def next_tasks(settings, record, limit=30):
    mode = owner_mode(record)
    if mode == "stopped":
        return next_while_stopped(record)
    tasks = task_list.load(settings["tasks"])
    facts = activity(record, tasks)
    picked = task_list.eligible(tasks, facts, settings, blocked=workers.why_no_build(settings, record))
    waiting = to_publish(tasks, facts)
    rows = {key: {"task": key, "title": tasks[key]["title"], "why": result["reason"]} for key, result in picked.status.items()}
    rest = [rows[key] for key, result in picked.status.items() if result["status"] not in ("start", "done")]
    answer = {"mode": mode, "run_mode": run_mode(record), "start": [rows[key] for key in picked.start], "not_now": rest[:limit],
              **publishing(settings, waiting)}
    if len(rest) > limit:
        answer["more"] = f"{len(rest) - limit} more, see: kaz list"
    limited, late = sorted(workers.limited(record)), workers.late_note(workers.overdue(record))
    answer |= ({"provider_limits": limited} if limited else {}) | ({"to_publish": waiting} if waiting else {}) | (
        {"late": late} if late else {})
    items = guidance.open_items(settings, record, tasks, facts, picked, waiting)
    if mode == "paused":
        answer |= {"start": [], "would_start": answer["start"]}
        items = [one for one in items if one.get("follow_up")]
        who, step = guidance.paused_step(items)
    else:
        who, step = guidance.next_step(tasks, picked.start, items)
    rows = pending_cancels(record, tasks)
    if rows:
        answer["cancel"] = rows
        items = cancel_items(rows) + items
        who, step = cancel_step(items)
    shown = [{key: value for key, value in one.items() if key not in ("batch_full", "follow_up")} for one in items]
    if len(shown) > limit:
        answer["more_open"] = f"{len(shown) - limit} more, see: kaz status"
    return answer | {"open": shown[:limit], "who_next": who, "next": step}


def list_tasks(settings, record):
    tasks = task_list.load(settings["tasks"])
    blocked = workers.why_no_build(settings, record)
    return {"mode": owner_mode(record), "text": task_list.overview(tasks, activity(record, tasks), settings, blocked=blocked)}


def nothing_to_change(command, tasks, args):
    """Why an edit of the list has nothing to do, or an empty text. The owner's wish is already met."""
    task = tasks.get(args.task)
    if not task:
        return ""
    key, state = args.task, task["state"]
    if command == "resume" and state != "postponed":
        return {"ready": f"{key} is not postponed. It is already ready.", "done": f"{key} is already done.",
                "decision": f"{key} is not postponed. It waits for the owner's decision.",
                "draft": f"{key} is not postponed. It is a draft that the owner has not confirmed."}[state]
    if command in ("postpone", "skip") and state in ("done", "draft") and not getattr(args, "cascade", False):
        return f"{key} is {'already done' if state == 'done' else 'a draft'}, so it will not run anyway."
    if command == "move":
        if args.before == key:
            return f"{key} is already where it is."
        finished = [k for k in (key, args.before) if k in tasks and tasks[k]["state"] == "done"]
        if finished:
            return f"{finished[0]} is already done, so its place in the queue does not matter."
    return ""


def edit_list(settings, record, args, what, edit):
    """One change by the owner to the task list, kept in the record of every task it touched."""
    task_id, book = args.task, task_list.TaskFile(settings["tasks"])
    needless, changed = nothing_to_change(args.command, book.tasks, args), []
    if not needless:
        try:
            changed = edit(book)
        except task_list.TaskError as exc:
            raise Hold(" ".join(exc.problems), "The list was not changed. Tell the owner why and ask what they want "
                                               "instead; the same command would be refused again.") from None
    record.write([rec.event("decision", "owner", what if key == task_id else f"Changed together with {task_id}: {what}",
                            task=key, data={"list": True, "changed": changed}) for key in changed])
    answer = {"task": task_id, "outcome": what if changed else
              (needless or "The list already says so.") + " Nothing needed doing.",
              "changed": changed, "who_next": "orchestrator", "next": "Run: kaz next"}
    held = held_runs(record, task_list.load(settings["tasks"]))
    stopped_now = [r for r in record.runs() if r["task"]["id"] in changed and r["run"] in held]
    if stopped_now:
        answer |= cancel_answer(stopped_now)
        for state in stopped_now:
            release_worker(settings, record, state)
    return answer


def cancel_answer(states):
    """What to cancel, for runs that were just taken out of the way."""
    rows = [row for state in states for row in cancel_rows(state, True, unnamed=True)]
    names = ", ".join(map(worker_name, rows))
    steps = " and ".join(cancelled_command(row["run"], row["role"]) for row in rows if row["worker_ref"])
    todo = [f"Cancel these workers if they are still running: {names}." if names else "",
            f"When they have ended, run: {steps}." if steps else "", "Then run: kaz next" if names else "Run: kaz next"]
    return {"cancel": rows, "next": " ".join(filter(None, todo))}


def release_worker(settings, record, state):
    """The list no longer wants this now: its worker is to be cancelled, so nobody is on the task any more."""
    with contextlib.suppress(Busy), lock(settings, state["task"]["id"]):
        run = Run(settings, record, record.run(state["run"]))
        if run.forget_worker(to_cancel=True):
            run.commit()


def resume(settings, record, args, what="Resumed", edit=None):
    """Back into the queue. A run that was set aside goes on where it stopped, with a worker that can be started.
    `edit --state ready` is the same wish, and names its own change of the list."""
    answer = edit_list(settings, record, args, what, edit or (lambda book: book.resume(args.task)))
    tasks = task_list.load(settings["tasks"])
    current = [r for r in record.runs(args.task) if r["stage"] in (*WORKING, "parked") and r["task"]["rev"] == tasks[args.task]["rev"]]
    if not answer["changed"] or not current:
        return answer
    with lock(settings, args.task):
        run = Run(settings, record, record.run(current[-1]["run"]))
        run.finish_file_work()
        state, worker, said = run.state, run.state["worker"], "Resumed."
        if worker and (worker["ref"] or worker.get("cancelled")) and not has_result(worker):
            run.forget_worker(to_cancel=True)
            run.hand_off(state["stage"], f"Resumed. {state['stage'].upper()} starts again.")
            run.commit()
            said = state["outcome"]
        here = card(state, owner_mode(record))
        if state["stage"] in WORKING and worker and has_result(worker) and state["worker"] is worker:
            here = without_worker(here) | {"who_next": "orchestrator", "next": f"{worker['role'].upper()} left a result before it was "
                                           f"stopped. Run: kaz {AFTER[state['stage']]} --run {state['run']}"}
    return here | {"outcome": said if state["stage"] != "parked" else f"Resumed. It still waits for the owner: {here['outcome']}",
                   "changed": answer["changed"]}


def without_worker(answer):
    return {key: value for key, value in answer.items() if key != "worker"}


def has_result(worker):
    return (Path(worker["folder"]) / DESK / RESULT).exists()


def mark_done(settings, record, args):
    """Finished without KazT3. An open run would be left behind, so the owner gives it up in the same step or not at all."""
    key, tasks = args.task, task_list.load(settings["tasks"])
    current = [r for r in record.runs(key) if r["stage"] in (*WORKING, "parked")] if key in tasks else []
    if current and not args.drop_run:
        raise Hold(f"{key} still has an open run (stage {current[-1]['stage']}), so it was not marked done.",
                   f"If the owner says it is finished without that run, run: kaz done {key} --drop-run. Otherwise go on with it: "
                   f"kaz status --task {key}")
    with lock(settings, key) if current else contextlib.nullcontext():
        answer = edit_list(settings, record, args, "Marked done", lambda book: book.mark_done(key))
        for state in current:
            run = Run(settings, record, record.run(state["run"]))
            run.forget_worker(to_cancel=True)
            run.give_up("Dropped by the owner: the task was marked done.", "Marked done without it")
            run.commit()
    if current:
        answer["outcome"] = f"Marked done. {len(current)} open run(s) were dropped."
        answer |= cancel_answer(current)
    return answer


def prepare(settings, record, task_id, reuse=None, force=False):
    """Start a task, or report the run it already has."""
    tasks = task_list.load(settings["tasks"])
    require(task_id in tasks, f"Task {task_id} is not in the list")
    # The second lock keeps two starts from each missing that the other takes the same files.
    with lock(settings, task_id), lock(settings, "_start"):
        existing, mode = existing_run(record.runs(task_id), tasks[task_id]["rev"], reuse), owner_mode(record)
        if existing:
            run = Run(settings, record, existing)
            run.finish_file_work()
            return run_card(settings, record, run.state) | {"note": "This run already existed; nothing new was started."}
        refused = {"task": task_id, "title": tasks[task_id]["title"], "stage": "not_started"}
        if mode != "running":
            return refused | {"outcome": f"The owner has {mode} the work.", "who_next": "owner",
                              "next": "Start nothing new until the owner says so and you run: kaz continue"}
        facts = activity(record, tasks)
        if reuse:  # the run to continue is no obstacle to itself
            facts.pop(task_id, None)
        blocked = workers.why_no_build(settings, record)
        picked = task_list.eligible(tasks, facts, settings, blocked=blocked)
        reason = "" if task_id in picked.start else picked.status[task_id]["reason"]
        if reason and not force:
            return refused | {"outcome": reason} | refusal_step(settings, tasks[task_id], picked.status[task_id], facts, blocked)
        return start_run(settings, record, tasks[task_id], reuse, overruled=reason)


def refusal_step(settings, task, result, facts, blocked):
    """What to do instead of a start that was refused."""
    who, step = guidance.step_for(task, result, facts.get(task["id"]))
    if blocked and result["reason"] == blocked:
        who, step = "owner", workers.clear_step(settings["roles"]["build"]["instanceId"])
    elif result["status"] in ("waiting", "queued"):
        step = f"Start another task: kaz next. Only if the owner insists on this one now: kaz prepare --task {task['id']} --force"
    return {"who_next": who, "next": step}


def existing_run(runs, rev, reuse):
    """The newest run of this revision that is still open, or already verified."""
    for state in reversed(runs):
        if state["task"]["rev"] == rev and state["run"] != reuse:
            if state["stage"] not in FINISHED or (state["stage"] == "verified" and not reuse):
                return state
    return None


def start_run(settings, record, task, reuse, overruled):
    require(task["criteria"], f"{task['id']} needs acceptance criteria before it can run")
    require(task["areas"].split(), f"{task['id']} needs the areas it may change")
    runs = record.runs(task["id"])
    if reuse:
        earlier = next((r for r in runs if r["run"] == reuse and r["task"]["rev"] == task["rev"]), None)
        source = earlier_work(settings, earlier) if earlier else None
        require(source, f"Run {reuse} has no work on {task['id']} revision {task['rev']} to continue from")
        base = earlier["base"]
        stale = ""
    else:
        (base, stale), source = newest_tip(settings, Repo(settings["project"])), {}
    forced = task_list.effective_state(task) if overruled else ""
    run = Run(settings, record, new_state(settings, task, secrets.token_hex(4), base, forced=forced, **source))
    replaced = [r for r in runs if r["stage"] not in FINISHED]
    for state in replaced:
        old = Run(settings, record, state)
        old.forget_worker(to_cancel=True)  # so that next and status ask for it until it is reported ended
        old.finish("superseded", f"Replaced by run {run.state['run']}.")
        old.tell("superseded", "helper", state["outcome"])
        old.commit()
    run.folder.mkdir(parents=True)
    run.tell("start", "helper", "Started" + (f", continuing the work of run {reuse}" if reuse else ""),
             base=base, title=task["title"], criteria=task["criteria"], areas=task["areas"])
    if overruled:
        run.tell("decision", "owner", f"Started although: {overruled}", forced=True)
    run.hand_off("build", "Continuing earlier work with BUILD." if reuse else "Ready for BUILD.", despite_limit=bool(overruled))
    run.commit()
    notes = (["Replaced run " + ", ".join(r["run"] for r in replaced) + ". Cancel its worker if one is still running."]
             if replaced else []) + ([stale] if stale else [])
    return card(run.state) | ({"note": " ".join(notes)} if notes else {})


def abandoned_ref(state):
    """Where clean keeps the unsaved work of a finished run before it deletes the folder."""
    return f"refs/kazt3/abandoned/{state['task']['id']}-r{state['task']['rev']}-{state['run']}"


def earlier_work(settings, state):
    """The files of an earlier run: its working copy, or what clean saved of it. None when there is neither."""
    copy = Path(state["folder"]) / "build"
    if copy.is_dir():
        return {"reuse": str(copy)}
    ref = abandoned_ref(state)
    saved = Repo(settings["project"]).resolve(ref)
    return {"restore": {"commit": saved, "ref": ref}} if saved else None


# ---------------------------------------------------------------- the worker itself

def require_waiting_for(run, role):
    state = run.state
    require(state["stage"] == role and state["worker"],
            f"Run {state['run']} is not waiting for {role.upper()} now. Its stage is {state['stage']}",
            f"Nothing was changed. See: kaz status --task {run.task['id']}", "orchestrator")


def remember_worker(run, role, ref):
    """Store the Orchestrator's own name for the worker it started, so another session can find it."""
    state, ref = run.state, " ".join(ref.split())
    require(ref and len(ref) <= 200, "--ref needs a text of at most 200 characters")
    require_waiting_for(run, role)
    worker = state["worker"]
    if worker["ref"] != ref:
        # A second worker for the same instructions costs as much as the first.
        restart = bool(worker["ref"]) or worker.pop("cancelled", False)
        state["starts"] += restart
        worker.update(ref=ref, sent_at=rec.now())
        state["cancel"] = None
        run.tell("worker", "orchestrator", f"{role.upper()} {'restarted' if restart else 'started'}: {ref}", role=role,
                 ref=ref, providerInstanceId=worker["providerInstanceId"], restart=restart)
        limit = run.settings["limits"]["starts"]
        if restart and state["starts"] > limit:  # hand_off lets the count reach the limit, so only more is too many
            # It is out already, so the start stays counted, and the answer asks to cancel it.
            run.forget_worker(to_cancel=True)
            run.park(f"The limit of {limit} worker starts for one task was reached.", resume=role, why="starts")
            run.commit()
            return run_card(run.settings, run.record, state)
        run.commit()
    here = run_card(run.settings, run.record, state)
    if here["stage"] == "held":  # the gate would refuse this work, so the worker is to be cancelled
        return here
    return {"task": run.task["id"], "title": run.task["title"], "run": state["run"], "stage": role,
            "outcome": f"{role.upper()} is working.", "worker_ref": ref, "who_next": role,
            "next": f"When it has ended, run: kaz {AFTER[role]} --run {state['run']}"}


def is_limit(reason, said):
    return said or bool(PROVIDER_LIMIT.search(reason))


def worker_cancelled(run, role):
    """The Orchestrator has ended a worker. Until then, answers keep asking for it."""
    state, worker, cancel = run.state, run.state["worker"], run.state.get("cancel") or {}
    asked = cancel.get("worker_ref") if cancel.get("role") == role else ""
    current = worker["ref"] if worker and worker["role"] == role else ""
    times = workers.report_of(role, worker) if current else {"role": role}
    if asked:
        state["cancel"] = None
    if current and asked in ("", current):
        run.forget_worker(to_cancel=False)
    if asked or current:
        run.tell("worker", "orchestrator", f"{role.upper()} cancelled: {asked or current}", ref=asked or current, cancelled=True, **times)
        run.commit()
    answer = run_card(run.settings, run.record, state)
    if not (asked or current):
        return answer | {"note": f"No {role.upper()} worker of this run was known to be out. Nothing was changed."}
    if state["worker"] and answer["stage"] == role and "stopped_by_owner" not in answer and has_result(state["worker"]):
        return without_worker(answer) | {"who_next": "orchestrator", "next": f"It left a result before it ended. Run: kaz {AFTER[role]} "
                                                                              f"--run {state['run']}"}
    return answer


def worker_failed(run, role, reason, provider_limit=False):
    """A worker could not do its work: not delegated, crashed, hung, or its provider refused.

    A limit of the provider parks the run, because the next start would end the same way. Anything
    else starts the role again, which counts as a start, until the limit of starts parks it.
    """
    state, reason = run.state, " ".join(reason.split())
    require(reason, "Say what happened with --reason")
    require_waiting_for(run, role)
    worker = state["worker"]
    require(not has_result(worker),
            f"{role.upper()} left a result before it ended, so its work can be judged.",
            f"Run: kaz {AFTER[role]} --run {state['run']}", "orchestrator")
    provider = worker["providerInstanceId"]
    limited = is_limit(reason, provider_limit)
    touched = note_project_changes(run)  # now: the next worker starts from the folder as it is, and nothing would show
    run.tell("failed", "orchestrator", f"{role.upper()} on {provider} failed: {short(reason)}", reason=reason,
             ref=worker["ref"], provider_limit=limited, **workers.report_of(role, worker))
    if limited:
        run.park(f"{provider} cannot work now: {reason}", resume=role, provider=provider, why="limit")
    else:
        run.hand_off(role, f"{role.upper()} failed and starts again: {short(reason)}")
        if state["stage"] == "parked":
            state["outcome"] += f" The last one failed: {short(reason)}"
    state["cancel"] = None
    run.commit()
    return run_card(run.settings, run.record, state) | ({"warning": touched + TELL_THE_OWNER} if touched else {})


def module_runs(record):
    """The latest event of every run that a command module keeps: {(role, run id): event}."""
    return {(role, event["data"][role]): event for event in record.events() for role in MODULE_ROLES
            if isinstance(event["data"].get(role), str) and "state" in event["data"]}


def module_workers(record):
    """Workers of command modules that are out now, as {(role, run id): worker}."""
    return {key: event["data"]["state"]["worker"] for key, event in module_runs(record).items()
            if event["data"]["state"].get("stage") == "out" and event["data"]["state"].get("worker")}


@contextlib.contextmanager
def open_module_run(settings, record, role, run_id):
    """The event and state of a module's run whose worker is out, under the lock the module's own commands take."""
    with lock(settings, f"_{role}"):
        event = module_runs(record).get((role, run_id))
        require(event, f"There is no {role} run {run_id}", f"See: kaz {role}-status", "orchestrator")
        state = event["data"]["state"]
        require(state.get("stage") == "out" and state.get("worker"), f"The {role} run {run_id} is not waiting for a worker",
                f"Nothing was changed. See: kaz {role}-status", "orchestrator")
        yield event, state


def tell_module_worker(record, event, state, role, run_id, summary, **data):
    about = workers.report_of(role, state["worker"]) | data
    record.write([rec.event("worker", "orchestrator", summary, task=event["task"], data={role: run_id, "state": state, **about})])


def remember_module_worker(settings, record, role, run_id, ref):
    """The same as remember_worker, for the run of a command module."""
    ref = " ".join(ref.split())
    require(ref and len(ref) <= 200, "--ref needs a text of at most 200 characters")
    with open_module_run(settings, record, role, run_id) as (event, state):
        worker = state["worker"]
        if worker.get("ref") != ref:
            restart = bool(worker.get("ref")) or worker.pop("cancelled", False)
            state["starts"] = state.get("starts", 1) + restart  # as for any worker: a second one costs a start
            worker.update(ref=ref, sent_at=rec.now())
            tell_module_worker(record, event, state, role, run_id, f"{role.upper()} {'restarted' if restart else 'started'}: {ref}",
                               ref=ref, restart=restart)
    return {"task": event["task"], "run": run_id, "stage": role, "outcome": f"{role.upper()} is working.", "worker_ref": ref,
            "who_next": role, "next": f"When it has ended, run: kaz {role}-review --run {run_id}"}


def module_worker_cancelled(settings, record, role, run_id):
    """The same as worker_cancelled, for the run of a command module."""
    with open_module_run(settings, record, role, run_id) as (event, state):
        worker, ref = state["worker"], state["worker"].get("ref", "")
        if ref:
            times = workers.spent(worker)
            worker.update(ref="", cancelled=True)
            worker.pop("sent_at", None)
            tell_module_worker(record, event, state, role, run_id, f"{role.upper()} cancelled: {ref}", ref=ref, cancelled=True, **times)
    outcome = f"{role.upper()} has ended." if ref else f"No {role.upper()} worker was known to be out. Nothing was changed."
    return {"task": event["task"], "run": run_id, "stage": role, "outcome": outcome, "worker_ref": "", "who_next": "orchestrator",
            "next": f"Run: kaz {role}-status. It says how to go on with this run."}


def module_worker_failed(settings, record, role, run_id, reason, provider_limit):
    """The same as worker_failed. The module decides what a failure means for its run."""
    reason = " ".join(reason.split())
    require(reason, "Say what happened with --reason")
    with open_module_run(settings, record, role, run_id) as (_, state):
        require(not has_result(state["worker"]), f"{role.upper()} left a result before it ended, so its work can be judged.",
                f"Run: kaz {role}-review --run {run_id}", "orchestrator")
        return command_modules()[0][role].failed(settings, record, run_id, reason, is_limit(reason, provider_limit))


def overdue(record):
    late = workers.overdue(record)
    if not late:
        return {"overdue": [], "outcome": "No worker is over its time.", "who_next": "orchestrator", "next": "Run: kaz next"}
    return {"overdue": late, "outcome": f"{len(late)} worker(s) are over their time.", "late": workers.late_note(late),
            "who_next": "orchestrator",
            "next": "Look at each worker by its worker_ref. If it has ended, run kaz gate (stage build), kaz verdict (stage check or "
                    "audit) or kaz scout-review (stage scout). If it still runs and its advice is wait, leave it alone: late is not "
                    "stuck. If its advice is look, read its thread. Only if nothing new happened there either, cancel it, then run: "
                    "kaz failed --run RUN --role STAGE --reason \"timed out\""}


# ---------------------------------------------------------------- gate

def moves_run(step):
    """Around the two steps that move a run: respect a stop by the owner, warn if the tool itself changed."""
    def guarded(run):
        mode = owner_mode(run.record)
        touched = note_project_changes(run)  # before the step, which may send the next worker
        if run.events:
            run._save()  # the step may end without saving: already decided, or stopped by the owner
        answer = card(run.state, mode) if mode == "stopped" else step(run) or card(run.state)
        late = workers.late_note([row for row in workers.overdue(run.record) if row["run"] == run.state["run"]])
        answer |= {"late": late} if late else {}  # still out; about one that has reported, the card itself speaks
        warning = " ".join(filter(None, (tool_changes(run.settings, run.state), touched)))
        return answer | ({"warning": warning + TELL_THE_OWNER} if warning else {})
    return guarded


@moves_run
def gate(run):
    """BUILD has ended: turn its working copy into a candidate commit and verify it."""
    state = run.state
    if state["stage"] != "build":
        return None  # already decided
    run.require_current()
    run.require_independent_reviewer()
    state["cancel"] = None
    again = state["recheck"]  # the same work as the last gate saw: remembered here, because later moves clear it
    result, problem = run.read_result(run.folder / "build", build_result_problem,
                                      lambda value: value["blocked"] or value["summary"])
    if problem:
        run.ask_again("build", problem)
        return run.commit()
    if result:
        run.received("build", short(result["blocked"] or result["summary"]), result=result)
    elif state["recheck"]:
        result = state["last_result"]
    else:
        return run.no_result()

    # Everything temporary lives in a folder of this call alone, so what a killed gate left behind,
    # or still holds open, cannot affect this one.
    for left_over in run.folder.glob("gate-*"):
        discard(left_over)
    scratch = run.folder / f"gate-{secrets.token_hex(3)}"
    scratch.mkdir()
    try:
        judge(run, result, scratch, again)
    finally:
        discard(scratch)
    return run.commit()


def judge(run, result, scratch, again=False):
    """Every hard rule, cheapest first. Ends in a repair, a hold, or a candidate handed to CHECK.
    `again` says that this work was judged before, so the owner's copy of it exists already."""
    state, settings, repo, task = run.state, run.settings, run.repo, run.task
    base, state["outside"] = state["base"], []
    tree = repo.snapshot(base, run.folder / "build", scratch / "index")
    unchanged = tree == repo.git("rev-parse", base + "^{tree}")
    # For the owner, before any rule can stop the gate: work that BUILD left and then called blocked exists nowhere else.
    # The candidate has this same tree. Work that was already rejected was kept when it first came.
    if not (unchanged or again or tree in state["seen"]):
        run.keep_change(tree)

    def refuse(findings, only_the_list=False):
        run.tell("gate", "helper", f"Not accepted, {len(findings)} finding(s)", findings=findings, tree=tree)
        if only_the_list:
            state["seen"].remove(tree)  # the same work may come back with a better list
            return run.correct(findings)
        run.repair(findings, "gate")

    if result["blocked"].strip():
        run.set_findings([], "")
        return run.park("BUILD could not proceed. " + result["blocked"].strip(), resume="build", work=not unchanged, why="blocked")
    state["last_result"] = result
    if unchanged:
        return refuse(["No change was made in the working copy."])
    if tree in state["seen"]:
        # What it was rejected for has to stay in sight: BUILD reads only the newest points.
        return refuse([SAME_AGAIN, *(text for _, text in open_findings(state) if text != SAME_AGAIN)])
    state["seen"].append(tree)
    message = f"{task['title']}\n\nTask {task['id']} revision {task['rev']}. Prepared by KazT3, not yet reviewed."
    candidate = commit(repo, tree, base, message)

    change = read_change(repo, settings, base, candidate)
    # Git follows a junction and takes the files behind it for plain files, so the modes do not show it. Only
    # changed paths are looked at: ignored folders such as node_modules may be full of links.
    change["links"] += [p for p in change["paths"] if p not in change["links"] and through_link(run.folder / "build", p)]
    if change["lines"] > settings["max_changed_lines"]:
        reason = (f"The change is {change['lines']} lines, above the limit of {settings['max_changed_lines']}. "
                  "Raise max_changed_lines in the settings and continue, or drop this and split the task.")
        run.set_findings([], "")
        run.tell("gate", "helper", reason, tree=tree)
        return run.park(reason, resume="gate", why="size")
    allowed = allowed_areas(state) + settings["test_paths"]
    state["outside"] = [p for p in change["paths"] if not matches(p, allowed)]
    others = others_files(settings, state, change)
    findings = scope_findings(repo, settings, base, candidate, change, state["outside"], others, message)
    # The owner may allow these like any path outside the areas: by naming the file.
    state["outside"] += [p for p in others if p not in state["outside"]]
    if findings:
        return refuse(findings)

    tests, named = changed_tests(settings, change, result["regression_tests"])
    if needs_regression(settings, task) and not named:
        # With no test in the change there is work to do; otherwise only the list has to name the right file.
        return refuse([regression_list_finding(settings, tests)], only_the_list=bool(tests))

    evidence = [f"Only allowed areas changed ({len(change['paths'])} files, {change['lines']} lines)."]
    findings = run_project_checks(run, candidate, change, tests, named, scratch, evidence)
    broken = findings and not_the_changes_fault(run, scratch)
    if broken:
        run.set_findings(findings, "gate")
        run.tell("gate", "helper", broken, findings=findings, tree=tree)
        return run.park(broken, resume="gate", why="check")
    if findings:
        return refuse(findings)

    ref = f"refs/kazt3/{task['id']}-r{task['rev']}"
    repo.git("update-ref", ref, candidate)
    state.update(candidate=candidate, ref=ref, evidence=evidence, changed=change["paths"], owner_accepted=[])
    run.set_findings([], "")
    run.tell("gate", "helper", "Passed", candidate=candidate, ref=ref, evidence=evidence, changed=change["paths"])
    run.hand_off("check", f"The gate passed: {len(change['paths'])} files, {change['lines']} lines. Ready for CHECK.")


def read_change(repo, settings, base, candidate):
    change = {"paths": [], "altered": [], "links": [], "removed_tests": [], "binary": [], "lines": 0}
    for row in repo.git("diff", "--raw", "--no-renames", "--no-abbrev", base, candidate).splitlines():
        meta, path = row.split("\t", 1)
        _, new_mode, _, _, status = meta.split()
        change["paths"].append(path)
        if status != "A":
            change["altered"].append(path)
        if new_mode not in ("100644", "100755", "000000"):
            change["links"].append(path)
        if status == "D" and matches(path, settings["test_paths"]):
            change["removed_tests"].append(path)
    for row in repo.git("diff", "--numstat", "--no-renames", base, candidate).splitlines():
        added, deleted, path = row.split("\t", 2)
        if added == "-":
            change["binary"].append(path)
        change["lines"] += sum(int(n) for n in (added, deleted) if n.isdigit())
    return change


def others_files(settings, state, change):
    """Files that were already in a shared area and were changed or deleted, unless the task names that very file."""
    named = {area.replace("\\", "/").removeprefix("./") for area in allowed_areas(state)}
    return [p for p in change["altered"] if task_list.in_shared(p, settings["shared_areas"]) and p not in named]


def shared_finding(settings, others):
    places = [place for place in settings["shared_areas"] if any(task_list.in_shared(p, [place]) for p in others)]
    return (f"{', '.join(places)} {'is' if len(places) == 1 else 'are'} shared: add your own file, do not change others'. "
            "Restore these: ")


def scope_findings(repo, settings, base, candidate, change, outside, others, message):
    guarded = [p for p in change["paths"] if matches(p, settings["protected"])]
    public = (repo.git("diff", "--no-ext-diff", "--no-textconv", "--text", base, candidate, raw=True) + message
              + "\n".join(change["paths"])).casefold()
    leaked = [w for w in settings["never_publish"] if w and w.casefold() in public]
    return [text + ", ".join(items[:20]) for text, items in (
        ("Links and nested repositories are not accepted: ", change["links"]),
        ("Outside the allowed areas, revert these: ", outside),
        ("Protected paths must not change: ", guarded),
        (shared_finding(settings, others), others),
        ("Existing tests were deleted: ", change["removed_tests"]),
        ("The change contains words that must never be published. Remove every mention of: ", leaked)) if items]


def needs_regression(settings, task):
    return bool(task["kind"] in settings["require_regression_for"] and settings["regression"])


def changed_tests(settings, change, listed):
    """(test files in the change, those of them that BUILD listed and the regression command can run)."""
    tests = [p for p in change["paths"] if matches(p, settings["test_paths"]) and p not in change["removed_tests"]]
    runnable = (settings["regression"] or {}).get("match")
    return tests, [p for p in listed if p in tests and (not runnable or matches(p, runnable))]


def regression_list_finding(settings, tests):
    runnable = settings["regression"].get("match")
    which = f" that the project's test command can run ({', '.join(runnable)})" if runnable else ""
    if not tests:
        return f"A fix needs a regression test. Add one under the project's test paths{which} and list it in regression_tests."
    return (f"List at least one regression test file{which} in regression_tests. It must be one you added or changed; test files in your "
            f"change: {', '.join(tests[:20])}. If none of them can be run, add one that can.")


def run_project_checks(run, candidate, change, tests, named, scratch, evidence):
    """Run the project's own commands on clean copies. Returns findings, adds to evidence."""
    settings, clean_copy = run.settings, scratch / "candidate"
    run.repo.export_with_history(candidate, clean_copy, scratch / "index")
    demanded = needs_regression(settings, run.task)
    if named and (demanded or worth_proving(settings, run.task)):
        findings = prove_regression(run, candidate, tests, named, clean_copy, scratch, evidence, demanded=demanded)
        if findings:
            return findings
    for item in settings["checks"]:
        if item.get("paths") and not any(matches(p, item["paths"]) for p in change["paths"]):
            continue
        code, out = run_command(expand(item["argv"], base=run.state["base"]), clean_copy, item.get("timeout", 900), settings)
        if code != 0:
            run.failed_check = (item, code, out)
            why = "timed out" if code is None else f"failed (exit {code})"
            return [f"Check \"{item['name']}\" {why} on a clean copy of your change:\n{out}"]
        evidence.append(f"Check \"{item['name']}\" passed on a clean copy.")
    return []


def without_details(text):
    """An output without what differs between two runs of the same thing: numbers, times and commit names."""
    return re.sub(r"\b[0-9a-f]{7,40}\b|\d+", "#", text)


def not_the_changes_fault(run, scratch):
    """Why the owner is asked about a failed check instead of BUILD, or an empty text.

    A check that says exactly the same about the untouched project does not judge the change: it cannot run here,
    or the project was already broken. No repair of BUILD would help. The owner is asked once in a run: a task may
    be meant to repair just that, and then BUILD gets the points like any others. A check that ran out of time is
    not run again, that would only cost the same time once more.
    """
    item, code, out = run.failed_check or ({}, None, "")
    asked = run.state.setdefault("checks_asked", [])
    if code is None or item["name"] in asked:
        return ""
    repo, base = run.repo, run.state["base"]
    # Two commits and a folder name of the same length as the change's own copy, so that a shortened output
    # begins at the same place.
    untouched, folder = commit(repo, repo.git("rev-parse", base + "^{tree}"), base, "Nothing changed"), scratch / "untouched"
    repo.export_with_history(untouched, folder, scratch / "index")
    again, said = run_command(expand(item["argv"], base=base), folder, item.get("timeout", 900), run.settings)
    if again != code or without_details(said.replace(folder.name, "candidate")) != without_details(out):
        return ""
    asked.append(item["name"])
    return (f"The check \"{item['name']}\" fails in the same way without this change, so BUILD cannot repair it: "
            + short(" ".join(out.split())[-300:], 300))


def worth_proving(settings, task):
    """Whether a test that the task does not demand is tried all the same.

    Only where the proof can matter: it is what lets work of a routine kind merge without the owner.
    """
    delivery = command_modules()[0].get("delivery")
    if not settings["regression"] or not hasattr(delivery, "options"):
        return False
    try:
        return task["kind"] in delivery.options(settings)["routine"]["kinds"]
    except Hold:  # wrong settings for publishing are said by `kaz check`, not by the gate
        return False


def prove_regression(run, candidate, tests, named, clean_copy, scratch, evidence, demanded=True):
    """A fix is proven by a test that fails on the base and passes on the candidate.

    When the task does not demand such a test, a listed file that proves nothing is no finding. BUILD
    was not told that its list is run, and the project's own checks still judge the work.
    """
    spec, settings, repo = run.settings["regression"], run.settings, run.repo
    command, timeout = expand(spec["argv"], named), spec.get("timeout", 600)
    code, out = run_command(command, clean_copy, timeout, settings)
    if code != 0:
        return ["The regression test does not pass on your change:\n" + out] if demanded else []

    # The base with only the candidate's test files added.
    index, before = scratch / "base-index", scratch / "base"
    base = run.state["base"]
    repo.git("read-tree", base, index=index)
    for path in tests:
        mode, _, blob = repo.git("ls-tree", candidate, "--", path).split("\t")[0].split()
        repo.git("update-index", "--add", "--cacheinfo", f"{mode},{blob},{path}", index=index)
    repo.export_with_history(commit(repo, repo.git("write-tree", index=index), base, "Only the tests"), before, scratch / "index")
    code, out = run_command(command, before, timeout, settings)
    # Where the settings say which exit codes mean a failed test, any other one means the test did not run at
    # all, for example because it imports what only the change brings. That is no proof.
    not_run = code not in (0, None) and bool(spec.get("fail_codes")) and code not in spec["fail_codes"]
    if (code in (0, None) or not_run) and not demanded:
        return []
    if code == 0:
        return ["The regression test also passes without your change, so it does not prove the fix. "
                "Make it fail on the original code."]
    if code is None:
        return ["The regression test timed out on the original code."]
    if not_run:
        return [f"The regression test could not run on the original code (exit {code}), so it proves nothing. It must run "
                f"there and fail on an assertion; import what is new inside the test.\n{out}"]
    evidence.append(f"{PROVEN_BY_TEST}: " + ", ".join(named))
    return []


# ---------------------------------------------------------------- verdict

@moves_run
def verdict(run):
    """CHECK or AUDIT has ended: read its verdict on the exact candidate it was given."""
    state, role = run.state, run.state["stage"]
    if role not in REVIEWS:
        return None  # already decided
    run.require_current()
    run.require_candidate_in_place()
    state["cancel"] = None
    candidate, source = state["candidate"], "review" if role == "check" else role
    result, problem = run.read_result(state["worker"]["folder"], lambda value: check_result_problem(value, candidate),
                                      lambda value: f"{value['verdict']}, {len(value['findings'])} finding(s)")
    if problem:
        run.ask_again(role, problem)
        return run.commit()
    if not result:
        return run.no_result()
    kind, findings = result["verdict"], result["findings"]
    run.received(role, f"{kind}, {len(findings)} finding(s)", result=result)
    run.tell("verdict", "helper", f"{kind} from {role.upper()} for {candidate[:10]}", candidate=candidate, findings=findings, role=role)
    if kind == "PASS":
        run.review_passed(role)
    elif kind == "FIX":
        run.repair(findings, source)
    else:
        run.set_findings(findings, source)
        run.park(f"{REVIEWED[source]} needs the owner's decision.", resume="build", why="review")
    return run.commit()


# ---------------------------------------------------------------- the owner's decisions

def nothing_decided(run, why):
    """Asked for a decision that changes nothing. Said plainly, so nobody believes it was recorded."""
    return run_card(run.settings, run.record, run.state) | {"recorded": False, "outcome": why}


def decide(run, *, reason, allow_areas=(), accept=(), criteria="", drop=False, want_audit=False):
    """Record what the owner decided and continue the run accordingly. The task list is not edited.

    With none of the choices, the owner's reason is the answer and a parked run tries again.
    """
    state, reason = run.state, " ".join(reason.split())
    require(reason, "Give the owner's reason with --reason")
    if state["stage"] in ("dropped", "superseded") or (state["stage"] == "verified" and not drop and not want_audit):
        return nothing_decided(run, f"Nothing to decide: this run is already {state['stage']}. Nothing was recorded.")
    if want_audit:
        return ask_for_audit(run, reason)
    worker = state["worker"]
    if drop:
        drop_run(run, reason)
    elif not apply_decision(run, reason, allow_areas, accept, criteria):
        if allow_areas or accept or criteria:
            return nothing_decided(run, "This was already decided. Nothing new was recorded.")
        return nothing_decided(run, "Nothing to decide: the run is not waiting for the owner. Nothing was recorded. "
                                    f"Its stage is {state['stage']}.")
    if worker and worker["ref"] and (state["worker"] is not worker or state["todo"] == "brief"):
        # Whatever it does now follows instructions that are no longer right.
        state["cancel"] = {"role": worker["role"], "worker_ref": worker["ref"]}
    run.commit()
    return run_card(run.settings, run.record, state)


def ask_for_audit(run, reason):
    """The owner wants a second look at this run's work, also when it was verified without one."""
    state = run.state
    if state.get("audit_asked") or state["stage"] == "audit" or (state.get("audited") and state["audited"] == state["candidate"]):
        return nothing_decided(run, "Nothing to decide: an audit of this run was already asked for, is going on or has passed. "
                                    "Nothing was recorded.")
    require_not_delivered(run)
    state["audit_asked"] = reason
    run.tell("decision", "owner", f"This run must be audited. {short(reason)}", reason=reason, audit=True)
    said = "Noted. AUDIT follows as soon as CHECK has passed."
    if state["stage"] == "verified":
        run.require_candidate_in_place()
        run.start_audit(audit.why_needed(run.settings, run.repo, state), "It was verified.")
        said = state["outcome"]
    run.commit()
    return card(state, owner_mode(run.record)) | {"outcome": said}


def require_not_delivered(run):
    out, batch = delivery_stages(run.record).get(run.state["run"], ("", ""))
    if run.state["stage"] == "verified" and out:
        raise Hold(f"{run.task['id']} is already {out} in batch {batch}.",
                   f"To take it out before the merge, run: kaz eject --batch {batch} --task {run.task['id']} --reason TEXT"
                   if out == "published" else "It is in the project, so nothing can be changed here. Run: kaz next", "orchestrator")


def drop_run(run, reason):
    require_not_delivered(run)
    run.give_up(f"Dropped by the owner: {reason}", reason)


def apply_decision(run, reason, allow_areas, accept, criteria):
    """Every decision but a drop. False when it changes nothing."""
    state, details = run.state, {"reason": reason}
    if allow_areas:
        details["areas"] = [a for a in map(clean_area, allow_areas) if a not in allowed_areas(state)]
        state["extra_areas"] += details["areas"]
        effective, what = bool(details["areas"]), "These areas may also change: " + ", ".join(allow_areas)
    elif accept:
        details["accepted"] = accept_findings(state, accept)
        effective, what = bool(details["accepted"]), "Accepted as it is, do not change it: " + " | ".join(details["accepted"])
    elif criteria:
        criteria = " ".join(criteria.split())
        details |= {"criteria": criteria, "criteria_before": state["task"]["criteria"]}
        effective, what = criteria != state["task"]["criteria"], "The acceptance criteria were changed to the text above"
        state["task"]["criteria"] = criteria
    else:
        effective, what = False, "Try again"
    if not effective and state["stage"] != "parked":
        return False
    state["decisions"].append(f"{what}. Owner's words: {reason}")
    run.tell("decision", "owner", f"{short(what)}. {short(reason)}", **details)
    if accept and not open_findings(state):
        run.require_candidate_in_place()
        if state["hold"]:
            state["starts"] = 0  # an audit may follow
        run.review_passed("audit" if state["findings_from"] == "audit" else "check", accepted=True)
    else:
        continue_after_decision(run, new_criteria=bool(criteria), again=not (allow_areas or accept or criteria))
    return True


def accept_findings(state, numbers):
    require(state["findings_from"] in REVIEWED and state["stage"] in ("parked", "build"),
            "Only an open finding of the reviewer can be accepted. A rule of the gate is changed in the settings or "
            "with --allow-area.")
    count = len(state["findings"])
    wrong = [str(n) for n in numbers if not 1 <= n <= count]
    require(not wrong, f"There is no finding {', '.join(wrong)}. They are numbered 1 to {count}")
    added = sorted(set(numbers) - set(state["accepted"]))
    texts = [state["findings"][n - 1] for n in added]
    state["accepted"] += added
    state["owner_accepted"] = state.get("owner_accepted", []) + texts
    return texts


def continue_after_decision(run, new_criteria, again):
    """`again`: the owner only wants another try, which also says that a provider at its limit can work again."""
    state, hold, provider = run.state, run.state["hold"], (run.state["hold"] or {}).get("provider")
    if hold:  # the owner has looked at it, so the limits count anew
        state.update(repairs=0, starts=0, unanswered=0, seen=[], rounds=[])
    if again and provider in workers.limited(run.record) and provider == role_spec(run.settings, hold["resume"])["instanceId"]:
        run.record.write([workers.works_again(provider)])
    now_allowed = any(matches(p, state["extra_areas"]) for p in state["outside"])
    candidate_waits = state["stage"] in REVIEWS or (hold and (state["findings_from"] in REVIEWED or hold["resume"] in REVIEWS))
    if new_criteria and candidate_waits:
        # The candidate was judged by the old text. It may already meet the new one.
        run.set_findings([], "")
        run.hand_off("check", "The owner changed the acceptance criteria. CHECK reviews the candidate again.")
    elif now_allowed or (hold and hold["resume"] == "gate"):
        run.check_same_work_again("The owner decided. BUILD's existing work is checked again.")
    elif hold:
        run.hand_off(hold["resume"], f"The owner decided. {hold['resume'].upper()} continues.")
    elif state["stage"] == "build" and state["worker"]:
        # BUILD already has the task: give it the new instructions, keep whatever it has done.
        worker = state["worker"]
        worker["brief"] = build_brief(run.settings, run.repo, state, Path(worker["folder"]))
        state.update(todo="brief", outcome="The owner decided. BUILD's instructions were updated.")
        run.tell("sent", "helper", "Updated instructions for BUILD", brief=worker["brief"], update=True)


def clean_area(area):
    path = area.strip().replace("\\", "/")
    require(path and not re.search(r"\s", path) and not task_list.unsafe_area(path),
            f"{area!r} is not a folder or file inside the project")
    return path.removeprefix("./")


# ---------------------------------------------------------------- reading the record

def list_or_nothing(settings):
    """The task list for reading answers. A list that is broken right now must not hide where the runs stand."""
    try:
        return task_list.load(settings["tasks"])
    except task_list.TaskError:
        return {}


def seen_now(state, tasks, delivered):
    """The state as it should be shown: verified work on an older revision will never be published."""
    if state["stage"] == "verified" and state["run"] not in delivered and is_outdated(state, tasks):
        return state | {"stage": "superseded",
                        "outcome": f"The list now asks for revision {tasks[state['task']['id']]['rev']}, so this will not be published."}
    return state


def is_postponed(state, tasks):
    task = tasks.get(state["task"]["id"])
    return bool(task) and task_list.effective_state(task) == "postponed"


def module_status(record, since=None):
    """What the command modules add to status and report."""
    found = {}
    for module in command_modules()[0].values():
        if hasattr(module, "status"):
            found |= module.status(record, since)
    return found


def held_step(run_id, task):
    """What to do about started work that the list does not want now. Never a command that its state refuses."""
    now = task_list.effective_state(task)
    if now == "postponed":
        return f"When the owner wants it again, run: kaz resume {task['id']}"
    if now == "done":
        return f"The list says it is done, so its open run is of no use. Run: kaz done {task['id']} --drop-run"
    return (f"When the owner wants it, they set it to ready in the KazT3 window. If they do not, run: kaz decide --run {run_id} --drop "
            "--reason TEXT")


def held_card(state, task, mode="running", full=False):
    """A started task that the owner has since postponed or finished in the list."""
    answer, worker, cancel = without_worker(card(state, mode, full)), state["worker"], state.get("cancel") or {}
    role, ref = (cancel["role"], cancel["worker_ref"]) if cancel.get("worker_ref") else (state["stage"], worker["ref"] if worker else "")
    step = held_step(state["run"], task)
    if ref:
        step = (f"Cancel its worker ({ref}) if it is still running. When it has ended, run: "
                f"{cancelled_command(state['run'], role)}. {step}")
    return answer | {"stage": "held", "outcome": held_by_list(state, task), "worker_ref": ref, "who_next": "orchestrator", "next": step}


def run_card(settings, record, state, full=False):
    """Where a run stands, also when the list has changed since."""
    tasks, mode = list_or_nothing(settings), owner_mode(record)
    if state["run"] in held_runs(record, tasks):
        return held_card(state, tasks[state["task"]["id"]], mode, full)
    return card(state, mode, full)


def status(settings, record, task_id=None):
    if task_id:
        return task_status(settings, record, task_id)
    mode, tasks, delivered = owner_mode(record), list_or_nothing(settings), delivery_stages(record)
    held = held_runs(record, tasks)
    latest = [seen_now(r, tasks, delivered) for r in {r["task"]["id"]: r for r in record.runs()}.values()]
    groups, counts = {}, {}
    for state in latest:
        stage = state["stage"]
        group = ("held" if state["run"] in held else "working" if stage in WORKING else
                 "postponed" if stage == "parked" and is_postponed(state, tasks) else stage)
        groups.setdefault(group, []).append(state)
        shown = stage if group == "working" else group
        counts[shown] = counts.get(shown, 0) + 1
    answer = {"mode": mode, "run_mode": run_mode(record), "counts": counts,
              "working": brief_list(card(r, mode) for r in groups.get("working", [])),
              "waiting_for_owner": brief_list(card(r) for r in groups.get("parked", [])),
              **publishing(settings, to_publish(tasks, activity(record, tasks)))}
    if "held" in groups:
        answer["held"] = brief_list(held_card(r, tasks[r["task"]["id"]], mode) for r in groups["held"])
    if "postponed" in groups:
        answer["postponed_with_work"] = [r["task"]["id"] for r in groups["postponed"]]
    others = [{"role": row["stage"], "run": row["run"], "worker_ref": row["worker_ref"]} for row in module_worker_rows(record)]
    if others:
        answer["other_workers"] = others
    if workers.limited(record):
        answer["provider_limits"] = sorted(workers.limited(record))
    cancels = pending_cancels(record, tasks)
    if cancels:
        answer["cancel"] = cancels
    late = workers.overdue(record)
    if late:
        answer |= {"overdue": late, "late": workers.late_note(late)}
    return answer | module_status(record) | {"who_next": "orchestrator", "next": "For the next step, run: kaz next"}


def task_status(settings, record, task_id):
    mode, tasks, delivered = owner_mode(record), list_or_nothing(settings), delivery_stages(record)
    runs = record.runs(task_id)
    if not runs:
        return {"task": task_id, "mode": mode} | not_started(settings, record, tasks, task_id)
    state = seen_now(runs[-1], tasks, delivered)
    answer = run_card(settings, record, state, full=True)
    if state["stage"] == "verified" and state["run"] in delivered:
        out, batch = delivered[state["run"]]
        answer |= {"delivery": f"{out} in batch {batch}",
                   "next": "Nothing more to do for this task." if out == "merged" else f"Run: kaz ci --batch {batch}"}
    late = workers.late_note([row for row in workers.overdue(record) if row["run"] == state["run"]])
    recent = [f"{rec.local_time(e['time'])} {e['actor']}: {short(e['summary'], 160)}" for e in record.events(task=task_id)[-6:]]
    return answer | ({"late": late} if late else {}) | {"mode": mode, "recent": recent}


def not_started(settings, record, tasks, task_id):
    if task_id not in tasks:
        return {"outcome": "This task has not been started, and it is not in the list.", "who_next": "orchestrator",
                "next": "Run: kaz list"}
    facts = activity(record, tasks)
    blocked = workers.why_no_build(settings, record)
    result = task_list.eligible(tasks, facts, settings, blocked=blocked).status[task_id]
    return {"title": tasks[task_id]["title"], "outcome": f"This task has not been started. {result['reason']}",
            **refusal_step(settings, tasks[task_id], result, facts, blocked)}


def since_time(date):
    try:
        return rec.day_start(date) if date else None
    except ValueError:
        raise Hold("--since needs a date like 2026-01-31") from None


def report(settings, record, since=None):
    start, tasks, delivered = since_time(since), list_or_nothing(settings), delivery_stages(record)
    runs = {r["run"]: seen_now(r, tasks, delivered) for r in record.runs()}
    starts = worker_starts(record, start)

    def row(state):
        return {"task": state["task"]["id"], "title": state["task"]["title"], "rev": state["task"]["rev"]}

    def rows(stage, kind):
        """Runs now in this stage that had this event in the period."""
        when = {e["run"]: e["time"] for e in record.events(since=start, kinds=(kind,)) if e["run"] in runs}
        return [(row(runs[run]) | {"when": rec.local_time(time)}, runs[run])
                for run, time in when.items() if runs[run]["stage"] == stage]

    parked_at = {e["run"]: rec.local_time(e["time"]) for e in record.events(kinds=("parked",))}
    return {
        "since": since or "the beginning", "mode": owner_mode(record),
        "achieved": [one | {"candidate": r["candidate"], "ref": r["ref"], "delivery": delivered.get(r["run"], ("not published",))[0],
                            "worker_starts": starts["by_task"].get(one["task"], 0)} for one, r in rows("verified", "verified")],
        # Whatever still waits is shown, however long ago it was parked.
        "waiting_for_owner": [row(r) | {"run": r["run"], "why": short(r["outcome"], 500), "since": parked_at[r["run"]]}
                              for r in runs.values() if r["stage"] == "parked" and not is_postponed(r, tasks)],
        "dropped": [one | {"why": short(r["outcome"])} for one, r in rows("dropped", "decision")],
        "superseded": [one | {"why": r["outcome"]} for one, r in rows("superseded", "verified")],
        "worker_starts": starts,
        "worker_times": workers.times(record, start),
        "who_next": "orchestrator", "next": "Tell the owner. To go on, run: kaz next",
    } | module_status(record, start or "")


def worker_starts(record, start):
    """Handoffs, plus the times a worker was started again for the same handoff."""
    by_task, by_provider = {}, {}
    for e in record.events(since=start, kinds=("sent", "worker")):
        if (e["kind"] == "sent" and not e["data"].get("update")) or e["data"].get("restart"):
            provider = e["data"].get("providerInstanceId", "not known")
            by_task[e["task"]] = by_task.get(e["task"], 0) + 1
            by_provider[provider] = by_provider.get(provider, 0) + 1
    return {"total": sum(by_task.values()), "by_task": by_task, "by_provider": by_provider}


def points_of(event, full):
    """What the gate, a reviewer or a blocked BUILD actually said."""
    data = event["data"]
    if event["kind"] in ("gate", "verdict"):
        found = data.get("findings", [])
    elif event["kind"] == "received" and event["actor"] == "build":
        found = [data.get("result", {}).get("blocked", "")]
    else:
        found = []
    return [f"{n}. {in_full(text) if full else short(text, 600)}" for n, text in enumerate(filter(str.strip, found), 1)]


def history(record, task_id=None, full=False, limit=None, kinds="", since=None):
    """One task's story in order, or everything that happened, newest first."""
    wanted = tuple(filter(None, (kind.strip() for kind in kinds.split(","))))
    unknown = [kind for kind in wanted if kind not in rec.KINDS]
    require(not unknown, f"There is no event kind {', '.join(unknown)}. The kinds are: {', '.join(sorted(rec.KINDS))}")
    require(limit is None or limit > 0, "--limit needs a number above 0")
    keys = (() if task_id else ("task",)) + ("rev", "run", "actor", "kind", "summary") + (("data",) if full else ())
    events = record.events(task=task_id, since=since_time(since), kinds=wanted, newest=limit or (None if task_id else 200))
    points = [points_of(e, full=bool(task_id)) for e in events]
    shown = [{"time": rec.local_time(e["time"])} | {k: e[k] for k in keys} | ({"findings": found} if found else {})
             for e, found in zip(events, points)]
    return {"task": task_id, "events": shown} if task_id else {"events": shown[::-1]}


def note(settings, record, text):
    """notes.md is the owner's to edit; the helper only adds lines to it."""
    text = " ".join(text.split())
    require(text, "The note is empty")
    path = Path(settings["home"]) / "notes.md"
    with lock(settings, "_notes"):  # two notes at once would each write the file back without the other's line
        existing = path.read_text(encoding="utf-8-sig", errors="replace") if path.exists() else "# Project notes\n"
        if f"- {text}" in existing.splitlines():
            return {"outcome": "This note was already there.", "file": str(path)}
        write_file(path, existing.rstrip("\n") + f"\n- {text}\n")
        record.write([rec.event("note", "owner", text)])
    return {"outcome": "Noted. Every later BUILD brief includes it.", "file": str(path)}


# ---------------------------------------------------------------- setup

def module_notes(settings):
    """What the owner should know about the project before work goes on, in plain sentences."""
    return [text for module in command_modules()[0].values() if hasattr(module, "notes") for text in module.notes(settings)]


def check(settings, record):
    tasks = task_list.load(settings["tasks"])
    base = target_tip(settings, Repo(settings["project"]))
    for module in command_modules()[0].values():
        if hasattr(module, "check_settings"):
            module.check_settings(settings)
    notes = module_notes(settings)
    return {"ok": True, "project": settings["project"], "target": settings["target"], "base": base,
            "tasks": len(tasks), "runnable": task_list.eligible(tasks, {}, settings).start,
            "roles": {k: v["instanceId"] + " / " + v["model"] for k, v in settings["roles"].items() if v and v.get("instanceId")},
            "audit": f"{settings['audit']}: {audit.WHEN[settings['audit']]}",
            "checks": [c["name"] for c in settings["checks"]], "regression": bool(settings["regression"]),
            **publishing(settings, to_publish(tasks, activity(record, tasks))), **({"notes": notes} if notes else {}),
            "who_next": "orchestrator", "next": "Tell the owner every note first. Run: kaz status" if notes else "Run: kaz status"}


def doctor(settings_path):
    """Look, change nothing. Each part is reported on its own, so one problem does not hide another."""
    def look(action):
        try:
            return action()
        except (Hold, task_list.TaskError, OSError, sqlite3.Error) as exc:
            return f"PROBLEM: {exc}"

    here = Path.cwd()
    answer = {
        "settings": "valid", "debug": debug_state(), "git": look(lambda: run_git(["version"], cwd=str(HERE)).strip()),
        "session_folder": str(here), "modules": module_health(),
        # What may influence an agent session started in this folder.
        "instruction_files": [str(folder / name) for folder in (here, *here.parents) for name in AGENT_FILES
                              if (folder / name).is_file()]}
    try:
        settings = load_settings(settings_path)
    except Hold as exc:
        return answer | {"settings": f"PROBLEM: {exc}"}
    answer["debug"] = debug_state()  # the settings may have turned it on
    answer["keep_exchanges"] = look(lambda: exchanges_state(settings))
    notes = look(lambda: module_notes(settings))
    programs = [item["argv"][0] for item in [*settings["checks"], settings["regression"]] if item]
    return answer | {
        "project": settings["project"], "target": look(lambda: target_branch(settings)),
        "tasks": look(lambda: f"{len(task_list.load(settings['tasks']))} in {settings['tasks']}"),
        "home": look(lambda: writable_home(settings)),
        "programs_not_found": sorted({p for p in programs if not shutil.which(expand([p])[0])}),
        "changed_since_start": look(lambda: changes_in_open_runs(settings)),
        "project_touched": look(lambda: touches_in_open_runs(settings)), **({"notes": notes} if notes else {})}


def debug_state():
    if not hasattr(debug, "call"):
        return "not installed: debug.py is missing beside kaz.py"
    if debug.on():
        return f"on, writing to {debug.place()}"
    return ('off. To turn it on: "Write a debug log" in the window\'s Settings, or "debug": true in the settings file, '
            "or the environment variable KAZT3_DEBUG=1 for one command")


def exchanges_state(settings):
    """Whether every worker's input and output is kept, where, and how much is there. Only names and sizes are looked at."""
    if not hasattr(exchanges, "size"):
        return "not installed: exchanges.py is missing beside kaz.py"
    place = exchanges.folder_in(settings["home"])
    runs, size = exchanges.size(place)
    holds = f"{place} holds {runs} run(s), {size / (1024 * 1024):.1f} MB"
    if exchanges.on():
        return f"on: every worker's input and output is kept, as it is. {holds}. kaz clean never deletes it"
    return ('off. To turn it on: "Keep every task\'s input and output" in the window\'s Settings, or "keep_exchanges": true '
            "in the settings file." + (f" {holds} from when it was on." if runs else ""))


def target_branch(settings):
    commit_id = Repo(settings["project"]).resolve(f"refs/heads/{settings['target']}^{{commit}}")
    require(commit_id, f"branch {settings['target']} does not exist in the project")
    return f"{settings['target']} at {commit_id[:10]}"


def writable_home(settings):
    place = Path(settings["home"])
    while not place.is_dir() and place != place.parent:  # not there yet: the first command creates it
        place = place.parent
    with tempfile.TemporaryFile(dir=place):
        return settings["home"]


def changes_in_open_runs(settings):
    if not record_path(settings).exists():
        return []
    with rec.Record(record_path(settings)) as record:
        found = [tool_changes(settings, r) for r in record.runs() if r["stage"] not in FINISHED]
    return [text for text in found if text]


def touches_in_open_runs(settings):
    """Every time a run found the project folder changed while a worker was out, for work that is neither merged
    nor given up. A verified candidate counts: it is what would be published next."""
    if not record_path(settings).exists():
        return []
    with rec.Record(record_path(settings)) as record:
        merged = {run for run, (stage, _) in delivery_stages(record).items() if stage == "merged"}
        watched = {r["run"] for r in record.runs() if r["stage"] not in ("dropped", "superseded")} - merged
        return [f"{e['task']}, run {e['run']}, {rec.local_time(e['time'])}: {e['summary']}"
                for e in record.events(kinds=("hold",)) if e["data"].get("project_touched") and e["run"] in watched]


# What projects call the one command that must pass before a push, the best name first. Only names that cannot mean
# anything else, such as a script that validates data: what is found takes the place of the usual test commands.
OWN_CHECK = ("prepush", "pre-push", "pre_push", "ci")


def own_python(root):
    """The Python of the project's own environment, or the one that runs KazT3."""
    for name in (".venv", "venv"):
        for place in ("Scripts/python.exe", "bin/python"):
            if (root / name / place).is_file():
                return (root / name / place).as_posix()
    return "{python}"


def shell():
    """The shell for .sh files. On Windows the one that comes with Git: `bash` alone may start another system."""
    found = Path(shutil.which("git") or "").parent.parent / "bin" / "bash.exe"
    return found.as_posix() if os.name == "nt" and found.is_file() else "bash"


def own_check(root, text, scripts, tool):
    """(name, command) of the check that the project itself runs before a push, or None.

    Whoever wrote it knows better than any guess what a change must pass. `text` reads a file of the project,
    `scripts` are those of its package.json and `tool` is what runs them.
    """
    runners = {".py": [own_python(root)], ".sh": [shell()], ".js": ["node"], ".mjs": ["node"],
               ".ps1": ["powershell" if os.name == "nt" else "pwsh", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File"]}
    for name in OWN_CHECK:
        for folder in ("scripts/", "script/", "tools/", "bin/", ""):
            for ending, runner in runners.items():
                path = folder + name + ending
                if (root / path).is_file():
                    # Without it such a command compares with a branch, and the clean copy has none.
                    base = ["--base", "{base}"] if re.search(r"""["'\s]--base\b""", text(path)) else []
                    return path, [*runner, path, *base]
    for name in OWN_CHECK:
        if scripts.get(name):
            return f"{tool} run {name}", [tool, "run", name]
    for file, runner in (("Makefile", "make"), ("justfile", "just")):
        for name in OWN_CHECK:
            if re.search(rf"(?m)^{name}\s*:(?!=)", text(file)):
                return f"{runner} {name}", [runner, name]
    # A hook of one plain command is that command. Anything longer is run as the script that it is.
    hook = ".husky/pre-push"
    lines = [line.strip() for line in text(hook).splitlines() if line.strip() and not re.match(r"\s*(#|\. )", line)]
    if len(lines) == 1 and not re.search(r"""[|&;<>$`"'\\(){}*?~=]""", lines[0]):
        return lines[0], lines[0].split()
    return (hook, [shell(), hook]) if lines else None


def detect(project):
    """Propose test commands by reading the project. Run at setup on the trusted branch;
    the owner confirms the result in settings. Never run on a worker's copy.

    The project's own check before a push comes first. The usual commands of its tools are only
    proposed when it has none."""
    root = Path(project)
    require(root.is_dir(), "Project folder does not exist")

    def text(name):
        try:
            return (root / name).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""

    checks, regression, test_paths, notes, python = [], None, [], [], own_python(root)
    py_files = ["pyproject.toml", "pytest.ini", "tox.ini", "setup.cfg", "setup.py", "requirements.txt"]
    if any((root / n).exists() for n in py_files):
        uses_pytest = (root / "pytest.ini").exists() or (root / "conftest.py").exists() or any(
            "pytest" in text(n) for n in py_files)
        if uses_pytest:
            checks.append({"name": "pytest", "argv": [python, "-m", "pytest", "-q"], "timeout": 1800})
            # pytest ends with 1 when tests failed; 2 and above mean it could not collect or run them.
            regression = {"argv": [python, "-m", "pytest", "-q", "{tests}"], "timeout": 600, "fail_codes": [1]}
        else:
            checks.append({"name": "unittest", "argv": [python, "-m", "unittest", "discover"], "timeout": 1800})
            regression = {"argv": [python, "-m", "unittest", "{tests}"], "timeout": 600}
        test_paths += ["tests/", "test/", "**/test_*.py", "**/*_test.py", "test_*.py"]
        if python == "{python}":
            notes.append("{python} is the interpreter that runs KazT3. If the project needs its own environment, "
                         "replace it with that environment's python.")
    scripts = {}
    tool = ("pnpm" if (root / "pnpm-lock.yaml").exists() else "yarn" if (root / "yarn.lock").exists()
            else "bun" if (root / "bun.lockb").exists() or (root / "bun.lock").exists() else "npm")
    if (root / "package.json").exists():
        with contextlib.suppress(ValueError, AttributeError):
            scripts = dict(json.loads(text("package.json")).get("scripts") or {})
        script = str(scripts.get("test") or "")
        if script and "no test specified" not in script:
            checks.append({"name": tool + " test", "argv": [tool, "test"], "timeout": 1800})
            if regression is None:
                regression = {"argv": [tool, "test", "--", "{tests}"], "timeout": 600}
            test_paths += ["**/*.test.*", "**/*.spec.*", "**/__tests__/**", "*.test.*", "*.spec.*"]
            notes.append("Dependencies must be installed where the checks run. Add an install step if needed.")
    if (root / "Cargo.toml").exists():
        checks.append({"name": "cargo test", "argv": ["cargo", "test"], "timeout": 3600})
        test_paths += ["tests/"]
    if (root / "go.mod").exists():
        checks.append({"name": "go test", "argv": ["go", "test", "./..."], "timeout": 1800})
        test_paths += ["**/*_test.go", "*_test.go"]
    if not checks and re.search(r"(?m)^test:", text("Makefile")):
        checks.append({"name": "make test", "argv": ["make", "test"], "timeout": 1800})
    own = own_check(root, text, scripts, tool)
    if own:
        name, argv = own
        usual = ", ".join(item["name"] for item in checks)
        checks = [{"name": name, "argv": argv, "timeout": 1800}]
        notes.insert(0, f"The project has a check of its own for before a push: {name}. It is proposed"
                        + (f" instead of the usual {usual}." if usual else "."))
        if "--base" not in argv:
            notes.append("It runs on a copy without branches. If it compares with a branch such as origin/main, give it "
                         "{base} there instead.")
    elif (root / ".pre-commit-config.yaml").exists():
        checks.append({"name": "pre-commit", "argv": ["pre-commit", "run", "--from-ref", "{base}", "--to-ref", "HEAD"],
                       "timeout": 900})
        notes.append("The project's own pre-commit rules are among the checks. The program pre-commit must be installed.")
    for name in ("lefthook.yml", "lefthook.yaml", ".lefthook.yml"):
        if not own and (root / name).exists():
            notes.append(f"{name} says what the project runs before a push. Enter those commands here.")
    hints = []
    for flow in sorted((root / ".github" / "workflows").glob("*.y*ml")) if (root / ".github/workflows").is_dir() else []:
        for line in flow.read_text(encoding="utf-8", errors="replace").splitlines():
            found = re.match(r"\s*(?:-\s*)?run:\s*(.+)", line)
            if found and re.search(r"test|pytest|lint|check|tsc|ruff|mypy", found.group(1), re.I):
                hints.append(f"{flow.name}: {found.group(1).strip()[:160]}")
    if not checks:
        notes.append("No test command was recognised. Enter the one that the project's own rules or CI use.")
    return {"checks": checks, "regression": regression, "test_paths": sorted(set(test_paths)),
            "ci_hints": hints[:40], "notes": notes}


def _force_remove(func, path, _):
    os.chmod(path, 0o700)
    func(path)


def remove_tree(folder):
    """Delete a folder, read-only files included, as Git leaves them on Windows."""
    shutil.rmtree(folder, onexc=_force_remove)


def work_folder(settings, name):
    return Path(settings["home"]) / "work" / name


def _reset(folder):
    if folder.exists():
        remove_tree(folder)
    folder.mkdir(parents=True)


def discard(folder):
    """Remove a temporary folder if possible. A program that still holds it open is no reason to fail."""
    with contextlib.suppress(OSError):
        remove_tree(folder)


# ---------------------------------------------------------------- command modules

def command_modules():
    """({name: module}, {name: what is wrong}) for the optional modules beside this file."""
    ready, broken = {}, {}
    for name in MODULES:
        if not (HERE / f"{name}.py").is_file():
            continue
        try:
            module = importlib.import_module(name)
            for command, (add_arguments, handler) in module.COMMANDS.items():
                require(callable(add_arguments) and callable(handler), f"{command} is not complete")
            ready[name] = module
        except Exception as exc:  # whatever is wrong in there, the other commands must keep working
            broken[name] = f"PROBLEM: {type(exc).__name__}: {exc}"
    return ready, broken


def module_health():
    ready, broken = command_modules()
    return {name: "ready" if name in ready else broken.get(name, "not installed") for name in MODULES}


def add_module_commands(commands):
    for module in command_modules()[0].values():
        for name, (add_arguments, handler) in module.COMMANDS.items():
            if name in commands.choices:
                continue  # the commands of this file cannot be replaced
            command = commands.add_parser(name, help=getattr(module, "HELP", {}).get(name))
            add_settings_option(command)
            add_arguments(command)
            command.set_defaults(module_handler=handler)


# ---------------------------------------------------------------- command line

def add_settings_option(command):
    # Left out here, a value given before the command stays in force.
    command.add_argument("--settings", default=argparse.SUPPRESS, help="the settings file")


def parse_arguments(argv):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command != "detect" and not args.settings:
        parser.error("--settings is required")
    return args


def build_parser():
    parser = argparse.ArgumentParser(prog="kaz")
    parser.add_argument("--settings", help="the settings file; also accepted after the command")
    commands = parser.add_subparsers(dest="command", required=True)

    def add(name, handler, help_text):
        command = commands.add_parser(name, help=help_text)
        add_settings_option(command)
        command.set_defaults(handler=handler)
        return command

    add("next", lambda s, r, a: next_tasks(s, r), "what can start now, and why the rest cannot")
    add("list", lambda s, r, a: list_tasks(s, r), "the whole task list as text")
    add_list_edits(add)
    add_run_commands(add)

    command = add("pause", lambda s, r, a: pause(r, a.stop), "start nothing new")
    command.add_argument("--stop", action="store_true", help="also stop the running work")
    add("continue", lambda s, r, a: lift_pause(r), "lift a pause or a stop")
    command = add("mode", lambda s, r, a: set_mode(r, a.wanted), "show or set whether tasks start without asking")
    choice = command.add_mutually_exclusive_group()
    choice.add_argument("--run-until-blocked", dest="wanted", action="store_const", const="run_until_blocked")
    choice.add_argument("--single", dest="wanted", action="store_const", const="single")
    add("overdue", lambda s, r, a: overdue(r), "workers that are over their time")
    command = add("status", lambda s, r, a: status(s, r, a.task), "where the runs stand")
    command.add_argument("--task", metavar="ID")
    command = add("report", lambda s, r, a: report(s, r, a.since), "what was achieved and what it cost")
    command.add_argument("--since", metavar="YYYY-MM-DD")
    command = add("history", lambda s, r, a: history(r, a.task, a.full, a.limit, a.kinds, a.since),
                  "the story of one task, or without --task the latest of everything")
    command.add_argument("--task", metavar="ID")
    command.add_argument("--limit", type=int, metavar="N", help="only the newest N (200 without --task)")
    command.add_argument("--kinds", default="", metavar="A,B", help="only these kinds of events")
    command.add_argument("--since", metavar="YYYY-MM-DD")
    command.add_argument("--full", action="store_true", help="include every brief and result")
    command = add("note", lambda s, r, a: note(s, r, a.text), "remember something about the project")
    command.add_argument("text")
    add("check", lambda s, r, a: check(s, r), "validate settings and task list")

    # These two must work before there are valid settings, so they get neither settings nor record.
    command = commands.add_parser("doctor", help="show what the tool sees")
    add_settings_option(command)
    command.set_defaults(alone=lambda a: doctor(a.settings))
    command = commands.add_parser("detect", help="propose test commands for a project")
    command.add_argument("--project", required=True)
    command.set_defaults(alone=lambda a: detect(a.project))
    add_module_commands(commands)
    return parser


def add_list_edits(add):
    def add_edit(name, what, edit, help_text):
        def handler(settings, record, args):
            return edit_list(settings, record, args, what(args), lambda book: edit(book, args))
        command = add(name, handler, help_text)
        command.add_argument("task", metavar="ID")
        return command

    command = add_edit("postpone", lambda a: f"Postponed until {a.until}" if a.until else "Postponed",
                       lambda book, a: book.postpone(a.task, a.until), "set a task aside")
    command.add_argument("--until", metavar="YYYY-MM-DD", help="the day it returns by itself")
    command = add("resume", resume, "bring a postponed task back")
    command.add_argument("task", metavar="ID")
    command = add_edit("move", lambda a: f"Moved before {a.before}", lambda book, a: book.move(a.task, a.before),
                       "change the order")
    command.add_argument("--before", metavar="ID", required=True)
    command = add_edit("skip", lambda a: "Skipped, with everything that needs it" if a.cascade else "Skipped",
                       lambda book, a: book.skip(a.task, a.cascade), "leave a task out until it is resumed")
    command.add_argument("--cascade", action="store_true", help="also everything that needs it")
    command = add("done", mark_done, "mark a task as finished")
    command.add_argument("task", metavar="ID")
    command.add_argument("--drop-run", action="store_true", help="also give up its open run")


def add_run_commands(add):
    def add_for_run(name, step, help_text):
        def handler(settings, record, args):
            with open_run(settings, record, args.run) as run:
                return step(run, args)
        command = add(name, handler, help_text)
        command.add_argument("--run", required=True)
        return command

    command = add("prepare", lambda s, r, a: prepare(s, r, a.task, a.reuse, a.force), "start a task")
    command.add_argument("--task", metavar="ID", required=True)
    command.add_argument("--reuse", metavar="RUN", help="continue from the working copy of an earlier run")
    command.add_argument("--force", action="store_true", help="the owner wants it now although kaz next says no")

    def sent(settings, record, args):
        if args.role in MODULE_ROLES:
            return remember_module_worker(settings, record, args.role, args.run, args.ref)
        with open_run(settings, record, args.run) as run:
            return remember_worker(run, args.role, args.ref)

    command = add("sent", sent, "remember which worker was started")
    command.add_argument("--run", required=True)
    command.add_argument("--role", required=True, choices=WORKING + MODULE_ROLES)
    command.add_argument("--ref", required=True, help="how to find the worker again, such as its task id")

    def failed(settings, record, args):
        if args.role in MODULE_ROLES:
            return module_worker_failed(settings, record, args.role, args.run, args.reason, args.provider_limit)
        with open_run(settings, record, args.run) as run:
            return worker_failed(run, args.role, args.reason, args.provider_limit)

    def cancelled(settings, record, args):
        if args.role in MODULE_ROLES:
            return module_worker_cancelled(settings, record, args.role, args.run)
        with open_run(settings, record, args.run) as run:
            return worker_cancelled(run, args.role)

    command = add("cancelled", cancelled, "a worker that was to be cancelled has ended")
    command.add_argument("--run", required=True)
    command.add_argument("--role", required=True, choices=WORKING + MODULE_ROLES)

    command = add("failed", failed, "a worker could not do its work")
    command.add_argument("--run", required=True)
    command.add_argument("--role", required=True, choices=WORKING + MODULE_ROLES)
    command.add_argument("--reason", required=True, help="what happened, such as the provider's own message")
    command.add_argument("--provider-limit", action="store_true", help="the provider refuses work for now, such as a quota")

    add_for_run("gate", lambda run, a: gate(run), "verify BUILD's work")
    add_for_run("verdict", lambda run, a: verdict(run), "read the reviewer's result")

    command = add_for_run("decide", lambda run, a: decide(
        run, reason=a.reason, allow_areas=a.allow_area or (), accept=a.accept_finding or (), criteria=a.criteria or "",
        drop=a.drop, want_audit=a.audit), "record the owner's decision")
    choice = command.add_mutually_exclusive_group(required=True)
    choice.add_argument("--allow-area", nargs="+", action="extend", metavar="PATH", help="this run may also change these")
    choice.add_argument("--accept-finding", nargs="+", action="extend", type=int, metavar="N", help="fine as it is")
    choice.add_argument("--criteria", metavar="TEXT", help="new acceptance criteria for this run")
    choice.add_argument("--continue", action="store_true", help="try again with the owner's answer")
    choice.add_argument("--drop", action="store_true", help="give this run up")
    choice.add_argument("--audit", action="store_true", help="a second reviewer must look at this run's work too")
    command.add_argument("--reason", required=True, help="the owner's words")


def record_path(settings):
    return Path(settings["home"]) / "record.db"


def open_record(settings):
    """The record as a context manager, for commands that live in a module."""
    return rec.Record(record_path(settings))


def stopped(settings, args, exc):
    """The answer when a command could not do its work. Recorded when there is a record to use."""
    hold = exc if isinstance(exc, Hold) else Hold(str(exc))
    reason, batch = str(hold), getattr(args, "batch", None)
    task, rev, run_id = getattr(args, "task", None), None, getattr(args, "run", None)
    answer = ({"task": task} if task else {}) | ({"batch": batch} if batch else {})
    if settings:
        with contextlib.suppress(sqlite3.Error, OSError), rec.Record(record_path(settings)) as record:
            state = record.run(run_id) if run_id else None
            if state:
                task, rev = state["task"]["id"], state["task"]["rev"]
                answer = {"task": task, "title": state["task"]["title"], "rev": rev, "run": run_id}
            record.write([rec.event("hold", "helper", reason, task=task, rev=rev, run=run_id,
                                    data={"command": args.command} | ({"batch": batch} if batch else {}))])
    return answer | {"stage": "hold", "outcome": reason, "who_next": hold.who, "next": hold.next}


def answer_to(args):
    """The answer to one command. With the debug log on, its start, its end and an unexpected error are written there."""
    if not hasattr(debug, "call"):
        return _answer_to(args)
    began = debug.command_starts(args.command, vars(args))
    try:
        answer = _answer_to(args)
        debug.command_ends(args.command, began, answer)
        return answer
    except Exception:
        debug.failure(f"kaz {args.command}", began)
        raise
    finally:
        debug.forget_start()  # nothing may wait for the next command's settings


def _answer_to(args):
    settings = None
    try:
        if hasattr(args, "alone"):
            return args.alone(args)
        settings = load_settings(args.settings)
        if hasattr(args, "module_handler"):
            return args.module_handler(settings, args)
        with open_record(settings) as record:
            return args.handler(settings, record, args)
    except Busy:
        return {"stage": "busy", "outcome": "Another command is still working on this.", "who_next": "orchestrator",
                "next": "Wait, then run the same command again."}
    except Hold as exc:
        return stopped(settings, args, exc)
    except task_list.NoList as exc:
        # Only the list in use is made by the window or `kaz import`. Another file, such as a draft given to SCOUT, is not.
        if settings and os.path.normcase(str(exc.path)) == os.path.normcase(str(settings["tasks"])):
            return stopped(settings, args, Hold(" ".join(exc.problems), NO_LIST_STEP))
        return stopped(settings, args, f"There is no file at {exc.path}.")
    except task_list.TaskError as exc:
        return stopped(settings, args, " ".join(exc.problems))
    except OSError as exc:
        return stopped(settings, args, f"A file could not be used: {exc}")
    except sqlite3.Error as exc:
        return stopped(None, args, f"The record in the home folder cannot be used: {exc}")


def speak_utf8():
    """Titles and findings may use any script, whatever the code page of the console. What UTF-8 cannot hold
    is written as \\udXXX, which is still correct JSON."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")


def main(argv=None):
    speak_utf8()
    json.dump(answer_to(parse_arguments(argv)), sys.stdout, ensure_ascii=False, indent=1)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
