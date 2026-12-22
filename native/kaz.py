"""KazT3 native helper. Deterministic, no AI, standard library only.

The kaz-task T3 workflow calls one command per step. Each command reads one JSON
object on stdin and prints one JSON object. Nothing here keeps its own state: the
workflow carries the context between steps, and Git holds every artifact.

Commands
  prepare   make a private working copy for BUILD and return its instructions
  gate      turn BUILD's edits into a candidate commit and verify it
  verdict   validate the reviewer's reply and decide the next step
  workflow  write the T3 workflow file with this installation's paths
  check     validate a settings file and task list without side effects
  detect    read a project folder and propose its test commands for the settings
"""
from __future__ import annotations

import argparse
import csv
import fnmatch
import hashlib
import io
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
TASK_FIELDS = "id title kind order rev state areas criteria depends risk value impact effort".split()
SECRET_NAMES = r"(TOKEN|SECRET|PASSWORD|PASSWD|API_?KEY|CREDENTIAL)"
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
    "build_notes": "",
    "env_drop": SECRET_NAMES,
    "diff_in_brief": 60000,
}


class Hold(Exception):
    """A stop the owner should see. The message is shown as the reason."""


def require(ok, reason):
    if not ok:
        raise Hold(reason)


# ---------------------------------------------------------------- settings and tasks

def load_settings(path):
    path = Path(path)
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise Hold(f"Settings file cannot be read: {exc}") from None
    require(isinstance(raw, dict), "Settings must be a JSON object")
    s = {**DEFAULTS, **raw}
    s["limits"] = {**DEFAULTS["limits"], **raw.get("limits", {})}
    for key in ("project", "tasks", "work_dir"):
        require(isinstance(s.get(key), str) and s[key], f"Settings need \"{key}\"")
        s[key] = str(Path(s[key]).expanduser().resolve())
    require(Path(s["project"]).is_dir(), "Project folder does not exist")
    roles = s.get("roles")
    require(isinstance(roles, dict) and {"build", "check"} <= set(roles), "Settings need roles.build and roles.check")
    for name in ("build", "check"):
        role = roles[name]
        require(isinstance(role, dict) and role.get("instanceId") and role.get("model"),
                f"roles.{name} needs instanceId and model")
        role.setdefault("runtimeMode", "auto")
        role.setdefault("timeout", "45 minutes" if name == "build" else "20 minutes")
    require(roles["build"]["instanceId"] != roles["check"]["instanceId"],
            "BUILD and CHECK must use different providers")
    for check in s["checks"]:
        require(isinstance(check, dict) and check.get("name") and isinstance(check.get("argv"), list) and check["argv"],
                "Each check needs a name and an argv list")
    if s["regression"]:
        require(isinstance(s["regression"].get("argv"), list) and "{tests}" in s["regression"]["argv"],
                "regression.argv must be a list containing \"{tests}\"")
    return s


def load_tasks(path):
    try:
        raw = Path(path).read_bytes()
    except OSError as exc:
        raise Hold(f"Task list cannot be read: {exc}") from None
    require(len(raw) <= 2_000_000, "Task list is too large")
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")), strict=True)
    require(reader.fieldnames == TASK_FIELDS, "Task list columns must be: " + ",".join(TASK_FIELDS))
    tasks = {}
    for row in reader:
        require(None not in row and None not in row.values(), f"Malformed row {reader.line_num}")
        item = {k: v.strip() for k, v in row.items()}
        key = item["id"]
        require(re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,39}", key) and key not in tasks, f"Invalid or duplicate task ID {key!r}")
        require(item["title"], f"{key} needs a title")
        require(item["kind"] in ("fix", "finish", "new"), f"{key}: kind must be fix, finish or new")
        require(item["state"] in ("ready", "postponed", "decision", "done", "draft"), f"{key}: unknown state")
        require(re.fullmatch(r"[1-9][0-9]{0,6}", item["rev"]), f"{key}: rev must be a positive number")
        tasks[key] = item
    return tasks


def signature(task):
    """Identity of a task's scope. Order, value, impact, effort and state may change freely."""
    scope = {k: v for k, v in task.items() if k not in ("order", "value", "impact", "effort", "state")}
    return hashlib.sha256(json.dumps(scope, sort_keys=True).encode()).hexdigest()


def runnable_task(settings, task_id):
    tasks = load_tasks(settings["tasks"])
    require(task_id in tasks, f"Task {task_id} is not in the list")
    task = tasks[task_id]
    require(task["state"] == "ready", f"{task_id} is {task['state']}, not ready")
    require(task["criteria"], f"{task_id} needs acceptance criteria before it can run")
    require(task["areas"].split(), f"{task_id} needs the areas it may change")
    pending = [d for d in task["depends"].split() if tasks.get(d, {}).get("state") != "done"]
    require(not pending, f"{task_id} waits for " + " ".join(pending))
    return task


def log(settings, event, **fields):
    """Append one line for people to read. Never read back to make a decision."""
    try:
        folder = Path(settings["work_dir"])
        folder.mkdir(parents=True, exist_ok=True)
        row = {"time": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "event": event, **fields}
        with (folder / "events.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        pass


# ---------------------------------------------------------------- git

def run_git(args, *, cwd, index=None, data=None, env_extra=None):
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    if index:
        env["GIT_INDEX_FILE"] = str(index)
    if env_extra:
        env.update(env_extra)
    cmd = ["git", "--no-replace-objects", "-c", "core.hooksPath=" + os.devnull, "-c", "core.fsmonitor=false",
           "-c", "core.quotePath=false", *args]
    try:
        done = subprocess.run(cmd, cwd=cwd, env=env, input=data, capture_output=True, timeout=600)
    except subprocess.TimeoutExpired:
        raise Hold("Git timed out during " + args[-1 if args[0].startswith("--") else 0]) from None
    if done.returncode:
        name = next((a for a in args if not a.startswith("-") and a not in (str(cwd),)), "command")
        raise Hold(f"Git {name} failed: " + done.stderr.decode("utf-8", "replace").strip()[-300:])
    return done.stdout.decode("utf-8", "replace")


class Repo:
    """The trusted project repository. The worker's own .git folder is never read."""

    def __init__(self, project):
        self.project = str(project)
        self.gitdir = run_git(["rev-parse", "--absolute-git-dir"], cwd=self.project).strip()

    def git(self, *args, work=None, index=None, data=None, env_extra=None, raw=False):
        base = ["--git-dir", self.gitdir] + (["--work-tree", str(work)] if work else [])
        out = run_git([*base, *args], cwd=str(work) if work else self.gitdir, index=index, data=data,
                      env_extra=env_extra)
        return out if raw else out.strip()

    def snapshot(self, base, folder, index):
        """Tree of the folder's current content, compared with base, honouring ignore rules."""
        Path(index).unlink(missing_ok=True)
        self.git("read-tree", base, index=index)
        self.git("add", "-A", work=folder, index=index)
        return self.git("write-tree", index=index)

    def export(self, tree, dest, index):
        Path(index).unlink(missing_ok=True)
        Path(dest).mkdir(parents=True, exist_ok=True)
        self.git("read-tree", tree, index=index)
        self.git("checkout-index", "-a", "-f", work=dest, index=index)


def commit(repo, tree, base, message):
    """Same tree, base and message always give the same commit, so a replayed step is harmless."""
    when = int(repo.git("show", "-s", "--format=%ct", base)) + 1
    stamp = f"{when} +0000"
    name = "KazT3"
    env = dict(GIT_AUTHOR_NAME=name, GIT_COMMITTER_NAME=name, GIT_AUTHOR_EMAIL="kazt3@localhost",
               GIT_COMMITTER_EMAIL="kazt3@localhost", GIT_AUTHOR_DATE=stamp, GIT_COMMITTER_DATE=stamp)
    return repo.git("commit-tree", tree, "-p", base, "-F", "-", data=message.encode(), env_extra=env)


def matches(path, patterns):
    for pattern in patterns:
        pattern = pattern.replace("\\", "/")
        if any(ch in pattern for ch in "*?["):
            if fnmatch.fnmatchcase(path, pattern):
                return True
        else:
            plain = pattern.rstrip("/")
            if path == plain or path.startswith(plain + "/"):
                return True
    return False


# ---------------------------------------------------------------- running project commands

def run_command(argv, cwd, timeout, settings):
    """Run a command from the owner's settings. Returns (exit code or None on timeout, output tail)."""
    drop = re.compile(settings["env_drop"], re.I)
    env = {k: v for k, v in os.environ.items() if not drop.search(k)}
    env.update(GIT_TERMINAL_PROMPT="0", CI="true")
    kwargs = dict(cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    else:
        kwargs["start_new_session"] = True
    argv = [shutil.which(argv[0]) or argv[0], *argv[1:]]
    try:
        child = subprocess.Popen(argv, **kwargs)
    except OSError as exc:
        return 127, f"Could not start {argv[0]}: {exc}"
    try:
        out, _ = child.communicate(timeout=timeout)
        code = child.returncode
    except subprocess.TimeoutExpired:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(child.pid)], capture_output=True)
        else:
            os.killpg(child.pid, signal.SIGKILL)
        out, _ = child.communicate()
        code = None
    return code, out.decode("utf-8", "replace")[-2500:].strip()


def expand(argv, tests=()):
    result = []
    for arg in argv:
        if arg == "{tests}":
            result.extend(tests)
        else:
            result.append(arg.replace("{python}", sys.executable))
    return result


# ---------------------------------------------------------------- replies

def parse_reply(text):
    """Accept one JSON object, alone or in one ```json fence. Anything else is not a reply."""
    if isinstance(text, dict):
        return text
    if not isinstance(text, str):
        return None
    body = text.strip()
    fenced = re.fullmatch(r"```(?:json)?\r?\n([\s\S]*?)\r?\n```", body)
    if fenced:
        body = fenced.group(1)

    def unique(pairs):
        if len(dict(pairs)) != len(pairs):
            raise ValueError("duplicate key")
        return dict(pairs)

    try:
        value = json.loads(body, object_pairs_hook=unique)
    except (ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


# ---------------------------------------------------------------- briefs

def task_view(task):
    return {k: task[k] for k in ("id", "title", "kind", "criteria", "areas")}


def build_brief(settings, ctx):
    task = ctx["task"]
    parts = [
        "You are BUILD in an automated pipeline. The current folder is a private working copy of the project. "
        "Work only inside it.",
        "Rules:\n"
        "- Read the project's own contributor instructions and follow its conventions.\n"
        "- Change only what the task needs, inside the allowed areas. Test files may be added or changed.\n"
        "- Do not commit, push, create branches or change Git settings. The host creates the commit.\n"
        "- Do not weaken, skip or delete existing tests.\n"
        + ("- This is a fix: add a regression test that fails before your change and passes after it.\n"
           if task["kind"] in settings["require_regression_for"] and settings["regression"] else "")
        + "- Run the relevant tests yourself before you finish.",
        "Task, in the owner's words (JSON):\n" + json.dumps(task_view(task), ensure_ascii=False, indent=1),
        "Allowed areas: " + ", ".join(task["areas"].split()),
    ]
    if settings["build_notes"]:
        parts.append("How to work in this project:\n" + settings["build_notes"])
    if ctx.get("feedback"):
        parts.append("Earlier work is in this folder. Points to resolve:\n"
                     + "\n".join("- " + f for f in ctx["feedback"]))
    parts.append("Submit your result with the t3_submit_output tool only when all work is complete and every test "
                 "you started has finished. Do not submit while something is still running.\n"
                 "- summary: what you changed and why\n"
                 "- regression_tests: relative paths of the test files you added or changed\n"
                 "- blocked: empty text")
    parts.append("If the task is already done, cannot be done within these rules, or needs a decision from the "
                 "owner, change nothing and submit with blocked set to the reason and what you recommend.")
    return "\n\n".join(parts)


def check_brief(settings, ctx, diff, evidence, changed):
    limit = settings["diff_in_brief"]
    shown = diff if len(diff) <= limit else diff[:limit] + "\n[diff cut here; read the files in this folder]"
    return "\n\n".join([
        "You are CHECK, an independent reviewer in an automated pipeline. The current folder is a private copy "
        f"of the project at candidate commit {ctx['candidate']}. You may read and run anything here. "
        "Whatever you change is discarded; do not try to fix the code.",
        "Decide whether the candidate meets the acceptance criteria, is correct, stays within the task, and "
        "introduces no regression. Judge the code and the evidence yourself. Passing tests alone are not proof.",
        "Task, in the owner's words (JSON):\n" + json.dumps(task_view(ctx["task"]), ensure_ascii=False, indent=1),
        "Changed files:\n" + "\n".join(changed),
        "What the host verified:\n" + "\n".join("- " + line for line in evidence),
        "Diff from the base:\n" + shown,
        "Submit your result with the t3_submit_output tool:\n"
        "- commit: " + ctx["candidate"] + "\n- verdict: PASS or FIX or HOLD\n- findings: list of texts\n"
        "PASS has no findings. FIX lists concrete problems the builder can repair. "
        "HOLD lists what needs the owner's decision.",
    ])


def t3_project(settings, action, folder, title=None):
    """T3 starts an agent only in a folder it knows as a project. Skipped when no T3 command is set."""
    cli = settings.get("t3_cli")
    if not cli:
        return
    argv = [*cli["argv"], "project", action, str(folder)] + (["--title", title] if title else [])
    done = subprocess.run(argv, env={**os.environ, **cli.get("env", {})}, capture_output=True, timeout=60,
                          creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    text = (done.stdout + done.stderr).decode("utf-8", "replace")
    if action == "add":
        require(done.returncode == 0 or "already" in text.lower(), "T3 could not add the working copy as a project: "
                + text.strip()[-300:])


def agent(settings, ctx, role, folder, brief):
    require(ctx["starts"] < settings["limits"]["starts"],
            f"Worker start limit of {settings['limits']['starts']} reached for this task")
    ctx["starts"] += 1
    t3_project(settings, "add", folder, f"KazT3 {ctx['task']['id']} {role}")
    spec = settings["roles"][role]
    model = {"instanceId": spec["instanceId"], "model": spec["model"]}
    if spec.get("options"):
        model["options"] = spec["options"]
    task = ctx["task"]
    return {"role": role, "title": f"{task['id']} {role.upper()} | {task['title']}"[:120], "project": str(folder),
            "model": model, "runtimeMode": spec["runtimeMode"], "timeout": spec["timeout"], "brief": brief}


# ---------------------------------------------------------------- commands

def still_current(settings, ctx):
    task = runnable_task(settings, ctx["task"]["id"])
    require(signature(task) == ctx["signature"], f"{task['id']} changed while it was running. Review it and raise rev.")


def repair(settings, ctx, findings):
    task = ctx["task"]
    if ctx["repairs"] >= settings["limits"]["repairs"]:
        raise Hold(f"{task['id']}: repairs exhausted. Still open: " + " | ".join(findings)[:600])
    ctx["repairs"] += 1
    ctx["feedback"] = findings
    log(settings, "repair", task=task["id"], rev=task["rev"], run=ctx["run"], repair=ctx["repairs"], findings=findings)
    build = Path(ctx["workdir"]) / "build"
    return {"ctx": ctx, "agent": agent(settings, ctx, "build", build, build_brief(settings, ctx))}


def prepare(settings, data):
    run = data.get("run")
    require(isinstance(run, str) and re.fullmatch(r"[A-Za-z0-9_-]{6,80}", run), "Missing run id")
    task = runnable_task(settings, str(data.get("task", "")))
    repo = Repo(settings["project"])
    base = repo.git("rev-parse", "--verify", "refs/heads/" + settings["target"] + "^{commit}")
    workdir = Path(settings["work_dir"]) / f"{task['id']}-r{task['rev']}-{run[:12]}"
    build, marker = workdir / "build", workdir / "prepared.json"
    reuse, feedback = data.get("reuse"), []
    if marker.exists():
        base = json.loads(marker.read_text(encoding="utf-8"))["base"]
    elif reuse:
        require(isinstance(reuse, str) and re.fullmatch(r"[A-Za-z0-9_-]{6,80}", reuse), "Invalid run to reuse")
        old = Path(settings["work_dir"]) / f"{task['id']}-r{task['rev']}-{reuse[:12]}"
        require((old / "prepared.json").exists() and (old / "build").is_dir(), "No earlier work to reuse for that run")
        base = json.loads((old / "prepared.json").read_text(encoding="utf-8"))["base"]
        if build.exists():
            shutil.rmtree(build, onerror=_force_remove)
        workdir.mkdir(parents=True, exist_ok=True)
        shutil.copytree(old / "build", build, symlinks=True)
        marker.write_text(json.dumps({"base": base, "reused": reuse}), encoding="utf-8")
    else:
        if build.exists():
            shutil.rmtree(build, onerror=_force_remove)
        workdir.mkdir(parents=True, exist_ok=True)
        run_git(["clone", "--quiet", "--local", "--no-checkout", settings["project"], str(build)], cwd=str(workdir))
        run_git(["checkout", "--quiet", "--detach", base], cwd=str(build))
        run_git(["remote", "remove", "origin"], cwd=str(build))
        marker.write_text(json.dumps({"base": base}), encoding="utf-8")
    if json.loads(marker.read_text(encoding="utf-8")).get("reused"):
        feedback = ["Work from an earlier, interrupted attempt is already in this folder. Review it, complete it "
                    "if anything is missing, run the tests, then submit."]
    ctx = {"task": task, "signature": signature(task), "base": base, "run": run, "workdir": str(workdir),
           "repairs": 0, "starts": 0, "seen": [], "feedback": feedback}
    log(settings, "start", task=task["id"], rev=task["rev"], run=run, base=base)
    return {"ctx": ctx, "title": f"{task['id']} | {task['title']}"[:120],
            "agent": agent(settings, ctx, "build", build, build_brief(settings, ctx))}


def gate(settings, data):
    ctx = data["ctx"]
    still_current(settings, ctx)
    task, base = ctx["task"], ctx["base"]
    workdir = Path(ctx["workdir"])
    build, index = workdir / "build", workdir / "gate.index"
    repo = Repo(settings["project"])
    reply = parse_reply(data.get("reply"))
    findings = []
    if reply and isinstance(reply.get("blocked"), str) and reply["blocked"].strip():
        raise Hold(f"{task['id']}: BUILD could not proceed. " + reply["blocked"].strip()[:700])
    if reply is None or not isinstance(reply.get("summary"), str):
        findings.append("Your final reply was not the single JSON object that was asked for.")
        reply = {}

    tree = repo.snapshot(base, build, index)
    if tree == repo.git("rev-parse", base + "^{tree}"):
        return repair(settings, ctx, findings + ["No change was made in the working copy."])
    if tree in ctx["seen"]:
        return repair(settings, ctx, findings + ["This is identical to an attempt that was already rejected."])
    ctx["seen"].append(tree)
    message = f"{task['title']}\n\nTask {task['id']} revision {task['rev']}. Prepared by KazT3, not yet reviewed."
    candidate = commit(repo, tree, base, message)

    changed, removed_tests, lines = [], [], 0
    for row in repo.git("diff", "--raw", "--no-renames", "--no-abbrev", base, candidate).splitlines():
        meta, path = row.split("\t", 1)
        _, new_mode, _, _, status = meta.split()
        changed.append(path)
        if new_mode not in ("100644", "100755", "000000"):
            findings.append(f"{path}: links and nested repositories are not accepted.")
        if status == "D" and matches(path, settings["test_paths"]):
            removed_tests.append(path)
    for row in repo.git("diff", "--numstat", "--no-renames", base, candidate).splitlines():
        added, deleted, _ = row.split("\t", 2)
        lines += sum(int(n) for n in (added, deleted) if n.isdigit())
    areas = task["areas"].split()
    outside = [p for p in changed if not matches(p, areas) and not matches(p, settings["test_paths"])]
    guarded = [p for p in changed if matches(p, settings["protected"])]
    if outside:
        findings.append("Outside the allowed areas, revert these: " + ", ".join(outside[:20]))
    if guarded:
        findings.append("Protected paths must not change: " + ", ".join(guarded[:20]))
    if removed_tests:
        findings.append("Existing tests were deleted: " + ", ".join(removed_tests[:20]))
    if lines > settings["max_changed_lines"]:
        raise Hold(f"{task['id']}: the change is {lines} lines, above the limit of {settings['max_changed_lines']}. "
                   "Split the task or raise the limit.")
    public = (repo.git("diff", "--no-ext-diff", "--no-textconv", base, candidate, raw=True) + message
              + "\n".join(changed)).casefold()
    leaked = [w for w in settings["never_publish"] if w and w.casefold() in public]
    if leaked:
        findings.append("The change contains words that must never be published. Remove every mention of: "
                        + ", ".join(leaked))
    if findings:
        return repair(settings, ctx, findings)

    evidence = [f"Only allowed areas changed ({len(changed)} files, {lines} lines)."]
    scratch = workdir / "verify"
    try:
        tests = [p for p in changed if matches(p, settings["test_paths"]) and p not in removed_tests]
        named = [p for p in reply.get("regression_tests", []) if isinstance(p, str) and p in tests]
        need = task["kind"] in settings["require_regression_for"] and settings["regression"]
        if need and not named:
            findings.append("A fix needs a regression test. Add one under the project's test paths and list it "
                            "in regression_tests.")
        clean = scratch / "candidate"
        _reset(clean)
        repo.export(candidate, clean, workdir / "verify.index")
        spec = settings["regression"] or {}
        if need and named and spec.get("match"):
            named = [p for p in named if matches(p, spec["match"])]
            if not named:
                findings.append("List at least one regression test file the project's test command can run ("
                                + ", ".join(spec["match"]) + ").")
        if need and named:
            code, out = run_command(expand(spec["argv"], named), clean, spec.get("timeout", 600), settings)
            if code != 0:
                findings.append("The regression test does not pass on your change:\n" + out)
            else:
                before = scratch / "base"
                _reset(before)
                index2 = workdir / "base.index"
                Path(index2).unlink(missing_ok=True)
                repo.git("read-tree", base, index=index2)
                for path in tests:
                    mode, _, blob = repo.git("ls-tree", candidate, "--", path).split("\t")[0].split()
                    repo.git("update-index", "--add", "--cacheinfo", f"{mode},{blob},{path}", index=index2)
                repo.export(repo.git("write-tree", index=index2), before, workdir / "verify.index")
                code, out = run_command(expand(spec["argv"], named), before, spec.get("timeout", 600), settings)
                if code == 0:
                    findings.append("The regression test also passes without your change, so it does not "
                                    "prove the fix. Make it fail on the original code.")
                elif code is None:
                    findings.append("The regression test timed out on the original code.")
                else:
                    evidence.append("Regression test fails on the base and passes on the candidate: " + ", ".join(named))
        if not findings:
            for check in settings["checks"]:
                if check.get("paths") and not any(matches(p, check["paths"]) for p in changed):
                    continue
                code, out = run_command(expand(check["argv"]), clean, check.get("timeout", 900), settings)
                if code != 0:
                    why = "timed out" if code is None else f"failed (exit {code})"
                    findings.append(f"Check \"{check['name']}\" {why} on a clean copy of your change:\n" + out)
                    break
                evidence.append(f"Check \"{check['name']}\" passed on a clean copy.")
    finally:
        shutil.rmtree(scratch, onerror=_force_remove) if scratch.exists() else None
    if findings:
        return repair(settings, ctx, findings)

    ref = f"refs/kazt3/{task['id']}-r{task['rev']}"
    repo.git("update-ref", ref, candidate)
    ctx.update(candidate=candidate, ref=ref, evidence=evidence, feedback=[])
    review = workdir / f"review-{ctx['repairs']}"
    if not (review / ".git").exists():
        if review.exists():
            shutil.rmtree(review, onerror=_force_remove)
        run_git(["clone", "--quiet", "--local", "--no-checkout", settings["project"], str(review)], cwd=str(workdir))
        run_git(["fetch", "--quiet", "origin", ref], cwd=str(review))
        run_git(["checkout", "--quiet", "--detach", candidate], cwd=str(review))
        run_git(["remote", "remove", "origin"], cwd=str(review))
    diff = repo.git("diff", "--no-ext-diff", "--no-textconv", base, candidate, raw=True)
    log(settings, "candidate", task=task["id"], rev=task["rev"], run=ctx["run"], candidate=candidate, evidence=evidence)
    return {"ctx": ctx, "agent": agent(settings, ctx, "check", review, check_brief(settings, ctx, diff, evidence, changed))}


def verdict(settings, data):
    ctx = data["ctx"]
    still_current(settings, ctx)
    task = ctx["task"]
    repo = Repo(settings["project"])
    require(repo.git("rev-parse", "--verify", ctx["ref"]) == ctx["candidate"],
            f"{task['id']}: the candidate reference moved during review")
    reply = parse_reply(data.get("reply"))
    require(reply is not None and set(reply) == {"commit", "verdict", "findings"},
            f"{task['id']}: the reviewer's reply was not in the required form")
    require(reply["commit"] == ctx["candidate"], f"{task['id']}: the reviewer answered about a different commit")
    findings, kind = reply["findings"], reply["verdict"]
    require(kind in ("PASS", "FIX", "HOLD") and isinstance(findings, list)
            and all(isinstance(f, str) and f.strip() for f in findings) and (kind == "PASS") == (not findings),
            f"{task['id']}: the reviewer's verdict was not valid")
    if kind == "HOLD":
        raise Hold(f"{task['id']}: the reviewer needs your decision. " + " | ".join(findings)[:600])
    if kind == "FIX":
        return repair(settings, ctx, [f[:800] for f in findings[:12]])
    result = {"task": task["id"], "rev": task["rev"], "status": "verified", "candidate": ctx["candidate"],
              "ref": ctx["ref"], "base": ctx["base"], "repairs": ctx["repairs"], "worker_starts": ctx["starts"],
              "evidence": ctx["evidence"]}
    for folder in Path(ctx["workdir"]).glob("review-*"):
        t3_project(settings, "remove", folder)
    t3_project(settings, "remove", Path(ctx["workdir"]) / "build")
    log(settings, "verified", run=ctx["run"], **result)
    return {"done": result}


def write_workflow(settings_path, out):
    code = (HERE / "kaz-task.ts").read_text(encoding="utf-8")
    for key, value in (("KAZ_PYTHON", sys.executable), ("KAZ_HELPER", str(HERE / "kaz.py")),
                       ("KAZ_SETTINGS", str(Path(settings_path).resolve()))):
        code = code.replace(f'"{key}"', json.dumps(value))
    Path(out).write_text(code, encoding="utf-8")
    return {"written": str(Path(out).resolve())}


def check(settings):
    tasks = load_tasks(settings["tasks"])
    repo = Repo(settings["project"])
    base = repo.git("rev-parse", "--verify", "refs/heads/" + settings["target"] + "^{commit}")
    ready = [t["id"] for t in tasks.values() if t["state"] == "ready" and t["criteria"] and t["areas"]]
    return {"ok": True, "project": settings["project"], "target": settings["target"], "base": base,
            "tasks": len(tasks), "runnable": ready,
            "roles": {k: v["instanceId"] + " / " + v["model"] for k, v in settings["roles"].items()},
            "checks": [c["name"] for c in settings["checks"]], "regression": bool(settings["regression"])}


def detect(project):
    """Propose test commands by reading the project. Run at setup on the trusted branch;
    the owner confirms the result in settings. Never run on a worker's copy."""
    root = Path(project)
    require(root.is_dir(), "Project folder does not exist")

    def text(name):
        try:
            return (root / name).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""

    checks, regression, test_paths, notes = [], None, [], []
    py_files = ["pyproject.toml", "pytest.ini", "tox.ini", "setup.cfg", "setup.py", "requirements.txt"]
    if any((root / n).exists() for n in py_files):
        uses_pytest = (root / "pytest.ini").exists() or (root / "conftest.py").exists() or any(
            "pytest" in text(n) for n in py_files)
        if uses_pytest:
            checks.append({"name": "pytest", "argv": ["{python}", "-m", "pytest", "-q"], "timeout": 1800})
            regression = {"argv": ["{python}", "-m", "pytest", "-q", "{tests}"], "timeout": 600}
        else:
            checks.append({"name": "unittest", "argv": ["{python}", "-m", "unittest", "discover"], "timeout": 1800})
            regression = {"argv": ["{python}", "-m", "unittest", "{tests}"], "timeout": 600}
        test_paths += ["tests/", "test/", "**/test_*.py", "**/*_test.py", "test_*.py"]
        notes.append("{python} is the interpreter that runs KazT3. If the project needs its own environment, "
                     "replace it with that environment's python.")
    if (root / "package.json").exists():
        try:
            script = json.loads(text("package.json")).get("scripts", {}).get("test", "")
        except ValueError:
            script = ""
        if script and "no test specified" not in script:
            tool = ("pnpm" if (root / "pnpm-lock.yaml").exists() else "yarn" if (root / "yarn.lock").exists()
                    else "bun" if (root / "bun.lockb").exists() or (root / "bun.lock").exists() else "npm")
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
    hints = []
    for flow in sorted((root / ".github" / "workflows").glob("*.y*ml")) if (root / ".github/workflows").is_dir() else []:
        for line in flow.read_text(encoding="utf-8", errors="replace").splitlines():
            found = re.match(r"\s*(?:-\s*)?run:\s*(.+)", line)
            if found and re.search(r"test|pytest|lint|check|tsc|ruff|mypy", found.group(1), re.I):
                hints.append(f"{flow.name}: {found.group(1).strip()[:160]}")
    if not checks:
        notes.append("No test command was recognised. Enter it by hand.")
    return {"checks": checks, "regression": regression, "test_paths": sorted(set(test_paths)),
            "ci_hints": hints[:40], "notes": notes}


def _force_remove(func, path, _):
    os.chmod(path, 0o700)
    func(path)


def _reset(folder):
    if folder.exists():
        shutil.rmtree(folder, onerror=_force_remove)
    folder.mkdir(parents=True)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="kaz")
    parser.add_argument("command", choices=["prepare", "gate", "verdict", "workflow", "check", "detect"])
    parser.add_argument("--settings")
    parser.add_argument("--project")
    parser.add_argument("--out")
    args = parser.parse_args(argv)
    settings = None
    try:
        if args.command == "detect":
            require(args.project, "Give --project with the folder to read")
            sys.stdout.write(json.dumps(detect(args.project), ensure_ascii=False, indent=1))
            return 0
        require(args.settings, "Give --settings with the settings file")
        settings = load_settings(args.settings)
        if args.command == "workflow":
            require(args.out, "Give --out with the workflow file to write")
            answer = write_workflow(args.settings, args.out)
        elif args.command == "check":
            answer = check(settings)
        else:
            data = json.load(sys.stdin)
            answer = {"prepare": prepare, "gate": gate, "verdict": verdict}[args.command](settings, data)
    except Hold as exc:
        answer = {"hold": str(exc)}
        if settings:
            log(settings, "hold", command=args.command, reason=str(exc))
    sys.stdout.write(json.dumps(answer, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
