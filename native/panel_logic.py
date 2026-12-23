"""Everything the KazT3 window decides or writes, kept free of widgets so it can be tested.

The window never starts or supervises work. It prepares a setup, edits the task list through
`tasks` and `intake`, and asks the helper (`kaz.py`, always as a separate process) for the rest.
Standard library only.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
# Isolated mode (python -I) does not put the script's own folder on the import path.
sys.path.insert(0, str(HERE))
import intake  # noqa: E402
import tasks as tasklist  # noqa: E402
from tasks import TaskError  # noqa: E402

MIN_PYTHON = (3, 10)
CLEAN_INSTANCE = "kazOrchestrator"
CLEAN_NAME = "KazT3 Orchestrator"
ROLES = ("orchestrator", "build", "check", "audit")
ROLE_HELP = {
    "orchestrator": "Passes work around and reports to you. It never writes or reviews code.",
    "build": "Writes the change in its own private copy of the project.",
    "check": "Reviews BUILD's change. Must be a different provider from BUILD.",
    "audit": "An extra, independent review. Leave the provider empty if you do not want one.",
}
TIMEOUTS = {"build": "45 minutes", "check": "20 minutes", "audit": "20 minutes"}

# Suggestions only: every field stays free text, because providers add models all the time.
MODEL_SUGGESTIONS = {
    "claudeAgent": ["claude-sonnet-5-6", "claude-opus-5-6", "claude-haiku-5-5", "claude-fable-5-2",
                    "claude-sonnet-5-5", "claude-opus-5-5"],
    "codex": ["gpt-6.2-sol", "gpt-6.3-astra", "gpt-6.1-terra", "gpt-6-luna", "gpt-5.6-luna"],
    "antigravity": ["gemini-3.8-flash", "gemini-4-argon", "gemini-4-carbon"],
}
EFFORT_OPTION = {"claudeAgent": "effort", "codex": "reasoningEffort"}
EFFORT_LEVELS = {"claudeAgent": ["", "low", "medium", "high", "xhigh", "max"],
                 "codex": ["", "low", "medium", "high", "xhigh"]}
# command name -> the T3 driver it serves
PROVIDER_CLIS = {"claude": "claudeAgent", "codex": "codex", "agy": "antigravity", "grok": "grok",
                 "opencode": "opencode", "cursor-agent": "cursor"}

INSTRUCTION_FILES = ("CLAUDE.md", "CLAUDE.local.md", "AGENTS.md", ".claude", ".agents", ".mcp.json")
PUBLISH_CHOICES = {"batch": "Ask me once for each batch", "task": "Ask me for every task",
                   "auto": "Publish without asking"}
STATE_WORDS = {"ready": "Ready", "needs_you": "Needs you", "not_set_up": "Not set up"}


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


def prerequisites(env):
    """Read-only look at what KazT3 needs. Nothing is installed or changed."""
    items = []
    version = ".".join(map(str, sys.version_info[:3]))
    items.append(_item("python", "Python", "ready" if sys.version_info >= MIN_PYTHON else "needs_you",
                       f"Version {version}", "Runs this window and the helper that keeps the rules.",
                       "" if sys.version_info >= MIN_PYTHON else "Install Python 3.10 or newer from python.org."))
    git = env.which("git")
    found = _version_of(git) if git else ""
    items.append(_item("git", "Git", "ready" if found else "needs_you", found or "Not found",
                       "Gives every worker its own private copy of your project and keeps accepted work.",
                       "" if found else "Install Git from git-scm.com, then press Check again."))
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


def role_form(role):
    """A saved role as the three fields the window shows."""
    role = role or {}
    options = role.get("options") or []
    effort = next((str(o.get("value", "")) for o in options
                   if isinstance(o, dict) and o.get("id") in EFFORT_OPTION.values()), "")
    return {"instanceId": role.get("instanceId", ""), "model": role.get("model", ""), "effort": effort}


def role_from_form(name, form, choices, previous=None):
    """The saved form of a role. Settings the window does not show are kept."""
    role = dict(previous or {})
    role["instanceId"], role["model"] = form["instanceId"].strip(), form["model"].strip()
    driver = driver_of(role["instanceId"], choices)
    others = [o for o in role.get("options") or [] if o.get("id") not in EFFORT_OPTION.values()]
    if form.get("effort", "").strip():
        others.append({"id": EFFORT_OPTION.get(driver, "effort"), "value": form["effort"].strip()})
    if others:
        role["options"] = others
    else:
        role.pop("options", None)
    if name in TIMEOUTS:
        role.setdefault("timeout", TIMEOUTS[name])
        # An unattended worker must not stop to ask; it can never exceed the Orchestrator's own access.
        role.setdefault("runtimeMode", "full-access")
    return role


def default_roles(choices):
    """A starting suggestion: BUILD and CHECK on two providers, the Orchestrator on a clean profile."""
    real = [(key, driver) for key, driver in choices.items() if key != CLEAN_INSTANCE]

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
        roles["audit"] = role("audit", *check)
    return roles


def role_problems(roles, choices):
    problems = []
    for name in ("orchestrator", "build", "check"):
        role = roles.get(name) or {}
        if not role.get("instanceId") or not role.get("model"):
            problems.append(f"Choose a provider and a model for {name.upper()}.")
    audit = roles.get("audit") or {}
    if audit.get("instanceId") and not audit.get("model"):
        problems.append("Choose a model for AUDIT, or clear its provider to leave AUDIT out.")
    build, check = (roles.get("build") or {}).get("instanceId"), (roles.get("check") or {}).get("instanceId")
    if build and check:
        same = build == check or (driver_of(build, choices) and driver_of(build, choices) == driver_of(check, choices))
        if same:
            problems.append("BUILD and CHECK must be on different providers, so the reviewer does not share "
                            "the builder's blind spots. Change one of them.")
    for name in ("build", "check", "audit"):
        if (roles.get(name) or {}).get("instanceId") == CLEAN_INSTANCE:
            problems.append(f"{name.upper()} cannot use {CLEAN_NAME}: that profile is not allowed to edit. "
                            "Choose another provider.")
    return problems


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

def default_settings():
    return {
        "home": "", "project": "", "target": "main", "tasks": "", "work_dir": "",
        "roles": {},
        "checks": [], "regression": None, "test_paths": [], "require_regression_for": ["fix"],
        "protected": [".github/", "**/*.lock"], "never_publish": [], "max_changed_lines": 800,
        "limits": {"repairs": 3, "starts": 10}, "parallel": 2, "features_wait_for_fixes": False,
        "publish": "batch", "auto_merge": False, "build_notes": "",
    }


def merge(saved):
    """Saved settings over the defaults. Keys the window does not know are kept as they are."""
    merged = {**default_settings(), **(saved or {})}
    merged["limits"] = {**default_settings()["limits"], **(merged.get("limits") or {})}
    merged["roles"] = dict(merged.get("roles") or {})
    return merged


def with_home(cfg, home):
    """Point the settings at a home folder. The list and working copies live inside it."""
    home = Path(home)
    cfg.update(home=str(home), work_dir=str(home / "work"), tasks=str(home / "tasks.csv"))
    return cfg


def settings_path(home):
    return Path(home) / "settings.json"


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
    if cfg.get("publish") not in PUBLISH_CHOICES:
        problems.append("Choose when KazT3 asks before publishing.")
    return problems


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
    return problems + test_problems(cfg) + role_problems(cfg.get("roles") or {}, choices) + rule_problems(cfg)


def save_settings(cfg, choices):
    """Write <home>/settings.json in one step, only if the settings are complete."""
    problems = settings_problems(cfg, choices)
    if problems:
        raise SetupError("\n".join(problems))
    saved = dict(cfg)
    saved["roles"] = {name: role for name, role in cfg["roles"].items() if role.get("instanceId")}
    path = settings_path(cfg["home"])
    _save_text(path, json.dumps(saved, indent=2, ensure_ascii=False) + "\n", "The settings")
    return path


def read_setup(home):
    """Progress of the wizard and the Orchestrator steps, so closing the window loses nothing."""
    try:
        data = _read_json(Path(home) / "setup.json") or {}
    except SetupError:
        data = {}  # only remembered answers, so starting them again is safe
    return {"draft": data.get("draft") or {}, "profile": data.get("profile") or "",
            "confirmed": data.get("confirmed") or {}}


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


def activity_from_record(answers, tasks):
    """{task id: {"stage", ...}} from the `report` and `status` answers, in the words `tasks` understands.

    Give the report first and the status last: a later answer about the same task wins.
    """
    by_list = {"achieved": "verified", "dropped": "parked", "waiting_for_owner": "parked", "working": "running"}
    by_stage = {"build": "running", "check": "running", "running": "running", "parked": "parked",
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
            if parent == "dropped":  # given up by the owner: it holds nothing and must not restart by itself
                entry.update(work=False, reason="you dropped its last run. Postpone it, or ask for it again.")
            found[key] = entry
    return found


OVERVIEW_SECTIONS = (("Can start now", ("start",)), ("Needs you", ("owner",)),
                     ("Missing details", ("incomplete",)), ("In progress", ("running", "publish", "merge")),
                     ("Waiting", ("waiting", "queued")), ("Postponed", ("postponed",)),
                     ("Not confirmed yet", ("draft",)), ("Done", ("done",)))


def overview(cfg, answers=()):
    """[(heading, [(id, title, reason)])] from the task list and, if known, what is in progress."""
    tasks = tasklist.load(cfg["tasks"])
    picked = tasklist.eligible(tasks, activity_from_record(answers, tasks), cfg)
    sections = []
    for heading, codes in OVERVIEW_SECTIONS:
        rows = [(key, tasks[key]["title"], one["reason"]) for key, one in picked.status.items()
                if one["status"] in codes]
        sections.append((heading, rows))
    return sections


def task_rows(cfg, answers=()):
    tasks = tasklist.load(cfg["tasks"])
    picked = tasklist.eligible(tasks, activity_from_record(answers, tasks), cfg)
    return [{**tasks[key], "status": one["reason"]} for key, one in picked.status.items()]


def log_entries(data, task="", problems_only=True):
    """Failures, holds and decisions found anywhere in a report or history answer, newest first."""
    routine = ("start", "sent", "worker", "received", "note", "clean", "verified", "paused", "continued")
    bad = ("fail", "hold", "not accepted", "reject", "back", "park", "block")
    entries = []
    for parent, one, key in _walk(data):
        keys = ("summary", "why", "reason", "outcome", "message")
        summary = next((one[k] for k in keys if isinstance(one.get(k), str) and one[k]), None)
        if not summary or (parent in ("", "data", "result") and not (one.get("kind") or one.get("event"))):
            continue
        kind = str(one.get("kind") or one.get("event") or parent).lower()
        kind = {"waiting_for_owner": "parked"}.get(kind, kind)
        if task and key and key != task:
            continue
        if problems_only and kind in routine:
            continue
        # A gate or a verdict matters here only when it did not pass.
        if problems_only and kind in ("gate", "verdict") and not any(word in summary.lower() for word in bad):
            continue
        when = str(next((one[k] for k in ("time", "when", "since", "at", "date") if one.get(k)), ""))
        entries.append({"time": when, "task": key or task, "kind": kind, "summary": summary,
                        "detail": render(one)})
    return sorted(reversed(entries), key=lambda e: e["time"], reverse=True)


def tasks_with_history(report, status):
    """Ids of every task a worker was ever started for, so their histories can be read."""
    found = []
    for answer in (status, report):
        for _, one, _ in _walk(answer):
            if isinstance(one.get("task"), str):
                found.append(one["task"])
            if isinstance(one.get("by_task"), dict):
                found.extend(str(key) for key in one["by_task"])
    return list(dict.fromkeys(found))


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
    return {name: value.strip() for name, value in form.items() if value.strip() != task.get(name, "")}


def _require_complete(task):
    if task["state"] == "ready" and not (task["criteria"] and task["areas"]):
        raise SetupError(f"{task['id']} cannot be ready yet: it needs acceptance criteria and areas.")


def correct_row(path, task_id, form):
    """Save one edited row of an imported list."""
    task = tasklist.load(path)[task_id]
    changes = changed_fields(task, form)
    return intake.apply_corrections(path, {task_id: changes}) if changes else analyse_list(path)


def split_row(path, task_id, text):
    parts = [{"title": title} for title in lines(text)]
    if len(parts) < 2:
        raise SetupError("Write at least two parts, one title per line.")
    return intake.apply_corrections(path, {task_id: {"split": parts}})


def drop_row(path, task_id):
    return intake.apply_corrections(path, {task_id: {"drop": True}})


def confirm_ready(path, report):
    """Mark everything that has no blocker left as ready to run."""
    corrections = {entry["id"]: {"state": "ready"} for entry in report["groups"]["ready_after_confirm"]}
    if not corrections:
        raise SetupError("Nothing is waiting for your confirmation. Fill in criteria and areas first.")
    return intake.apply_corrections(path, corrections)


def edit_task(path, task_id, form):
    """Change a task in the list in use. A change to what it asks for raises its revision."""
    book = tasklist.TaskFile(path)
    task = book.tasks[task_id]
    changes = changed_fields(task, form)
    if not changes:
        return []
    if changes.get("state", "postponed") != "postponed":
        changes["until"] = ""
    after = {**task, **changes}
    _require_complete(after)
    if task["state"] != "draft" and "rev" not in changes and tasklist.signature(after) != tasklist.signature(task):
        changes["rev"] = str(int(task["rev"]) + 1)
    return book.rewrite({task_id: changes})


def move_step(path, task_id, direction):
    """Move one place up (-1) or down (+1) among the tasks of the same group."""
    book = tasklist.TaskFile(path)
    task = book.tasks[task_id]
    if task["state"] == "done":
        raise SetupError(f"{task_id} is done, so it has no place in the queue.")
    group = [t["id"] for t in tasklist.ordered(book.tasks)
             if (t["kind"] == "new") == (task["kind"] == "new") and t["state"] != "done"]
    index = group.index(task_id)
    other = index + direction
    if not 0 <= other < len(group):
        kind = "new features" if task["kind"] == "new" else "fixes and unfinished work"
        raise SetupError(f"{task_id} is already {'first' if direction < 0 else 'last'} among the {kind}.")
    return book.move(task_id, group[other]) if direction < 0 else book.move(group[other], task_id)


def list_action(path, action, task_id, until=""):
    book = tasklist.TaskFile(path)
    if action == "postpone":
        return book.postpone(task_id, until.strip() or None)
    if action == "resume":
        return book.resume(task_id)
    if action == "done":
        return book.mark_done(task_id)
    raise SetupError(f"Unknown action {action}.")


# ---------------------------------------------------------------- the Orchestrator

def uses_clean_profile(cfg):
    return (cfg.get("roles", {}).get("orchestrator") or {}).get("instanceId") == CLEAN_INSTANCE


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


def create_profile(profile, env):
    """Write the clean profile's settings, never over an existing file."""
    _refuse_own_profile(profile, env)
    path = Path(profile) / "settings.json"
    if path.exists():
        raise SetupError(f"{path} already exists, so it was left as it is. Choose another folder for a new profile.")
    _save_text(path, json.dumps(profile_settings(), indent=2) + "\n", "The profile")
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


def provider_entry(home, profile):
    """The T3 provider instance that runs the Orchestrator."""
    variables = {"CLAUDE_CODE_DISABLE_CLAUDE_MDS": "1", "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
                 "ENABLE_CLAUDEAI_MCP_SERVERS": "false", "CLAUDE_CODE_DISABLE_BUNDLED_SKILLS": "1",
                 "BASH_DEFAULT_TIMEOUT_MS": "7200000", "BASH_MAX_TIMEOUT_MS": "7200000"}
    return {"driver": "claudeAgent", "displayName": CLEAN_NAME, "enabled": True,
            "environment": [{"name": k, "value": v, "sensitive": False} for k, v in variables.items()],
            "config": {"homePath": str(profile),
                       "launchArgs": f'--append-system-prompt-file "{slashed(Path(home) / "orchestrator.md")}" '
                                     "--no-chrome"}}


def add_provider_instance(env, home, profile, *, apply=False):
    """Add the Orchestrator instance to T3. Without `apply`, only say what would change."""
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
    if CLEAN_INSTANCE in instances:
        raise SetupError(f"T3 already has an instance called {CLEAN_INSTANCE}. Nothing was changed.")
    entry = provider_entry(home, profile)
    change = (f"Add one provider instance, “{CLEAN_NAME}” ({CLEAN_INSTANCE}), to {path}.\n"
              "Nothing else in T3 changes, and a copy of the file is kept beside it.\n\n"
              + json.dumps({CLEAN_INSTANCE: entry}, indent=2))
    if apply:
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        _save_text(path.with_name(f"{path.name}.kazt3-{stamp}.bak"), original, "The copy of T3's settings")
        data["providerInstances"] = {**instances, CLEAN_INSTANCE: entry}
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


def _step(key, title, state, detail, actions=()):
    return {"id": key, "title": title, "state": state, "detail": detail, "actions": list(actions)}


def orchestrator_steps(env, cfg, setup):
    """The steps of SETUP.md, each with its state and the buttons that can help."""
    home, confirmed = Path(cfg["home"]), setup.get("confirmed", {})
    profile = setup.get("profile") or str(default_profile(env))
    clean = uses_clean_profile(cfg)
    chosen = (cfg.get("roles", {}).get("orchestrator") or {}).get("instanceId") or "none"
    needed = {"python", "git", "t3"}
    missing = [i["name"] for i in prerequisites(env) if i["id"] in needed and i["state"] != "ready"]
    if clean and not env.which("claude"):
        missing.append("Claude Code")
    steps = [_step("parts", "Programs", "needs_you" if missing else "ready",
                   f"Missing: {', '.join(missing)}. See step 1." if missing else "Everything needed is installed.")]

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
        ready = profile_ready(profile)
        steps.append(_step("profile", "Clean profile", "ready" if ready else "not_set_up",
                           f"Profile folder: {profile}. It keeps your personal memory and instruction files away "
                           "from the Orchestrator.", [("create_profile", "Create the profile")]))
        signed = (Path(profile) / ".credentials.json").is_file() or confirmed.get("signed_in")
        steps.append(_step("signin", "Sign in (only you can)", "ready" if signed else "needs_you",
                           "Copy the command, run it in a PowerShell window, sign in in the browser, then close "
                           "that window.", [("copy_signin", "Copy the sign-in command"),
                                            ("confirm:signed_in", "I have signed in")]))
        present = any(one["id"] == CLEAN_INSTANCE for one in read_t3_instances(env.t3_settings))
        steps.append(_step("provider", "Orchestrator provider in T3", "ready" if present else "not_set_up",
                           f"T3 has the “{CLEAN_NAME}” instance." if present else
                           "T3 needs one extra Claude instance that uses the clean profile. You see the exact "
                           "change before anything is written.",
                           [] if present else [("add_provider", "Add it to T3…"),
                                               ("copy_provider", "Copy the values")]))
    else:
        steps.append(_step("profile", "Clean profile", "not_set_up",
                           f"Skipped: the Orchestrator uses “{chosen}”, an instance you already have, so your "
                           "personal instruction files and memory can reach it. To use a clean profile, choose "
                           f"{CLEAN_INSTANCE} for the Orchestrator in step 5."))

    added = confirmed.get("project_added")
    steps.append(_step("project", "KazT3 folder as a T3 project", "ready" if added else "needs_you",
                       f"T3 must list {home} as a project.",
                       [("add_project", "Add it to T3…"), ("confirm:project_added", "I added it myself")]))
    steps.append(_step("project_settings", "Project settings in T3",
                       "ready" if confirmed.get("project_settings") else "needs_you",
                       "In T3, open this project's settings. Leave on only the providers you chose here, turn off "
                       "skills and MCP servers the work does not need, and keep “Continue threads after restarts” "
                       "on (Settings, then Maintenance).", [("confirm:project_settings", "Done")]))
    model = CLEAN_NAME if clean else chosen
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
