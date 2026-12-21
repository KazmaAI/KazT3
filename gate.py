"""Local Git acceptance and replay controls. No publication or network operations."""
from __future__ import annotations

import re
import subprocess
import tempfile
from pathlib import Path


class Hold(Exception):
    """An expected refusal. Never promote on an unexpected exception either."""


def require(ok, reason):
    if not ok:
        raise Hold(reason)


def git(repo, *args):
    return subprocess.run(
        ["git", "--no-replace-objects", *args], cwd=repo, check=True,
        capture_output=True, encoding="utf-8", timeout=20,
    ).stdout.strip()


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
                rc = subprocess.run(command, cwd=path, timeout=30, capture_output=True).returncode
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
    changes = git(work, "diff", "--name-only", "-z", base, oid).strip("\0").split("\0")
    require(set(changes) <= set(allowed), "out-of-scope")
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
    tree = git(repo, "merge-tree", "--write-tree", target, candidate)
    merge = git(repo, "commit-tree", tree, "-p", target, "-p", candidate, "-m", "Local integration")
    verify(repo, merge, command)
    return merge


def promote(repo, approval, current):
    """Caller supplies trusted, freshly read intent and the accepted T3 answer."""
    require(approval == current and approval["action"] == "merge", "stale-approval")
    merge = pin(repo, approval["merge"])
    target, candidate = git(repo, "show", "-s", "--format=%P", merge).split()
    require(candidate == current["candidate"], "stale-candidate")
    ref = current["ref"]
    require(re.fullmatch(r"refs/heads/phase0/[a-z0-9-]+", ref), "fixture-only")
    tip = git(repo, "rev-parse", "--verify", ref)
    if merge in git(repo, "rev-list", tip).splitlines():
        return "already-integrated"
    require(tip == target, "stale-target")
    try:
        git(repo, "update-ref", ref, merge, target)
    except subprocess.CalledProcessError:
        raise Hold("target-raced") from None
    require(git(repo, "rev-parse", ref) == merge, "verify-target")
    return "integrated"
