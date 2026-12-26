"""Offline tests for delivery: real Git, a bare repository as the remote, and a fake GitHub CLI.

The fake keeps pull requests and checks in a JSON file that a test can edit, so no test ever
reaches the network or the real `gh`. The heads of its pull requests are read from the bare
repository, as a real host would do.
"""
import contextlib
import json
import subprocess
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import delivery
import host
import kaz
import record
import tasks
from test_kaz import FIXED, TASK, Case, git, write

FAKE_GH = r'''
import json, subprocess, sys
from pathlib import Path

store, args = Path(sys.argv[1]), sys.argv[2:]
state = json.loads(store.read_text(encoding="utf-8"))
stdin = sys.stdin.buffer.read().decode("utf-8")
state["calls"].append(args)

def git(*command, check=True):
    return subprocess.run(["git", "--git-dir", state["remote"], *command], check=check, capture_output=True, text=True).stdout.strip()

def save():
    store.write_text(json.dumps(state), encoding="utf-8")

def fail(text):
    save()
    print(text, file=sys.stderr)
    sys.exit(1)

def option(name):
    return args[args.index(name) + 1] if name in args else None

def head(pr):
    return pr.get("moved") or (pr["last"] if pr["state"] == "MERGED" else git("rev-parse", "refs/heads/" + pr["branch"], check=False))

def shown(pr):
    return {"number": pr["number"], "url": "https://host.example/pull/%d" % pr["number"], "state": pr["state"], "isDraft": pr["draft"],
            "headRefOid": head(pr), "baseRefName": pr["base"], "mergeable": pr.get("mergeable", "MERGEABLE")}

def the_pr():
    return next(pr for pr in state["prs"] if str(pr["number"]) == args[2])

if state["broken"]:
    fail(state["broken"])
what = args[:2]
if what == ["pr", "list"]:
    out = [shown(pr) for pr in state["prs"] if pr["branch"] == option("--head")]
elif what == ["pr", "create"]:
    if "--draft" in args and state["no_drafts"]:
        fail("Draft pull requests are not supported in this repository")
    state["prs"].append({"number": len(state["prs"]) + 1, "branch": option("--head"), "base": option("--base"),
                         "title": option("--title"), "body": stdin, "state": "OPEN", "draft": "--draft" in args})
    out = None
elif what == ["pr", "edit"]:
    the_pr().update(title=option("--title"), body=stdin)
    out = None
elif what == ["pr", "ready"]:
    the_pr()["draft"] = False
    out = None
elif what == ["pr", "close"]:
    the_pr()["state"] = "CLOSED"
    out = None
elif what == ["pr", "merge"]:
    pr = the_pr()
    if state["refuse_merge"]:
        fail(state["refuse_merge"])
    if pr["draft"]:
        fail("Pull request is still a draft")
    if option("--match-head-commit") != head(pr):
        fail("Head branch was modified")
    tip, base = head(pr), git("rev-parse", pr["base"])
    tree = git("merge-tree", "--write-tree", base, tip)
    done = git("-c", "user.name=H", "-c", "user.email=h@example.invalid", "commit-tree", tree, "-p", base, "-p", tip, "-m", "merge")
    git("update-ref", "refs/heads/" + pr["base"], done)
    pr.update(state="MERGED", last=tip)
    out = None
elif what == ["pr", "view"]:
    pr = the_pr()
    out = shown(pr)
    if "statusCheckRollup" in option("--json"):
        rows = [c for c in state["checks"] if c.get("commit", out["headRefOid"]) == out["headRefOid"]]
        out["statusCheckRollup"] = [
            {"__typename": "CheckRun", "name": c["name"], "workflowName": "CI", "startedAt": "", "status": "IN_PROGRESS" if c["is"] == "pending"
             else "COMPLETED", "conclusion": {"pass": "SUCCESS", "fail": "FAILURE"}.get(c["is"], ""),
             "detailsUrl": "https://host.example/o/r/actions/runs/7/job/%d" % (100 + number)} for number, c in enumerate(rows)]
elif what == ["run", "list"]:
    pending = state["workflow_running"] or any(c["is"] == "pending" for c in state["checks"])
    bad = any(c["is"] == "fail" for c in state["checks"])
    out = [{"databaseId": 7, "status": "in_progress" if pending else "completed", "workflowName": "CI", "attempt": state["attempt"],
            "conclusion": "" if pending else "failure" if bad else "success"}] if state["checks"] else []
elif what == ["run", "rerun"]:
    out = None
elif what == ["run", "view"]:
    print(state["log"])
    out = None
else:
    fail("unexpected: " + " ".join(args))
save()
if out is not None:
    print(json.dumps(out))
'''


class Delivery(Case):
    def setUp(self):
        self.root = None
        super().setUp()
        self.origin = self.root / "origin.git"
        git(self.root, "clone", "-q", "--bare", str(self.project), str(self.origin))
        git(self.project, "remote", "add", "origin", str(self.origin))
        self.gh_state, script = self.root / "gh.json", self.root / "fake_gh.py"
        script.write_text(FAKE_GH, encoding="utf-8")
        self.gh = [sys.executable, "-I", "-B", str(script), str(self.gh_state)]
        self.host(remote=str(self.origin), prs=[], checks=[], calls=[], broken="", no_drafts=False, refuse_merge="",
                  workflow_running=False, attempt=1, log="")
        self.write_settings()
        self.write_tasks({}, {"id": "T002", "title": "Write the guide", "order": "20", "areas": "docs/"},
                         {"id": "T003", "title": "Show the list", "order": "30", "areas": "web/"},
                         {"id": "T004", "title": "Sort the list", "order": "40", "areas": "web/", "depends": "T003"})
        self.untouched = self.owner_side()

    def tearDown(self):
        # Whatever a test did, the owner's checkout, index and branches are as they were.
        self.assertEqual(self.owner_side(), self.untouched)

    def owner_side(self):
        files = {p.relative_to(self.project).as_posix(): p.read_bytes() for p in self.project.rglob("*")
                 if p.is_file() and ".git" not in p.relative_to(self.project).parts}
        return (files, (self.project / ".git/index").read_bytes(), (self.project / ".git/HEAD").read_text(),
                git(self.project, "for-each-ref", "refs/heads"), git(self.project, "--no-optional-locks", "status", "--porcelain"))

    def write_settings(self, delivery=None, **changes):
        if hasattr(self, "gh"):
            changes = {"checks": [], "regression": None, "delivery": {"gh": self.gh} | (delivery or {})} | changes
        super().write_settings(**changes)

    # ------------------------------------------------------------ the host

    def host(self, **changes):
        state = json.loads(self.gh_state.read_text(encoding="utf-8")) if self.gh_state.exists() else {}
        self.gh_state.write_text(json.dumps(state | changes), encoding="utf-8")

    def seen(self):
        return json.loads(self.gh_state.read_text(encoding="utf-8"))

    def calls(self, *what):
        return [call for call in self.seen()["calls"] if call[:len(what)] == list(what)]

    def checks(self, attempt=1, **states):
        self.host(checks=[{"name": name, "is": state} for name, state in states.items()], attempt=attempt)

    def at_origin(self, branch):
        return subprocess.run(["git", "rev-parse", "--verify", "-q", f"refs/heads/{branch}"], cwd=self.origin, capture_output=True,
                              text=True).stdout.strip()

    def push_to_origin(self, branch, files):
        """Somebody else's commit on the remote."""
        clone = self.root / f"other-{len(list(self.root.glob('other-*')))}"
        git(self.root, "clone", "-q", "-b", branch, str(self.origin), str(clone))
        for name, body in files.items():
            write(clone / name, body)
        git(clone, "add", "-A")
        git(clone, "-c", "user.name=O", "-c", "user.email=o@example.invalid", "commit", "-qm", "other work")
        git(clone, "push", "-q", "origin", branch)
        return git(clone, "rev-parse", "HEAD")

    # ------------------------------------------------------------ verified work

    def verified(self, key, files, summary="Done", **state_changes):
        """A task that passed gate and review, made directly so that a test does not wait for it."""
        settings = kaz.load_settings(self.settings_path)
        task = tasks.load(settings["tasks"])[key]
        repo, index = kaz.Repo(self.project), self.root / "index"
        index.unlink(missing_ok=True)
        repo.git("read-tree", self.base, index=index)
        for name, body in files.items():
            blob = repo.git("hash-object", "-w", "--stdin", data=body if isinstance(body, bytes) else body.encode())
            repo.git("update-index", "--add", "--cacheinfo", f"100644,{blob},{name}", index=index)
        candidate = kaz.commit(repo, repo.git("write-tree", index=index), self.base, task["title"])
        ref = f"refs/kazt3/{key}-r{task['rev']}"
        repo.git("update-ref", ref, candidate)
        state = kaz.new_state(settings, task, f"run{key}", self.base) | {
            "candidate": candidate, "ref": ref, "changed": list(files), "copied": True, "builders": ["maker"],
            "last_result": {"summary": summary, "regression_tests": [], "blocked": ""}, "seen": [repo.git("rev-parse", candidate + "^{tree}")],
            "evidence": ["Only allowed areas changed (1 files, 1 lines).",
                         f"{kaz.PROVEN_BY_TEST}: tests/test_x.py"]} | state_changes
        with record.Record(self.home / "record.db") as book:
            run = kaz.Run(settings, book, state)
            run.verify("Verified: the gate and the independent review both passed.")
            run.commit()
        return candidate

    def three(self):
        self.verified("T001", {"shop/shipping.py": FIXED})
        self.verified("T002", {"docs/guide.md": "Free from 5000\n"}, summary="Wrote the guide. The links were not checked.")
        self.verified("T003", {"web/list.js": "show()\n"})

    def batch(self):
        answer = self.kaz("batch")
        self.batch_id = answer.get("batch")
        return answer

    def publish(self, *args):
        return self.kaz("publish", "--batch", self.batch_id, *args)

    def published(self):
        self.three()
        self.batch()
        answer = self.publish("--owner-said", "Yes, go")
        self.assertEqual(answer["stage"], "published", answer)
        return answer

    def ci(self, *args):
        return self.kaz("ci", "--batch", self.batch_id, *args)

    def eject(self, key, reason="CI failed: tests"):
        return self.kaz("eject", "--batch", self.batch_id, "--task", key, "--reason", reason)

    def merge(self, *args):
        return self.kaz("merge", "--batch", self.batch_id, *args)

    def batch_state(self):
        with record.Record(self.home / "record.db") as book:
            return book.batch(self.batch_id)

    def run_state(self, key):
        with record.Record(self.home / "record.db") as book:
            return book.runs(key)[-1]

    def ids(self, rows):
        return [row["task"] for row in rows]


class Combining(Delivery):
    def test_three_independent_tasks_become_a_chain(self):
        self.three()
        self.assertIn("kaz batch", self.kaz("next")["next"] + json.dumps(self.kaz("next")["to_publish"]) + "kaz batch")
        answer = self.batch()
        self.assertEqual((answer["stage"], answer["tier"], answer["who_next"]), ("proposed", "routine", "owner"), answer)
        self.assertEqual(self.ids(answer["tasks"]), ["T001", "T002", "T003"])
        self.assertIn("shop/shipping.py", answer["tasks"][0]["changed"])
        self.assertIn("fails on the base and passes on the candidate", answer["tasks"][0]["proven"])
        self.assertIn("links were not checked", answer["tasks"][1]["not_proven"])
        self.assertIn("T002 Write the guide", answer["question"])
        self.assertIn(f"kaz publish --batch {self.batch_id} --owner-said", answer["next"])
        ref = f"refs/kazt3/batch/{self.batch_id}"
        self.assertEqual(git(self.project, "log", "--format=%s", f"{self.base}..{ref}").splitlines(),
                         ["Show the list", "Write the guide", "Free shipping at the threshold"])
        self.assertIn("Task T003 revision 1", git(self.project, "show", "-s", "--format=%b", ref))
        self.assertEqual(self.batch()["batch"], answer["batch"])  # the same input gives the same batch
        self.assertEqual(len([e for e in self.events("batch") if e["task"] == "T001"]), 1)
        self.assertEqual(self.kaz("status")["batches"][0]["waits_for"], "publishing")
        self.assertEqual(self.kaz("next")["to_publish"], ["T001", "T002", "T003"])

    def test_a_clash_with_an_earlier_task_is_left_for_later(self):
        self.verified("T001", {"shop/shipping.py": FIXED})
        self.verified("T002", {"shop/shipping.py": FIXED.replace(">=", ">").replace("subtotal >", "1 + subtotal >")})
        self.verified("T003", {"web/list.js": "show()\n"})
        answer = self.batch()
        self.assertEqual(self.ids(answer["tasks"]), ["T001", "T003"])
        self.assertEqual(self.ids(answer["left_out"]), ["T002"])
        self.assertIn("same places as an earlier task", answer["left_out"][0]["why"])
        self.assertEqual(self.run_state("T002")["stage"], "verified")
        self.batch()
        self.assertEqual(len(self.events("left_out")), 1)  # said again, recorded once

    def test_the_target_moved_and_a_task_no_longer_fits(self):
        self.three()
        moved = self.push_to_origin("main", {"shop/shipping.py": FIXED.replace(">=", "> 1 +"), "NEWS.md": "new\n"})
        answer = self.batch()
        self.assertEqual(self.ids(answer["tasks"]), ["T002", "T003"])
        self.assertEqual(self.batch_state()["base"], moved)
        self.assertIn("main has changed in the same places", answer["left_out"][0]["why"])
        self.assertIn("kaz rework --task T001", answer["left_out"][0]["next"])

        answer = self.kaz("rework", "--task", "T001")
        self.assertEqual((answer["stage"], answer["who_next"]), ("build", "build"), answer)
        build = Path(answer["worker"]["folder"])
        self.assertEqual(git(build, "rev-parse", "HEAD"), moved)
        self.assertIn("<<<<<<<", (build / "shop/shipping.py").read_text())
        self.assertTrue((build / "NEWS.md").exists())
        self.assertIn("conflict markers", self.brief(answer))
        self.assertIn("has changed in the same places", self.brief(answer))
        self.assertFalse(git(build, "remote"))
        self.assertIn("nothing to send back", self.kaz("rework", "--task", "T001")["note"])
        # The repaired work goes through the gate like any other, from its new base.
        self.run_id, self.build = answer["run"], build
        self.edit("shop/shipping.py", FIXED)
        self.write_settings(require_regression_for=[])
        self.built(regression_tests=[])
        self.assertEqual(self.gate()["stage"], "check")
        self.assertEqual(git(self.project, "rev-parse", self.state()["candidate"] + "^"), moved)

    def test_unpushed_commits_of_the_owner_are_not_published(self):
        git(self.project, "commit", "--allow-empty", "-qm", "private", "--author", "T <t@example.invalid>")
        self.untouched = self.owner_side()
        self.three()
        self.batch()
        self.assertEqual(self.batch_state()["base"], self.at_origin("main"))

    def test_batch_size_and_one_task_at_a_time(self):
        self.three()
        self.write_settings({"batch_size": 2})
        answer = self.batch()
        self.assertEqual((self.ids(answer["tasks"]), answer["later"]), (["T001", "T002"], 1))
        first = self.batch_id
        self.write_settings(publish="task")
        self.assertEqual(self.ids(self.batch()["tasks"]), ["T001"])
        self.assertEqual(self.publish_of(first)["stage"], "replaced")
        self.assertFalse(git(self.project, "for-each-ref", f"refs/kazt3/batch/{first}"))

    def publish_of(self, batch_id):
        return self.kaz("publish", "--batch", batch_id, "--owner-said", "yes")

    def test_a_failing_check_before_publishing_is_pinned_to_one_task(self):
        script = "import pathlib, sys; sys.exit(pathlib.Path('docs/guide.md').exists() and pathlib.Path('shop').exists())"
        self.three()
        self.write_settings({"pre_publish": {"argv": ["{python}", "-c", script], "timeout": 60}})
        answer = self.batch()
        self.assertEqual(self.ids(answer["tasks"]), ["T001", "T003"])
        self.assertEqual(self.ids(answer["left_out"]), ["T002"])
        self.assertIn("fails with it", answer["left_out"][0]["why"])
        self.assertIn("passed on the combination", answer["outcome"])
        self.assertFalse(list((self.home / "work").glob("batch-*")))
        self.assertIn("exit 1", self.brief(self.kaz("rework", "--task", "T002")))

        self.write_settings({"pre_publish": {"argv": ["{python}", "-c", "raise SystemExit(3)"]}})
        answer = self.batch()
        self.assert_hold(answer, "on main itself")

    def own_checks(self, script):
        """The project's own checks, as the gate runs them, and no check before publishing."""
        self.write_settings(checks=[{"name": "whole", "argv": ["{python}", "-c", script], "timeout": 60}])

    def test_work_built_on_unpushed_commits_is_checked_where_it_is_published(self):
        write(self.project / "shop/helper.py", "LIMIT = 5000\n")
        git(self.project, "add", "-A")
        git(self.project, "-c", "user.name=O", "-c", "user.email=o@example.invalid", "commit", "-qm", "mine, never pushed")
        self.untouched, self.base = self.owner_side(), git(self.project, "rev-parse", "HEAD")
        self.verified("T001", {"shop/shipping.py": "from shop.helper import LIMIT\n" + FIXED})
        self.verified("T003", {"web/list.js": "show()\n"})
        self.own_checks("import shop.shipping")
        answer = self.batch()
        self.assertEqual((self.ids(answer["tasks"]), self.ids(answer["left_out"])), (["T003"], ["T001"]), answer)
        self.assertIn("fails with it", answer["left_out"][0]["why"])
        self.assertIn("Check \"whole\": exit 1", self.brief(self.kaz("rework", "--task", "T001")))
        self.assertIs(self.batch_state()["checked"], True)
        self.assertIn("passed on the combination", answer["outcome"])
        self.assertFalse(list((self.home / "work").glob("batch-*")))

    def test_tasks_that_only_fail_together_are_not_combined_unchecked(self):
        self.three()
        self.own_checks("import pathlib, sys; "
                        "sys.exit(pathlib.Path('docs/guide.md').exists() and pathlib.Path('web/list.js').exists())")
        answer = self.batch()
        self.assertEqual((self.ids(answer["tasks"]), self.ids(answer["left_out"])), (["T001", "T002"], ["T003"]), answer)
        self.assertIn("fails with it", answer["left_out"][0]["why"])
        self.assertIs(self.batch_state()["checked"], True)
        self.publish("--owner-said", "Yes")
        self.assertIn("passed the project's own check before publishing", self.seen()["prs"][0]["body"])

    def test_one_task_on_the_commit_it_was_tested_on_is_not_checked_again(self):
        self.verified("T001", {"shop/shipping.py": FIXED})
        self.own_checks("raise SystemExit(3)")  # would fail, so it did not run
        answer = self.batch()
        self.assertEqual((answer["stage"], self.ids(answer["tasks"])), ("proposed", ["T001"]), answer)
        self.assertIs(self.batch_state()["checked"], False)
        self.assertNotIn("passed on the combination", answer["outcome"])
        self.publish("--owner-said", "Yes")
        self.assertIn("was not tested before publishing", self.seen()["prs"][0]["body"])

    def test_own_checks_that_fail_on_the_target_itself_name_their_setting(self):
        self.three()
        self.own_checks("raise SystemExit(3)")
        answer = self.batch()
        self.assert_hold(answer, "on main itself")
        self.assertIn("(checks)", answer["next"])
        self.own_checks("pass")
        self.assertIn("kaz batch", self.kaz("next")["next"])  # the check changed, so it is worth asking again

    def test_a_check_for_other_paths_is_not_run_on_the_combination(self):
        self.three()
        self.write_settings(checks=[{"name": "ci", "argv": ["{python}", "-c", "raise SystemExit(3)"], "paths": ["ci/"]}])
        self.assertEqual(self.batch()["stage"], "proposed")
        self.assertIs(self.batch_state()["checked"], False)

    def test_only_current_and_wanted_work_is_combined(self):
        self.three()
        self.kaz("postpone", "T002")
        book = tasks.TaskFile(self.home / "tasks.csv")
        book.rewrite({"T001": {"rev": "2"}})
        answer = self.batch()
        self.assertEqual(self.ids(answer["tasks"]), ["T003"])
        self.assertIn("kaz resume T002", answer["left_out"][0]["next"])
        # Verified for a revision the owner has replaced: superseded, not waiting to be published.
        status = self.kaz("status", "--task", "T001")
        self.assertEqual((status["stage"], status["rev"]), ("superseded", "1"))
        report = self.kaz("report")
        self.assertEqual([(r["task"], r["rev"]) for r in report["superseded"]], [("T001", "1")])
        self.assertNotIn("T001", self.ids(report["achieved"]))
        self.assertEqual(self.kaz("status")["counts"], {"superseded": 1, "verified": 2})

    def test_what_is_not_routine_goes_to_the_owner(self):
        cases = ({"files": {"package.json": "{}\n"}}, {"files": {"lib/AuthCheck.py": "x\n"}}, {"files": {"db/migrations/1.py": "x\n"}},
                 {"files": {"web/a.js": "x\n" * 201}}, {"files": {"web/logo.png": b"\x89PNG\0\1"}})
        for case in cases:
            with self.subTest(files=list(case["files"])):
                self.verified("T003", case["files"])
                answer = self.batch()
                self.assertEqual((answer["tier"], answer["tasks"][0]["tier"]), ("owner", "owner"), answer)
                self.assertIn("Not routine: T003", answer["question"])
        self.verified("T003", {"web/ok.js": "x\n"})
        self.assertEqual(self.batch()["tier"], "routine")
        book = tasks.TaskFile(self.home / "tasks.csv")
        book.rewrite({"T003": {"kind": "new", "rev": "2"}})
        self.verified("T003", {"web/ok.js": "x\n"})
        self.assertIn("kind new", self.batch()["tasks"][0]["why_owner"])
        self.verified("T001", {"shop/ok.py": "x\n"})
        self.assertEqual([t["tier"] for t in self.batch()["tasks"]], ["routine", "owner"])
        self.assertEqual(self.batch()["tier"], "owner")  # the highest of anything in it

    def test_work_without_a_test_of_its_own_goes_to_the_owner(self):
        self.verified("T003", {"web/ok.js": "x\n"}, evidence=["Only allowed areas changed (1 files, 1 lines).",
                                                             "Check \"tests\" passed on a clean copy."])
        one = self.batch()["tasks"][0]
        self.assertEqual(one["tier"], "owner")
        self.assertIn("no test of its own", one["why_owner"])

    def test_a_lock_file_is_the_owners_to_merge(self):
        self.verified("T003", {"web/poetry.lock": "x\n"})
        one = self.batch()["tasks"][0]
        self.assertEqual(one["tier"], "owner")
        self.assertIn("web/poetry.lock", one["why_owner"])

    def test_wrong_publishing_settings_are_not_called_a_dead_remote(self):
        self.write_settings(delivery={"batch_sise": 3})
        note = self.kaz("prepare", "--task", "T001")["note"]
        self.assertIn("publishing settings are wrong", note)
        self.assertNotIn("could not be read", note)

    def test_scout_reads_what_the_remote_has(self):
        newer = self.push_to_origin("main", {"docs/elsewhere.md": "merged on the host\n"})
        import scout
        self.assertEqual(scout.target_commit(kaz.load_settings(self.settings_path)), newer)

    def test_a_task_starts_from_what_the_remote_has(self):
        newer = self.push_to_origin("main", {"docs/elsewhere.md": "merged on the host\n"})
        answer = self.kaz("prepare", "--task", "T001")
        with record.Record(self.home / "record.db") as book:
            self.assertEqual(book.run(answer["run"])["base"], newer)
        self.assertNotIn("note", answer)
        self.assertEqual(git(self.project, "rev-parse", "main"), self.base)  # the owner's own branch did not move

    def test_a_remote_that_cannot_be_read_stops_no_task(self):
        git(self.project, "remote", "set-url", "origin", str(self.root / "gone.git"))
        answer = self.kaz("prepare", "--task", "T001")
        self.assertEqual(answer["stage"], "build")
        self.assertIn("may be behind", answer["note"])
        self.assertIn("project folder's own main", answer["note"])

    def read_once(self):
        """This computer has seen a newer commit on the remote. Returns (settings, repo, that commit)."""
        newer = self.push_to_origin("main", {"docs/elsewhere.md": "merged on the host\n"})
        settings, repo = kaz.load_settings(self.settings_path), kaz.Repo(self.project)
        self.assertEqual(kaz.newest_tip(settings, repo), (newer, ""))
        return settings, repo, newer

    def test_a_removed_remote_leaves_no_old_start_behind(self):
        settings, repo, _ = self.read_once()
        git(self.project, "remote", "remove", "origin")
        self.assertEqual(kaz.newest_tip(settings, repo), (self.base, ""))
        self.assertFalse(repo.resolve("refs/kazt3/target/main"))

    def test_a_remote_without_the_target_branch_leaves_no_old_start_behind(self):
        settings, repo, _ = self.read_once()
        git(self.origin, "branch", "-m", "main", "trunk")
        self.assertEqual(kaz.newest_tip(settings, repo), (self.base, ""))
        self.assertFalse(repo.resolve("refs/kazt3/target/main"))

    def test_an_unreadable_remote_says_where_the_task_really_starts(self):
        _, _, newer = self.read_once()
        git(self.project, "remote", "set-url", "origin", str(self.root / "gone.git"))
        answer = self.kaz("prepare", "--task", "T001")
        note = answer["note"]
        self.assertIn("what the remote had when it was last read, which may be behind", note)
        self.assertNotIn("project folder's own", note)
        with record.Record(self.home / "record.db") as book:
            self.assertEqual(book.run(answer["run"])["base"], newer)

    def test_unpushed_commits_of_the_owner_are_said(self):
        self.push_to_origin("main", {"docs/elsewhere.md": "merged on the host\n"})
        write(self.project / "mine.txt", "never pushed\n")
        git(self.project, "add", "-A")
        git(self.project, "-c", "user.name=O", "-c", "user.email=o@example.invalid", "commit", "-qm", "mine")
        self.untouched = self.owner_side()  # the owner's own commit; nothing after it may move
        answer = self.kaz("prepare", "--task", "T001")
        self.assertIn("never pushed", answer["note"])
        with record.Record(self.home / "record.db") as book:
            self.assertEqual(book.run(answer["run"])["base"], git(self.project, "rev-parse", "main"))

    def test_settings_are_checked(self):
        for block, problem in (({"batch_sise": 3}, "unknown entry: batch_sise"), ({"merge_method": "fast"}, "merge_method"),
                               ({"branch_prefix": "-x"}, "branch_prefix"), ({"ci": {"rerun_failed": -1}}, "rerun_failed"),
                               ({"pre_publish": {}}, "argv")):
            with self.subTest(problem=problem):
                self.write_settings(block)
                self.assert_hold(self.kaz("check"), problem)
        self.write_settings({"publish": "automatic", "auto_merge": False}, publish="task", auto_merge=True)
        chosen = delivery.options(kaz.load_settings(self.settings_path))
        self.assertEqual((chosen["publish"], chosen["auto_merge"], chosen["batch_size"]), ("task", True, 1))
        self.write_settings(publish="sometimes")
        self.assert_hold(self.kaz("check"), "batch, task or auto")


class WhenToPublish(Delivery):
    """`kaz next` proposes a batch when it is worth one, and says what is open around publishing."""

    def test_not_for_every_single_task(self):
        self.verified("T001", {"shop/shipping.py": FIXED})
        self.kaz("prepare", "--task", "T002")
        self.kaz("prepare", "--task", "T003")
        answer = self.kaz("next")
        self.assertEqual((answer["start"], answer["to_publish"], answer["verified_waiting"]), ([], ["T001"], 1))
        self.assertNotIn("kaz batch", json.dumps(answer))
        self.write_settings({"batch_size": 1})
        self.assertEqual(self.kaz("next")["next"], "Run: kaz batch")

    def test_a_full_batch_comes_before_new_work_but_is_proposed_once(self):
        self.write_settings({"batch_size": 1})
        self.verified("T001", {"shop/shipping.py": FIXED})
        answer = self.kaz("next")
        self.assertEqual((answer["next"], answer["batch_size"], len(answer["start"])), ("Run: kaz batch", 1, 2))
        self.batch()
        answer = self.kaz("next")  # the question is with the owner; other work goes on
        self.assertIn("kaz prepare --task T002", answer["next"])
        self.assertIn(f"kaz publish --batch {self.batch_id} --owner-said", json.dumps(answer["open"]))

    def test_whatever_there_is_when_nothing_else_goes_on(self):
        self.write_tasks({}, {"id": "T002", "state": "decision", "areas": "docs/"})
        self.verified("T001", {"shop/shipping.py": FIXED})
        self.assertIn("kaz batch", self.kaz("next")["next"])
        self.batch()
        answer = self.kaz("next")
        self.assertEqual(answer["who_next"], "owner")
        self.assertIn("has not answered whether to publish T001", answer["next"])

    def test_a_task_that_does_not_fit_the_proposal_is_not_offered_again_and_again(self):
        self.write_tasks({}, {"id": "T002", "areas": "docs/"})
        self.verified("T001", {"shop/shipping.py": FIXED})
        self.verified("T002", {"shop/shipping.py": FIXED.replace(">=", ">").replace("subtotal >", "1 + subtotal >")})
        self.assertEqual(self.ids(self.batch()["left_out"]), ["T002"])
        self.assertEqual(self.kaz("next")["who_next"], "owner")

    def test_an_open_pull_request_says_when_to_look(self):
        self.write_tasks({}, {"id": "T002", "areas": "docs/"}, {"id": "T003", "areas": "web/"})
        self.published()
        answer = self.kaz("next")
        self.assertIn(f"Look again in 10 minutes. Run: kaz ci --batch {self.batch_id}", answer["next"])
        self.assertEqual(answer["open"][0]["look_again_minutes"], 10)
        state = self.batch_state()
        state["ci"]["looked"] = (datetime.now(timezone.utc) - timedelta(minutes=11)).isoformat()
        with record.Record(self.home / "record.db") as book:
            book.write([], batch=state)
        self.assertIn("It is time to look at CI", self.kaz("next")["next"])
        self.checks(tests="pass")
        self.ci()
        answer = self.kaz("next")
        self.assertEqual(answer["who_next"], "owner")
        self.assertIn(f"kaz merge --batch {self.batch_id} --owner-said", answer["next"])
        self.write_settings(auto_merge=True)
        self.assertIn(f"Run: kaz merge --batch {self.batch_id}", self.kaz("next")["next"])

    def test_commits_only_the_owner_has_are_named(self):
        for command in ("check", "doctor"):
            self.assertNotIn("notes", self.kaz(command))
        self.three()
        self.batch()  # learns where the remote is
        git(self.project, "-c", "user.name=T", "-c", "user.email=t@example.invalid", "commit", "--allow-empty", "-qm", "private")
        self.untouched = self.owner_side()
        for command in ("check", "doctor", "batch"):
            with self.subTest(command=command):
                said = self.kaz(command)["notes"][0]
                self.assertIn("main has 1 commit(s) that origin does not have", said)
                self.assertIn("never publishes them", said)

    def test_what_was_not_proven_is_taken_from_its_own_field(self):
        result = {"summary": "The tests were not checked by me.", "regression_tests": [], "blocked": ""}
        self.verified("T001", {"shop/a.py": "x\n"}, last_result=result | {"not_proven": ["Old printers"]})
        self.verified("T002", {"docs/a.md": "x\n"}, last_result=result | {"not_proven": []})
        self.verified("T003", {"web/a.js": "x\n"}, last_result=result)
        self.assertEqual([one["not_proven"] for one in self.batch()["tasks"]],
                         ["Old printers.", "", "The tests were not checked by me."])
        self.publish("--owner-said", "Yes")
        self.assertIn("**Not proven:** Old printers.", self.seen()["prs"][0]["body"])

    def test_an_audit_is_mentioned_and_can_replace_a_proposal(self):
        self.verified("T001", {"shop/a.py": "x\n"})
        self.batch()
        self.run_id = "runT001"
        self.assertEqual(self.decide("--audit", reason="Look twice")["stage"], "audit")
        self.assert_hold(self.publish("--owner-said", "Yes"), "no longer be published")
        self.review(self.kaz("status", "--task", "T001"))
        self.assertEqual(self.verdict()["stage"], "verified")
        self.assertIn("already asked for", self.decide("--audit")["outcome"])
        self.verified("T003", {"web/list.js": "show()\n"})
        answer = self.batch()
        self.assertEqual(["separate audit" in one["proven"] for one in answer["tasks"]], [True, False])
        self.publish("--owner-said", "Yes")
        self.run_id = "runT003"
        self.assertIn("kaz eject", self.decide("--audit")["next"])  # too late: it is in the pull request


class AlreadyInTarget(Delivery):
    """The same change reaches the target branch by another way before it is published."""

    def setUp(self):
        super().setUp()
        self.write_tasks({})  # one task, so that nothing else is going on

    def one(self):
        self.verified("T001", {"shop/shipping.py": FIXED})

    def arrives(self):
        self.push_to_origin("main", {"shop/shipping.py": FIXED})

    def refused(self):
        answer = self.kaz("next")
        self.assertEqual((answer["who_next"], answer["to_publish"]), ("owner", ["T001"]), answer)
        self.assertEqual([one["next"] for one in answer["open"]],
                         ["Ask the owner whether to mark it done: kaz done T001"], answer)
        self.assertIn("T001 cannot be published: Everything it changes is already in main.", answer["open"][0]["what"])
        self.assertNotIn("kaz batch", json.dumps(answer))
        return answer

    def stage(self, batch_id):
        with record.Record(self.home / "record.db") as book:
            return book.batch(batch_id)["stage"]

    def test_next_does_not_ask_for_the_same_batch_again(self):
        self.one()
        self.arrives()
        self.assertIn("kaz batch", self.kaz("next")["next"])
        for _ in range(2):
            answer = self.batch()
            self.assertEqual((answer["stage"], answer["who_next"]), ("nothing", "owner"), answer)
            self.assertEqual(answer["next"], "Ask the owner whether to mark it done: kaz done T001")
        self.assertEqual(len(self.events("left_out")), 1)
        self.refused()
        self.kaz("pause")
        self.assertEqual(len(self.kaz("next")["open"]), 1)  # closing it starts nothing
        self.kaz("continue")
        self.kaz("done", "T001")
        self.assertNotIn("T001", json.dumps(self.kaz("next")["open"]))

    def test_a_change_of_the_target_or_the_task_asks_again(self):
        self.one()
        self.arrives()
        self.batch()
        self.refused()
        self.push_to_origin("main", {"shop/shipping.py": FIXED.replace(">=", "> 1 +")})
        git(self.project, "fetch", "-q", "origin")  # until this computer hears of it, nothing has changed
        self.assertEqual(self.kaz("next")["next"].count("kaz batch"), 1)
        answer = self.batch()
        self.assertIn("kaz rework --task T001", answer["next"])
        answer = self.kaz("next")
        self.assertIn("kaz rework --task T001", answer["next"])
        self.assertNotIn("kaz batch", json.dumps(answer))
        self.write_tasks({"criteria": "Something else"})
        self.assertIn("kaz batch", self.kaz("next")["next"])
        answer = self.batch()
        self.assertIn("Its text in the list changed", answer["left_out"][0]["why"])
        self.assertNotIn("kaz batch", json.dumps(self.kaz("next")))

    def test_a_proposal_that_came_true_is_closed(self):
        self.one()
        self.batch()
        proposed = self.batch_id
        self.arrives()
        answer = self.batch()
        self.assertEqual((answer["stage"], answer["closed_batches"]), ("nothing", [proposed]), answer)
        self.assertEqual(self.stage(proposed), "closed")
        self.assertIn("already in main", [e for e in self.events("closed")][-1]["summary"])
        self.refused()
        self.assertNotIn("batches", self.kaz("status"))
        self.batch_id = proposed
        answer = self.publish("--owner-said", "Yes")
        self.assert_hold(answer, "already in main")
        self.assertEqual(answer["next"], "Run: kaz next")
        self.assertFalse(self.at_origin(f"kazt3/batch-{proposed}"))

    def test_publish_notices_it_by_itself(self):
        self.one()
        self.batch()
        self.arrives()
        answer = self.publish()  # no need to ask the owner for a yes first
        self.assert_hold(answer, "already in main")
        self.assertEqual((answer["next"], self.stage(self.batch_id)), ("Run: kaz next", "closed"))
        self.assertFalse(self.at_origin(f"kazt3/batch-{self.batch_id}"))
        self.assertEqual(self.seen()["prs"], [])
        self.refused()

    def test_a_part_of_a_proposal_that_came_true_needs_a_new_one(self):
        self.write_tasks({}, {"id": "T002", "order": "20", "areas": "docs/"}, {"id": "T003", "order": "30", "areas": "web/"})
        self.three()
        self.batch()
        self.arrives()
        self.assert_hold(self.publish("--owner-said", "Yes"), "T001 can no longer be published as proposed")
        self.assertFalse(self.at_origin(f"kazt3/batch-{self.batch_id}"))
        answer = self.batch()
        self.assertEqual(self.ids(answer["tasks"]), ["T002", "T003"])
        self.assertEqual(self.publish("--owner-said", "Yes")["stage"], "published")

    def test_a_proposal_whose_task_was_finished_otherwise_is_closed(self):
        self.one()
        self.batch()
        proposed = self.batch_id
        self.kaz("done", "T001")
        answer = self.kaz("next")
        self.assertIn(f"Nothing in proposed batch {proposed} can be published", json.dumps(answer["open"]))
        self.assertEqual(self.batch()["closed_batches"], [proposed])
        self.assertNotIn(proposed, json.dumps(self.kaz("next")))

    def test_a_check_that_fails_on_the_target_is_not_asked_for_again(self):
        self.one()
        self.write_settings({"pre_publish": {"argv": ["{python}", "-c", "raise SystemExit(3)"]}})
        self.assert_hold(self.batch(), "on main itself")
        answer = self.kaz("next")
        self.assertEqual(answer["who_next"], "owner", answer)
        self.assertIn("The owner repairs main", answer["next"])
        self.assertNotIn("can be published together", json.dumps(answer))
        self.write_settings({"pre_publish": {"argv": ["{python}", "-c", "pass"]}})
        self.assertIn("kaz batch", self.kaz("next")["next"])
        self.assertEqual(self.batch()["stage"], "proposed")


class SharedInDelivery(Delivery):
    def setUp(self):
        super().setUp()
        self.write_settings(shared_areas=["changelog.d/"])

    def test_the_same_new_file_clashes_for_the_later_task(self):
        self.verified("T001", {"changelog.d/next.md": "one\n"})
        self.verified("T002", {"changelog.d/next.md": "two\n"})
        self.verified("T003", {"changelog.d/other.md": "three\n"})
        answer = self.batch()
        self.assertEqual(self.ids(answer["tasks"]), ["T001", "T003"])
        self.assertIn("same places as an earlier task", answer["left_out"][0]["why"])


class PausedDelivery(Delivery):
    def test_a_pull_request_is_followed_up_and_nothing_new_is_published(self):
        self.verified("T001", {"shop/shipping.py": FIXED})
        self.kaz("pause")
        answer = self.kaz("next")
        self.assertEqual((answer["open"], answer["who_next"]), ([], "owner"), answer)
        self.kaz("continue")
        self.batch()
        self.kaz("pause")
        self.assertEqual(self.kaz("next")["open"], [])
        self.kaz("continue")
        self.publish("--owner-said", "Yes")
        self.kaz("pause")
        answer = self.kaz("next")
        self.assertIn(f"kaz ci --batch {self.batch_id}", answer["next"])
        self.assertEqual(len(answer["open"]), 1)


class Publishing(Delivery):
    def test_the_owner_is_asked_and_repeating_does_nothing_twice(self):
        self.three()
        self.batch()
        answer = self.publish()
        self.assert_hold(answer, "needs the owner's yes")
        self.assertIn("Publish 3 task(s)", answer["next"])
        self.assertFalse(self.calls("pr", "create"))
        answer = self.publish("--owner-said", "Yes, go")
        branch = f"kazt3/batch-{self.batch_id}"
        self.assertEqual((answer["stage"], answer["pull_request"]), ("published", "https://host.example/pull/1"))
        self.assertEqual(self.at_origin(branch), self.batch_state()["commit"])
        self.assertEqual(self.publish("--owner-said", "Yes, go"), answer)
        self.assertEqual(len(self.calls("pr", "create")), 1)
        pr = self.seen()["prs"][0]
        self.assertTrue(pr["draft"])
        for text in ("T001", "Free shipping at the threshold", "**Proven:** Regression test fails on the base",
                     "**Not proven:** The links were not checked.", f"kaz eject --batch {self.batch_id} --task T002"):
            self.assertIn(text, pr["body"])
        self.assertIn("Yes, go", [e["data"].get("reason") for e in self.events("decision")])
        self.assertEqual(self.kaz("status", "--task", "T001")["delivery"], f"published in batch {self.batch_id}")
        # The areas stay taken until the merge, and the work cannot be dropped behind its back.
        self.assertIn("waiting to be merged", {r["task"]: r["why"] for r in self.kaz("next")["not_now"]}["T003"])
        self.run_id = "runT001"
        self.assertIn("kaz eject", self.decide("--drop")["next"])
        self.assertEqual(self.kaz("batch")["stage"], "nothing")

    def test_automatic_publishing_needs_no_words(self):
        self.write_settings(publish="auto")
        self.three()
        answer = self.batch()
        self.assertEqual((answer["who_next"], answer["next"]), ("orchestrator", f"Run: kaz publish --batch {self.batch_id}"))
        self.assertEqual(self.publish()["stage"], "published")

    def test_an_interrupted_publish_is_continued(self):
        self.three()
        self.batch()
        self.host(no_drafts=True)
        original = host.Host.open_draft

        def dies(*args):
            original(*args)
            raise KeyboardInterrupt
        host.Host.open_draft = dies
        try:
            with self.assertRaises(KeyboardInterrupt):
                self.publish("--owner-said", "Yes")
        finally:
            host.Host.open_draft = original
        self.assertEqual(self.publish()["stage"], "published")  # the approval was kept
        self.assertEqual(len(self.seen()["prs"]), 1)
        self.assertFalse(self.seen()["prs"][0]["draft"])  # a host without drafts gets a normal one

    def test_giving_up_a_half_published_proposal_leaves_no_branch(self):
        self.three()
        self.batch()
        self.host(broken="")
        original = host.Host.open_draft
        host.Host.open_draft = lambda *a: (_ for _ in ()).throw(KeyboardInterrupt())
        try:
            with self.assertRaises(KeyboardInterrupt):
                self.publish("--owner-said", "Yes")
        finally:
            host.Host.open_draft = original
        first = f"kazt3/batch-{self.batch_id}"
        self.assertTrue(self.at_origin(first))
        self.kaz("postpone", "T002")
        self.assertEqual(self.ids(self.batch()["tasks"]), ["T001", "T003"])
        self.assertFalse(self.at_origin(first))
        self.assertTrue(self.at_origin("main"))

    def test_clean_removes_what_an_interrupted_command_left(self):
        self.verified("T001", {"shop/a.py": "x\n"})
        write(self.home / "work/batch-0a1b2c/copy/shop/a.py", "x\n")
        write(self.home / "work/batch-notes/mine.txt", "x\n")
        answer = self.kaz("clean")
        self.assertEqual((answer["removed"], [k["folder"] for k in answer["kept"]]), (["batch-0a1b2c"], ["batch-notes"]))
        self.kaz("rework", "--task", "T001", "--reason", "Shorter")
        self.assertTrue(git(self.project, "for-each-ref", "refs/kazt3/rework"))
        self.kaz("clean")
        self.assertTrue(git(self.project, "for-each-ref", "refs/kazt3/rework"))
        self.run_id = "runT001"
        self.decide("--drop")
        self.kaz("clean")
        self.assertFalse(git(self.project, "for-each-ref", "refs/kazt3/rework"))

    def test_a_branch_at_another_commit_is_left_alone(self):
        self.three()
        self.batch()
        branch = f"kazt3/batch-{self.batch_id}"
        git(self.origin, "update-ref", f"refs/heads/{branch}", self.base)
        self.assert_hold(self.publish("--owner-said", "Yes"), "already exists on origin at another commit")
        self.assertEqual(self.at_origin(branch), self.base)
        self.assertFalse(self.calls("pr", "create"))

    def test_words_that_must_not_be_published(self):
        self.three()
        self.batch()
        for word, where in (("GUIDE", "changes"), ("shipping AT", "commit message"), ("KAZT3/batch", "branch name"),
                            ("links were not", "pull request")):
            with self.subTest(where=where):
                self.write_settings(never_publish=[word])
                self.assert_hold(self.publish("--owner-said", "Yes"), "must never be published")
                self.assertIn(where, self.publish("--owner-said", "Yes")["outcome"].casefold())
        self.assertFalse(self.at_origin(f"kazt3/batch-{self.batch_id}"))
        self.assertFalse(self.calls("pr", "create"))

    def test_a_changed_proposal_cannot_be_published(self):
        self.three()
        self.batch()
        self.run_id = "runT002"
        self.decide("--drop")
        self.assert_hold(self.publish("--owner-said", "Yes"), "T002 can no longer be published")

    def test_problems_of_the_host_are_explained(self):
        self.three()
        self.batch()
        self.host(broken="To get started with GitHub CLI, please run: gh auth login")
        answer = self.publish("--owner-said", "Yes")
        self.assert_hold(answer, "GitHub CLI refused")
        self.assertIn("gh auth login", answer["next"])
        self.assertFalse(self.at_origin(f"kazt3/batch-{self.batch_id}"))
        self.write_settings({"gh": ["no-such-program-here"]})
        self.assertIn("could not be started", self.publish("--owner-said", "Yes")["outcome"])
        self.write_settings({"remote": "elsewhere"})
        self.assertIn("no Git remote named elsewhere", self.publish("--owner-said", "Yes")["outcome"])

    def test_a_stop_by_the_owner_holds_delivery(self):
        self.three()
        self.batch()
        self.kaz("pause", "--stop")
        self.assertEqual(self.publish("--owner-said", "Yes")["stage"], "stopped")
        self.assertFalse(self.at_origin(f"kazt3/batch-{self.batch_id}"))

    def test_worker_text_is_harmless_in_a_pull_request(self):
        self.verified("T001", {"shop/a.py": "x\n"}, summary="Thanks @someone, fixes #12 <img src=x>")
        self.batch()
        self.publish("--owner-said", "Yes")
        body = self.seen()["prs"][0]["body"]
        for text in ("@someone", "#12", "<img"):
            self.assertNotIn(text, body)

    def test_repository_names(self):
        for url, name in (("https://github.com/o/r.git", "github.com/o/r"), ("git@github.com:o/r.git", "github.com/o/r"),
                          ("https://user@ghe.example.com/o/r", "ghe.example.com/o/r"), ("ssh://git@ssh.github.com:443/o/r.git", "github.com/o/r"),
                          ("git@work:o/r.git", ""), ("C:/somewhere/origin.git", ""), ("../origin.git", "")):
            self.assertEqual(host.repository_of(url), name, url)


class Checking(Delivery):
    def test_pending_none_and_green(self):
        self.published()
        answer = self.ci()
        self.assertEqual((answer["ci"], answer["who_next"]), ("none", "orchestrator"))
        self.assertIn("not green", answer["outcome"])
        self.checks(tests="pass", lint="pending")
        answer = self.ci()
        self.assertEqual(answer["ci"], "pending")
        self.assertIn("lint", answer["outcome"])
        self.assertEqual(answer["look_again_minutes"], 10)
        self.checks(tests="pass", lint="pass")
        self.host(workflow_running=True)  # a later job is not reported before it starts
        self.assertEqual(self.ci()["ci"], "pending")
        self.host(workflow_running=False)
        answer = self.ci()
        self.assertEqual((answer["ci"], answer["who_next"]), ("green", "owner"))
        self.assertIn("kaz merge", answer["next"])
        self.assertEqual(self.kaz("status")["batches"][0]["waits_for"], "the merge")
        self.assertEqual([e["data"]["state"] for e in self.events("ci")], ["none", "pending", "green"])

    def test_required_checks(self):
        self.published()
        self.write_settings({"ci": {"required_checks": ["tests", "CI / docs"]}})
        self.checks(tests="pass", other="fail")
        self.assertIn("CI / docs", self.ci()["outcome"])
        self.checks(tests="pass", other="fail", docs="pass")
        self.assertEqual(self.ci()["ci"], "green")

    def test_checks_of_another_commit_do_not_count(self):
        self.published()
        self.host(checks=[{"name": "tests", "is": "pass", "commit": self.base}])
        self.assertNotEqual(self.ci()["ci"], "green")
        prs = self.seen()["prs"]
        prs[0]["moved"] = self.base
        self.host(prs=prs)
        self.checks(tests="pass")
        self.assert_hold(self.ci(), "not at the batch's")

    def test_a_flaky_failure_is_run_again_and_remembered(self):
        self.published()
        self.checks(tests="fail", lint="pass")
        answer = self.ci()
        self.assertEqual((answer["ci"], answer["failed"], answer["who_next"]), ("rerunning", ["CI / tests"], "orchestrator"))
        self.assertEqual(self.calls("run", "rerun"), [["run", "rerun", "7", "--failed"]])
        self.assertEqual(self.ci()["ci"], "rerunning")  # the host still shows the old failure
        self.assertEqual(len(self.calls("run", "rerun")), 1)
        self.checks(attempt=2, tests="pending", lint="pass")
        self.assertEqual(self.ci()["ci"], "pending")
        self.checks(attempt=2, tests="pass", lint="pass")
        answer = self.ci()
        self.assertEqual((answer["ci"], answer["flaky"]), ("green", ["CI / tests"]))
        self.ci()
        ranked = self.kaz("flaky")["checks"]
        self.assertEqual([(c["check"], c["flaky"], c["failed"]) for c in ranked], [("CI / tests", 1, 0)])
        self.assertEqual(self.kaz("flaky", "--since", "2999-01-01")["checks"], [])

    def test_an_interrupted_rerun_is_asked_for_again(self):
        self.published()
        self.checks(tests="fail")
        original = host.Host.rerun_failed
        host.Host.rerun_failed = lambda *a: (_ for _ in ()).throw(KeyboardInterrupt())
        try:
            with self.assertRaises(KeyboardInterrupt):
                self.ci()
        finally:
            host.Host.rerun_failed = original
        self.assertEqual(self.ci()["ci"], "rerunning")
        self.assertEqual((len(self.calls("run", "rerun")), self.batch_state()["ci"]["reruns"]), (1, 1))

    def red_twice(self, log):
        self.published()
        self.host(log=log)
        self.checks(tests="fail")
        self.ci()
        self.checks(attempt=2, tests="fail")
        return self.ci()

    def test_red_twice_names_the_task_whose_file_failed(self):
        answer = self.red_twice("job\tstep\tERROR /home/runner/work/r/r/web/list.js:1 broken")
        self.assertEqual((answer["ci"], answer["suspect"], answer["who_next"]), ("red", "T003", "orchestrator"))
        self.assertIn(f"kaz eject --batch {self.batch_id} --task T003", answer["next"])
        self.assertEqual(self.ci(), answer)
        self.assertEqual(len(self.calls("run", "view")), 1)
        self.assertEqual(self.kaz("flaky")["checks"][0]["failed"], 1)

    def test_a_check_name_cannot_add_to_the_suggested_command(self):
        self.verified("T001", {"shop/a.py": "x\n"})
        self.batch()
        self.publish("--owner-said", "Yes")
        self.write_settings({"ci": {"rerun_failed": 0}})
        self.checks(**{'tests"; rm -rf $(pwd) `x`': "fail"})
        answer = self.ci()
        self.assertEqual(answer["suspect"], "T001")
        self.assertTrue(answer["next"].endswith('--reason "CI failed: CI / tests rm -rf (pwd) x"'), answer["next"])

    def test_red_without_a_suspect_goes_to_the_owner(self):
        answer = self.red_twice("web/list.js and shop/shipping.py are both named")
        self.assertNotIn("suspect", answer)
        self.assertEqual(answer["who_next"], "owner")
        self.assertIn("--rerun", answer["next"])
        self.assertEqual(self.ci("--rerun")["ci"], "rerunning")
        self.checks(attempt=3, tests="pass")
        self.assertEqual(self.ci()["flaky"], ["CI / tests"])

    def test_a_silent_host_ends_with_the_owner(self):
        self.published()
        state = self.batch_state()
        state["published"] = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
        with record.Record(self.home / "record.db") as book:
            book.write([], batch=state)
        self.assertEqual(self.ci()["who_next"], "owner")


class Ejecting(Delivery):
    def test_a_task_leaves_and_the_same_pull_request_goes_on(self):
        self.published()
        before, branch = self.batch_state()["commit"], f"kazt3/batch-{self.batch_id}"
        self.host(log="docs/guide.md:1 bad link")
        self.checks(tests="fail")
        self.write_settings({"ci": {"rerun_failed": 0}})
        self.assertEqual(self.ci()["suspect"], "T002")
        answer = self.eject("T002")
        self.assertEqual(self.ids(answer["tasks"]), ["T001", "T003"])
        after = self.batch_state()["commit"]
        self.assertNotEqual(after, before)
        self.assertEqual(self.at_origin(branch), after)
        self.assertEqual(git(self.project, "log", "--format=%s", f"{self.base}..{after}").splitlines(),
                         ["Show the list", "Free shipping at the threshold"])
        self.assertEqual(len(self.seen()["prs"]), 1)
        self.assertNotIn("T002", self.seen()["prs"][0]["body"])
        card = answer["task_card"]
        self.assertEqual((card["stage"], card["who_next"]), ("build", "build"))
        self.assertIn("bad link", self.brief(card))
        # The working copy starts with the work that was there, although its folder was long gone.
        build = Path(card["worker"]["folder"])
        self.assertEqual((build / "docs/guide.md").read_text(), "Free from 5000\n")
        self.assertIn("docs/", git(build, "status", "--porcelain"))
        self.assertEqual(self.run_state("T002")["repairs"], 1)
        again = self.eject("T002")
        self.assertEqual((again["tasks"], again["task_card"]), (answer["tasks"], card))
        self.assertEqual(self.run_state("T002")["repairs"], 1)
        self.checks(tests="pass")
        self.assertEqual(self.ci()["ci"], "green")

    def test_a_moved_branch_is_never_overwritten(self):
        self.published()
        branch = f"kazt3/batch-{self.batch_id}"
        theirs = self.push_to_origin(branch, {"docs/extra.md": "by hand\n"})
        self.assert_hold(self.eject("T002"), "not at the batch's")
        self.assertEqual(self.at_origin(branch), theirs)
        self.assertEqual(self.run_state("T002")["stage"], "verified")

    def long_published(self):
        """A pull request that is two hours old, so only a new push gives CI time again."""
        self.published()
        state = self.batch_state()
        state["published"] = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
        with record.Record(self.home / "record.db") as book:
            book.write([], batch=state)

    def assert_ci_has_time(self):
        """The push of the eject counts, so nobody is asked yet to merge without CI."""
        self.assertTrue(self.batch_state()["pushed"])
        answer = self.ci()
        self.assertEqual((answer["ci"], answer["who_next"]), ("none", "orchestrator"), answer)
        self.assert_hold(self.merge("--owner-said", "x"), "CI is not green")

    def test_an_interrupted_eject_is_completed_by_the_next_command(self):
        self.long_published()
        original = delivery.send_back
        delivery.send_back = lambda *a: (_ for _ in ()).throw(KeyboardInterrupt())
        try:
            with self.assertRaises(KeyboardInterrupt):
                self.eject("T002")
        finally:
            delivery.send_back = original
        self.assertEqual(self.run_state("T002")["stage"], "verified")
        pushed = self.batch_state()["pushed"]
        self.assert_ci_has_time()
        self.assertEqual(self.batch_state()["pushed"], pushed)  # the time is that of the push, not of the retry
        self.checks(tests="pass")
        self.assertEqual(self.ids(self.ci()["tasks"]), ["T001", "T003"])
        self.assertEqual(self.run_state("T002")["stage"], "build")

    def test_an_eject_held_up_by_a_busy_task_keeps_the_time_of_its_push(self):
        self.long_published()
        with kaz.lock(kaz.load_settings(self.settings_path), "T002"):
            self.assertEqual(self.eject("T002")["stage"], "busy")
        self.assert_ci_has_time()
        self.assertEqual(self.run_state("T002")["stage"], "build")

    FAILS_WITHOUT_GUIDE = ("import pathlib, sys; "
                           "sys.exit(pathlib.Path('web/list.js').exists() and not pathlib.Path('docs/guide.md').exists())")

    def passes_check(self, commit):
        settings = kaz.load_settings(self.settings_path)
        return not delivery.run_on_clean_copy(settings, kaz.Repo(self.project), commit, settings["delivery"]["pre_publish"], self.base)

    def test_what_is_left_after_an_eject_is_checked_again(self):
        self.write_settings({"pre_publish": {"argv": ["{python}", "-c", self.FAILS_WITHOUT_GUIDE], "timeout": 60}})
        self.published()
        self.assertIn("passed the project's own check", self.seen()["prs"][0]["body"])
        answer = self.eject("T002")
        self.assertEqual((self.ids(answer["tasks"]), self.ids(answer["left_out"])), (["T001"], ["T003"]), answer)
        self.assertIn("fails with it", answer["left_out"][0]["why"])
        pushed = self.at_origin(f"kazt3/batch-{self.batch_id}")
        self.assertEqual(pushed, self.batch_state()["commit"])
        self.assertTrue(self.passes_check(pushed))
        self.assertIs(self.batch_state()["checked"], True)
        self.assertEqual(self.run_state("T003")["stage"], "verified")
        self.assertFalse(list((self.home / "work").glob("batch-*")))

    def test_a_proposal_is_checked_again_after_an_eject(self):
        self.write_settings({"pre_publish": {"argv": ["{python}", "-c", self.FAILS_WITHOUT_GUIDE], "timeout": 60}})
        self.three()
        self.batch()
        self.assertEqual(self.ids(self.eject("T002")["tasks"]), ["T001"])
        self.assertEqual(self.publish("--owner-said", "Yes")["stage"], "published")
        self.assertTrue(self.passes_check(self.at_origin(f"kazt3/batch-{self.batch_id}")))

    def test_an_eject_does_not_claim_a_check_that_did_not_run(self):
        self.write_settings({"pre_publish": {"argv": ["{python}", "-c", "pass"]}})
        self.published()
        self.assertIs(self.batch_state()["checked"], True)
        self.write_settings()  # the owner took the check out, and the project has none of its own
        self.assertEqual(self.ids(self.eject("T002")["tasks"]), ["T001", "T003"])
        self.assertIs(self.batch_state()["checked"], False)
        self.assertIn("was not tested before publishing", self.seen()["prs"][0]["body"])

    def test_a_check_that_fails_on_the_target_stops_no_eject(self):
        self.published()
        self.write_settings({"pre_publish": {"argv": ["{python}", "-c", "raise SystemExit(3)"]}})
        self.assertEqual(self.ids(self.eject("T002")["tasks"]), ["T001", "T003"])
        self.assertIs(self.batch_state()["checked"], False)

    def test_used_up_repairs_park_the_task(self):
        self.verified("T001", {"shop/a.py": "x\n"}, repairs=3)
        self.verified("T003", {"web/list.js": "show()\n"})
        self.batch()
        self.publish("--owner-said", "Yes")
        answer = self.eject("T001")
        self.assertEqual((answer["task_card"]["stage"], answer["who_next"]), ("parked", "owner"))
        self.run_id = "runT001"
        answer = self.decide("--continue", reason="Once more")
        self.assertEqual((Path(answer["worker"]["folder"]) / "shop/a.py").read_text(), "x\n")

    def test_the_only_task_closes_the_pull_request(self):
        self.verified("T001", {"shop/a.py": "x\n"})
        self.batch()
        self.publish("--owner-said", "Yes")
        answer = self.eject("T001")
        self.assertEqual((answer["stage"], self.seen()["prs"][0]["state"]), ("closed", "CLOSED"))
        self.assertEqual(self.run_state("T001")["stage"], "build")

    def test_a_task_that_is_not_in_the_batch(self):
        self.published()
        self.assert_hold(self.eject("T004"), "not in batch")


class WithoutCi(Delivery):
    def quiet_for(self, minutes):
        state = self.batch_state()
        state["published"] = (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat()
        with record.Record(self.home / "record.db") as book:
            book.write([], batch=state)

    def test_the_owner_is_asked_as_soon_as_the_grace_is_over(self):
        self.write_settings(auto_merge=True)
        self.published()
        self.quiet_for(8)
        answer = self.ci()
        self.assertEqual((answer["ci"], answer["who_next"], answer["look_again_minutes"]), ("none", "orchestrator", 2))
        self.assert_hold(self.merge("--owner-said", "Merge"), "CI is not green")
        self.quiet_for(11)
        answer = self.ci()
        self.assertEqual((answer["ci"], answer["who_next"]), ("none", "owner"))
        self.assertIn(f"kaz merge --batch {self.batch_id} --owner-said", answer["next"])
        self.assertIn("waits for the owner", json.dumps(self.kaz("next")["open"]))
        self.assert_hold(self.merge(), "No check by CI was reported")  # whatever auto_merge says
        self.assertFalse(self.calls("pr", "merge"))
        self.assertEqual(self.merge("--owner-said", "There is no CI, merge it")["stage"], "merged")
        self.assertIn("without any check by CI", self.events("decision")[-1]["summary"])

    def test_the_grace_can_be_set_and_required_checks_are_never_skipped(self):
        self.published()
        self.write_settings({"ci": {"none_after_minutes": 0}})
        self.assertEqual(self.ci()["who_next"], "owner")
        self.write_settings({"ci": {"none_after_minutes": 0, "required_checks": ["tests"]}})
        self.assertIn("The settings require: tests", self.ci()["outcome"])
        self.assert_hold(self.merge("--owner-said", "Merge"), "CI is not green")
        self.write_settings({"ci": {"none_after_minutes": -1}})
        self.assert_hold(self.kaz("check"), "none_after_minutes")

    def test_a_yes_for_green_is_no_yes_for_nothing(self):
        self.published()
        self.checks(tests="pass")
        self.host(refuse_merge="Not now")
        self.merge("--owner-said", "Merge it, it is green")
        self.host(refuse_merge="", checks=[])
        self.quiet_for(11)
        self.assert_hold(self.merge(), "No check by CI was reported")


class Merging(Delivery):
    def routine(self, **changes):
        self.write_settings(auto_merge=True, **changes)
        self.published()
        self.checks(tests="pass")

    def test_a_routine_batch_merges_with_the_switch_on(self):
        self.routine()
        self.assertEqual(self.ci()["who_next"], "orchestrator")
        head = self.batch_state()["commit"]
        answer = self.merge()
        self.assertEqual(answer["stage"], "merged", answer)
        self.assertEqual(self.calls("pr", "merge"), [["pr", "merge", "1", "--merge", "--match-head-commit", head]])
        listed = tasks.load(self.home / "tasks.csv")
        self.assertEqual([listed[key]["state"] for key in ("T001", "T002", "T003", "T004")], ["done", "done", "done", "ready"])
        self.assertEqual(self.merge()["stage"], "merged")
        # A task that waited for a merged one starts from the merged code, though the owner's branch is older.
        self.assertEqual([row["task"] for row in self.kaz("next")["start"]], ["T004"])
        answer = self.kaz("prepare", "--task", "T004")
        self.assertEqual((Path(answer["worker"]["folder"]) / "web/list.js").read_text(), "show()\n")
        self.assertEqual(self.kaz("report")["batches"][0]["stage"], "merged")
        self.assertNotIn("batches", self.kaz("status"))
        self.assertEqual({r["delivery"] for r in self.kaz("report")["achieved"]}, {"merged"})
        self.assertFalse(git(self.project, "for-each-ref", "refs/kazt3/batch"))

    def test_the_owner_decides_without_the_switch(self):
        self.published()
        self.checks(tests="pass")
        self.assert_hold(self.merge(), "needs the owner's yes. Automatic merging is off")
        self.assertEqual(self.merge("--owner-said", "Merge it")["stage"], "merged")
        self.assertIn("Merge it", [e["data"].get("reason") for e in self.events("decision")])

    def test_a_batch_that_is_not_routine_needs_the_owner(self):
        self.write_settings(auto_merge=True)
        self.verified("T001", {"package.json": "{}\n"})
        self.batch()
        self.publish("--owner-said", "Yes")
        self.checks(tests="pass")
        self.assertEqual(self.ci()["who_next"], "owner")
        self.assert_hold(self.merge(), "not routine: T001: it changes package.json")
        self.assertFalse(self.calls("pr", "merge"))

    def test_rules_made_stricter_later_count(self):
        self.routine()
        self.write_settings({"routine": {"max_changed_lines": 0}}, auto_merge=True)
        self.assert_hold(self.merge(), "not routine")

    def test_only_green_for_the_exact_commit(self):
        self.routine()
        for states in ({"tests": "pending"}, {"tests": "fail"}, {}):
            with self.subTest(states=states):
                self.checks(**states)
                self.assert_hold(self.merge("--owner-said", "Merge"), "CI is not green")
        self.checks(tests="pass")
        self.push_to_origin(f"kazt3/batch-{self.batch_id}", {"docs/extra.md": "by hand\n"})
        self.assert_hold(self.merge("--owner-said", "Merge"), "not at the batch's")
        self.assertFalse(self.calls("pr", "merge"))

    def test_a_refusal_of_the_host_keeps_the_approval(self):
        self.published()
        self.checks(tests="pass")
        self.host(refuse_merge="Required status check is expected")
        answer = self.merge("--owner-said", "Merge it")
        self.assert_hold(answer, "Required status check")
        self.assertIn("kaz ci", answer["next"])
        self.host(refuse_merge="")
        self.assertEqual(self.merge()["stage"], "merged")

    def test_sync_finishes_what_was_merged_on_the_host(self):
        self.published()
        self.assertEqual(self.kaz("sync")["open"], [self.batch_id])
        head = self.batch_state()["commit"]
        git(self.origin, "update-ref", "refs/heads/main", head)
        prs = self.seen()["prs"]
        prs[0].update(state="MERGED", last=head)
        self.host(prs=prs)
        self.assertIn("kaz sync", self.ci()["next"])
        answer = self.kaz("sync")
        self.assertEqual(answer["merged"], ["T001", "T002", "T003"])
        self.assertEqual([row["task"] for row in self.kaz("next")["start"]], ["T004"])
        self.assertEqual(self.kaz("sync")["merged"], [])
        self.assertEqual(self.kaz("clean")["kept"], [])

    def test_a_closed_pull_request_returns_its_tasks_and_asks_before_trying_again(self):
        self.write_settings(publish="auto")
        self.published()
        first, prs = self.batch_id, self.seen()["prs"]
        prs[0]["state"] = "CLOSED"
        self.host(prs=prs)
        answer = self.kaz("sync")
        self.assertEqual((answer["returned"], answer["who_next"]), (["T001", "T002", "T003"], "owner"))
        self.assertEqual(self.kaz("next")["to_publish"], ["T001", "T002", "T003"])
        answer = self.batch()
        self.assertEqual(answer["batch"], f"{first}-2")
        self.assertIn("closed without merging", answer["question"])
        self.assert_hold(self.publish(), "needs the owner's yes")
        self.assertEqual(self.publish("--owner-said", "Yes, again")["pull_request"], "https://host.example/pull/2")

    def test_a_newer_revision_is_not_marked_done(self):
        self.published()
        tasks.TaskFile(self.home / "tasks.csv").rewrite({"T001": {"rev": "2"}})
        self.assertIn("waiting to be merged", json.dumps(self.kaz("next")))
        self.checks(tests="pass")
        answer = self.merge("--owner-said", "Merge")
        self.assertIn("revision 2", " ".join(answer["notes"]))
        self.assertEqual(tasks.load(self.home / "tasks.csv")["T001"]["state"], "ready")
        self.assertIn("T001", [row["task"] for row in self.kaz("next")["start"]])


class WholeWay(Delivery):
    def test_from_prepare_to_a_pull_request(self):
        """The candidates of the other tests are made by hand. This one comes from the real gate."""
        self.review(self.to_review())
        self.assertIn("kaz batch", self.verdict()["next"])
        answer = self.batch()
        self.assertEqual(self.ids(answer["tasks"]), ["T001"])
        self.assertEqual(self.publish("--owner-said", "Yes")["stage"], "published")
        self.assertIn("Prepared by KazT3", self.seen()["prs"][0]["body"])
        self.assertEqual(self.kaz("clean")["kept"], [])
        answer = self.eject("T001")
        self.assertEqual((Path(answer["task_card"]["worker"]["folder"]) / "shop/shipping.py").read_text(), FIXED)


if __name__ == "__main__":
    unittest.main(verbosity=1)
