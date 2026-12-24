"""KazT3 delivery: everything that is said to the Git remote and, through the GitHub CLI, to its host.

Only facts come out of here; delivery.py decides what they mean. The remote is reached with the
owner's own sign-in, and nothing may ask a question, because nobody is there to answer.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess

import kaz
from kaz import Hold

TIMEOUT = 180
PR_FIELDS = "number,url,state,isDraft,headRefOid,baseRefName,mergeable"
GOOD = ("SUCCESS", "NEUTRAL", "SKIPPED")
SIGN_IN = "Ask the owner to install the GitHub CLI and to sign in once with: gh auth login. Then run the same command again."


def repository_of(url):
    """HOST/OWNER/NAME for the CLI, or an empty text when it must find out by itself (an SSH alias, a folder)."""
    found = (re.fullmatch(r"(?:https?|ssh|git)://(?:[^@/]+@)?([^/:]+)(?::\d+)?/([^/]+)/([^/]+?)(?:\.git)?/?", url)
             or re.fullmatch(r"(?:[^@/]+@)([^/:]+):([^/]+)/([^/]+?)(?:\.git)?/?", url))
    if not found or "." not in found[1]:
        return ""
    return "/".join((found[1].casefold().removeprefix("ssh."), found[2], found[3]))


class Remote:
    """The Git remote. Reads and writes exactly the references it is told to."""

    def __init__(self, settings, name, repo):
        self.name, self.repo, self.target = name, repo, settings["target"]
        self.target_ref = kaz.target_ref(settings)

    def git(self, *args):
        # From the project folder, so that a remote given as a relative path is found.
        return kaz.run_git(args, cwd=self.repo.project, where=["--git-dir", self.repo.gitdir]).strip()

    def exists(self):
        return self.name in self.git("remote").splitlines()

    def tip(self, branch):
        """The commit a branch has on the remote now, or an empty text."""
        try:
            found = self.git("ls-remote", self.name, f"refs/heads/{branch}")
        except Hold as exc:
            raise Hold(f"The remote {self.name} cannot be reached. {exc}",
                       "Check the connection and the owner's sign-in, then run the same command again.") from None
        rows = (line.split() for line in found.splitlines())
        return next((commit for commit, ref in rows if ref == f"refs/heads/{branch}"), "")

    def fetch_target(self):
        """The remote's target branch, kept under KazT3's own name. No branch of the owner moves."""
        self.git("fetch", "--quiet", "--no-tags", "--no-write-fetch-head", "--no-auto-maintenance", "--no-recurse-submodules",
                 "--refmap=", self.name, f"+refs/heads/{self.target}:{self.target_ref}")
        return self.repo.resolve(self.target_ref)

    def create(self, branch, commit):
        self.git("push", "--quiet", self.name, f"{commit}:refs/heads/{branch}")

    def replace(self, branch, expected, commit):
        """Only if the branch is still exactly at the expected commit."""
        self.git("push", "--quiet", f"--force-with-lease=refs/heads/{branch}:{expected}", self.name,
                 f"{commit}:refs/heads/{branch}")

    def delete(self, branch, expected):
        self.git("push", "--quiet", f"--force-with-lease=refs/heads/{branch}:{expected}", self.name, f":refs/heads/{branch}")

    def url(self):
        return self.git("remote", "get-url", self.name)


class Host:
    """Pull requests and checks, through the GitHub CLI."""

    def __init__(self, settings, argv, remote):
        self.argv, self.cwd, self.remote, self.target = kaz.expand(argv), settings["project"], remote, settings["target"]
        self._where = None

    def call(self, *args, data=None):
        if self._where is None:
            repository = repository_of(self.remote.url())
            self._where = ["--repo", repository] if repository else []
        env = dict(os.environ, GH_PROMPT_DISABLED="1", GH_NO_UPDATE_NOTIFIER="1", NO_COLOR="1", GIT_TERMINAL_PROMPT="0")
        command = [shutil.which(self.argv[0]) or self.argv[0], *self.argv[1:], *args, *self._where]
        debug = kaz.debug
        began = debug.clock() if debug.on() else 0
        try:
            done = subprocess.run(command, cwd=self.cwd, env=env, capture_output=True, timeout=TIMEOUT,
                                  input=(data or "").encode(), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired:
            if debug.on():
                debug.call("gh", command, self.cwd, began, f"timed out after {TIMEOUT} s", data=data)
            raise Hold(f"The GitHub CLI did not answer within {TIMEOUT} seconds ({args[0]} {args[1]}).",
                       "Run the same command again. It continues where it stopped.", "orchestrator") from None
        except OSError as exc:
            if debug.on():
                debug.call("gh", command, self.cwd, began, f"could not start: {exc}", data=data)
            raise Hold(f"The GitHub CLI could not be started: {exc}", SIGN_IN) from None
        if debug.on():
            debug.call("gh", command, self.cwd, began, done.returncode, done.stderr if done.returncode else b"", data)
        if done.returncode:
            text = done.stderr.decode("utf-8", "replace").strip()[-400:]
            raise Hold(f"The GitHub CLI refused ({args[0]} {args[1]}): {text}",
                       SIGN_IN if "auth" in text.casefold() else "Fix the cause, then run the same command again. "
                                                                 "It continues where it stopped.")
        return done.stdout.decode("utf-8", "replace")

    def read(self, *args):
        try:
            return json.loads(self.call(*args))
        except ValueError:
            raise Hold(f"The GitHub CLI gave an answer that is not JSON ({args[0]} {args[1]}).",
                       "Update the GitHub CLI, then run the same command again.") from None

    # ------------------------------------------------------------ pull requests

    def find(self, branch):
        """The pull request of a branch: the open one if there is one, else the latest, else None."""
        found = self.read("pr", "list", "--head", branch, "--state", "all", "--limit", "20", "--json", PR_FIELDS)
        found.sort(key=lambda pr: (pr["state"] == "OPEN", pr["number"]))
        return found[-1] if found else None

    def view(self, number):
        return self.read("pr", "view", str(number), "--json", PR_FIELDS)

    def open_draft(self, branch, title, body):
        args = ["pr", "create", "--base", self.target, "--head", branch, "--title", title, "--body-file", "-"]
        try:
            self.call(*args, "--draft", data=body)
        except Hold as exc:
            if "draft" not in str(exc).casefold():
                raise
            self.call(*args, data=body)  # some plans have no drafts in private repositories

    def edit(self, number, title, body):
        self.call("pr", "edit", str(number), "--title", title, "--body-file", "-", data=body)

    def ready(self, number):
        self.call("pr", "ready", str(number))

    def close(self, number):
        self.call("pr", "close", str(number))

    def merge(self, number, method, commit):
        self.call("pr", "merge", str(number), f"--{method}", "--match-head-commit", commit)

    # ------------------------------------------------------------ checks

    def checks(self, number, commit, required=()):
        """What CI says about one exact commit.

        {"head", "state": none | pending | green | red, "failed": [...], "waiting": [names], "passed": [names]}
        The checks and the head they belong to come from one answer, so they cannot be about different
        commits. A workflow that is still running counts as waiting even when every check it has
        reported so far is done, because its later jobs are not reported before they start.
        """
        seen = self.read("pr", "view", str(number), "--json", "headRefOid,statusCheckRollup")
        answer = {"head": seen["headRefOid"], "state": "none", "failed": [], "waiting": [], "passed": []}
        if seen["headRefOid"] != commit:
            return answer
        runs = {str(run["databaseId"]): run for run in self.read(
            "run", "list", "--commit", commit, "--limit", "100", "--json", "databaseId,status,conclusion,workflowName,attempt")}
        checks = latest([read_check(raw, runs) for raw in seen.get("statusCheckRollup") or []])
        if required:
            checks = [one for one in checks if {one["name"], one["short"]} & set(required)]
            reported = {name for one in checks for name in (one["name"], one["short"])}
            missing = [name for name in required if name not in reported] if checks or runs else []
        else:
            checks += [workflow for workflow in map(read_workflow, runs.values())
                       if workflow["state"] == "waiting" or (workflow["state"] == "failed" and not any(
                           one["run"] == workflow["run"] and one["state"] == "failed" for one in checks))]
            missing = []
        for one in checks:
            answer[one["state"]].append(one if one["state"] == "failed" else one["name"])
        answer["waiting"] += missing
        if answer["waiting"]:
            answer["state"] = "pending"
        elif checks:
            answer["state"] = "red" if answer["failed"] else "green"
        return answer

    def rerun_failed(self, run_id):
        self.call("run", "rerun", run_id, "--failed")

    def failed_log(self, check):
        """What a failed job printed, as far as the host still has it."""
        if not check["job"]:
            return ""
        try:
            return self.call("run", "view", "--job", check["job"], "--log-failed")[-400_000:]
        except Hold:
            return ""  # a hint is missing, nothing more


def read_check(raw, runs):
    if raw.get("__typename") == "StatusContext":
        state = {"SUCCESS": "passed", "PENDING": "waiting", "EXPECTED": "waiting"}.get(raw["state"], "failed")
        name, short, url = raw["context"], raw["context"], raw.get("targetUrl") or ""
    else:
        done = raw["status"] == "COMPLETED"
        state = "waiting" if not done else "passed" if raw["conclusion"] in GOOD else "failed"
        short, url = raw["name"], raw.get("detailsUrl") or ""
        name = f"{raw['workflowName']} / {short}" if raw.get("workflowName") else short
    run, job = re.search(r"/actions/runs/(\d+)", url), re.search(r"/job/(\d+)", url)
    run = run[1] if run else ""
    return {"name": name, "short": short, "state": state, "url": url, "run": run, "job": job[1] if job else "",
            "attempt": runs.get(run, {}).get("attempt", 0), "started": raw.get("startedAt") or ""}


def read_workflow(run):
    done = run["status"].upper() == "COMPLETED"
    good = (run["conclusion"] or "").upper() in GOOD
    name = run["workflowName"]
    return {"name": name, "short": name, "state": "waiting" if not done else "passed" if good else "failed", "url": "",
            "run": str(run["databaseId"]), "job": "", "attempt": run.get("attempt", 0), "started": ""}


def latest(checks):
    """One entry per check of a workflow run. After a re-run the host may still list the earlier result."""
    newest = {}
    for one in sorted(checks, key=lambda one: (int(one["job"] or 0), one["started"])):
        newest[one["name"], one["run"]] = one
    return list(newest.values())
