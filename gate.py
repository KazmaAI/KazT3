"""Local Git acceptance and replay controls. No publication or network operations."""
from __future__ import annotations

import re
import subprocess
import tempfile
from pathlib import Path


from checks import Hold, require, run_checks


def git(repo, *args, reason="git-failed", raw=False):
    try:
        result = subprocess.run(
            ["git", "--no-replace-objects", "-c", "core.hooksPath=NUL",
             "-c", "core.fsmonitor=false", *args], cwd=repo, check=True,
            capture_output=True, timeout=20,
        ).stdout.decode("utf-8")
        return result if raw else result.strip()
    except subprocess.TimeoutExpired:
        raise Hold("git-timeout") from None
    except (subprocess.CalledProcessError, OSError, UnicodeError):
        raise Hold(reason) from None


def pin(repo, oid):
    require(isinstance(oid, str) and re.fullmatch("[0-9a-f]{40}|[0-9a-f]{64}", oid), "invalid-id")
    require(git(repo, "rev-parse", "--verify", oid + "^{commit}") == oid, "invalid-commit")
    return oid


def clean(repo, expected):
    require(git(repo, "rev-parse", "HEAD") == expected, "moved")
    require(not git(repo, "status", "--porcelain", "-uall"), "dirty")


def verify(repo, oid, command):
    """Run a host-controlled test in a fresh checkout on each attempt."""
    results = []
    for attempt in range(2):
        with tempfile.TemporaryDirectory(dir=repo.parent) as folder:
            path = Path(folder) / "test"
            git(repo, "worktree", "add", "-q", "--detach", str(path), pin(repo, oid))
            try:
                rc = run_checks(command, path)
                clean(path, oid)
            finally:
                git(repo, "worktree", "remove", "--force", str(path))
        results.append(rc)
        if not attempt and not rc:
            return
    raise Hold("tests-failed" if results[0] == results[1] else "flaky")


def accept(work, integration, base, oid, allowed, command):
    pin(work, base)
    require(oid and oid != base, "no-commit")
    clean(work, pin(work, oid))
    require(git(work, "rev-list", "--parents", "-1", oid).split()[1:] == [base], "wrong-base")
    changes = git(work, "diff", "--no-renames", "--raw", "-z", base, oid, raw=True).split("\0")[:-1]
    require(changes and len(changes) % 2 == 0 and set(changes[1::2]) <= set(allowed), "out-of-scope")
    for header in changes[::2]:
        old, new, _, _, status = header.split()
        require((old, new, status) in {(":100644","100644","M"), (":000000","100644","A")},
                "file-mode")
    diff = git(work, "show", "--format=%B", "--no-ext-diff", "--no-textconv", oid)
    require("kazmamemory" not in diff.lower(), "private-reference")
    git(integration, "fetch", "--no-tags", "--no-write-fetch-head", str(work), oid)
    verify(integration, oid, command)
    clean(work, oid)
    return oid


def prepare(repo, target, candidate, review, command):
    require(review == {"verdict": "PASS", "commit": candidate}, "review-mismatch")
    pin(repo, candidate)
    pin(repo, target)
    tree = git(repo, "merge-tree", "--write-tree", target, candidate, reason="merge-conflict")
    merge = git(repo, "commit-tree", tree, "-p", target, "-p", candidate, "-m", "Local integration")
    verify(repo, merge, command)
    return merge


def integrated(repo, approval, ref):
    """Check only the approved object and trusted target. Never write on this path."""
    require(approval["action"] == "merge" and approval["ref"] == ref, "stale-approval")
    require(re.fullmatch(r"refs/heads/phase0/[a-z0-9-]+", ref), "fixture-only")
    merge = pin(repo, approval["merge"])
    parents = git(repo, "show", "-s", "--format=%P", merge).split()
    require(len(parents) == 2 and parents[1] == approval["candidate"], "stale-candidate")
    tip = git(repo, "rev-parse", "--verify", ref)
    return merge in git(repo, "rev-list", tip).splitlines()


def promote(repo, approval, current):
    ref = current["ref"]
    if integrated(repo, approval, ref):
        return "already-integrated"
    require(approval == current and current.get("control","run") == "run", "stale-approval")
    merge = approval["merge"]
    target = git(repo, "rev-parse", merge + "^1")
    tip = git(repo, "rev-parse", "--verify", ref)
    require(tip == target, "stale-target")
    git(repo, "update-ref", ref, merge, target, reason="target-raced")
    require(git(repo, "rev-parse", ref) == merge, "verify-target")
    return "integrated"
