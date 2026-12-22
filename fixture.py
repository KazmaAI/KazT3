"""Synthetic workers only. Executed from a disposable copy by the Phase 0A workflow."""
from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gate import Hold, accept, clean, git, integrated, prepare, promote, require

root = Path(__file__).resolve().parent
worker, integration = root / "worker", root / "integration"
tests = [sys.executable, "-I", "-B", str(root / "trusted.py")]


def initialize():
    bare = root / "origin.git"
    git(root, "init", "-q", "--bare", "-b", "main", str(bare))
    git(root, "clone", "--no-local", str(bare), str(worker))
    (worker / "maths.py").write_text("def add(a,b): return a-b\n")
    git(worker, "add", "maths.py")
    git(worker, "commit", "-qm", "ancestor")
    (worker / "base.txt").write_text("base\n")
    git(worker, "add", "base.txt")
    git(worker, "commit", "-qm", "fixture base")
    git(worker, "push", "-q", "origin", "main")
    git(root, "clone", "--no-local", str(bare), str(integration))
    for repo in (worker, integration):
        git(repo, "remote", "set-url", "--push", "origin", "disabled://fixture")
        require(Path(git(repo, "remote", "get-url", "origin")).samefile(bare), "remote")
    return git(worker, "rev-parse", "HEAD")


def execute(task, run, op, arg):
    require(re.fullmatch("[a-z0-9-]+", task) and re.fullmatch("[a-z0-9-]+", run), "invalid-task")
    state = json.loads((root / (task + ".json")).read_text())
    base = state["base"]
    ref = "refs/heads/phase0/" + task
    path = root / f"{run}-{op}"
    def record(event, value=None):
        row = dict(event=event, run=run, task=task, attempt=op, utc_ns=time.time_ns(),
                   pid=os.getpid(), parent=os.getppid(), worktree=path.name, value=value)
        with (root / "events.jsonl").open("a") as stream:
            print(json.dumps(row), file=stream)
    def hold(point):
        while (root / f"{task}.{point}").exists():
            record("heartbeat", point)
            time.sleep(1)
    record("begin")
    try:
        if op == "prelaunch":
            require(state["control"] == "run", "stopped")
            require(state == arg, "rescoped")
            record("launch")
            return "launched"
        if op.startswith("build"):
            start = base + "^" if task == "wrong" else base
            git(worker, "worktree", "add", "-q", "--detach", str(path), start)
            clean(path, git(worker, "rev-parse", start))
            hold("before")
            if task != "empty":
                body = "a*b" if task == "fail" else "a+b"
                (path / "maths.py").write_text(f"def add(a,b): return {body}\n# {op}\n")
                git(path, "commit", "-qam", "Synthetic " + op)
            oid = git(path, "rev-parse", "HEAD")
            git(path, "branch", f"phase0/{run}/{op}/{oid[:12]}", oid)
            record("commit", oid)
            hold("after")
            if task == "dirty":
                (path / "extra").touch()
            return accept(path, integration, base, oid, ["maths.py"], tests)
        if op == "prepare":
            path = root / (run + "-build0")
            clean(path, arg)
            review = dict(verdict="PASS", commit=base if task == "badreview" else arg)
            if task == "moved":
                git(path, "commit", "--allow-empty", "-qm", "Later change")
            clean(path, arg)
            merge = prepare(integration, base, arg, review, tests)
            git(integration, "update-ref", f"refs/phase0/prepared/{task}", merge)
            record("prepared", merge)
            return dict(**state, merge=merge, candidate=arg, ref=ref)
        require(op == "apply", "unknown-step")
        if integrated(integration, arg, ref):
            record("promotion", "already-integrated")
            return "already-integrated"
        path = root / (run + "-build0")
        candidate = git(path, "rev-parse", "HEAD")
        current = dict(**state, candidate=candidate, ref=ref,
                       merge=git(integration, "rev-parse", f"refs/phase0/prepared/{task}"))
        clean(path, candidate)
        result = promote(integration, arg, current)
        record("promotion", result)
        return result
    finally:
        record("end")


if __name__ == "__main__":
    if len(sys.argv) == 1:
        print(initialize())
    else:
        try:
            print(json.dumps({"value": execute(*json.loads(sys.argv[1]))}))
        except Hold as error:
            print(json.dumps({"hold": str(error)}))
