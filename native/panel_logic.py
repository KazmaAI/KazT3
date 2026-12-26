"""Everything the KazT3 window decides or writes, kept free of widgets so it can be tested.

The window never starts or supervises work. It prepares a setup and asks the helper (`kaz.py`,
always as a separate process) to change the task list, so every change is on record. It writes the
list itself, through `intake`, only for a first or replacing import and to split or drop a draft.
Standard library only.
"""
from __future__ import annotations

import contextlib
import copy
import datetime as dt
import hashlib
import json
import os
import re
import shlex
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
# Isolated mode (python -I) does not put the script's own folder on the import path.
sys.path.insert(0, str(HERE))
import intake  # noqa: E402
import minimum  # noqa: E402
import record as rec  # noqa: E402
import tasks as tasklist  # noqa: E402
from tasks import NoList, TaskError  # noqa: E402

MIN_PYTHON = minimum.MINIMUM_PYTHON
PUBLISH_GIT = (2, 40)  # combining tasks into one batch needs `git merge-tree --merge-base`
CLEAN_INSTANCE = "kazOrchestrator"
CLEAN_NAME = "KazT3 Orchestrator"
ROLES = ("orchestrator", "build", "check", "scout", "audit")
OPTIONAL_ROLES = ("scout", "audit")
ROLE_HELP = {
    "orchestrator": "Passes work around and reports to you. It never writes or reviews code.",
    "build": "Writes the change in its own private copy of the project.",
    "check": "Reviews BUILD's change. Must be a different provider from BUILD.",
    "scout": "Optional. Reads your project and proposes “Done when” and areas for draft tasks. With no "
             "provider here, CHECK's provider and model are used.",
    "audit": "Optional. A second review after CHECK for some tasks (see below). With no provider here, another "
             "worker with CHECK's provider and model does it.",
}
# when AUDIT looks: what is saved -> (the choice, what it means)
AUDIT_CHOICES = {
    "risk": ("For risky work (default)", "Only when a task is marked risky, or its change touches sensitive files "
             "(sign-in, security, dependencies, build, database) or is bigger than a routine change."),
    "always": ("For every task", "Every task gets the second review after CHECK, which costs one more worker start "
               "per task."),
    "never": ("Never by itself", "No audit unless you ask the Orchestrator for one for a particular task."),
}
TIMEOUTS = {"build": "45 minutes", "check": "20 minutes", "scout": "45 minutes", "audit": "20 minutes"}
TIME_LIMIT_HELP = ("The time limit is a reminder and stops no work. A worker that takes longer is shown as late and goes on. "
                   "Only one that is over twice its limit, has changed no file for 15 minutes and shows nothing new in "
                   "its thread is started again, and BUILD then goes on from the files it had.")
TIME_SUGGESTIONS = ["20 minutes", "45 minutes", "1 hour", "1 hour 30 minutes", "2 hours"]
ACCESS_CHOICES = {"full-access": "Full access", "auto": "Auto", "auto-accept-edits": "Accept edits only",
                  "approval-required": "Ask each time"}

# Used when T3 has not written its own list yet (see t3_models). Every field stays free text.
MODEL_SUGGESTIONS = {
    "claudeAgent": ["claude-sonnet-5-6", "claude-opus-5-6", "claude-haiku-5-5", "claude-fable-5-2",
                    "claude-sonnet-5-5", "claude-opus-5-5"],
    "codex": ["gpt-6.3-astra", "gpt-6.2-sol", "gpt-6.1-terra", "gpt-6-luna", "gpt-5.6-luna"],
    "antigravity": ["gemini-3.8-flash", "gemini-4-argon", "gemini-4-carbon"],
}
EFFORT_OPTION = {"claudeAgent": "effort", "codex": "reasoningEffort"}
EFFORT_LEVELS = {"claudeAgent": ["", "low", "medium", "high", "xhigh", "max"],
                 "codex": ["", "low", "medium", "high", "xhigh"]}
# What providers call the effort of a model. T3 passes an option on by exactly this id.
EFFORT_IDS = ("effort", "reasoningEffort", "thought_level", "variant")
# command name -> the T3 driver it serves
PROVIDER_CLIS = {"claude": "claudeAgent", "codex": "codex", "agy": "antigravity", "grok": "grok",
                 "opencode": "opencode", "cursor-agent": "cursor"}

INSTRUCTION_FILES = ("CLAUDE.md", "CLAUDE.local.md", "AGENTS.md", ".claude", ".agents", ".mcp.json")
PUBLISH_CHOICES = {"batch": "Ask me once for each batch", "task": "Ask me for every task",
                   "auto": "Publish without asking"}
PUBLISH_ALIASES = {"per_batch": "batch", "per_task": "task", "automatic": "auto"}  # the helper takes these too
MERGE_METHODS = {"merge": "Merge commit (keeps every commit)", "squash": "Squash into one commit",
                 "rebase": "Rebase (commits added on top)"}
ROUTINE_KINDS = {"fix": "Fixes", "finish": "Finishing unfinished work"}
PROOF_KINDS = {"fix": "Fixes", "finish": "Finishing tasks", "new": "New features"}
STATE_WORDS = {"ready": "Ready", "needs_you": "Needs you", "not_set_up": "Not set up"}
# The owner's words the helper keeps with an edit made here. It is the owner acting.
OWNER_SAID = "Changed in the KazT3 window"
IMPORT_SAID = "Imported in the KazT3 window"
# Folder names that projects use for one new file per change. A match is only ever a suggestion.
SHARED_NAMES = ("changelog.d", "changes", "news.d", "newsfragments", ".changeset")
SHARED_HELP = ("Folders where every task adds its own new file, such as a changelog folder: tasks that only meet there "
               "can run at the same time, and a worker may only add files there. One per line.")


class SetupError(Exception):
    """A problem the user can act on. The message says what to do next."""


# ---------------------------------------------------------------- where things are

@dataclass
class Env:
    """The parts of the computer the window looks at, so tests can point them somewhere else."""

    user_home: Path
    pointer: Path        # one line naming the home folder: the only thing kept outside it
    t3_settings: Path
    environ: dict = field(default_factory=dict)
    which: object = shutil.which

    @classmethod
    def default(cls):
        environ = dict(os.environ)
        home = Path.home()
        config = Path(environ.get("APPDATA") or home / ".config")
        t3_home = Path(environ.get("T3CODE_HOME") or home / ".t3")
        return cls(home, config / "KazT3" / "home.txt", t3_home / "userdata" / "settings.json", environ)


def slashed(path):
    return str(path).replace("\\", "/")


def write_atomic(path, data):
    """Replace a file in one step, so a crash never leaves half a file behind."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data.encode("utf-8") if isinstance(data, str) else data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


def _save_text(path, text, what):
    try:
        write_atomic(path, text)
    except OSError as exc:
        raise SetupError(f"{what} could not be saved to {path}: {exc}. Check that the folder is not "
                         "read-only and that no other program has the file open, then try again.") from None


def _read_json(path):
    """The object in a JSON file, or None if the file is missing."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise SetupError(f"{path} cannot be read: {exc}. Fix or remove that file, then try again.") from None
    if not isinstance(data, dict):
        raise SetupError(f"{path} does not hold settings. Fix or remove that file, then try again.")
    return data


def read_pointer(env):
    try:
        text = env.pointer.read_text(encoding="utf-8-sig").strip()
    except (OSError, UnicodeDecodeError):
        return None
    return Path(text) if text else None


def write_pointer(env, home):
    _save_text(env.pointer, str(home) + "\n", "The location of your KazT3 folder")


THEME_CHOICES = ("system", "dark", "light")


def read_theme(env):
    """The look the owner chose: system (follow Windows), dark or light. Kept beside the note of the folder."""
    try:
        text = env.pointer.with_name("theme.txt").read_text(encoding="utf-8-sig").strip()
    except (OSError, UnicodeDecodeError):
        return "system"
    return text if text in THEME_CHOICES else "system"


def write_theme(env, choice):
    if choice not in THEME_CHOICES:
        raise SetupError("The look must be system, dark or light.")
    _save_text(env.pointer.with_name("theme.txt"), choice + "\n", "Your choice of look")


# ---------------------------------------------------------------- what the computer has

def _quiet():
    """Keep a console from flashing up behind the window."""
    return {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}


def _version_of(command):
    try:
        done = subprocess.run([command, "--version"], capture_output=True, text=True, timeout=15,
                              encoding="utf-8", errors="replace", **_quiet())
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout.strip().splitlines()[0] if done.returncode == 0 and done.stdout.strip() else ""


def t3_command(env):
    """The `t3` command line tool, which the desktop app writes into its own folder."""
    found = env.which("t3")
    if found:
        return found
    for name in ("t3.cmd", "t3"):
        candidate = env.user_home / ".t3" / "bin" / name
        if candidate.is_file():
            return str(candidate)
    return None


def find_t3(env):
    """Where T3 Code is installed, or None. Looks only in the usual places and on PATH."""
    places = []
    local = env.environ.get("LOCALAPPDATA")
    if local:
        places.append((Path(local) / "Programs" / "t3code", "T3 Code*.exe"))
    for key in ("ProgramFiles", "ProgramFiles(x86)"):
        if env.environ.get(key):
            places.append((Path(env.environ[key]) / "t3code", "T3 Code*.exe"))
            places.append((Path(env.environ[key]) / "T3 Code", "T3 Code*.exe"))
    if sys.platform == "darwin":
        places += [(Path("/Applications"), "T3 Code*.app"), (env.user_home / "Applications", "T3 Code*.app")]
    for folder, pattern in places:
        matches = [p for p in folder.glob(pattern) if not p.name.startswith("Uninstall")] if folder.is_dir() else []
        if matches:
            return str(sorted(matches)[0])
    return t3_command(env)


def provider_clis(env):
    return {name: path for name in PROVIDER_CLIS if (path := env.which(name))}


def _item(key, name, state, detail, purpose, how=""):
    return {"id": key, "name": name, "state": state, "detail": detail, "purpose": purpose, "how": how}


def python_item(version=None):
    """Whether this Python will do, in the words of `minimum`, which is the one place that decides."""
    version = tuple(version or sys.version_info[:3])
    problem = minimum.problem(version)
    return _item("python", "Python", "needs_you" if problem else "ready",
                 problem or "Version " + ".".join(map(str, version)),
                 "Runs this window and the helper that keeps the rules.",
                 "Install the newest Python from python.org, then start KazT3 again." if problem else "")


def prerequisites(env):
    """Read-only look at what KazT3 needs. Nothing is installed or changed."""
    items = [python_item()]
    git = env.which("git")
    found = _version_of(git) if git else ""
    version = re.search(r"(\d+)\.(\d+)", found)
    old = bool(version) and (int(version[1]), int(version[2])) < PUBLISH_GIT
    items.append(_item("git", "Git", "ready" if found else "needs_you", found or "Not found",
                       "Gives every worker its own private copy of your project and keeps accepted work.",
                       "Install Git from git-scm.com, then press Check again." if not found else
                       f"Publishing needs Git {PUBLISH_GIT[0]}.{PUBLISH_GIT[1]} or newer. Update it from "
                       "git-scm.com before you publish." if old else ""))
    t3 = find_t3(env)
    items.append(_item("t3", "T3 Code", "ready" if t3 else "needs_you", t3 or "Not found",
                       "The desktop app where the Orchestrator runs and starts the workers.",
                       "" if t3 else "Download it from t3.codes/download (or: winget install "
                                     "T3Tools.T3Code), open it once, then press Check again."))
    found = provider_clis(env)
    drivers = {PROVIDER_CLIS[name] for name in found} | {one["driver"] for one in read_t3_instances(env.t3_settings)}
    listed = ", ".join(found) or "none found"
    enough = len(drivers) >= 2
    items.append(_item("providers", "AI providers", "ready" if enough else "needs_you",
                       f"Command line tools found: {listed}",
                       "BUILD and CHECK must come from two different providers. Sign-in is managed by each "
                       "tool and by T3 (Settings, then Providers).",
                       "" if enough else "Install and sign in to a second one, for example Claude Code "
                                         "(claude auth login) and Codex CLI (codex login)."))
    return items


# ---------------------------------------------------------------- providers and models

def read_t3_instances(path):
    """Provider instance ids and their drivers from T3's settings. Nothing else is read out."""
    try:
        instances = json.loads(Path(path).read_text(encoding="utf-8-sig"))["providerInstances"]
        return [{"id": str(key), "driver": str(value["driver"])}
                for key, value in instances.items() if isinstance(value, dict) and value.get("driver")]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return []


def instance_choices(env):
    """{instance id: driver} for the provider drop-downs: T3's own list plus the usual built-in ids."""
    choices = {one["id"]: one["driver"] for one in read_t3_instances(env.t3_settings)}
    for name in provider_clis(env):
        driver = PROVIDER_CLIS[name]
        if driver not in choices.values():  # T3's built-in instance is named after its driver
            choices[driver] = driver
    choices.setdefault(CLEAN_INSTANCE, "claudeAgent")
    return choices


def driver_of(instance_id, choices):
    return choices.get(instance_id) or (instance_id if instance_id in MODEL_SUGGESTIONS else "")


def t3_models(env, instance_id, choices):
    """{model: (id of its effort option or "", [efforts])} as T3 offers them for this provider, or {}.

    T3 keeps a file for each instance beside its settings. An instance it has not started yet has none,
    so another one of the same provider stands in. That file is T3's own business: whatever cannot be
    read as expected is left out, and the built-in suggestions take over.
    """
    driver = driver_of(instance_id, choices)
    same = [key for key, one in choices.items() if driver and one == driver and key != instance_id]
    for name in (instance_id, *same):
        if not re.fullmatch(r"[\w-]+", name):
            continue
        try:
            path = env.t3_settings.parent.parent / "caches" / f"{name}.json"
            found = {str(one["slug"]): _effort_of(one) for one in json.loads(path.read_text(encoding="utf-8-sig"))["models"]}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
        if found:
            return found
    return {}


def _effort_of(model):
    for option in (model.get("capabilities") or {}).get("optionDescriptors") or []:
        if option.get("id") in EFFORT_IDS and option.get("type") == "select":
            levels = [str(one["id"]) for one in option.get("options") or []]
            return option["id"], [level for level in levels if level != "t3:default"]  # the same as leaving it empty
    return "", []


def effort_choices(models, model, driver):
    """(id of the effort option, what the drop-down offers) for one model. The empty one is the model's own default."""
    if model in models:
        option, levels = models[model]
        return option, ["", *levels]
    return "", EFFORT_LEVELS.get(driver, [""])


# Words whose usual spelling is more than a capital first letter.
NAME_WORDS = {"gpt": "GPT", "oss": "OSS", "ai": "AI", "xai": "xAI", "zai": "ZAI", "glm": "GLM", "vl": "VL",
              "opencode": "OpenCode", "openai": "OpenAI", "deepseek": "DeepSeek", "githubcopilot": "GitHubCopilot"}


def shown_name(ident):
    """A provider's or model's id as the window shows it: gpt-6.3-astra becomes GPT-6.3-Astra.

    Only capitals change, never a character, so `real_name` always finds the way back.
    """
    return re.sub(r"[A-Za-z]+", lambda word: NAME_WORDS.get(word[0].casefold(), word[0][0].upper() + word[0][1:])
                  if not (word.start() and ident[word.start() - 1].isdigit()) else word[0], ident or "")


def real_name(text, offered, saved=()):
    """The id behind a shown or typed name. Text that fits none is taken as it is.

    What T3 offers comes first, so an id that was saved with other capitals is put right.
    """
    text = text.strip()
    for known in (offered, saved):
        if text in known:
            return text
        for one in known:
            if one.casefold() == text.casefold():
                return one
    return text


def role_form(role):
    """A saved role as the three fields the window shows."""
    role = role or {}
    options = role.get("options") or []
    effort = next((str(o.get("value", "")) for o in options
                   if isinstance(o, dict) and o.get("id") in EFFORT_IDS), "")
    return {"instanceId": role.get("instanceId", ""), "model": role.get("model", ""), "effort": effort}


def role_from_form(name, form, choices, previous=None):
    """The saved form of a role. Settings the window does not show are kept."""
    role = dict(previous or {})
    role["instanceId"], role["model"] = form["instanceId"].strip(), form["model"].strip()
    driver = driver_of(role["instanceId"], choices)
    if not driver and previous and previous.get("instanceId") == role["instanceId"]:
        driver = previous.get("driver", "")
    if driver:
        role["driver"] = driver
    else:
        role.pop("driver", None)
    saved = role.get("options") or []
    others = [o for o in saved if o.get("id") not in EFFORT_IDS]
    if form.get("effort", "").strip():
        same = previous and previous.get("instanceId") == role["instanceId"]
        before = next((o["id"] for o in saved if same and o.get("id") in EFFORT_IDS), "")
        option = form.get("effort_option") or before or EFFORT_OPTION.get(driver, "effort")
        others.append({"id": option, "value": form["effort"].strip()})
    if others:
        role["options"] = others
    else:
        role.pop("options", None)
    if name in TIMEOUTS:
        if form.get("timeout", "").strip():
            role["timeout"] = form["timeout"].strip()
        if form.get("access", "").strip():
            role["runtimeMode"] = form["access"].strip()
        role.setdefault("timeout", TIMEOUTS[name])
        # An unattended worker must not stop to ask; it can never exceed the Orchestrator's own access.
        role.setdefault("runtimeMode", "full-access")
    return role


def default_roles(choices):
    """A starting suggestion: BUILD and CHECK on two providers, the Orchestrator on a clean profile."""
    real = [(key, driver) for key, driver in choices.items() if not is_clean_instance(key)]

    def pick(preferred, avoid=""):
        usable = [(key, driver) for key, driver in real if driver != avoid]
        return next((one for one in usable if one[1] == preferred), usable[0] if usable else ("", ""))

    def role(name, instance, driver):
        model = (MODEL_SUGGESTIONS.get(driver) or [""])[0]
        effort = "medium" if driver == "codex" else ""
        return role_from_form(name, {"instanceId": instance, "model": model, "effort": effort}, choices)

    build = pick("codex")
    check = pick("claudeAgent", avoid=build[1])
    roles = {"orchestrator": role("orchestrator", CLEAN_INSTANCE, "claudeAgent"),
             "build": role("build", *build), "check": role("check", *check)}
    if check[0]:
        roles.update({name: role(name, *check) for name in OPTIONAL_ROLES})
    return roles


def time_seconds(text):
    """The length of a time such as "45 minutes" or "1 hour 30 minutes", read as the helper reads it."""
    found = re.findall(r"(\d+)\s*(h|m|s)[a-z]*", str(text).casefold())
    return sum(int(number) * {"h": 3600, "m": 60, "s": 1}[unit] for number, unit in found)


def role_problems(roles, choices, audit="risk"):
    """What stops these roles from being used. `audit` is the setting for when AUDIT looks."""
    problems = [] if audit in AUDIT_CHOICES else ["Choose when AUDIT looks."]
    for name in ("orchestrator", "build", "check"):
        role = roles.get(name) or {}
        if not role.get("instanceId") or not role.get("model"):
            problems.append(f"Choose a provider and a model for {name.upper()}.")
    for name in OPTIONAL_ROLES:
        role = roles.get(name) or {}
        if role.get("instanceId") and not role.get("model"):
            problems.append(f"Choose a model for {name.upper()}, or clear its provider to leave {name.upper()} out.")
    for name in TIMEOUTS:
        role = roles.get(name) or {}
        if role.get("instanceId") and role.get("timeout") and not time_seconds(role["timeout"]):
            problems.append(f"Write the time limit of {name.upper()} like “45 minutes” or “1 hour”.")
    build, check, auditor = (roles.get(name) or {} for name in ("build", "check", "audit"))
    if _same_provider(build, check, choices):
        problems.append("BUILD and CHECK must be on different providers, so the reviewer does not share "
                        "the builder's blind spots. Change one of them.")
    if audit != "never" and _same_provider(build, auditor, choices):
        problems.append("AUDIT must be on a different provider from BUILD, so the second look is not the builder's "
                        "own. Change AUDIT's provider, clear it (CHECK's is then used), or set AUDIT to "
                        "“Never by itself”.")
    for name in TIMEOUTS:
        if is_clean_instance((roles.get(name) or {}).get("instanceId")):
            problems.append(f"{name.upper()} cannot use {CLEAN_NAME}: that profile is not allowed to edit. "
                            "Choose another provider.")
    return problems


def _same_provider(one, other, choices):
    """As the helper judges it: the same instance, or two instances that share a driver."""
    first, second = one.get("instanceId"), other.get("instanceId")
    if not (first and second):
        return False
    drivers = [(driver_of(role["instanceId"], choices) or role.get("driver", "")).casefold() for role in (one, other)]
    return first == second or bool(drivers[0]) and drivers[0] == drivers[1]


# ---------------------------------------------------------------- the project folder

def _git(project, *args):
    return subprocess.run(["git", "-C", str(project), *args], capture_output=True, text=True, timeout=60,
                          encoding="utf-8", errors="replace", **_quiet())


def git_info(project):
    """{"ok", "problem", "branches", "default"} for a folder the user picked."""
    bad = {"ok": False, "branches": [], "default": ""}
    if not project or not Path(project).is_dir():
        return {**bad, "problem": "Choose a folder that exists."}
    try:
        top = _git(project, "rev-parse", "--show-toplevel")
        if top.returncode != 0:
            return {**bad, "problem": "This folder is not a Git repository. Choose your project's folder, or "
                                      "run “git init” and make a first commit in it."}
        root = Path(top.stdout.strip())
        if root.resolve() != Path(project).resolve():
            return {**bad, "problem": f"This is a folder inside a repository. Choose its top folder: {root}"}
        branches = _git(project, "for-each-ref", "--format=%(refname:short)", "refs/heads").stdout.split()
        if not branches:
            return {**bad, "problem": "This repository has no commit yet. Make a first commit, then check again."}
        remote = _git(project, "symbolic-ref", "--short", "refs/remotes/origin/HEAD").stdout.strip()
        current = _git(project, "branch", "--show-current").stdout.strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return {**bad, "problem": f"Git could not be run: {exc}. Install Git and try again."}
    wanted = [remote.removeprefix("origin/"), "main", "master", current]
    default = next((name for name in wanted if name in branches), branches[0])
    return {"ok": True, "problem": "", "branches": branches, "default": default}


def shared_suggestions(project, branch=""):
    """Folders, at the top of the project or one below, whose name says each change adds a file there."""
    if not project or not Path(project).is_dir():
        return []
    try:
        done = _git(project, "ls-tree", "-r", "-d", "-z", "--name-only", branch or "HEAD")
    except (OSError, subprocess.SubprocessError):
        return []
    return [f"{path}/" for path in done.stdout.split("\0")
            if path.count("/") <= 1 and path.rsplit("/", 1)[-1] in SHARED_NAMES]


def shared_lines(text):
    """The shared folders as typed, one per line, written the way the list writes areas."""
    return list(dict.fromkeys(line.replace("\\", "/").removeprefix("./") for line in lines(text)))


# ---------------------------------------------------------------- the home folder

def _inside(path, parent):
    path, parent = Path(path).resolve(), Path(parent).resolve()
    return path == parent or parent in path.parents


def home_problems(home, project, env):
    """(things that must be fixed, things to know). Looks only; creates nothing."""
    if not str(home).strip():
        return ["Choose a folder for KazT3."], []
    home = Path(home)
    if not home.is_absolute():
        return ["Give the full path of the folder, or use Browse."], []
    blocking, warnings = [], []
    if home.exists() and not home.is_dir():
        return [f"{home} is a file. Choose a folder."], []
    if project and Path(project).is_dir():
        if _inside(home, project):
            blocking.append("The folder is inside your project. Choose one outside it.")
        elif _inside(project, home):
            blocking.append("Your project is inside this folder. Choose a separate folder.")
    repository = next((folder for folder in (home, *home.parents) if (folder / ".git").exists()), None)
    if repository and not any("project" in one for one in blocking):
        blocking.append(f"{repository} is a Git repository. Workers would read its instruction files. "
                        "Choose a folder outside any repository.")
    own = [name for name in INSTRUCTION_FILES if (home / name).exists()]
    if own:
        blocking.append(f"The folder holds {', '.join(own)}, which would change how agents behave. "
                        "Choose an empty folder.")
    above = [str(folder / name) for folder in home.parents for name in INSTRUCTION_FILES if (folder / name).exists()]
    if above:
        warnings.append("Agents may also read these files above the folder: " + ", ".join(above[:4])
                        + (" and more" if len(above) > 4 else "")
                        + ". The clean Orchestrator profile ignores them; workers may not.")
    if home.is_dir() and not (home / "settings.json").exists() and not (home / "setup.json").exists():
        if any(home.iterdir()):
            warnings.append("The folder already has other files. KazT3 only touches its own.")
    return blocking, warnings


def default_home(project, env):
    """Beside the project if that is a clean place, otherwise in the user's documents."""
    project = Path(project)
    beside = project.parent / f"{project.name}-kazt3"
    if not home_problems(beside, project, env)[0]:
        return beside
    return env.user_home / "Documents" / "KazT3" / project.name


def create_home(home, project, env):
    """Called only when the user has confirmed the folder."""
    blocking, _ = home_problems(home, project, env)
    if blocking:
        raise SetupError(" ".join(blocking))
    try:
        (Path(home) / "work").mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise SetupError(f"The folder could not be created: {exc}. Choose a folder you can write to.") from None
    write_pointer(env, Path(home))


# ---------------------------------------------------------------- settings

def default_delivery():
    return {"remote": "origin", "branch_prefix": "kazt3/", "batch_size": 5, "pre_publish": None,
            "merge_method": "merge", "routine": {"max_changed_lines": 200, "kinds": ["fix", "finish"]},
            "ci": {"rerun_failed": 1, "required_checks": [], "none_after_minutes": 10}, "gh": ["gh"]}


def default_settings():
    return {
        "home": "", "project": "", "target": "main", "tasks": "", "work_dir": "",
        "roles": {}, "audit": "risk",
        "checks": [], "regression": None, "test_paths": [], "require_regression_for": ["fix"],
        "protected": [".github/"], "never_publish": [], "shared_areas": [], "max_changed_lines": 800,
        "limits": {"repairs": 3, "starts": 10}, "parallel": 2, "features_wait_for_fixes": False,
        "publish": "batch", "auto_merge": False, "delivery": default_delivery(), "build_notes": "", "debug": False,
        "keep_exchanges": False,
    }


def merge(saved):
    """Saved settings over the defaults, as a separate copy. Keys the window does not know are kept."""
    saved = copy.deepcopy(saved or {})
    merged = {**default_settings(), **saved}
    merged["limits"] = {**default_settings()["limits"], **(merged.get("limits") or {})}
    merged["roles"] = dict(merged.get("roles") or {})
    delivery = dict(saved.get("delivery") or {})
    for key in ("publish", "auto_merge"):  # the helper also reads these from the block; the top level wins
        if key in delivery:
            value = delivery.pop(key)
            if key not in saved:
                merged[key] = value
    merged["publish"] = PUBLISH_ALIASES.get(str(merged["publish"]), merged["publish"])
    block = default_delivery()
    for name in ("routine", "ci"):
        block[name].update(delivery.pop(name, None) or {})
    block.update(delivery)
    merged["delivery"] = block
    return merged


def with_home(cfg, home):
    """Point the settings at a home folder. The list and working copies live inside it."""
    home = Path(home)
    cfg.update(home=str(home), work_dir=str(home / "work"), tasks=str(home / "tasks.csv"))
    return cfg


def settings_path(home):
    return Path(home) / "settings.json"


DEBUG_HELP = ("For finding out why something went wrong. Every helper command, every Git and GitHub call and the full "
              "output of your test commands is then written to the file below. Passwords, tokens and your words never "
              "to publish are left out. It counts once you save.")


def debug_file(home):
    """Where the helper writes when "debug" is on. The name is the helper's own."""
    return Path(home) / "debug.log"


KEEP_HELP = ("A copy of everything each worker is given and everything it leaves: its instructions, its result file and, "
             "for BUILD, the change as a patch. One folder per run, numbered in the order it happened, in the folder below. "
             "Nothing is masked, so the files can hold anything a worker read or wrote; they stay on this computer, and "
             "cleaning up working copies never deletes them. It counts once you save.")


NO_LIST_STEP = 'Make it in the setup step "Task list": it imports the list you have or starts from the example.'


def exchanges_folder(home):
    """Where the helper keeps them when "keep_exchanges" is on. The name is the helper's own."""
    return Path(home) / "exchanges"


def newest_exchange(home, task_id):
    """The folder of the task's newest run that has something kept, or None. Only names and dates are looked at."""
    try:
        found = [path for path in exchanges_folder(home).iterdir()
                 if path.is_dir() and re.fullmatch(re.escape(task_id) + r"-r\d+-[0-9a-f]+", path.name)]
        return max(found, key=lambda path: path.stat().st_mtime, default=None)
    except OSError:
        return None


def note_crash(cfg, error):
    """An unexpected error of the window, in the same debug log as the helper's steps, if that is switched on."""
    try:
        import debug
        if cfg.get("home") and (cfg.get("debug") is True or debug.forced()):
            debug.start(cfg["home"], cfg.get("never_publish") or ())
            debug.failure("window", error=error)
            debug.stop()
    except Exception:  # noqa: BLE001  the user is told about the error itself; this is only a note of it
        pass


def load_settings(home):
    """Saved settings merged with defaults, or None before setup is finished."""
    saved = _read_json(settings_path(home))
    return None if saved is None else merge({"home": str(home), **saved})


def _whole(cfg_value, low, high, name):
    if type(cfg_value) is not int or not low <= cfg_value <= high:
        return [f"{name} must be a whole number from {low} to {high}."]
    return []


def rule_problems(cfg):
    limits = cfg.get("limits") or {}
    problems = _whole(cfg.get("max_changed_lines"), 1, 100_000, "The size limit")
    problems += _whole(limits.get("repairs"), 0, 3, "Repairs per task")
    problems += _whole(limits.get("starts"), 1, 100, "Worker starts per task")
    problems += _whole(cfg.get("parallel"), 1, 8, "Tasks at the same time")
    try:
        tasklist.check_shared(cfg.get("shared_areas", []))
    except TaskError:
        problems.append("Shared folders must be folders inside your project, one per line, such as changelog.d/.")
    return problems


def delivery_problems(cfg):
    """The same rules the helper applies to delivery, in words for the window."""
    block = merge(cfg)["delivery"]
    routine, ci, before = block["routine"], block["ci"], block["pre_publish"]
    problems = []
    if PUBLISH_ALIASES.get(str(cfg.get("publish")), cfg.get("publish")) not in PUBLISH_CHOICES:
        problems.append("Choose when KazT3 asks before publishing.")
    if not re.fullmatch(r"[A-Za-z0-9_][\w./-]*", str(block["remote"])):
        problems.append("Choose the Git remote to publish to, such as origin.")
    if not re.fullmatch(r"([A-Za-z0-9_][\w-]*/?)*", str(block["branch_prefix"])):
        problems.append("The branch prefix can have letters, digits, - and _, with single slashes between, "
                        "such as kazt3/.")
    problems += _whole(block["batch_size"], 1, 50, "Tasks in one batch")
    if block["merge_method"] not in MERGE_METHODS:
        problems.append("Choose how a pull request is merged.")
    problems += _whole(routine.get("max_changed_lines"), 0, 100_000, "The line limit of a routine change")
    problems += _whole(ci.get("rerun_failed"), 0, 10, "The number of CI re-runs")
    problems += _whole(ci.get("none_after_minutes"), 0, 1440, "The minutes to wait for a check to appear")
    if before is not None and not (isinstance(before, dict) and before.get("argv")):
        problems.append("The check before publishing needs a command. Clear the field to use the project's own test commands instead.")
    if not block["gh"]:
        problems.append("Give the GitHub CLI command, normally gh.")
    return problems


REGRESSION_HELP = ("Used to prove a fix: its new test must fail before the change and pass after. {tests} stands "
                   "for the test files. Without this command no new test is demanded, whatever is ticked below, "
                   "and nothing merges by itself.")


def test_problems(cfg):
    problems = []
    if not cfg.get("checks"):
        problems.append("Add at least one test command, so changes can be verified.")
    for check in cfg.get("checks") or []:
        if not check.get("name") or not check.get("argv"):
            problems.append("Every test command needs a name and a command.")
            break
    regression = cfg.get("regression")
    if regression and "{tests}" not in (regression.get("argv") or []):
        problems.append("The command for single tests must contain {tests} on its own, where the test files go.")
    return problems


def settings_problems(cfg, choices):
    problems = []
    info = git_info(cfg.get("project"))
    if not info["ok"]:
        problems.append(info["problem"])
    elif cfg.get("target") not in info["branches"]:
        problems.append(f"The branch “{cfg.get('target')}” does not exist. Choose one of the project's branches.")
    if not cfg.get("home"):
        problems.append("Choose the KazT3 folder.")
    return (problems + test_problems(cfg) + role_problems(cfg.get("roles") or {}, choices, cfg.get("audit", "risk"))
            + rule_problems(cfg) + delivery_problems(cfg))


def save_settings(cfg, choices, path=None):
    """Write <home>/settings.json in one step, only if the settings are complete."""
    problems = settings_problems(cfg, choices)
    if problems:
        raise SetupError("\n".join(problems))
    saved = merge(cfg)
    saved["roles"] = {}
    for name, role in cfg["roles"].items():
        if role.get("instanceId"):
            driver = driver_of(role["instanceId"], choices)
            saved["roles"][name] = {**role, "driver": driver} if driver else dict(role)
    path = path or settings_path(cfg["home"])
    _save_text(path, json.dumps(saved, indent=2, ensure_ascii=False) + "\n", "The settings")
    return path


DRAFT_SETTINGS = "settings.draft.json"


@contextlib.contextmanager
def recording(cfg, choices):
    """`cfg` as the helper can work with it, for changes to the list.

    Before setup is finished there is no settings.json yet, so the answers so far are written to a file
    of their own, which is removed again. That way even the first changes are on record.
    """
    if settings_path(cfg["home"]).is_file():
        yield cfg
        return
    path = Path(cfg["home"]) / DRAFT_SETTINGS
    try:
        save_settings(cfg, choices, path)
    except SetupError as exc:
        raise SetupError(f"Finish the steps before the task list first.\n{exc}") from None
    try:
        yield {**cfg, "settings_file": str(path)}
    finally:
        path.unlink(missing_ok=True)


def _helper_file(cfg):
    return Path(cfg.get("settings_file") or settings_path(cfg["home"]))


def read_setup(home):
    """Progress of the wizard and the Orchestrator steps, so closing the window loses nothing."""
    try:
        data = _read_json(Path(home) / "setup.json") or {}
    except SetupError:
        data = {}  # only remembered answers, so starting them again is safe
    return {"draft": data.get("draft") or {}, "profile": data.get("profile") or "",
            "confirmed": data.get("confirmed") or {}, "made_profile": data.get("made_profile") or ""}


def save_setup(home, setup):
    _save_text(Path(home) / "setup.json", json.dumps(setup, indent=2, ensure_ascii=False), "Your progress")


# ---------------------------------------------------------------- commands as text

def split_command(text):
    """Words of a command line. Quotes group words; backslashes stay, so Windows paths survive."""
    lexer = shlex.shlex(text, posix=True)
    lexer.whitespace_split, lexer.commenters, lexer.escape = True, "", ""
    try:
        return list(lexer)
    except ValueError:
        raise SetupError(f"A quote is opened and not closed in: {text}") from None


def join_command(argv):
    def quoted(word):
        if word and not any(c.isspace() or c in "\"'" for c in word):
            return word
        return f"'{word}'" if '"' in word else f'"{word}"'

    return " ".join(quoted(str(word)) for word in argv or [])


def checks_from_rows(rows, previous=()):
    """rows: [(name, command, timeout seconds as text)]. Blank rows are left out."""
    old = {check.get("name"): check for check in previous}
    checks = []
    for name, command, timeout in rows:
        name, command = name.strip(), command.strip()
        if not name and not command:
            continue
        seconds = timeout.strip() or "1800"
        if not seconds.isdigit() or not int(seconds):
            raise SetupError(f"The time limit of “{name or command}” must be a number of seconds.")
        checks.append({**old.get(name, {}), "name": name, "argv": split_command(command), "timeout": int(seconds)})
    return checks


def regression_from_text(command, previous=None):
    if not command.strip():
        return None
    return {"timeout": 600, **(previous or {}), "argv": split_command(command)}


def lines(text):
    return list(dict.fromkeys(line.strip() for line in text.splitlines() if line.strip()))


# ---------------------------------------------------------------- the helper

@dataclass
class Result:
    ok: bool
    data: object = None   # parsed JSON, if the helper printed any
    text: str = ""        # what it printed
    problem: str = ""     # plain words, with what to do next


def _python():
    """This interpreter, but the console one: the windowless one may swallow output."""
    exe = Path(sys.executable)
    plain = exe.with_name(exe.name.replace("pythonw", "python"))
    return str(plain if plain.is_file() else exe)


def run_helper(command, *args, settings=None, helper=HERE / "kaz.py", timeout=180, cwd=None):
    """Run one helper command as its own process and make sense of whatever comes back."""
    if not Path(helper).is_file():
        return Result(False, problem=f"The helper is missing: {helper}. Install KazT3 again.")
    argv = [_python(), "-X", "utf8", "-I", "-B", str(helper), command]
    if settings:
        argv += ["--settings", str(settings)]
    argv += [str(arg) for arg in args]
    try:
        done = subprocess.run(argv, capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL, cwd=cwd,
                              **_quiet())
    except subprocess.TimeoutExpired:
        return Result(False, problem=f"“{command}” did not finish within {timeout} seconds. Try again.")
    except OSError as exc:
        return Result(False, problem=f"The helper could not be started: {exc}. Check your Python installation.")
    text = done.stdout.decode("utf-8", "replace").strip()
    errors = done.stderr.decode("utf-8", "replace").strip()
    try:
        data = json.loads(text) if text else None
    except ValueError:
        data = None
    # The helper exits normally when it refuses something; the answer itself says so.
    if isinstance(data, dict) and (data.get("hold") or data.get("stage") in ("hold", "busy")):
        reason = str(data.get("hold") or data.get("outcome") or "The helper could not do that.")
        follow = "Wait a moment, then try again." if data.get("stage") == "busy" else "Fix that, then try again."
        return Result(False, data, text, f"{reason}\n{follow}")
    if done.returncode != 0:
        if "invalid choice" in errors:
            problem = f"This version of the helper has no “{command}” command yet. Update KazT3."
        else:
            tail = "\n".join((errors or text).splitlines()[-4:])
            problem = f"“{command}” failed. {tail or 'It gave no reason. Run the health check in Settings.'}"
        return Result(False, data, text, problem)
    if not text:
        return Result(False, problem=f"“{command}” answered nothing. Update KazT3 and try again.")
    return Result(True, data, text)


def render(data, indent=0):
    """Any helper answer as readable lines, whatever its exact shape."""
    pad = "  " * indent
    if isinstance(data, dict):
        out = []
        for key, value in data.items():
            label = str(key).replace("_", " ").capitalize()
            if isinstance(value, (dict, list)) and value:
                out += [f"{pad}{label}:", render(value, indent + 1)]
            else:
                out.append(f"{pad}{label}: {_plain(value)}")
        return "\n".join(out)
    if isinstance(data, list):
        out = []
        for value in data:
            if isinstance(value, dict):
                out.append(pad + "- " + ", ".join(f"{k}: {_plain(v)}" for k, v in value.items()))
            elif isinstance(value, list):
                out.append(render(value, indent + 1))
            else:
                out.append(f"{pad}- {_plain(value)}")
        return "\n".join(out)
    return pad + _plain(data)


def _plain(value):
    if value in (None, "", [], {}):
        return "none"
    if value is True or value is False:
        return "yes" if value else "no"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def answer_text(result):
    """What to show for a helper answer that is meant to be read."""
    if not result.ok:
        return result.problem
    if isinstance(result.data, dict):
        for key in ("card", "text", "message"):
            if isinstance(result.data.get(key), str):
                return result.data[key]
    if isinstance(result.data, str):
        return result.data
    return result.text if result.data is None else render(result.data)


def proposal(result):
    """The test settings `detect` proposes, with anything unusable left out."""
    data = result.data
    if not result.ok or not isinstance(data, dict) or not isinstance(data.get("checks"), list):
        raise SetupError(result.problem or "The helper's answer was not understood. Enter the test commands "
                                           "by hand, or update KazT3.")
    checks = [c for c in data["checks"] if isinstance(c, dict) and c.get("name") and isinstance(c.get("argv"), list)]
    regression = data.get("regression")
    if not (isinstance(regression, dict) and isinstance(regression.get("argv"), list)):
        regression = None

    def texts(key):
        value = data.get(key)
        return [str(one) for one in value] if isinstance(value, list) else []

    return {"checks": checks, "regression": regression, "test_paths": texts("test_paths"),
            "ci_hints": texts("ci_hints"), "notes": texts("notes")}


# ---------------------------------------------------------------- what the record says

def _walk(data, parent="", task=""):
    """Every dict inside an answer: (name of the list it sits in, the dict, the task it belongs to)."""
    if isinstance(data, dict):
        if isinstance(data.get("task"), str):
            task = data["task"]  # a history answer names the task once, above its events
        yield parent, data, task
        for key, value in data.items():
            yield from _walk(value, str(key), task)
    elif isinstance(data, list):
        for value in data:
            yield from _walk(value, parent, task)


# the stage of a run -> what to say while it is at it
DOING = {"build": "BUILD is working on it.", "check": "CHECK is reviewing it.", "audit": "AUDIT is looking at it."}


def activity_from_record(answers, tasks):
    """{task id: {"stage", ...}} from the `report` and `status` answers, in the words `tasks` understands.

    Give the report first and the status last: a later answer about the same task wins.
    """
    by_list = {"achieved": "verified", "dropped": "parked", "waiting_for_owner": "parked", "working": "running"}
    by_stage = {**dict.fromkeys(DOING, "running"), "running": "running", "parked": "parked",
                "verified": "verified", "published": "published", "merged": "merged"}
    found = {}
    for answer in answers:
        for parent, one, _ in _walk(answer):
            key = one.get("task")
            if not isinstance(key, str) or key not in tasks:
                continue
            stage = by_list.get(parent) or by_stage.get(str(one.get("stage", "")))
            if not stage:
                continue
            entry = {"stage": stage}
            reason = one.get("why") or one.get("outcome")
            if stage == "parked" and reason:
                entry["reason"] = str(reason)
            if stage == "running" and str(one.get("stage", "")) in DOING:
                entry["reason"] = DOING[one["stage"]]
            if parent == "dropped":  # given up by the owner: it holds nothing and must not restart by itself
                entry.update(work=False, reason="you dropped its last run. Postpone it, or ask for it again.")
            found[key] = entry
    return found


OVERVIEW_SECTIONS = (("Can start now", ("start",)), ("Needs you", ("owner",)),
                     ("Missing details", ("incomplete",)), ("In progress", ("running", "publish", "merge")),
                     ("Waiting", ("waiting", "queued")), ("Postponed", ("postponed",)),
                     ("Not confirmed yet", ("draft",)), ("Done", ("done",)))


def blocked_reason(cfg, limits):
    """Why no new task can start, from a `limit` answer: every task starts with BUILD."""
    build = ((cfg.get("roles") or {}).get("build") or {}).get("instanceId")
    if any(one["provider"] == build for one in limit_rows(limits)):
        return f"Ready, but BUILD works on {build}, which is at its limit."
    return ""


def overview(cfg, answers=(), blocked=""):
    """[(heading, [(id, title, reason)])] from the task list and, if known, what is in progress."""
    tasks = tasklist.load(cfg["tasks"])
    picked = tasklist.eligible(tasks, activity_from_record(answers, tasks), cfg, blocked=blocked)
    sections = []
    for heading, codes in OVERVIEW_SECTIONS:
        rows = [(key, tasks[key]["title"], one["reason"]) for key, one in picked.status.items()
                if one["status"] in codes]
        sections.append((heading, rows))
    return sections


IMPORTANCE = tasklist.IMPORTANCE
importance = tasklist.importance


def _times(cfg, query):
    """{key: local "YYYY-MM-DD HH:MM"} from one query of the record. Reads the record without writing to it."""
    path = Path(cfg.get("home") or "") / "record.db"
    if not cfg.get("home") or not path.is_file():
        return {}
    try:
        link = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=2)
        try:
            found = link.execute(query).fetchall()
        finally:
            link.close()
        return {key: rec.local_time(stamp) for key, stamp in found if key and stamp}
    except (sqlite3.Error, ValueError):
        return {}  # the helper may be writing, or the record is from another version: the column stays empty


def last_changes(cfg):
    """{task id: when its newest record entry was written}."""
    return _times(cfg, "SELECT task, MAX(time) FROM events WHERE task IS NOT NULL GROUP BY task")


def batch_changes(cfg):
    """{batch id: when it last changed}."""
    return _times(cfg, "SELECT batch, updated FROM batches")


def when_of(text, changed):
    """The last change of the first task a line names, or "" when it names none."""
    return next((changed[word] for word in re.findall(r"[A-Za-z0-9_.-]+", str(text)) if word in changed), "")


def task_rows(cfg, answers=(), blocked=""):
    tasks = tasklist.load(cfg["tasks"])
    picked = tasklist.eligible(tasks, activity_from_record(answers, tasks), cfg, blocked=blocked)
    changed = last_changes(cfg)
    return [{**tasks[key], "status": one["reason"], "importance": importance(tasks[key]),
             "changed": changed.get(key, "")} for key, one in picked.status.items()]


def first_draft(cfg):
    """The id of the first draft in the list's own order, or ""."""
    return next((task["id"] for task in tasklist.ordered(tasklist.load(cfg["tasks"])) if task["state"] == "draft"), "")


def _rows(answer, key):
    """A list of dicts from a helper answer, or nothing when the answer is not what was expected."""
    value = answer.get(key) if isinstance(answer, dict) else None
    return [one for one in value if isinstance(one, dict)] if isinstance(value, list) else []


# -------- the log

LOG_LIMIT = 200
LOG_VIEWS = {
    "Failures and holds": ("gate", "verdict", "ci", "hold", "failed", "parked", "repair", "left_out", "ejected",
                           "closed"),
    "Decisions": ("decision", "paused", "continued", "mode", "note", "limit"),
    "Everything": (),
}
LOG_PERIODS = {"All time": None, "Today": 0, "Last 7 days": 6, "Last 30 days": 29}
KIND_WORDS = {
    "start": "Started", "sent": "Handed over", "worker": "Worker", "received": "Result", "gate": "Tests",
    "verdict": "Review", "repair": "Sent back", "decision": "Your decision", "parked": "Needs you", "hold": "On hold",
    "verified": "Verified", "superseded": "Replaced", "failed": "Failed", "paused": "Paused",
    "continued": "Continued", "mode": "Run mode", "note": "Note", "clean": "Cleanup", "scout": "SCOUT",
    "limit": "Provider limit",
    "batch": "Batch", "left_out": "Left out", "published": "Published", "ci": "CI", "ejected": "Taken out",
    "merged": "Merged", "closed": "Closed",
}


def history_args(task="", view="Failures and holds", period="All time", today=None):
    """The arguments of the one `history` call that answers what the Log tab asks."""
    args = ["--limit", str(LOG_LIMIT)]
    if task:
        args += ["--task", task]
    if LOG_VIEWS[view]:
        args += ["--kinds", ",".join(LOG_VIEWS[view])]
    return args + since_args(period, today)


def since_args(period, today=None):
    if LOG_PERIODS[period] is None:
        return []
    day = (today or dt.date.today()) - dt.timedelta(days=LOG_PERIODS[period])
    return ["--since", day.isoformat()]


def _passed(kind, summary):
    """A test run, review or CI look that found nothing wrong."""
    return (kind == "gate" and summary == "Passed" or kind == "verdict" and summary.startswith("PASS")
            or kind == "ci" and bool(re.search(r"CI is green(?!;)|CI is running|no check yet", summary)))


def log_rows(data, view="Failures and holds"):
    """One row per event of a `history` answer, newest first."""
    events = _rows(data, "events")
    task = data.get("task") if isinstance(data, dict) else None
    if task:  # the story of one task comes oldest first
        events = events[::-1]
    rows = []
    for event in events:
        kind, summary = str(event.get("kind", "")), str(event.get("summary", ""))
        if view == "Failures and holds" and _passed(kind, summary):
            continue
        key = str(event.get("task") or task or "")
        rows.append({"time": str(event.get("time", "")), "task": key, "kind": KIND_WORDS.get(kind, kind),
                     "summary": summary, "event": event})
    return rows


ACTOR_WORDS = {"owner": "you", "orchestrator": "the Orchestrator", "helper": "KazT3", "build": "BUILD",
               "check": "CHECK", "audit": "AUDIT", "scout": "SCOUT"}


def log_detail(row, story=None):
    """Everything about one event. `story`, a `history --task` answer, has the findings in full."""
    event = row["event"]

    def mark(one):
        return [one.get(key) for key in ("time", "run", "actor", "kind", "summary")]

    event = next((one for one in _rows(story, "events") if mark(one) == mark(event)), event)
    actor = str(event.get("actor", ""))
    out = [f"{row['kind']}, {row['time']}" + (f", recorded by {ACTOR_WORDS.get(actor, actor)}" if actor else "")]
    if row["task"]:
        out.append(f"Task {row['task']}" + (f", revision {event['rev']}" if event.get("rev") else "")
                   + (f", run {event['run']}" if event.get("run") else ""))
    out += ["", row["summary"]]
    findings = event.get("findings")
    if isinstance(findings, list) and findings:
        out += ["", "Findings:"] + [str(one) for one in findings]
    return "\n".join(out)


# -------- time and cost

def time_cost(report, task=""):
    """Where the time went, from a `report` answer: each task's worker starts, and totals per provider."""
    times = report.get("worker_times") if isinstance(report, dict) else None
    times = times if isinstance(times, dict) else {}
    tasks, providers = [], {}
    for key in sorted(times):
        if task and key != task:
            continue
        rows = [{"role": str(one.get("role", "")).upper(), "provider": str(one.get("provider", "not known")),
                 "started": str(one.get("started", "")), "minutes": int(one.get("minutes") or 0),
                 "result": str(one.get("result", "")), "late": str(one.get("late", ""))}
                for one in _rows(times, key)]
        for one in rows:
            total = providers.setdefault(one["provider"], {"starts": 0, "minutes": 0, "late": 0})
            total["starts"] += 1
            total["minutes"] += one["minutes"]
            total["late"] += bool(one["late"])
        tasks.append({"task": key, "rows": rows, "minutes": sum(one["minutes"] for one in rows),
                      "late": sum(bool(one["late"]) for one in rows)})
    if not task:  # the helper's own count of starts is the one that counts against the limits
        starts = report.get("worker_starts") if isinstance(report, dict) else None
        counted = starts.get("by_provider") if isinstance(starts, dict) else None
        for name, count in (counted or {}).items():
            providers.setdefault(name, {"starts": 0, "minutes": 0, "late": 0})["starts"] = count
    return {"tasks": tasks, "providers": [{"provider": name, **total} for name, total in sorted(providers.items())]}


# -------- what waits, and the run mode

def mode_line(status):
    """(one line, needs attention) about whether new work starts, from a `status` answer."""
    if not isinstance(status, dict) or "mode" not in status:
        return "Run mode: not known yet.", False
    ask = ("keeps starting tasks until nothing can start" if status.get("run_mode") == "run_until_blocked"
           else "asks you before each new task")
    state = status.get("mode")
    if state == "paused":
        return f"Paused: no new task starts. Run mode: {ask}. Tell the Orchestrator “Continue” to go on.", True
    if state == "stopped":
        return f"Stopped: nothing moves. Run mode: {ask}. Tell the Orchestrator “Continue” to go on.", True
    return f"Not paused. Run mode: {ask}.", False


def batch_rows(cfg, report=None, status=None):
    """Batches of verified work and what each waits for, newest last. Status knows best, so it comes last."""
    found = {}
    for answer in (report, status):
        for one in _rows(answer, "batches"):
            found[str(one.get("batch", ""))] = one
    waits = {
        "publishing": "Publishing" if cfg.get("publish") == "auto" else "Your yes to publish",
        "the merge": "The merge" if cfg.get("auto_merge") else "Your yes to merge",
        "a decision about the failed checks": "A decision about the failed checks",
    }
    stages = {"proposed": "Ready to publish", "published": "Published", "merged": "Merged"}
    rows = []
    changed = batch_changes(cfg)
    for key, one in found.items():
        waiting = str(one.get("waits_for", ""))
        url = str(one.get("pull_request", ""))
        rows.append({"batch": key, "changed": changed.get(key, ""),
                     "tasks": ", ".join(str(t.get("task", "")) for t in _rows(one, "tasks")),
                     "stage": stages.get(one.get("stage"), str(one.get("stage", ""))),
                     "waits": waits.get(waiting, waiting[:1].upper() + waiting[1:]) or "Nothing",
                     "url": url if url.startswith("https://") else ""})
    return rows


# -------- reliability

def flaky_rows(data):
    """(check, failed then passed, failed for real, not known yet, last seen), in the helper's ranking."""
    return [(str(one.get("check", "")), one.get("flaky", 0), one.get("failed", 0), one.get("not_known_yet", 0),
             str(one.get("last", ""))) for one in _rows(data, "checks")]


WHO_WORDS = {"owner": "You", "orchestrator": "Orchestrator", "build": "BUILD (working)",
             "check": "CHECK (reviewing)", "audit": "AUDIT (looking)", "scout": "SCOUT (reading)"}
PUBLISH_NOW = {"batch": "asks you once for each batch", "task": "asks you for every task",
               "auto": "publishes without asking"}


def open_rows(answer, listed=()):
    """What is open and whose move it is, from a `next` answer. Yours come first.

    `listed` are workers to stop that are already shown on their own (see `cancel_rows`).
    """
    rows = [{"who": WHO_WORDS.get(one.get("who_next"), str(one.get("who_next", ""))), "what": str(one.get("what", "")),
             "next": str(one.get("next", "")), "yours": one.get("who_next") == "owner"} for one in _rows(answer, "open")]
    rows = [row for row in rows if not (row["what"].startswith("Cancel the ")
                                        and any(f"({one['ref']})" in row["what"] for one in listed))]
    return sorted(rows, key=lambda row: not row["yours"])


def cancel_rows(*answers):
    """Workers the Orchestrator still has to stop, from the `next` and `status` answers, each once."""
    found = {}
    for answer in answers:
        for one in _rows(answer, "cancel"):
            if one.get("worker_ref"):
                task, role = str(one.get("task", "")), str(one.get("role", "")).upper()
                who = f"{role} worker" if task.upper() == role else f"{task}: {role} worker"
                found[str(one["worker_ref"])] = {"ref": str(one["worker_ref"]), "what": f"{who} ({one['worker_ref']})"}
    return list(found.values())


def limit_rows(answer):
    """Providers at their limit, from a `limit` answer."""
    return [{"provider": str(one.get("provider", "")), "since": str(one.get("since", "")),
             "reason": str(one.get("reason", ""))} for one in _rows(answer, "provider_limits") if one.get("provider")]


def publishing_line(answer):
    """One sentence about what waits to be published and on what terms, from a `next` or `status` answer."""
    if not isinstance(answer, dict) or "verified_waiting" not in answer:
        return ""
    line = f"Verified and waiting to be published: {answer['verified_waiting']}."
    if answer.get("publishing_problem"):
        return f"{line} The delivery settings have a problem: {answer['publishing_problem']}"
    how = PUBLISH_NOW.get(answer.get("publish"), str(answer.get("publish", "not known")))
    return (f"{line} A batch holds up to {answer.get('batch_size', '?')}. KazT3 {how}. Auto-merge is "
            f"{'on' if answer.get('auto_merge') else 'off'}.")


def late_notes(*answers):
    """The notes about workers that are over their time, or were when they reported."""
    notes = []
    for answer in answers:
        if not isinstance(answer, dict):
            continue
        if isinstance(answer.get("late"), str) and answer["late"]:
            notes.append(answer["late"])
        for key in ("working", "waiting_for_owner", "held"):
            notes += [f"{one.get('task', '')}: {one['late']}" for one in _rows(answer, key) if one.get("late")]
    return list(dict.fromkeys(notes))


def attention_rows(status):
    """(task, what is wrong, detail) for workers over their time and work on hold."""
    rows = []
    for one in _rows(status, "overdue"):
        name = f"{one.get('task', '')}  {one.get('title', '')}".strip()
        rows.append((name, f"Late: {one.get('minutes', '?')} minutes",
                     f"Its limit is {one.get('timeout', 'not set')}. It goes on. Ask the Orchestrator "
                     "for “Status” if you want it to look at this worker."))
    for one in _rows(status, "held"):
        name = f"{one.get('task', '')}  {one.get('title', '')}".strip()
        rows.append((name, "On hold", str(one.get("outcome", ""))))
    for key in ("working", "waiting_for_owner"):
        for one in _rows(status, key):
            if one.get("late"):
                name = f"{one.get('task', '')}  {one.get('title', '')}".strip()
                rows.append((name, "Took too long", str(one["late"])))
    return rows


def waiting_count(status):
    return len(_rows(status, "waiting_for_owner"))


# -------- SCOUT

SCOUT_GUIDE = ("The Orchestrator can have a read-only worker (SCOUT) read your project and propose “Done when” and "
               "areas for these drafts. Say “prepare the list” to the Orchestrator; nothing in your list changes "
               "until you approve it.")
SCOUT_PHRASE = "prepare the list"


def draft_gaps(path):
    """(how many drafts, how many of them lack “Done when” or areas). Finished rows are left out, as SCOUT does."""
    tasks = tasklist.load(path)
    finished = {entry["id"] for entries in intake.analyse(tasks)["groups"].values() for entry in entries
                if {p["code"] for p in entry["problems"]} & {"done", "dropped"}}
    drafts = [t for t in tasks.values() if t["state"] == "draft" and t["id"] not in finished]
    return len(drafts), sum(1 for t in drafts if not (t["criteria"] and t["areas"]))


def scout_view(data):
    """{"line", "proposal"} from a `scout-status` answer: the latest run, and the proposal file it names."""
    runs = _rows(data, "runs")
    if not runs:
        return {"line": "SCOUT has not been asked yet.", "proposal": None}
    latest = runs[-1]
    asked = latest.get("asked", 0)
    if "proposed" in latest:
        line = (f"Latest run: {asked} draft(s) asked, {latest.get('proposed', 0)} proposed, "
                f"{latest.get('accepted', 0)} written to your list, {latest.get('refused', 0)} refused.")
    elif latest.get("stage") == "scout is reading":
        line = f"SCOUT is reading {asked} draft(s) now."
    else:
        line = f"Latest run: {asked} draft(s) asked, no proposal ({latest.get('stage', 'not known')})."
    left = data.get("left_to_scout")
    if isinstance(left, int) and left:
        line += f" {left} draft(s) not looked at yet."
    proposal = None
    for run in reversed(runs):  # the latest proposal that is still on disk
        named = run.get("proposal")
        if named and Path(named).is_file():
            proposal = Path(named)
            break
    if proposal:
        line += f"\nProposal: {proposal}"
    return {"line": line, "proposal": proposal}


def cleanup_preview(result):
    """{"remove": [(what, why)], "keep": [(what, why)], "understood": bool} from `clean --dry-run`."""
    found = {"remove": [], "keep": [], "understood": False}
    if not result.ok or not isinstance(result.data, dict):
        return found
    for key, value in result.data.items():
        name = str(key).lower()
        side = ("keep" if "keep" in name or "kept" in name else
                "remove" if any(word in name for word in ("remov", "delet", "would")) else None)
        if not side or not isinstance(value, list):
            continue
        found["understood"] = True
        for one in value:
            if isinstance(one, dict):
                what = next((one[k] for k in ("folder", "path", "name", "run", "task") if one.get(k)), "")
                found[side].append((str(what or render(one)), str(one.get("why") or one.get("reason") or "")))
            else:
                found[side].append((str(one), ""))
    return found


# ---------------------------------------------------------------- the task list

def start_from_example(home, example=HERE / "tasks.example.csv"):
    target = Path(home) / "tasks.csv"
    if target.exists():
        raise SetupError("There is already a task list in the KazT3 folder. It was left as it is.")
    try:
        data = Path(example).read_bytes()
    except OSError as exc:
        raise SetupError(f"The example list cannot be read: {exc}. Install KazT3 again.") from None
    tasklist.parse(data)
    _save_text(target, data, "The task list")
    return target


def import_list(source, home, replace=False):
    """Convert an existing list into <home>/tasks.csv. The source file is only read."""
    source, target = Path(source), Path(home) / "tasks.csv"
    if source.resolve() == target.resolve():
        raise SetupError("That is the list KazT3 already uses. Pick your original list.")
    if target.exists() and not replace:
        raise SetupError("There is already a task list in the KazT3 folder. Confirm to replace it.")
    draft = target.with_name("tasks.import.csv")
    draft.unlink(missing_ok=True)  # left over from an interrupted import
    try:
        report = intake.convert(source, draft)
        if target.exists():
            stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
            shutil.copy2(target, target.with_name(f"{target.name}.{stamp}.bak"))
        os.replace(draft, target)
    except OSError as exc:
        raise SetupError(f"The list could not be saved: {exc}. Close it in other programs and try again.") from None
    finally:
        draft.unlink(missing_ok=True)
    return report


def analyse_list(path):
    return intake.analyse(tasklist.load(path))


def report_rows(report, tasks):
    """One table row per task, in the report's groups."""
    rows = []
    for group, heading in intake.GROUPS:
        for entry in report["groups"].get(group, []):
            task = tasks[entry["id"]]
            problems = sorted(entry["problems"], key=lambda p: p["code"] in intake.ADVICE_ONLY)
            reasons = [("(guess) " if p["guess"] else "") + p["message"] for p in problems]
            rows.append({**task, "group": group, "group_name": heading, "reasons": reasons})
    return rows


def report_summary(report):
    """Counts per group, and what is still in the way."""
    counts = {name: len(report["groups"].get(name, [])) for name, _ in intake.GROUPS}
    words = {"no_criteria": "missing acceptance criteria", "no_areas": "missing areas", "too_large": "too big",
             "owner_decision": "waiting for your decision", "missing_dependency": "depending on something not listed",
             "cycle": "waiting for each other", "possible_dependency": "maybe missing a dependency"}
    blocking = {}
    for entry in report["groups"].get("needs_input", []):
        for code in {p["code"] for p in entry["problems"]}:
            if code in words:
                blocking[code] = blocking.get(code, 0) + 1
    headline = (f"{report['total']} tasks: {counts['ready_after_confirm']} ready after you confirm, "
                f"{counts['needs_input']} need your input, {counts['not_for_pipeline']} not for the pipeline")
    headline += f", {counts['confirmed']} already confirmed." if counts["confirmed"] else "."
    still = ", ".join(f"{words[code]}: {number}" for code, number in blocking.items())
    skipped = [f"{s['where']} (rows: {s['rows']}): {s['reason']}" for s in report.get("skipped", [])]
    return {"headline": headline, "blocking": f"Still in the way: {still}." if still else "",
            "skipped": skipped, "counts": counts}


def changed_fields(task, form):
    now = {**task, "importance": importance(task)}  # the form shows it by itself; the list keeps it in `value`
    return {name: value.strip() for name, value in form.items() if value.strip() != now.get(name, "")}


def _require_complete(task):
    if task["state"] == "ready" and not (task["criteria"] and task["areas"]):
        raise SetupError(f"{task['id']} cannot be ready yet: it needs acceptance criteria and areas.")


def _require_draft(path, task_id):
    if tasklist.load(path)[task_id]["state"] != "draft":
        raise SetupError(f"Only a draft can be split or dropped. {task_id} is not one: use Skip or Postpone on the "
                         "Tasks tab to leave it out.")


def split_row(path, task_id, text):
    _require_draft(path, task_id)
    parts = [{"title": title} for title in lines(text)]
    if len(parts) < 2:
        raise SetupError("Write at least two parts, one title per line.")
    return intake.apply_corrections(path, {task_id: {"split": parts}})


def drop_row(path, task_id):
    _require_draft(path, task_id)
    return intake.apply_corrections(path, {task_id: {"drop": True}})


# -------- list edits through the helper, which records each one as the owner's decision

EDIT_FIELDS = ("title", "kind", "criteria", "areas", "depends", "importance")
DONE_QUESTIONS = {
    "working": "This task is being worked on. Marking it done will stop that work and drop it. Continue?",
    "parked": "This task has unfinished work that waits for you. Marking it done will drop that work. Continue?",
}


def refusal(result):
    """Why the helper did not change the list. Its advice is for the Orchestrator, so only the reason is kept."""
    data = result.data if isinstance(result.data, dict) else {}
    said = str(data.get("outcome") or result.problem)
    if "being worked on" in said:
        said += " Tell the Orchestrator what should change, or wait until it has finished."
    return said


def _tell(cfg, helper, command, *args):
    result = helper(command, *args, settings=_helper_file(cfg))
    if not result.ok or not isinstance(result.data, dict):
        raise SetupError(refusal(result))
    return result.data


def _field_args(fields):
    """Options for `add` and `edit`. Written as --name=value, so a text may begin with a dash."""
    args = []
    for name, value in fields.items():
        if name in ("areas", "depends"):  # "--areas=" alone empties the column
            args += [f"--{name}={one}" for one in value.split() or [""]]
        elif name == "importance":
            args.append(f"--importance={value or 'none'}")
        else:
            args.append(f"--{name}={value}")
    return args


def _cancels(data):
    """What to add when a change left a worker behind."""
    if not any(one.get("worker_ref") for one in _rows(data, "cancel")):
        return ""
    return " A worker was on it: the Orchestrator has to stop it, as listed at the top of Overview."


def add_task(cfg, form, helper):
    """Append a new task. Returns (its id, what to tell the owner)."""
    fields = {name: str(form.get(name, "")).strip() for name in EDIT_FIELDS}
    if not fields["title"]:
        raise SetupError("Give the task a title: one sentence that says what it is.")
    fields = {name: value for name, value in fields.items() if value}
    fields.setdefault("kind", "fix")
    data = _tell(cfg, helper, "add", *_field_args(fields), f"--owner-said={OWNER_SAID}")
    key = data.get("task", "")
    if data.get("state") == "ready":
        return key, f"Added {key}. It is ready to run."
    return key, (f"Added {key} as a draft. It needs “Done when” and areas before it can run: fill them in here, or "
                 "tell the Orchestrator “prepare the list”.")


def save_task(cfg, task_id, form, helper):
    """Save the edited form of one task in one `edit`. Returns what to tell the owner, or "" when nothing changed.

    A draft stays a draft unless the owner chose another state. Marking done a task with unfinished work
    is not done here: see `unfinished_before_done`.
    """
    path = cfg["tasks"]
    task = tasklist.load(path)[task_id]
    changes = changed_fields(task, form)
    if not changes:
        return ""
    _require_complete({**task, **changes})  # said here in the window's words, before the helper is asked
    if task["state"] == "draft" and "state" not in changes and {"criteria", "areas"} & set(changes):
        changes["state"] = "draft"  # without this the helper releases a draft that gets its details
    try:
        data = _tell(cfg, helper, "edit", task_id, *_field_args(changes), f"--owner-said={OWNER_SAID}")
    except SetupError as exc:
        if changes.get("state") == "postponed" and "being worked on" in str(exc):
            raise SetupError(f"{exc} To set it aside now, use the Postpone button on the Tasks tab.") from None
        raise
    if not data.get("changed"):
        return ""
    now = tasklist.load(path)[task_id]
    said = f"{task_id} saved."
    if now["state"] == "draft" and now["criteria"] and now["areas"]:
        said += " It is still a draft: set its State to ready when it should run."
    elif int(now["rev"]) > int(task["rev"]):
        said += " What it asks for changed, so it has a new revision."
    return said


def unfinished_before_done(cfg, task_id, form, helper):
    """Whether saving this form marks done a task whose unfinished work must first be dropped, with a yes."""
    task = tasklist.load(cfg["tasks"])[task_id]
    changes = changed_fields(task, form)
    if changes.get("state") != "done" or not open_run_stage(cfg, task_id, helper):
        return False
    if len(changes) > 1:
        raise SetupError(f"{task_id} has unfinished work. To mark it done, change only its State. Nothing was saved.")
    return True


def open_run_stage(cfg, task_id, helper):
    """"working" or "parked" when the task has started work that is not finished, else ""."""
    data = _tell(cfg, helper, "status", f"--task={task_id}")
    stage = data.get("stage") if data.get("run") else ""
    if stage == "parked":
        return "parked"
    return "working" if stage in (*DOING, "held") else ""


def mark_done(cfg, task_id, helper, drop_run=False):
    """Returns what to tell the owner, or None when the helper first needs a yes to drop an open run."""
    args = [task_id] + (["--drop-run"] if drop_run else [])
    result = helper("done", *args, settings=_helper_file(cfg))
    data = result.data if isinstance(result.data, dict) else {}
    if not result.ok:
        if not drop_run and "--drop-run" in str(data.get("next", "")):
            return None
        raise SetupError(refusal(result))
    if not data.get("changed"):
        return str(data.get("outcome", "Nothing to change."))
    return f"{task_id} marked done." + (" Its unfinished work was dropped." if drop_run else "") + _cancels(data)


def postpone(cfg, task_id, until, helper):
    until = until.strip()
    data = _tell(cfg, helper, "postpone", task_id, *([f"--until={until}"] if until else []))
    if not data.get("changed"):
        return str(data.get("outcome", "Nothing to change."))
    return f"{task_id} postponed" + (f" until {until}." if until else " until you resume it.") + _cancels(data)


def resume(cfg, task_id, helper):
    data = _tell(cfg, helper, "resume", task_id)
    if "changed" in data and not data["changed"]:
        return str(data.get("outcome", "Nothing to change."))
    return f"{task_id} resumed."


def dependents(path, task_id):
    """The tasks that are left out with one that is skipped: every ready or undecided task that needs it."""
    tasks = tasklist.load(path)
    return [key for key, task in tasks.items() if key != task_id and task["state"] in ("ready", "decision")
            and task_id in tasklist._prerequisites(tasks, [task])]


def skip(cfg, task_id, cascade, helper):
    data = _tell(cfg, helper, "skip", task_id, *(["--cascade"] if cascade else []))
    changed = data.get("changed") or []
    if not changed:
        return str(data.get("outcome", "Nothing to change."))
    return f"Skipped {', '.join(changed)}. Resume brings a task back." + _cancels(data)


def move_step(cfg, task_id, direction, helper):
    """Move one place up (-1) or down (+1) among the tasks of the same group."""
    tasks = tasklist.load(cfg["tasks"])
    task = tasks[task_id]
    if task["state"] == "done":
        raise SetupError(f"{task_id} is done, so it has no place in the queue.")
    group = [t["id"] for t in tasklist.ordered(tasks)
             if (t["kind"] == "new") == (task["kind"] == "new") and t["state"] != "done"]
    other = group.index(task_id) + direction
    if not 0 <= other < len(group):
        kind = "new features" if task["kind"] == "new" else "fixes and unfinished work"
        raise SetupError(f"{task_id} is already {'first' if direction < 0 else 'last'} among the {kind}.")
    # The helper places one task before another, so moving down moves the neighbour up.
    first, before = (task_id, group[other]) if direction < 0 else (group[other], task_id)
    _tell(cfg, helper, "move", first, f"--before={before}")
    return f"{task_id} moved {'up' if direction < 0 else 'down'}."


def confirm_recorded(cfg, report, helper):
    """Mark everything that has no blocker left as ready to run, each through the helper."""
    entries = report["groups"]["ready_after_confirm"]
    if not entries:
        raise SetupError("Nothing is waiting for your confirmation. Fill in criteria and areas first.")
    for entry in entries:
        save_task(cfg, entry["id"], {"state": "ready"}, helper)
    return analyse_list(cfg["tasks"])


def merge_list(cfg, source, helper):
    """Add to the list in use what another list has and this one lacks. Returns (one line, everything said)."""
    data = _tell(cfg, helper, "import", f"--source={Path(source)}", f"--owner-said={IMPORT_SAID}")
    headline = f"{data.get('added', 0)} added as drafts, {data.get('already_there', 0)} already in the list."
    out = [str(data.get("outcome") or headline)]
    out += [f"Added: {one.get('task', '')}  {one.get('title', '')}" for one in _rows(data, "new_tasks")]
    out += [f"{one.get('task', '')}: {one.get('note', '')}" for one in _rows(data, "already_in_list")
            if one.get("note") != "Already in the list."]  # only those the helper has something to say about
    out += [f"Not imported: {one}" for one in data.get("not_imported") or []]
    if data.get("more"):
        out.append("Not every row is shown here.")
    return headline, "\n".join(out)


def clear_limit(cfg, provider, helper):
    """The owner says a provider can work again."""
    data = _tell(cfg, helper, "limit", f"--provider={provider}", "--clear")
    said = str(data.get("outcome", f"{provider} counts as working again."))
    waiting = ", ".join(str(one.get("task", "")) for one in _rows(data, "waiting"))
    if waiting:
        said += f" Tell the Orchestrator that {provider} works again, so that it carries on with {waiting}."
    return said


# ---------------------------------------------------------------- delivery

def _without_secrets(url):
    """A remote address as it may be shown: no user name, password or token."""
    return re.sub(r"(?<=://)[^/@]*@", "", url).split("?")[0]


def remote_list(project):
    """[(name, address)] of the project's Git remotes."""
    if not project or not Path(project).is_dir():
        return []
    try:
        names = _git(project, "remote").stdout.split()
        return [(name, _without_secrets(_git(project, "remote", "get-url", name).stdout.strip())) for name in names]
    except (OSError, subprocess.SubprocessError):
        return []


def chosen_remote(remotes, saved):
    """The remote to show as chosen. A name the project does not have can never be right, so the first
    real one takes its place; with no remote at all the saved name stays, and publishing is off."""
    names = [name for name, _ in remotes]
    return saved if saved in names or not names else names[0]


def remote_problems(remotes, chosen):
    """What stops publishing to the chosen remote. No remote at all is allowed: publishing is then off."""
    tone, text = remote_state(remotes, chosen)
    return [text] if remotes and tone == "needs_you" else []


def remote_state(remotes, chosen):
    """(tone, one sentence) about where finished work would go."""
    if not remotes:
        return "needs_you", ("Publishing is off: this project has no Git remote. To add one, run this in the project "
                             "folder: git remote add origin <address of your repository>, then press Look again.")
    address = dict(remotes).get(chosen)
    if address is None:
        return "needs_you", f"The project has no remote called “{chosen}”. Choose one from the list."
    return "ok", f"Finished work is published to {chosen}: {address}"


def gh_state(env, argv=("gh",), runner=subprocess.run):
    """Whether the GitHub CLI is there and signed in. Nothing it prints is read or shown."""
    words = [sys.executable if word == "{python}" else word for word in argv or ["gh"]]
    program = env.which(words[0])
    if not program and Path(words[0]).is_absolute() and Path(words[0]).is_file():
        program = words[0]
    if not program:
        return {"state": "not_set_up", "text": "Not found. Install it from cli.github.com, run “gh auth login” once "
                                               "in a terminal, then press Check again."}
    quiet = dict(os.environ, GH_PROMPT_DISABLED="1", GH_NO_UPDATE_NOTIFIER="1")
    try:
        done = runner([program, *words[1:], "auth", "status"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                      stderr=subprocess.DEVNULL, timeout=30, env=quiet, **_quiet())
    except (OSError, subprocess.SubprocessError):
        return {"state": "needs_you", "text": "Found, but its sign-in could not be checked. Check your connection, "
                                              "then press Check again."}
    if done.returncode == 0:
        return {"state": "ready", "text": "Found and signed in."}
    return {"state": "needs_you", "text": "Found, not signed in. Run “gh auth login” in a terminal, then press "
                                          "Check again."}


def check_suggestions(cfg, hints=()):
    """Commands worth offering as the check before publishing: the confirmed tests, then what CI runs."""
    found = [join_command(check.get("argv")) for check in cfg.get("checks") or []]
    found += [str(hint).split(": ", 1)[-1] for hint in hints]
    return list(dict.fromkeys(one for one in found if one))


def pre_publish_from_text(command, seconds, previous=None):
    if not command.strip():
        return None
    seconds = seconds.strip() or "1800"
    if not seconds.isdigit() or not int(seconds):
        raise SetupError("The time limit of the check before publishing must be a number of seconds.")
    return {**(previous or {}), "argv": split_command(command), "timeout": int(seconds)}


# ---------------------------------------------------------------- what KazT3 keeps outside the project

def chosen_profile(env, setup):
    return Path(setup.get("profile") or default_profile(env))


def t3_backups(env):
    folder = env.t3_settings.parent
    return sorted(folder.glob(env.t3_settings.name + ".kazt3-*.bak")) if folder.is_dir() else []


def kept_places(env, cfg, setup):
    """What KazT3 keeps outside its folder and your project, each with the folder to open."""
    profile, backups = chosen_profile(env, setup), t3_backups(env)
    return [
        {"name": "Note of where the KazT3 folder is", "path": env.pointer, "folder": env.pointer.parent,
         "note": "One line of text." if env.pointer.is_file() else "Not written yet."},
        {"name": "Orchestrator's clean profile", "path": profile, "folder": profile,
         "note": "Its settings and sign-in." if profile.is_dir() else
                 ("Not created yet." if uses_clean_profile(cfg) else "Not used: you chose another instance.")},
        {"name": "Copies of T3's settings", "path": env.t3_settings.parent, "folder": env.t3_settings.parent,
         "note": f"{len(backups)} copy(ies) made before KazT3 changed T3." if backups else
                 "None: KazT3 has not changed T3's settings."},
    ]


HOME_ITEMS = ("settings.json", DRAFT_SETTINGS, "setup.json", "tasks.csv", "tasks.csv.lock", "tasks.import.csv", "record.db",
              "record.db-journal", "record.db-wal", "record.db-shm", "notes.md", "orchestrator.md", "work", "scout",
              "debug.log", "debug.1.log", "exchanges")


def _overlaps(one, other):
    return _inside(one, other) or _inside(other, one)


def profile_keep_reason(env, cfg, setup):
    """Why the profile folder must not be deleted from here, or an empty text when it may be."""
    profile = chosen_profile(env, setup)
    if not profile.is_dir():
        return "There is no profile folder yet."
    ordinary = [env.user_home / ".claude"]
    if env.environ.get("CLAUDE_CONFIG_DIR"):
        ordinary.append(Path(env.environ["CLAUDE_CONFIG_DIR"]))
    precious = [env.t3_settings, *ordinary]
    precious += [Path(cfg[key]) for key in ("project", "home") if cfg.get(key)]
    if (not profile.is_absolute() or profile.resolve() == Path(profile.anchor).resolve()
            or _inside(env.user_home, profile) or (profile / ".git").exists()
            or any(_overlaps(profile, one) for one in precious)):
        return "It holds, or is part of, something that must not be deleted."
    if str(profile) != setup.get("made_profile"):
        return "KazT3 did not create it from an empty folder. Delete it yourself if you no longer need it."
    if not profile_ready(profile):
        return "Its settings were changed since KazT3 created it. Delete it yourself if you no longer need it."
    return ""


def home_keep_reason(env, cfg):
    home = cfg.get("home")
    if not home or not Path(home).is_dir():
        return "There is no KazT3 folder."
    home = Path(home)
    if not ((home / "settings.json").is_file() or (home / "setup.json").is_file()):
        return "It does not look like a KazT3 folder."
    if (home.resolve() == Path(home.anchor).resolve() or _inside(env.user_home, home) or (home / ".git").exists()
            or (cfg.get("project") and _overlaps(home, cfg["project"]))):
        return "It holds, or is part of, something that must not be deleted."
    return ""


def uninstall_plan(env, cfg, setup, *, profile=False, home=False):
    """Exactly what removing KazT3 would delete, what stays, and what only you can do. Changes nothing."""
    plan = {"delete": [], "keep": [], "manual": []}
    if env.pointer.is_file():
        plan["delete"].append(("pointer", env.pointer))
    folder = chosen_profile(env, setup)
    why = profile_keep_reason(env, cfg, setup)
    if profile and not why:
        plan["delete"].append(("profile", folder))
    elif folder.is_dir():
        plan["keep"].append((str(folder), why or "You did not tick it."))
    if cfg.get("home") and Path(cfg["home"]).is_dir():
        base = Path(cfg["home"])
        why = home_keep_reason(env, cfg)
        if home and not why:
            ours = [base / name for name in HOME_ITEMS] + sorted(base.glob("tasks.csv.*.bak"))
            ours = [path for path in ours if path.exists() or path.is_symlink()]
            plan["delete"] += [("home", path) for path in ours]
            others = sorted(p.name for p in base.iterdir() if p not in ours)
            if others:
                plan["keep"].append((str(base), "These are not KazT3's: " + ", ".join(others)))
            else:
                plan["delete"].append(("home_folder", base))
        else:
            plan["keep"].append((str(base), why or "You did not tick it."))
    if cfg.get("project"):
        plan["keep"].append((str(cfg["project"]), "Your project. Work already accepted stays in its Git."))
    copies = len(t3_backups(env))
    plan["keep"].append((str(env.t3_settings), "T3's settings are never touched here"
                         + (f", nor the {copies} copy(ies) beside them." if copies else ".")))
    name = clean_name(clean_instance(env, cfg["home"]), cfg["home"]) if cfg.get("home") else CLEAN_NAME
    plan["manual"] = [f"In T3, remove the project called KazT3 and, under Settings, Providers, the instance "
                      f"“{name}”.", f"Delete the program folder: {HERE.parent}"]
    return plan


def plan_text(plan):
    words = {"pointer": "the note of where the KazT3 folder is", "profile": "the Orchestrator's profile folder",
             "home": "KazT3 folder", "home_folder": "the KazT3 folder itself, once empty"}
    out = ["WILL BE DELETED"]
    out += [f"  {path}{os.sep if path.is_dir() else ''}\n      ({words[kind]})" for kind, path in plan["delete"]]
    out += ["  nothing"] if not plan["delete"] else []
    if any(kind == "home" and path.name == "work" for kind, path in plan["delete"]):
        out += ["", "Working copies under work may hold unfinished work. Run Cleanup first: it saves such work",
                "in your project's Git."]
    out += ["", "STAYS"] + [f"  {what}\n      ({why})" for what, why in plan["keep"]]
    out += ["", "LEFT FOR YOU"] + [f"  {one}" for one in plan["manual"]]
    return "\n".join(out)


def _remove(path):
    def writable(function, target, _error):  # Git marks its files read-only
        os.chmod(target, stat.S_IWRITE)
        function(target)

    if path.is_symlink() or path.is_junction():
        path.rmdir() if path.is_junction() else path.unlink()  # the link only, never what it points to
    elif path.is_dir():
        shutil.rmtree(path, onexc=writable)
    else:
        path.unlink(missing_ok=True)


def uninstall(plan, *, confirmed=False, confirmed_home=False):
    """Delete what the plan lists, and only that. Returns the problems, if any."""
    if not confirmed:
        raise SetupError("Nothing was deleted: removing KazT3 was not confirmed.")
    if not confirmed_home and any(kind.startswith("home") for kind, _ in plan["delete"]):
        raise SetupError("Nothing was deleted: deleting the KazT3 folder needs its own confirmation.")
    problems = []
    for kind, path in plan["delete"]:
        try:
            if kind == "home_folder":
                path.rmdir()
            else:
                _remove(path)
            if kind == "pointer" and path.parent.name == "KazT3" and not any(path.parent.iterdir()):
                path.parent.rmdir()
        except OSError as exc:
            problems.append(f"{path} could not be deleted: {exc}. Close programs that use it, then delete it "
                            "yourself.")
    return problems


# ---------------------------------------------------------------- the Orchestrator

def is_clean_instance(instance_id):
    """Whether this is a clean Orchestrator instance of KazT3: the plain id, or one made for another folder."""
    return str(instance_id or "").startswith(CLEAN_INSTANCE)


def uses_clean_profile(cfg):
    return is_clean_instance((cfg.get("roles", {}).get("orchestrator") or {}).get("instanceId"))


def _clean_instances(env):
    """{id: launch arguments} of the clean Orchestrator instances in T3. Nothing else of T3's settings is read out."""
    try:
        instances = json.loads(env.t3_settings.read_text(encoding="utf-8-sig"))["providerInstances"]
        found = {}
        for key, value in instances.items():
            if is_clean_instance(key):
                config = value.get("config") if isinstance(value, dict) else None
                found[str(key)] = str(config.get("launchArgs", "")) if isinstance(config, dict) else ""
        return found
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def _names_home(arguments, home):
    """Whether launch arguments attach this KazT3 folder's instructions, not those of a path that only ends the same."""
    wanted = os.path.normcase(slashed(Path(home) / "orchestrator.md"))
    given = os.path.normcase(arguments.replace("\\", "/"))
    return re.search(r"(?:^|[\s\"'=])" + re.escape(wanted), given) is not None


def clean_instance(env, home):
    """The id of the clean Orchestrator instance that belongs to this KazT3 folder.

    Every folder has its own, because the instance attaches that folder's instructions. An instance that
    already serves this folder keeps its id, so a setup made when there was only one id goes on as it is.
    Otherwise the plain id is used while T3 has none, and a folder that comes later gets the id with a short
    mark of its path, so adding it never touches the first one.
    """
    found = _clean_instances(env)
    mine = sorted(key for key, arguments in found.items() if _names_home(arguments, home))
    if CLEAN_INSTANCE in mine or not mine and CLEAN_INSTANCE not in found:
        return CLEAN_INSTANCE
    if mine:
        return mine[0]
    mark = hashlib.sha1(os.path.normcase(os.path.normpath(str(home))).encode()).hexdigest()[:6]
    return f"{CLEAN_INSTANCE}-{mark}"


def clean_name(instance, home):
    """What T3 shows for the instance. A later folder's name says which setup it is for."""
    if instance == CLEAN_INSTANCE:
        return CLEAN_NAME
    folder = Path(home).name  # two folders can share a name, so the mark of the path is shown too
    return f"{CLEAN_NAME} ({folder.removesuffix('-kazt3') or folder} {instance.rsplit('-', 1)[-1]})"


def default_profile(env):
    return env.user_home / ".claude-kazt3"


def instructions_text(home, helper=HERE / "kaz.py", template=HERE / "orchestrator" / "INSTRUCTIONS.md"):
    try:
        text = Path(template).read_text(encoding="utf-8")
    except OSError as exc:
        raise SetupError(f"The Orchestrator's instructions are missing: {exc}. Install KazT3 again.") from None
    command = f'"{slashed(_python())}" -I -B "{slashed(helper)}" --settings "{slashed(settings_path(home))}"'
    return text.replace("<KAZ>", command)


def install_instructions(home):
    path = Path(home) / "orchestrator.md"
    _save_text(path, instructions_text(home), "The instructions")
    return path


def profile_settings():
    """The clean profile: no memory, no instruction files, no tools that edit or delegate."""
    return {"autoMemoryEnabled": False,
            "claudeMdExcludes": ["**/CLAUDE.md", "**/CLAUDE.local.md", "**/AGENTS.md", "**/.claude/rules/**"],
            "permissions": {"deny": ["Edit", "Write", "NotebookEdit", "Agent", "Workflow"]}}


def _refuse_own_profile(profile, env):
    ordinary = [env.user_home / ".claude"]
    if env.environ.get("CLAUDE_CONFIG_DIR"):
        ordinary.append(Path(env.environ["CLAUDE_CONFIG_DIR"]))
    if not str(profile).strip() or not Path(profile).is_absolute():
        raise SetupError("Give the full path of a new folder for the Orchestrator's profile.")
    if Path(profile).resolve() in [one.resolve() for one in ordinary]:
        raise SetupError("That is your everyday Claude profile. KazT3 will not change it. Choose a new folder.")


def create_profile(profile, env, setup=None):
    """Write the clean profile's settings, never over an existing file.

    When the folder was new or empty, `setup` remembers that KazT3 made it, so it may later remove it.
    """
    _refuse_own_profile(profile, env)
    path = Path(profile) / "settings.json"
    if path.exists():
        raise SetupError(f"{path} already exists, so it was left as it is. Choose another folder for a new profile.")
    fresh = not Path(profile).exists() or Path(profile).is_dir() and not any(Path(profile).iterdir())
    _save_text(path, json.dumps(profile_settings(), indent=2) + "\n", "The profile")
    if setup is not None and fresh:
        setup["made_profile"] = str(Path(profile))
    return path


def profile_ready(profile):
    try:
        data = _read_json(Path(profile) / "settings.json") or {}
    except SetupError:
        return False
    wanted = profile_settings()
    permissions = data.get("permissions")
    denied = set(permissions.get("deny") or []) if isinstance(permissions, dict) else set()
    return data.get("autoMemoryEnabled") is False and set(wanted["permissions"]["deny"]) <= denied


def signin_command(profile):
    if os.name == "nt":
        return "$env:CLAUDE_CONFIG_DIR = '" + str(profile).replace("'", "''") + "'; claude auth login"
    return f"CLAUDE_CONFIG_DIR={shlex.quote(str(profile))} claude auth login"


def provider_entry(home, profile, instance=CLEAN_INSTANCE):
    """The T3 provider instance that runs the Orchestrator of this KazT3 folder."""
    variables = {"CLAUDE_CODE_DISABLE_CLAUDE_MDS": "1", "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
                 "ENABLE_CLAUDEAI_MCP_SERVERS": "false", "CLAUDE_CODE_DISABLE_BUNDLED_SKILLS": "1",
                 "BASH_DEFAULT_TIMEOUT_MS": "7200000", "BASH_MAX_TIMEOUT_MS": "7200000"}
    return {"driver": "claudeAgent", "displayName": clean_name(instance, home), "enabled": True,
            "environment": [{"name": k, "value": v, "sensitive": False} for k, v in variables.items()],
            "config": {"homePath": str(profile),
                       "launchArgs": f'--append-system-prompt-file "{slashed(Path(home) / "orchestrator.md")}" '
                                     "--no-chrome"}}


def add_provider_instance(env, home, profile, *, apply=False):
    """Add this folder's Orchestrator instance to T3. Without `apply`, only say what would change."""
    _refuse_own_profile(profile, env)
    path = env.t3_settings
    manual = "Or add it yourself in T3: Settings, then Providers (use “Copy the values”)."
    try:
        original = path.read_bytes()
        data = json.loads(original.decode("utf-8-sig"))
        instances = data.get("providerInstances", {})
        if not isinstance(instances, dict):
            raise ValueError("unexpected shape")
    except FileNotFoundError:
        raise SetupError(f"T3 has no settings file yet. Open T3 once, then try again. {manual}") from None
    except (OSError, ValueError, AttributeError):
        raise SetupError(f"T3's settings could not be understood, so nothing was changed. {manual}") from None
    instance = clean_instance(env, home)  # this folder's own: another setup's instance is never touched
    if instance in instances:
        raise SetupError(f"T3 already has an instance called {instance}. Nothing was changed.")
    entry = provider_entry(home, profile, instance)
    change = (f"Add one provider instance, “{entry['displayName']}” ({instance}), to {path}.\n"
              "Nothing else in T3 changes, and a copy of the file is kept beside it.\n"
              "Close T3 before you confirm, and start it again afterwards: an open T3 may not see the change, "
              "or may write its own settings back over it.\n\n"
              + json.dumps({instance: entry}, indent=2))
    if apply:
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        _save_text(path.with_name(f"{path.name}.kazt3-{stamp}.bak"), original, "The copy of T3's settings")
        data["providerInstances"] = {**instances, instance: entry}
        _save_text(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n", "T3's settings")
    return change


def register_project(env, home, *, apply=False, runner=subprocess.run):
    """Add the home folder to T3 as a project. Without `apply`, only say what would be run."""
    command = t3_command(env)
    manual = f"In T3 choose Add project and pick {home}."
    if not command:
        raise SetupError(f"The t3 command was not found. {manual}")
    if any(c in str(home) for c in '&|<>^%"'):  # a .cmd file would read these as instructions
        raise SetupError(f"The folder name has a character the t3 command cannot take. {manual}")
    argv = [command, "project", "add", str(home), "--title", "KazT3"]
    change = f"Run this, which adds one project called KazT3 to T3:\n\n{join_command(argv)}"
    if not apply:
        return change
    try:
        done = runner(argv, capture_output=True, text=True, timeout=120, encoding="utf-8", errors="replace",
                      **_quiet())
    except (OSError, subprocess.SubprocessError) as exc:
        raise SetupError(f"T3 could not be run: {exc}. {manual}") from None
    said = f"{done.stdout}\n{done.stderr}".strip()
    if done.returncode != 0 and "already exists" not in said:
        tail = "\n".join(said.splitlines()[-3:])
        raise SetupError(f"T3 did not add the project: {tail}\n{manual}")
    return said or "The project was added."


def first_message(home, cfg):
    opening = ""
    if not uses_clean_profile(cfg):  # nothing attaches the instructions for an everyday profile
        opening = f"Read {slashed(Path(home) / 'orchestrator.md')} and follow it exactly in this thread.\n\n"
    return (opening + "Before anything else: list every instruction file, memory, skill, hook and MCP server you "
            "can see, and say which tools for editing files or starting subagents you have. Then run kaz doctor "
            "and kaz status.")


def requirements(env, cfg=None):
    """Everything a working setup needs, each with its state and how to get it. Nothing is installed or changed."""
    items = prerequisites(env)
    argv = ((cfg or {}).get("delivery") or {}).get("gh") or ["gh"]
    seen = gh_state(env, argv)
    items.append(_item("gh", "GitHub CLI", seen["state"] if seen["state"] in ("ready", "needs_you") else "needs_you",
                       seen["text"], "Opens the pull requests and reads the CI results.",
                       "" if seen["state"] == "ready" else
                       "Only needed for publishing. Install it from cli.github.com (or: winget install GitHub.cli), "
                       "run “gh auth login” once in a terminal, then press Check again."))
    return items


KIND_RANK = {"fix": 0, "finish": 1, "new": 2}


def arrangement(tasks):
    """{task id: its new order number} for the tasks that are not where the rule puts them.

    The rule: fixes, then unfinished work, then new features; inside each the more important first; otherwise the
    order they already have. Finished tasks keep their place and number.
    """
    levels = {level: rank for rank, level in enumerate(IMPORTANCE)}
    queue = [task for task in tasklist.ordered(tasks) if task["state"] != "done"]
    now = [task["id"] for task in queue]
    wanted = sorted(queue, key=lambda task: (KIND_RANK.get(task["kind"], 9), levels.get(importance(task), len(levels)),
                                             now.index(task["id"])))
    if [task["id"] for task in wanted] == now:
        return {}
    return {task["id"]: str(place * 10) for place, task in enumerate(wanted, 1) if task["order"] != str(place * 10)}


def arrange(cfg, helper):
    """Put the open tasks in the rule's order, each change through the helper. Returns what to tell the owner."""
    moves = arrangement(tasklist.load(cfg["tasks"]))
    if not moves:
        return "The list is already in order: fixes, unfinished work, then new features, the more important first."
    for key, number in moves.items():
        _tell(cfg, helper, "edit", key, f"--order={number}", f"--owner-said={OWNER_SAID}")
    return f"Arranged: {len(moves)} task(s) got a new place. Fixes come first, then unfinished work, then new features."


SAY = (("Run until blocked", "It keeps starting tasks until nothing can move without you."),
       ("Status", "Where everything stands and what needs you."),
       ("What did you send to BUILD for K019, and what came back?", "It shows the brief and the worker's result."),
       ("Pause", "No new task starts; work under way finishes. “Continue” goes on."),
       ("Postpone K019", "Sets one task aside. “Resume K019” brings it back."),
       ("Add a task: …", "It adds what you describe to the list and asks what is missing."),
       ("Prepare the list", "SCOUT reads your project and proposes “Done when” and areas for the drafts."),
       ("Yes, publish it", "Your answer when it asks whether a batch may become a pull request."),
       ("Merge it", "Your answer when a pull request is green and waits for you."))


def _guide(key, title, state, detail, go=None, copy=None):
    return {"id": key, "title": title, "state": state, "detail": detail, "go": go, "copy": copy}


def guide(env, cfg, setup, status=None):
    """The way from a finished setup to running work, step by step, each with where it stands now.

    `go` is (button text, where): ("setup", step), ("tab", name), ("task", id) or ("new", ""). `copy` is
    (button text, the text to copy).
    """
    home = Path(cfg["home"])
    needs = requirements(env, cfg)
    lacking_parts = [one for one in needs if one["state"] != "ready"]
    lines = [f"{one['name']}: {one['detail']}" + (f" What to do: {one['how']}" if one["how"] else "")
             for one in (lacking_parts or needs)]
    steps = [_guide("needs", "What this computer needs", "needs_you" if lacking_parts else "ready",
                    ("Missing or not ready:\n" if lacking_parts else "All in place:\n") + "\n".join(lines),
                    ("Check this computer", ("setup", "parts")))]
    steps += [_guide("project", "The project KazT3 works on", "ready",
                    f"{cfg.get('project', '')}, branch {cfg.get('target', '')}. Everything KazT3 makes is in {home}. "
                    "To work on another project, such as your real one after a trial, make a second setup: it gets "
                    "its own folder, list and record, and this one stays as it is.",
                    ("Set up another project…", ("new", "")))]

    open_steps = [one for one in orchestrator_steps(env, cfg, setup)
                  if one["state"] != "ready" and not one.get("skipped")]
    if open_steps:
        steps.append(_guide("orchestrator", "Get the Orchestrator ready", "needs_you",
                            f"{len(open_steps)} step(s) are open. Next: {open_steps[0]['title']}. "
                            f"{open_steps[0]['detail']}", ("Open the Orchestrator steps", ("setup", "orchestrator"))))
    else:
        steps.append(_guide("orchestrator", "Get the Orchestrator ready", "ready",
                            "Its instructions, profile, T3 project and session are in place.",
                            ("Open the Orchestrator steps", ("setup", "orchestrator"))))

    try:
        tasks = tasklist.load(cfg["tasks"])
        drafts, lacking = draft_gaps(cfg["tasks"])
        problem, missing = "", ""
    except NoList as exc:
        tasks, drafts, lacking, problem, missing = {}, 0, 0, "", str(exc)
    except (TaskError, OSError) as exc:
        tasks, drafts, lacking, problem, missing = {}, 0, 0, str(exc), ""
    open_tasks = [task for task in tasks.values() if task["state"] != "done"]
    ready = [task for task in tasks.values() if task["state"] == "ready"]
    if problem:
        steps.append(_guide("list", "Bring in your task list", "needs_you", f"The list cannot be read: {problem}",
                            ("Open the Tasks tab", ("tab", "tasks"))))
    elif missing:  # nothing is wrong with a list that was not made yet
        steps.append(_guide("list", "Bring in your task list", "not_set_up", f"{missing} {NO_LIST_STEP}",
                            ("Import a list…", ("setup", "tasks"))))
    elif not tasks:
        steps.append(_guide("list", "Bring in your task list", "not_set_up",
                            "The list is empty. Import the list you already have (a Markdown table or list, or a "
                            "CSV); your own file is only read. Or add tasks one by one.",
                            ("Import a list…", ("setup", "tasks"))))
    else:
        steps.append(_guide("list", "Bring in your task list", "ready",
                            f"{len(tasks)} task(s) in the list, {len(open_tasks)} not done. Importing again only "
                            "adds what the list does not have yet.", ("Import a list…", ("setup", "tasks"))))

    if lacking:
        steps.append(_guide("prepare", "Prepare the drafts", "needs_you",
                            f"{lacking} draft(s) do not say when they are done or where the change goes, so they "
                            "cannot run. Say “Prepare the list” to the Orchestrator: SCOUT reads your project and "
                            "writes a proposal. Nothing in your list changes until you approve it. You can also "
                            "fill a task in yourself on the Tasks tab.", ("Open the Tasks tab", ("tab", "tasks")),
                            ("Copy “Prepare the list”", "Prepare the list")))
    else:
        steps.append(_guide("prepare", "Prepare the drafts", "ready" if tasks else "not_set_up",
                            "Every draft says when it is done and where the change goes." if tasks
                            else "Comes after the list.", ("Open the Tasks tab", ("tab", "tasks"))))

    done_rows = len(tasks) - len(open_tasks)
    moves = len(arrangement(tasks)) if tasks and not problem else 0
    if not tasks:
        steps.append(_guide("arrange", "Clean and arrange the list", "not_set_up", "Comes after the list."))
    else:
        steps.append(_guide("arrange", "Clean and arrange the list", "needs_you" if moves else "ready",
                            (f"{moves} task(s) are not where the rule puts them. " if moves else "The list is in order. ")
                            + "The rule: fixes first, then unfinished work, then new features; inside each, the more "
                            "important first. “Arrange the list” on the Tasks tab does it in one go, and Move up "
                            f"and Move down change single places. {done_rows} finished task(s) are hidden there "
                            "unless you ask to see them; mark a task done when it was finished elsewhere.",
                            ("Open the Tasks tab", ("tab", "tasks"))))

    first = first_draft(cfg) if tasks and not problem else ""
    if not tasks:
        steps.append(_guide("confirm", "Confirm what may run", "not_set_up", "Comes after the list."))
    elif ready:
        steps.append(_guide("confirm", "Confirm what may run", "ready",
                            f"{len(ready)} task(s) are ready" + (f", {drafts} still draft(s)." if drafts else ".")
                            + " Only a ready task is ever started. Set the importance and the order here too.",
                            ("Open the Tasks tab", ("tab", "tasks"))))
    else:
        steps.append(_guide("confirm", "Confirm what may run", "needs_you",
                            "No task is ready, so nothing can start. Open a draft, read its “Done when” and areas, "
                            "and set its State to ready.",
                            (f"Open {first}", ("task", first)) if first else ("Open the Tasks tab", ("tab", "tasks"))))

    session = bool(setup.get("confirmed", {}).get("session"))
    steps.append(_guide("start", "Start the work", "ready" if session and ready else "needs_you" if ready else "not_set_up",
                        "In T3, open the Orchestrator session in the KazT3 project and say “Run until blocked”. "
                        "This window never starts work. A task that needs you is parked alone; the others keep "
                        "going." if ready else "Comes when a task is ready.",
                        None, ("Copy “Run until blocked”", "Run until blocked") if ready else None))

    how = PUBLISH_NOW.get(cfg.get("publish", "batch"), "asks you once for each batch")
    merging = ("Every merge waits for your word." if not cfg.get("auto_merge") else
               "Automatic merging is on, but no regression test command is set, so no work can prove itself and every "
               "merge waits for your word." if not cfg.get("regression") else
               "Routine fixes that bring a test of their own merge by themselves when CI is green; anything else "
               "waits for your word.")
    steps.append(_guide("delivery", "Publishing and merging", "ready",
                        f"Verified tasks are combined into one pull request per batch. KazT3 {how}. {merging} "
                        "Nothing is ever deployed.", ("Change these settings", ("setup", "delivery"))))

    mode = mode_line(status)[0] if isinstance(status, dict) else ""
    steps.append(_guide("follow", "Follow it and answer", "ready",
                        "The Overview shows what is open and whose move it is; the Log shows every step. Questions "
                        "and answers go through the Orchestrator session in T3." + (f" Now: {mode}" if mode else ""),
                        ("Open the Overview", ("tab", "overview"))))
    return steps


def _same_path(one, other):
    def plain(path):
        return os.path.normcase(os.path.normpath(str(path)))

    return plain(one) == plain(other)


def provider_state(env, home, profile):
    """Of this folder's own instance in T3: "absent", "ready", or "other" when it does not use this profile
    or cannot be understood. An instance that serves another KazT3 folder is not this folder's."""
    instance = clean_instance(env, home)
    if not any(one["id"] == instance for one in read_t3_instances(env.t3_settings)):
        return "absent"
    try:  # only the two values that say where it points; nothing else of T3's settings is read out
        config = json.loads(env.t3_settings.read_text(encoding="utf-8-sig"))["providerInstances"][instance]
        config = config["config"]
        where, arguments = str(config["homePath"]), str(config["launchArgs"])
    except (OSError, ValueError, KeyError, TypeError):
        return "other"
    return "ready" if _same_path(where, profile) and _names_home(arguments, home) else "other"


def orchestrator_ready(steps):
    return all(step["state"] == "ready" or step.get("skipped") for step in steps)


def _step(key, title, state, detail, actions=()):
    return {"id": key, "title": title, "state": state, "detail": detail, "actions": list(actions)}


def orchestrator_steps(env, cfg, setup):
    """The steps of SETUP.md, each with its state and the buttons that can help."""
    home, confirmed = Path(cfg["home"]), setup.get("confirmed", {})
    profile = setup.get("profile") or str(default_profile(env))
    clean = uses_clean_profile(cfg)
    chosen = shown_name((cfg.get("roles", {}).get("orchestrator") or {}).get("instanceId") or "none")
    needed = {"python", "git", "t3"}
    missing = [i["name"] for i in prerequisites(env) if i["id"] in needed and i["state"] != "ready"]
    if clean and not env.which("claude"):
        missing.append("Claude Code")
    steps = [_step("parts", "Programs", "needs_you" if missing else "ready",
                   f"Missing: {', '.join(missing)}. See “Check this computer”." if missing
                   else "Everything needed is installed.")]

    blocking, warnings = home_problems(home, cfg.get("project"), env)
    steps.append(_step("home", "KazT3 folder", "needs_you" if blocking else "ready",
                       " ".join(blocking + warnings) or f"{home} is a clean place."))

    path = home / "orchestrator.md"
    try:
        current = path.read_text(encoding="utf-8") == instructions_text(home) if path.is_file() else None
    except (OSError, ValueError, SetupError):
        current = False
    state, detail = {True: ("ready", f"In place: {path}"),
                     False: ("needs_you", "The copy is out of date. Copy it again."),
                     None: ("not_set_up", "The Orchestrator's rules are not in the folder yet.")}[current]
    steps.append(_step("instructions", "Orchestrator instructions", state, detail,
                       [("copy_instructions", "Copy into the folder")]))

    if clean:
        if profile_ready(profile):
            state, detail, actions = "ready", f"Profile folder: {profile}.", []
        elif (Path(profile) / "settings.json").is_file():
            state, actions = "needs_you", []
            detail = (f"{profile} holds a settings file without the protections KazT3 needs. Choose a new, empty "
                      "folder above.")
        else:
            state, actions = "not_set_up", [("create_profile", "Create the profile")]
            detail = f"Profile folder: {profile}."
        steps.append(_step("profile", "Clean profile", state,
                           detail + " It keeps your personal memory and instruction files away from the "
                                    "Orchestrator.", actions))
        signed = ((Path(profile) / ".credentials.json").is_file()
                  or confirmed.get("signed_in") in (True, str(profile)))
        steps.append(_step("signin", "Sign in (only you can)", "ready" if signed else "needs_you",
                           "Signed in." if signed else
                           "Copy the command, run it in a PowerShell window, sign in in the browser, then close "
                           "that window.", [] if signed else [("copy_signin", "Copy the sign-in command"),
                                                              ("confirm:signed_in", "I have signed in")]))
        present = provider_state(env, home, profile)
        shown = clean_name(clean_instance(env, home), home)
        steps.append(_step("provider", "Orchestrator provider in T3",
                           {"ready": "ready", "other": "needs_you", "absent": "not_set_up"}[present],
                           {"ready": f"T3 has the “{shown}” instance, pointing at this setup.",
                            "other": f"T3 has a “{shown}” instance for this KazT3 folder, but it does not use "
                                     "this profile folder. In T3 (Settings, then Providers) correct it with the "
                                     "copied values, or remove it there and add it again here.",
                            "absent": "T3 needs one extra Claude instance that uses the clean profile. Every KazT3 "
                                      "folder has its own, so another setup's instance stays as it is. You see "
                                      "the exact change before anything is written."}[present],
                           {"ready": [], "other": [("copy_provider", "Copy the values")],
                            "absent": [("add_provider", "Add it to T3…"), ("copy_provider", "Copy the values")]}
                           [present]))
    else:
        skipped = _step("profile", "Clean profile", "not_set_up",
                        f"Skipped: the Orchestrator uses “{chosen}”, an instance you already have, so your personal "
                        "instruction files and memory can reach it. To use a clean profile, choose "
                        f"{shown_name(CLEAN_INSTANCE)} for the Orchestrator on the Workers step.")
        steps.append({**skipped, "skipped": True})

    added = confirmed.get("project_added")
    steps.append(_step("project", "KazT3 folder as a T3 project", "ready" if added else "needs_you",
                       f"T3 must list {home} as a project.",
                       [("add_project", "Add it to T3…"), ("confirm:project_added", "I added it myself")]))
    steps.append(_step("project_settings", "Project settings in T3",
                       "ready" if confirmed.get("project_settings") else "needs_you",
                       "In T3, open this project's settings. Leave on only the providers you chose here, turn off "
                       "skills and MCP servers the work does not need, and keep “Continue threads after restarts” "
                       "on (Settings, then Maintenance).", [("confirm:project_settings", "Done")]))
    model = clean_name(clean_instance(env, home), home) if clean else chosen
    steps.append(_step("session", "Start the Orchestrator session (only you can)",
                       "ready" if confirmed.get("session") else "needs_you",
                       f"New thread in the KazT3 project (not a new worktree). Model: {model}. Permissions: Full "
                       "access. Full access lets the Orchestrator and every worker reach anything your Windows "
                       "account can; KazT3 controls what is accepted, not what a worker can touch.",
                       [("confirm:session", "I started it")]))
    steps.append(_step("message", "First message", "ready" if confirmed.get("message") else "needs_you",
                       "Send it first and read the answer: it should list no personal instructions or memory. "
                       "Then say “Start”, or “Run until blocked”.",
                       [("copy_message", "Copy the message"), ("confirm:message", "The answer looked right")]))
    return steps
