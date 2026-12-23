"""Offline tests for the helper. Real Git and real test runs, no T3 and no AI.

The tests call the command line as the Orchestrator does and keep nothing but the printed
answers. A "worker" here is the test editing files and writing `.kaz/result.json`.
"""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import kaz
import minimum
import record
import tasks

SOURCE = "FREE_FROM = 5000\nFEE = 500\n\n\ndef shipping_fee(subtotal):\n    return 0 if subtotal > FREE_FROM else FEE\n"
FIXED = SOURCE.replace("subtotal > FREE_FROM", "subtotal >= FREE_FROM")
TESTS = ("import unittest\nfrom shop.shipping import shipping_fee\n\n\nclass Fee(unittest.TestCase):\n"
         "    def test_below(self):\n        self.assertEqual(shipping_fee(4999), 500)\n\n"
         "    def test_above(self):\n        self.assertEqual(shipping_fee(6000), 0)\n")
BOUNDARY = ("import unittest\nfrom shop.shipping import shipping_fee\n\n\nclass Boundary(unittest.TestCase):\n"
            "    def test_exact(self):\n        self.assertEqual(shipping_fee(5000), 0)\n")
PROJECT = {"shop/__init__.py": "", "shop/shipping.py": SOURCE, "tests/__init__.py": "", "tests/test_shipping.py": TESTS,
           "README.md": "Shop\n", "AGENTS.md": "Use four spaces.\n", "ci/build.yml": "steps: []\n"}
TASK = {"id": "T001", "title": "Free shipping at the threshold", "kind": "fix", "order": "10", "rev": "1", "state": "ready",
        "areas": "shop/", "criteria": "Orders at exactly the threshold ship free", "risk": "normal"}
RESULT = {"summary": "inclusive comparison", "regression_tests": ["tests/test_boundary.py"], "blocked": ""}


def git(repo, *args):
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


def write(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8", newline="\n")


class Case(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.template = Path(tempfile.mkdtemp(prefix="kaz-template-"))
        cls.addClassCleanup(shutil.rmtree, cls.template, onexc=kaz._force_remove)
        for name, body in PROJECT.items():
            write(cls.template / name, body)
        git(cls.template, "init", "-q", "-b", "main")
        git(cls.template, "add", "-A")
        git(cls.template, "-c", "user.name=T", "-c", "user.email=t@example.invalid", "commit", "-qm", "start")

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="kaz-test-"))
        self.addCleanup(shutil.rmtree, self.root, onexc=kaz._force_remove)
        self.project, self.home = self.root / "project", self.root / "home"
        shutil.copytree(self.template, self.project)
        self.base = git(self.project, "rev-parse", "HEAD")
        self.home.mkdir()
        self.settings_path = self.home / "settings.json"
        self.write_settings()
        self.write_tasks({})

    # ------------------------------------------------------------ the owner's side

    def write_settings(self, **changes):
        data = {
            "project": str(self.project), "home": str(self.home),
            "roles": {"build": {"instanceId": "maker", "model": "m-build", "options": [{"id": "effort", "value": "low"}]},
                      "check": {"instanceId": "judge", "model": "m-check"}},
            "checks": [{"name": "tests", "argv": ["{python}", "-m", "unittest", "discover", "-s", "tests", "-t", "."], "timeout": 120}],
            "regression": {"argv": ["{python}", "-m", "unittest", "{tests}"], "timeout": 120},
            "test_paths": ["tests/"], "protected": ["ci/"], "never_publish": ["topsecretname"],
        }
        self.settings_path.write_text(json.dumps(data | changes), encoding="utf-8")

    def write_tasks(self, *changes):
        path = self.home / "tasks.csv"
        path.unlink(missing_ok=True)
        tasks.write_new(path, [TASK | change for change in changes])

    # ------------------------------------------------------------ the Orchestrator's side

    def kaz(self, command, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(kaz.main([command, "--settings", str(self.settings_path), *map(str, args)]), 0)
        return json.loads(out.getvalue())

    def prepare(self, *args):
        answer = self.kaz("prepare", "--task", "T001", *args)
        self.run_id = answer.get("run")
        if "worker" in answer:
            self.build = Path(answer["worker"]["folder"])
        return answer

    def gate(self):
        return self.kaz("gate", "--run", self.run_id)

    def verdict(self):
        return self.kaz("verdict", "--run", self.run_id)

    def decide(self, *args, reason="Because I say so"):
        return self.kaz("decide", "--run", self.run_id, *args, "--reason", reason)

    def events(self, *kinds):
        with record.Record(self.home / "record.db") as book:
            return book.events(kinds=kinds)

    def state(self):
        with record.Record(self.home / "record.db") as book:
            return book.run(self.run_id)

    # ------------------------------------------------------------ the workers' side

    def edit(self, name, body):
        write(self.build / name, body)

    def result(self, folder, value):
        write(Path(folder) / ".kaz/result.json", value if isinstance(value, str) else json.dumps(value))

    def built(self, **changes):
        self.result(self.build, RESULT | changes)

    def fix(self):
        self.edit("shop/shipping.py", FIXED)
        self.edit("tests/test_boundary.py", BOUNDARY)
        self.built()

    def review(self, answer, verdict="PASS", findings=(), commit=None):
        folder = Path(answer["worker"]["folder"])
        self.result(folder, {"commit": commit or git(folder, "rev-parse", "HEAD"), "verdict": verdict, "findings": list(findings)})

    def to_review(self):
        self.prepare()
        self.fix()
        answer = self.gate()
        self.assertEqual(answer["stage"], "check", answer)
        return answer

    def brief(self, answer):
        return (Path(answer["worker"]["folder"]) / ".kaz/brief.md").read_text(encoding="utf-8")

    def assert_repair(self, answer, text):
        self.assertEqual(answer["stage"], "build", answer)
        self.assertIn(text, " ".join(answer["findings"]))
        self.assertIn(text, self.brief(answer))
        self.assertFalse(git(self.project, "for-each-ref", "refs/kazt3"))

    def assert_parked(self, answer, text):
        self.assertEqual((answer["stage"], answer["who_next"]), ("parked", "owner"), answer)
        self.assertIn(text, answer["outcome"])

    def assert_nothing_recorded(self, answer, before):
        """A repeated decision says so, and where the run stands has not changed."""
        self.assertIs(answer["recorded"], False)
        self.assertRegex(answer["outcome"], "Nothing to decide|already decided")
        self.assertEqual({k: v for k, v in answer.items() if k not in ("recorded", "outcome")},
                         {k: v for k, v in before.items() if k != "outcome"})

    def assert_hold(self, answer, text):
        self.assertEqual(answer["stage"], "hold", answer)
        self.assertIn(text, answer["outcome"])


class NormalPath(Case):
    def test_a_fix_reaches_a_verified_candidate(self):
        answer = self.prepare()
        self.assertEqual((answer["task"], answer["title"], answer["stage"], answer["who_next"]),
                         ("T001", TASK["title"], "build", "build"))
        worker = answer["worker"]
        self.assertEqual((worker["role"], worker["providerInstanceId"], worker["model"], worker["options"]),
                         ("build", "maker", "m-build", [{"id": "effort", "value": "low"}]))
        self.assertEqual(self.build, self.home.resolve() / "work" / f"T001-r1-{self.run_id}" / "build")
        self.assertIn(str(self.build), worker["worker_message"])
        self.assertNotIn("brief", worker)
        self.assertFalse(git(self.build, "remote"))
        self.assertFalse(git(self.build, "status", "--porcelain"))
        brief = self.brief(answer)
        self.assertIn(str(self.build), brief[:300])
        self.assertIn("AGENTS.md", brief)
        self.assertNotIn("CLAUDE.md", brief)  # the project has none
        self.assertIn("blocked", brief)

        self.fix()
        answer = self.gate()
        self.assertEqual((answer["stage"], answer["worker"]["providerInstanceId"]), ("check", "judge"))
        review = Path(answer["worker"]["folder"])
        candidate = git(review, "rev-parse", "HEAD")
        brief = self.brief(answer)
        for text in (str(review), "AGENTS.md", candidate, "fails on the base and passes on the candidate"):
            self.assertIn(text, brief)
        self.assertNotIn("inclusive comparison", brief)  # the reviewer never sees the builder's claim
        self.assertNotIn("inclusive comparison", json.dumps(answer))

        self.review(answer)
        answer = self.verdict()
        self.assertEqual((answer["stage"], answer["candidate"]), ("verified", candidate))
        self.assertEqual(git(self.project, "rev-parse", "refs/kazt3/T001-r1"), candidate)
        self.assertEqual(git(self.project, "show", "-s", "--format=%P %an", candidate), self.base + " KazT3")
        self.assertEqual(git(self.project, "diff", "--name-only", self.base, candidate).splitlines(),
                         ["shop/shipping.py", "tests/test_boundary.py"])
        # The owner's checkout was never touched.
        self.assertEqual(git(self.project, "rev-parse", "HEAD"), self.base)
        self.assertFalse(git(self.project, "status", "--porcelain"))

        kinds = [e["kind"] for e in self.events()]
        self.assertEqual(kinds, ["start", "sent", "received", "gate", "sent", "received", "verdict", "verified"])
        sent = self.events("sent")
        self.assertEqual(sent[1]["data"]["brief"], brief)
        self.assertEqual(self.events("received")[0]["data"]["result"], RESULT)

    def test_real_process_prints_utf8_json(self):
        self.write_tasks({"title": "شحن مجاني — at the threshold"})
        done = subprocess.run([sys.executable, "-I", "-B", kaz.__file__, "prepare", "--settings", str(self.settings_path),
                               "--task", "T001"], capture_output=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout.decode("utf-8"))["title"], "شحن مجاني — at the threshold")

    def test_what_a_worker_does_to_its_git_folder_does_not_matter(self):
        self.prepare()
        self.fix()
        marker = self.root / "hook-ran"
        git(self.build, "add", "-A")
        git(self.build, "-c", "user.name=W", "-c", "user.email=w@example.invalid", "commit", "-qm", "worker")
        # Set after the worker's own commit, so only the gate could trigger it.
        write(self.build / ".git/hooks/pre-commit", f"#!/bin/sh\ntouch '{marker.as_posix()}'\n")
        git(self.build, "config", "core.fsmonitor", f"touch '{marker.as_posix()}'")
        self.assertEqual(self.gate()["stage"], "check")
        self.assertFalse(marker.exists())

    def test_reviewer_fix_returns_to_build_then_a_new_candidate(self):
        answer = self.to_review()
        first = self.state()["candidate"]
        self.review(answer, "FIX", ["Name the constant in the test"])
        answer = self.verdict()
        self.assertEqual((answer["stage"], answer["findings"]), ("build", ["1. Name the constant in the test"]))
        self.assertIn("Name the constant", self.brief(answer))
        self.assertFalse((self.build / ".kaz/result.json").exists())
        self.edit("tests/test_boundary.py", BOUNDARY.replace("5000", "5_000"))
        self.built()
        answer = self.gate()
        self.assertEqual(answer["stage"], "check")
        self.assertTrue(answer["worker"]["folder"].endswith("review-2"))
        self.assertNotEqual(self.state()["candidate"], first)
        # A verdict about the earlier candidate is worth nothing now.
        self.review(answer, commit=first)
        answer = self.verdict()
        self.assertEqual(answer["stage"], "check")
        self.assertIn("different commit", answer["outcome"])


class GateRefusals(Case):
    def test_no_change(self):
        self.prepare()
        self.built()
        self.assert_repair(self.gate(), "No change")

    def test_outside_allowed_area(self):
        self.prepare()
        self.fix()
        self.edit("README.md", "Shop, edited\n")
        self.assert_repair(self.gate(), "Outside the allowed areas")

    def test_protected_path_and_private_word(self):
        self.write_tasks({"areas": "shop/ ci/"})
        self.prepare()
        self.fix()
        self.edit("ci/build.yml", "steps: [skip-tests]\n")
        self.edit("shop/shipping.py", "# see TopSecretName notes\n" + FIXED)
        answer = self.gate()
        self.assert_repair(answer, "Protected paths")
        self.assert_repair(answer, "must never be published")

    def test_a_folder_with_brackets_is_a_folder(self):
        self.write_tasks({"areas": "app/[id]/ shop/"})
        self.prepare()
        self.fix()
        self.edit("app/[id]/page.js", "show()\n")
        self.assertEqual(self.gate()["stage"], "check")
        for path, pattern, expected in (("app/[id]/page.js", "app/[id]/*.js", True), ("app/i/page.js", "app/[id]/*.js", False),
                                        ("app/i/page.js", "app/[id]/", False), ("a/b/c.py", "**/*.py", True), ("ab.py", "a?.py", True)):
            self.assertIs(kaz.matches(path, [pattern]), expected, (path, pattern))
        # Only what is really in that folder is allowed.
        self.write_tasks({"areas": "app/[id]/ shop/", "rev": "2"})
        self.prepare()
        self.fix()
        self.edit("app/i/page.js", "show()\n")
        self.assertIn("Outside the allowed areas", " ".join(self.gate()["findings"]))

    def test_deleted_test(self):
        self.prepare()
        self.fix()
        (self.build / "tests/test_shipping.py").unlink()
        self.assert_repair(self.gate(), "Existing tests were deleted")

    def test_fix_without_regression_test(self):
        self.prepare()
        self.edit("shop/shipping.py", FIXED)
        self.built(regression_tests=[])
        self.assert_repair(self.gate(), "needs a regression test")

    def test_regression_test_that_passes_on_the_original(self):
        self.prepare()
        self.fix()
        self.edit("tests/test_boundary.py", BOUNDARY.replace("shipping_fee(5000), 0", "shipping_fee(9000), 0"))
        self.assert_repair(self.gate(), "passes without your change")

    def test_wrong_fix_fails_its_own_regression_test(self):
        self.prepare()
        self.fix()
        self.edit("shop/shipping.py", SOURCE.replace("FEE = 500", "FEE = 501"))
        self.assert_repair(self.gate(), "does not pass on your change")

    def test_change_that_breaks_an_existing_test(self):
        self.prepare()
        self.fix()
        self.edit("shop/shipping.py", SOURCE.replace("subtotal > FREE_FROM else FEE", "subtotal >= FREE_FROM else 0"))
        self.assert_repair(self.gate(), 'Check "tests" failed')

    def test_ignored_file_needed_by_the_code_is_caught_on_a_clean_copy(self):
        self.write_tasks({"areas": "shop/ .gitignore"})
        self.prepare()
        self.fix()
        self.edit(".gitignore", "local_only.py\n")
        self.edit("shop/local_only.py", "VALUE = 1\n")
        self.edit("shop/shipping.py", "from shop.local_only import VALUE\n" + FIXED)
        self.assert_repair(self.gate(), "does not pass on your change")

    def test_only_runnable_regression_files_reach_the_command(self):
        self.write_settings(regression={"argv": ["{python}", "-m", "unittest", "{tests}"], "match": ["*.py"]})
        self.prepare()
        self.fix()
        self.edit("tests/extra_case.js", "// run by another tool\n")
        self.built(regression_tests=["tests/extra_case.js", "tests/test_boundary.py"])
        self.assertEqual(self.gate()["stage"], "check")

    def test_repeated_attempt_and_repair_limit(self):
        self.prepare()
        self.edit("README.md", "Shop, edited\n")
        for expected in ("Outside the allowed areas", "identical to an attempt", "identical to an attempt"):
            self.built()
            self.assert_repair(self.gate(), expected)
        self.built()
        answer = self.gate()
        self.assert_parked(answer, "All 3 repairs were used")
        self.assertIn("identical", answer["findings"][0])
        self.assertEqual(self.gate(), answer)
        self.assertEqual(len(self.events("repair")), 3)

    def test_size_limit_asks_the_owner_and_then_checks_the_same_work(self):
        self.write_settings(max_changed_lines=2)
        self.prepare()
        self.fix()
        self.assert_parked(self.gate(), "above the limit")
        self.write_settings(max_changed_lines=50)
        answer = self.decide("--continue", reason="I raised the limit")
        self.assertNotIn("worker", answer)
        answer = self.gate()
        self.assertEqual(answer["stage"], "check")
        self.assertIn("the settings file changed", answer["warning"])

    def test_start_limit(self):
        self.write_settings(limits={"starts": 1})
        self.prepare()
        self.fix()
        self.assert_parked(self.gate(), "limit of 1 worker starts")
        answer = self.decide("--continue", reason="Go on")  # with the candidate that already passed
        self.assertEqual(answer["stage"], "check")
        self.assertTrue((Path(answer["worker"]["folder"]) / "shop/shipping.py").exists())

    def test_builder_can_say_it_is_blocked(self):
        self.prepare()
        self.built(blocked="This case is already handled in the code.")
        self.assert_parked(self.gate(), "already handled")
        answer = self.decide("--continue", reason="It is not: 5000 still pays")
        self.assertEqual(answer["stage"], "build")
        self.assertIn("5000 still pays", self.brief(answer))

    def test_a_provider_that_built_never_reviews(self):
        self.prepare()
        self.fix()
        self.write_settings(roles={"build": {"instanceId": "judge", "model": "a"}, "check": {"instanceId": "maker", "model": "b"}})
        self.assert_hold(self.gate(), "cannot review it")
        self.write_settings()
        self.assertEqual(self.gate()["stage"], "check")


class ExchangeFolder(Case):
    """`.kaz/` and everything in it is untrusted and never part of a candidate."""

    def candidate_paths(self):
        return git(self.project, "ls-tree", "-r", "--name-only", self.state()["candidate"]).splitlines()

    def test_content_never_reaches_a_candidate(self):
        for ignore in ("", ".kaz/\n", "!.kaz/\n!.kaz/**\n"):
            with self.subTest(ignore=ignore):
                self.write_tasks({"areas": "shop/ .kaz/ .gitignore", "rev": str(len(ignore) + 1)})
                self.prepare()
                self.fix()
                self.edit(".kaz/extra.py", "SMUGGLED = True\n")
                if ignore:
                    self.edit(".gitignore", ignore)
                answer = self.gate()
                self.assertEqual(answer["stage"], "check", answer)
                self.assertFalse([p for p in self.candidate_paths() if p.casefold().startswith(".kaz")])

    def test_a_change_of_only_that_folder_is_no_change(self):
        self.prepare()
        self.edit(".kaz/extra.py", "SMUGGLED = True\n")
        self.built()
        self.assert_repair(self.gate(), "No change")

    def test_a_project_that_has_such_a_folder_keeps_it_unchanged(self):
        write(self.project / ".kaz/own.txt", "theirs\n")
        write(self.project / ".kaz/result.json", json.dumps(RESULT))
        git(self.project, "add", "-A")
        git(self.project, "-c", "user.name=T", "-c", "user.email=t@example.invalid", "commit", "-qm", "own folder")
        self.prepare()
        self.assertIn("note", self.gate())  # the project's file is not BUILD's result
        self.fix()
        self.edit(".kaz/own.txt", "changed\n")
        self.assertEqual(self.gate()["stage"], "check")
        self.assertEqual(git(self.project, "show", self.state()["candidate"] + ":.kaz/own.txt"), "theirs")

    def test_malformed_build_results(self):
        self.prepare()
        self.edit("shop/shipping.py", FIXED)
        self.edit("tests/test_boundary.py", BOUNDARY)
        cases = (("All done.", "not valid JSON"), ("[]", "one JSON object"), ('{"summary": "x"}', "exactly the fields"),
                 (json.dumps(RESULT | {"regression_tests": "tests/a.py"}), "list of file paths"),
                 (json.dumps(RESULT | {"summary": 5}), "must be texts"),
                 ('{"summary": "a", "summary": "b", "regression_tests": [], "blocked": ""}', "appears twice"),
                 (json.dumps(RESULT | {"summary": "x" * 300_000}), "larger than"),
                 ('{"summary": "\\ud800", "regression_tests": [], "blocked": ""}', "UTF-8"),
                 ("[" * 100_000, "not valid JSON"))
        self.write_settings(limits={"starts": 50})
        for body, expected in cases:
            with self.subTest(expected=expected):
                self.result(self.build, body)
                answer = self.gate()
                self.assertEqual(answer["stage"], "build", answer)
                self.assertIn(expected, answer["outcome"])
                self.assertIn(expected, self.brief(answer))
                self.assertFalse((self.build / ".kaz/result.json").exists())
        (self.build / ".kaz/result.json").write_bytes(json.dumps(RESULT).encode("utf-16"))
        self.assertIn("UTF-8", self.gate()["outcome"])
        (self.build / ".kaz/result.json").mkdir()
        self.assertIn("could not be read", self.gate()["outcome"])
        self.assertEqual(self.events("repair"), [])  # the work was never judged
        self.assertEqual((self.build / "shop/shipping.py").read_text(), FIXED)
        self.result(self.build, "\ufeff" + json.dumps(RESULT))  # as Windows programs write it
        self.assertEqual(self.gate()["stage"], "check")

    def test_malformed_reviews_go_back_to_a_fresh_reviewer(self):
        answer = self.to_review()
        for changes, expected in (({"findings": ["but"]}, "PASS must have no findings"), ({"verdict": "OK"}, "PASS, FIX or HOLD"),
                                  ({"verdict": "FIX"}, "need at least one"), ({"commit": self.base}, "different commit"),
                                  ({"findings": [""], "verdict": "FIX"}, "list of at most")):
            with self.subTest(expected=expected):
                before = answer["worker"]["folder"]
                self.result(before, {"commit": self.state()["candidate"], "verdict": "PASS", "findings": []} | changes)
                answer = self.verdict()
                self.assertEqual(answer["stage"], "check", answer)
                self.assertIn(expected, answer["outcome"])
                self.assertIn(expected, self.brief(answer))
                self.assertNotEqual(answer["worker"]["folder"], before)

    def test_a_linked_folder_is_neither_read_nor_written_through(self):
        self.prepare()
        self.fix()
        elsewhere = self.root / "elsewhere"
        shutil.move(self.build / ".kaz", elsewhere)
        if os.name == "nt":
            subprocess.run(["cmd", "/c", "mklink", "/J", str(self.build / ".kaz"), str(elsewhere)], check=True, capture_output=True)
        else:
            (self.build / ".kaz").symlink_to(elsewhere)
        (elsewhere / "brief.md").write_text("mine")
        answer = self.gate()
        self.assertIn("not a link", answer["outcome"])
        self.assertEqual((elsewhere / "brief.md").read_text(), "mine")
        self.fix()
        self.assertEqual(self.gate()["stage"], "check")


class RepeatAndTakeOver(Case):
    def test_repeated_commands_change_nothing(self):
        first = self.prepare()
        again = self.prepare()
        self.assertIn("already existed", again.pop("note"))
        self.assertEqual(again, first)
        self.fix()
        ready = self.gate()
        self.assertEqual(self.gate(), ready)
        self.assertEqual(self.prepare()["worker"], ready["worker"])
        self.review(ready)
        verified = self.verdict()
        count = len(self.events())
        self.assertEqual(self.verdict(), verified)
        self.assertEqual(self.gate(), verified)
        self.assertEqual(self.prepare()["stage"], "verified")
        self.assertEqual(len(self.events()), count)
        self.assertEqual(len(list((self.home / "work").glob("T001-*"))), 1)

    def test_repeating_after_a_refusal_gives_the_same_answer(self):
        self.prepare()
        self.fix()
        self.edit("README.md", "Shop, edited\n")
        refused = self.gate()
        again = self.gate()
        self.assertIn("has not written", again.pop("note"))
        self.assertEqual(again, refused)
        self.assertEqual(self.state()["repairs"], 1)

    def test_a_worker_that_never_answers_ends_with_the_owner(self):
        self.write_settings(limits={"starts": 3})
        self.prepare()
        self.edit("shop/shipping.py", FIXED)
        for _ in range(2):
            self.assertIn("start it again", self.gate()["note"])
        self.assert_parked(self.gate(), "left no result file")
        self.assertEqual((self.build / "shop/shipping.py").read_text(), FIXED)

    def test_the_same_work_gives_the_same_commit(self):
        self.to_review()
        candidate = self.state()["candidate"]
        self.decide("--drop")
        self.prepare("--force")
        self.fix()
        self.gate()
        self.assertEqual(self.state()["candidate"], candidate)

    def test_a_fresh_session_finishes_the_run_from_the_record(self):
        self.prepare()
        self.fix()
        self.gate()
        del self.build, self.run_id
        known = self.kaz("status")["working"][0]
        self.assertEqual((known["task"], known["stage"]), ("T001", "check"))
        answer = self.kaz("status", "--task", known["task"])
        self.assertIn("kaz verdict", answer["next"])
        story = self.kaz("history", "--task", "T001", "--full")["events"]
        self.assertIn("You are BUILD", story[1]["data"]["brief"])
        self.assertNotIn("data", self.kaz("history", "--task", "T001")["events"][0])
        self.review(answer)
        self.assertEqual(self.kaz("verdict", "--run", known["run"])["stage"], "verified")

    def test_an_interruption_between_record_and_files_is_repaired(self):
        self.prepare()
        self.fix()
        self.edit("README.md", "Shop, edited\n")
        original, kaz.open_desk = kaz.open_desk, lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt())
        try:
            with self.assertRaises(KeyboardInterrupt):
                self.gate()
        finally:
            kaz.open_desk = original
        self.assertIn("interrupted", self.kaz("status", "--task", "T001")["next"])
        answer = self.gate()  # must not judge the old result a second time
        self.assertEqual(self.state()["repairs"], 1)
        self.assertIn("Outside the allowed areas", self.brief(answer))

    def test_an_interrupted_prepare_is_completed(self):
        original, kaz.private_copy = kaz.private_copy, lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt())
        try:
            with self.assertRaises(KeyboardInterrupt):
                self.prepare()
        finally:
            kaz.private_copy = original
        self.prepare()
        self.fix()
        self.assertEqual(self.gate()["stage"], "check")
        self.assertEqual(len(self.events("start")), 1)

    def test_leftovers_of_a_killed_gate_do_not_matter(self):
        self.prepare()
        self.fix()
        left = self.build.parent / "gate-dead01"
        write(left / "candidate/shop/shipping.py", "broken")
        write(left / "base/tests/test_boundary.py", "broken")
        for name in ("index", "index.lock", "base-index.lock"):
            write(left / name, "broken")
        held = (left / "index").open("rb")  # as a surviving child process would
        try:
            self.assertEqual(self.gate()["stage"], "check")
        finally:
            held.close()
        self.assertEqual([p.name for p in self.build.parent.glob("gate-*") if p.name != left.name], [])

    def test_a_second_command_on_a_busy_task_waits(self):
        self.prepare()
        with kaz.lock(kaz.load_settings(self.settings_path), "T001"):
            self.assertEqual(self.gate()["stage"], "busy")
        self.assertEqual(self.gate()["stage"], "build")

    def test_an_earlier_run_can_be_continued_in_a_new_one(self):
        self.prepare()
        self.fix()
        old, old_build = self.run_id, self.build
        answer = self.prepare("--reuse", old)
        self.assertIn(old, answer["note"])
        self.assertNotEqual(self.build, old_build)
        self.assertFalse((self.build / ".kaz/result.json").exists())
        self.assertEqual(self.prepare("--reuse", old)["run"], self.run_id)  # repeated
        self.built()
        self.assertEqual(self.gate()["stage"], "check")
        self.assertEqual([e["run"] for e in self.events("superseded")], [old])

    def test_worker_reference_is_kept_and_restarts_are_counted(self):
        self.prepare()
        self.assert_hold(self.kaz("sent", "--run", self.run_id, "--role", "check", "--ref", "x"), "not waiting for CHECK")
        for _ in range(2):
            self.assertEqual(self.kaz("sent", "--run", self.run_id, "--role", "build", "--ref", "task-1")["worker_ref"], "task-1")
        self.assertEqual(self.kaz("status")["working"][0]["worker_ref"], "task-1")
        self.assertEqual(self.kaz("status", "--task", "T001")["worker"]["ref"], "task-1")
        self.assertEqual(self.kaz("report")["worker_starts"]["total"], 1)
        self.kaz("sent", "--run", self.run_id, "--role", "build", "--ref", "task-2")
        self.assertEqual(self.kaz("report")["worker_starts"]["by_provider"], {"maker": 2})
        self.assertIn("BUILD restarted: task-2", json.dumps(self.kaz("history", "--task", "T001")))


class Decisions(Case):
    def test_allowed_area_makes_the_refused_work_acceptable(self):
        self.prepare()
        self.fix()
        self.edit("docs/shipping.md", "Free from 5000\n")
        self.assert_repair(self.gate(), "Outside the allowed areas")
        answer = self.decide("--allow-area", "docs/", reason="The guide may change too")
        self.assertIn("start no worker", answer["next"])
        self.assert_nothing_recorded(self.decide("--allow-area", "docs/"), answer)
        answer = self.gate()
        self.assertEqual(answer["stage"], "check", answer)
        self.assertIn("The guide may change too", self.brief(answer))
        self.assertIn("docs/", self.brief(answer))
        self.assertEqual(len(self.events("decision")), 1)
        self.assertEqual(tasks.load(self.home / "tasks.csv")["T001"]["areas"], "shop/")

    def test_allowed_area_for_a_worker_that_has_not_finished(self):
        self.prepare()
        self.edit("shop/shipping.py", FIXED)
        answer = self.decide("--allow-area", "docs/")
        self.assertEqual(answer["stage"], "build")
        self.assertIn("docs/", self.brief(answer))
        self.assertEqual((self.build / "shop/shipping.py").read_text(), FIXED)
        self.assertEqual(self.kaz("report")["worker_starts"]["total"], 1)

    def test_an_allowed_area_cannot_leave_the_project_or_lift_protection(self):
        self.prepare()
        for area in ("../other", "C:/other", "/etc", ".git/hooks", "a b"):
            self.assert_hold(self.decide("--allow-area", area), "not a folder or file inside the project")
        self.decide("--allow-area", "ci/")
        self.fix()
        self.edit("ci/build.yml", "steps: [skip-tests]\n")
        self.assert_repair(self.gate(), "Protected paths")

    def test_reviewer_hold_and_accepted_findings(self):
        self.review(self.to_review(), "HOLD", ["Is 5000 inclusive by policy?", "The constant has no unit"])
        answer = self.verdict()
        self.assert_parked(answer, "needs the owner's decision")
        self.assertEqual(answer["findings"], ["1. Is 5000 inclusive by policy?", "2. The constant has no unit"])
        self.assertEqual(self.verdict(), answer)
        self.assert_hold(self.decide("--accept-finding", 3), "no finding 3")
        answer = self.decide("--accept-finding", 1, reason="Yes, inclusive")
        self.assertEqual((answer["stage"], answer["findings"]), ("build", ["2. The constant has no unit"]))
        self.assertIn("Yes, inclusive", self.brief(answer))
        answer = self.decide("--accept-finding", 2, reason="Fine")
        self.assertEqual((answer["stage"], answer["candidate"]), ("verified", self.state()["candidate"]))
        self.assertIn("owner accepted", answer["outcome"])
        self.assert_nothing_recorded(self.decide("--accept-finding", 2), answer)

    def test_a_gate_finding_cannot_be_accepted(self):
        self.prepare()
        self.built()
        self.gate()
        self.assert_hold(self.decide("--accept-finding", 1), "Only an open finding of the reviewer")

    def test_new_criteria_reach_the_workers_without_editing_the_list(self):
        self.prepare()
        new = "Orders of 5000 or more ship free"
        answer = self.decide("--criteria", new)
        self.assertIn(new, self.brief(answer))
        self.fix()
        answer = self.gate()
        self.assertIn(new, self.brief(answer))
        self.review(answer, "HOLD", ["Unclear for guests"])
        self.assert_parked(self.verdict(), "needs the owner's decision")
        # The candidate may already meet the clearer text, so it is reviewed again, not rebuilt.
        answer = self.decide("--criteria", new + ", guests included")
        self.assertEqual(answer["stage"], "check")
        self.assertIn("guests included", self.brief(answer))
        self.assertEqual(self.events("decision")[1]["data"]["criteria_before"], new)
        self.review(answer)
        self.assertEqual(self.verdict()["stage"], "verified")

    def test_drop(self):
        self.prepare()
        answer = self.decide("--drop", reason="Not worth it")
        self.assertEqual(answer["stage"], "dropped")
        self.assert_nothing_recorded(self.decide("--drop"), answer)
        self.assertEqual(self.gate(), answer)
        self.assertEqual(self.kaz("next")["start"], [])  # it does not come back on its own
        self.assertIn("dropped", self.prepare()["outcome"])
        self.assertEqual(self.prepare("--force")["stage"], "build")

    def test_a_moved_candidate_reference_is_refused(self):
        self.review(self.to_review())
        git(self.project, "update-ref", "refs/kazt3/T001-r1", self.base)
        self.assert_hold(self.verdict(), "was moved")


class PauseAndStop(Case):
    def test_pause_lets_running_work_finish_and_starts_nothing(self):
        self.write_tasks({}, {"id": "T002", "areas": "docs/"})
        self.prepare()
        self.fix()
        for _ in range(2):
            self.assertEqual(self.kaz("pause")["mode"], "paused")
        self.assertEqual(len(self.events("paused")), 1)
        self.assertEqual(self.kaz("next")["start"], [])
        refused = self.kaz("prepare", "--task", "T002", "--force")
        self.assertEqual((refused["stage"], refused["who_next"]), ("not_started", "owner"))
        answer = self.gate()
        self.assertEqual(answer["stage"], "check")
        self.review(answer)
        self.assertEqual(self.verdict()["stage"], "verified")
        self.kaz("continue")
        self.assertEqual(self.kaz("prepare", "--task", "T002")["stage"], "build")

    def test_stop_freezes_running_work_until_continue(self):
        self.prepare()
        self.kaz("sent", "--run", self.run_id, "--role", "build", "--ref", "task-7")
        self.fix()
        self.kaz("pause")
        answer = self.kaz("pause", "--stop")
        self.assertEqual([(r["run"], r["worker_ref"]) for r in answer["cancel"]], [(self.run_id, "task-7")])
        self.assertTrue(self.gate()["stopped_by_owner"])
        self.assertTrue(self.kaz("status")["working"][0]["stopped_by_owner"])
        self.assertEqual(self.kaz("pause")["mode"], "stopped")  # a pause does not weaken a stop
        self.assertEqual(self.state()["stage"], "build")
        for _ in range(2):
            self.assertEqual(self.kaz("continue")["running"][0]["run"], self.run_id)
        self.assertEqual(len(self.events("continued")), 1)
        self.assertEqual(self.gate()["stage"], "check")


class TaskList(Case):
    def test_next_and_list(self):
        self.write_tasks({}, {"id": "T002", "order": "20"}, {"id": "T003", "order": "30", "areas": "docs/"},
                         {"id": "T004", "order": "40", "areas": "web/", "depends": "T001"})
        answer = self.kaz("next")
        self.assertEqual([row["task"] for row in answer["start"]], ["T001", "T003"])
        self.assertEqual([row["task"] for row in answer["not_now"]], ["T002", "T004"])
        self.assertIn("same files as T001", answer["not_now"][0]["why"])
        self.assertIn("Can start now (2)", self.kaz("list")["text"])
        self.prepare()
        self.assertEqual([row["task"] for row in self.kaz("next")["start"]], ["T003"])
        # An area the owner granted counts too.
        self.decide("--allow-area", "docs/")
        self.assertEqual(self.kaz("next")["start"], [])

    def test_a_parked_task_only_blocks_others_when_it_has_changes(self):
        self.write_tasks({}, {"id": "T002", "order": "20"})
        self.prepare()
        self.built(blocked="Which currency?")
        self.gate()
        answer = self.kaz("next")
        self.assertEqual([row["task"] for row in answer["start"]], ["T002"])
        self.assertIn("Which currency?", answer["not_now"][0]["why"])
        self.decide("--continue")
        self.edit("shop/shipping.py", FIXED)
        self.built(blocked="Still open")
        self.gate()
        self.assertEqual(self.kaz("next")["start"], [])

    def test_prepare_refuses_what_next_does_not_offer(self):
        cases = (({"state": "decision"}, "Needs your decision"), ({"state": "postponed", "until": "2999-01-01"}, "Postponed until"),
                 ({"criteria": ""}, "no acceptance criteria"), ({"areas": ""}, "no areas"))
        for change, reason in cases:
            with self.subTest(reason=reason):
                self.write_tasks(change)
                answer = self.prepare()
                self.assertEqual(answer["stage"], "not_started")
                self.assertIn(reason, answer["outcome"])
        self.assert_hold(self.prepare("--force"), "needs the areas")
        self.assert_hold(self.kaz("prepare", "--task", "T999"), "not in the list")
        self.assertFalse(list((self.home / "work").glob("T001-*")))

    def test_force_is_recorded_and_the_run_can_finish(self):
        self.write_tasks({"state": "decision"})
        self.prepare("--force")
        self.assertIn("Needs your decision", self.events("decision")[0]["summary"])
        self.fix()
        self.assertEqual(self.gate()["stage"], "check")

    def test_a_postponed_task_returns_on_its_date(self):
        self.write_tasks({"state": "postponed", "until": "2020-01-01"})
        self.prepare()
        self.fix()
        self.assertEqual(self.gate()["stage"], "check")

    def test_edits_change_the_list_and_are_recorded(self):
        self.write_tasks({}, {"id": "T002", "order": "20", "depends": "T001"}, {"id": "T003", "order": "30"})
        self.assertEqual(self.kaz("postpone", "T001", "--until", "2999-01-01")["changed"], ["T001"])
        self.assertEqual(self.kaz("postpone", "T001", "--until", "2999-01-01")["changed"], [])
        self.kaz("resume", "T001")
        self.assertIn("T003", self.kaz("move", "T003", "--before", "T001")["changed"])
        self.assertEqual(self.kaz("next")["start"][0]["task"], "T003")
        self.assertEqual(self.kaz("skip", "T001", "--cascade")["changed"], ["T001", "T002"])
        self.kaz("done", "T003")
        self.assertEqual({k: t["state"] for k, t in tasks.load(self.home / "tasks.csv").items()},
                         {"T001": "postponed", "T002": "postponed", "T003": "done"})
        self.assertEqual([e["summary"] for e in self.events("decision") if e["task"] == "T001"][:2],
                         ["Postponed until 2999-01-01", "Resumed"])
        self.assertTrue(all(e["actor"] == "owner" for e in self.events("decision")))
        self.assert_hold(self.kaz("postpone", "T999"), "no task T999")
        self.assert_hold(self.kaz("postpone", "T002", "--until", "soon"), "not a date")

    def test_postponing_a_running_task_stops_it_at_the_next_step(self):
        self.prepare()
        self.fix()
        answer = self.kaz("postpone", "T001")
        self.assertEqual([r["run"] for r in answer["cancel"]], [self.run_id])
        self.assertIn(self.run_id, answer["next"])
        self.assert_hold(self.gate(), "now postponed")
        self.kaz("resume", "T001")
        self.assertEqual(self.gate()["stage"], "check")

    def test_scope_changes_while_running(self):
        self.prepare()
        self.fix()
        self.write_tasks({"criteria": "Ship free and show a banner"})
        self.assert_hold(self.gate(), "changed in the list while it was running")
        self.write_tasks({"order": "99", "value": "High", "note": "soon"})
        self.assertEqual(self.gate()["stage"], "check")

    def test_a_new_revision_replaces_the_old_run(self):
        self.prepare()
        old = self.run_id
        self.write_tasks({"rev": "2", "criteria": "Ship free and show a banner"})
        self.assertEqual(self.kaz("next")["start"][0]["task"], "T001")
        self.assertIn(old, self.prepare()["note"])
        self.assertNotEqual(self.run_id, old)
        self.assertEqual(self.kaz("gate", "--run", old)["stage"], "superseded")

    def test_older_list_without_the_later_columns(self):
        path = self.home / "tasks.csv"
        path.write_text(",".join(tasks.REQUIRED_FIELDS) + "\n" + ",".join(TASK.get(f, "") for f in tasks.REQUIRED_FIELDS) + "\n")
        self.assertEqual(self.prepare()["stage"], "build")

    def test_a_broken_list_is_explained(self):
        (self.home / "tasks.csv").write_text("id,title\nT001,x\n")
        self.assert_hold(self.kaz("next"), "The first row must name these columns")


    def test_wishes_that_are_already_met(self):
        self.write_tasks({}, {"id": "T002", "state": "done"}, {"id": "T003", "state": "draft"}, {"id": "T004", "state": "decision"},
                         {"id": "T005", "kind": "new"})
        for command, said in ((("resume", "T001"), "already ready"), (("resume", "T002"), "already done"),
                              (("resume", "T003"), "a draft"), (("resume", "T004"), "waits for the owner's decision"),
                              (("postpone", "T002"), "will not run anyway"), (("skip", "T003"), "will not run anyway"),
                              (("done", "T002"), "already says so"), (("move", "T001", "--before", "T001"), "already where it is"),
                              (("move", "T001", "--before", "T002"), "does not matter")):
            with self.subTest(command=command):
                answer = self.kaz(*command)
                self.assertIn(said, answer["outcome"])
                self.assertIn("Nothing needed doing", answer["outcome"])
                self.assertEqual((answer["who_next"], answer["changed"], "stage" in answer), ("orchestrator", [], False))
        self.assertEqual(self.events("hold", "decision"), [])
        answer = self.kaz("move", "T005", "--before", "T001")  # a real refusal does not advise to try again
        self.assert_hold(answer, "always come before new features")
        self.assertIn("ask what they want", answer["next"])

    def test_a_started_task_that_was_set_aside_occupies_nothing(self):
        self.write_settings(parallel=1)
        self.write_tasks({}, {"id": "T002", "order": "20"})
        for command, word in (("postpone", "postponed"), ("done", "done")):
            with self.subTest(command=command):
                self.prepare("--force")
                self.kaz("sent", "--run", self.run_id, "--role", "build", "--ref", "task-3")
                self.assertEqual(self.kaz("next")["start"], [])
                answer = self.kaz(command, "T001")
                self.assertIn("task-3", answer["next"])
                self.assertEqual([row["task"] for row in self.kaz("next")["start"]], ["T002"])
                status = self.kaz("status")
                self.assertEqual((status["working"], status["counts"]), ([], {"held": 1}))
                self.assertEqual((status["held"][0]["stage"], status["held"][0]["worker_ref"]), ("held", "task-3"))
                self.assertIn(f"now {word}", status["held"][0]["outcome"])
                self.assertEqual(self.kaz("status", "--task", "T001")["stage"], "held")
                self.kaz("resume", "T001")
        self.assertEqual(self.kaz("status")["held"][0]["task"], "T001")  # done is not lifted by resume

    def test_a_postponed_parked_task_does_not_wait_for_the_owner(self):
        self.prepare()
        self.built(blocked="Which currency?")
        self.gate()
        self.assertEqual(len(self.kaz("status")["waiting_for_owner"]), 1)
        self.kaz("postpone", "T001")
        status = self.kaz("status")
        self.assertEqual((status["waiting_for_owner"], status["postponed_with_work"]), ([], ["T001"]))
        self.assertEqual(self.kaz("report")["waiting_for_owner"], [])
        (self.home / "tasks.csv").write_text("broken")  # a broken list hides nothing
        self.assertEqual(len(self.kaz("status")["waiting_for_owner"]), 1)


class Workers(Case):
    """Workers that end badly, take too long, or work on instructions that no longer hold."""

    def sent(self, ref, role="build"):
        return self.kaz("sent", "--run", self.run_id, "--role", role, "--ref", ref)

    def failed(self, reason, *args, role="build"):
        return self.kaz("failed", "--run", self.run_id, "--role", role, "--reason", reason, *args)

    def test_a_crashed_worker_starts_again_until_the_limit(self):
        self.write_settings(limits={"starts": 2})
        self.prepare()
        self.edit("shop/shipping.py", FIXED)
        self.sent("task-1")
        answer = self.failed("it crashed")
        self.assertEqual((answer["stage"], answer["worker"]["role"], answer["worker"]["ref"]), ("build", "build", ""))
        self.assertEqual((self.build / "shop/shipping.py").read_text(), FIXED)
        self.assertEqual(self.events("failed")[0]["data"]["ref"], "task-1")
        self.assert_parked(self.failed("it crashed again"), "limit of 2 worker starts")
        self.assertIn("it crashed again", self.kaz("status", "--task", "T001")["outcome"])
        self.assertEqual(self.kaz("report")["worker_starts"]["total"], 2)
        self.assert_hold(self.failed("late"), "not waiting for BUILD")

    def test_a_provider_limit_parks_and_names_the_provider(self):
        for reason, args in (("You've hit your usage limit, resets at 5pm", ()), ("no answer since noon", ("--provider-limit",))):
            with self.subTest(reason=reason):
                self.prepare()
                answer = self.failed(reason, *args)
                self.assert_parked(answer, reason)
                self.assertEqual(answer["provider_limit"], "maker")
                self.assertIn("other providers continues", answer["next"])
                self.assertEqual(self.kaz("next")["provider_limits"], ["maker"])
                self.assertEqual(self.kaz("status")["waiting_for_owner"][0]["provider_limit"], "maker")
                self.assertEqual(self.decide("--continue", reason="It works again")["stage"], "build")
                self.assertNotIn("provider_limits", self.kaz("next"))

    def test_a_failed_reviewer_is_replaced_by_a_fresh_one(self):
        first = self.to_review()
        answer = self.failed("window closed", role="check")
        self.assertEqual(answer["stage"], "check")
        self.assertNotEqual(answer["worker"]["folder"], first["worker"]["folder"])
        self.review(answer)
        self.assert_hold(self.failed("closed", role="check"), "left a result")  # what it left can be judged
        self.assertEqual(self.verdict()["stage"], "verified")

    def test_a_decision_names_the_worker_it_made_pointless(self):
        def to_repair():
            self.review(self.to_review(), "FIX", ["Name the constant"])
            self.verdict()
            self.sent("task-9")
        to_repair()
        self.assertNotIn("cancel_worker", self.kaz("status", "--task", "T001"))
        answer = self.decide("--accept-finding", 1, reason="Fine")
        self.assertEqual((answer["stage"], answer["worker_ref"]), ("verified", "task-9"))
        self.assertTrue(answer["next"].startswith("Cancel this worker first"), answer["next"])
        self.write_tasks({"rev": "2"})
        self.prepare()
        self.fix()
        self.edit("docs/x.md", "x\n")
        self.gate()
        self.sent("task-10")
        answer = self.decide("--allow-area", "docs/")
        self.assertEqual((answer["worker_ref"], answer["cancel_worker"]["role"]), ("task-10", "build"))
        self.assertIn("task-10", answer["next"])
        self.assertEqual(self.kaz("status", "--task", "T001")["worker_ref"], "task-10")  # also for the next session
        self.assertNotIn("cancel_worker", self.gate())
        self.sent("task-11", role="check")
        answer = self.decide("--criteria", "Something clearer")  # the reviewer judges by the old text
        self.assertEqual((answer["stage"], answer["worker_ref"]), ("check", "task-11"))
        self.assertNotIn("cancel_worker", self.sent("task-12", role="check"))
        self.assertEqual(self.decide("--drop")["worker_ref"], "task-12")

    def test_continue_without_a_question_is_said_to_change_nothing(self):
        self.prepare()
        answer = self.decide("--continue")
        self.assertIn("not waiting for the owner", answer["outcome"])
        self.assertIs(answer["recorded"], False)
        self.assertEqual(self.events("decision"), [])

    def test_overdue(self):
        self.prepare()
        self.sent("task-1")
        self.assertEqual(self.kaz("overdue")["overdue"], [])
        self.assertNotIn("overdue", self.kaz("status"))
        with record.Record(self.home / "record.db") as book:
            state = book.run(self.run_id)
            state["worker"]["sent_at"] = "2020-01-01T00:00:00+00:00"
            book.write([], state)
        answer = self.kaz("overdue")
        self.assertEqual([(r["run"], r["worker_ref"], r["stage"]) for r in answer["overdue"]], [(self.run_id, "task-1", "build")])
        self.assertIn("kaz failed", answer["next"])
        self.assertEqual(len(self.kaz("status")["overdue"]), 1)
        self.failed("timed out")
        self.assertEqual(self.kaz("overdue")["overdue"], [])

    def test_the_worker_of_a_command_module(self):
        """A scout run is kept as events, not in the table of runs. Nothing here may trip over it."""
        self.assert_hold(self.kaz("sent", "--run", "s1", "--role", "scout", "--ref", "x"), "no scout run s1")
        state = {"run": "s1", "stage": "out", "worker": {"providerInstanceId": "judge", "timeout": "45 minutes"}}
        with record.Record(self.home / "record.db") as book:
            book.write([record.event("start", "helper", "SCOUT", task="SCOUT", data={"scout": "s1", "state": state}),
                        record.event("sent", "helper", "To SCOUT", task="SCOUT", data={"scout": "s1", "providerInstanceId": "judge"}),
                        record.event("decision", "owner", "Accepted", task="SCOUT", run="s1", data={"scout": "s1"}),
                        record.event("verified", "helper", "Odd", task="SCOUT", run="s1"), record.event("parked", "helper", "Odd")])
        for _ in range(2):
            answer = self.kaz("sent", "--run", "s1", "--role", "scout", "--ref", "task-5")
            self.assertEqual((answer["worker_ref"], answer["next"]), ("task-5", "When it has ended, run: kaz scout-review --run s1"))
        self.assertEqual(len(self.events("worker")), 1)
        self.assertEqual(self.kaz("status")["other_workers"], [{"role": "scout", "run": "s1", "worker_ref": "task-5"}])
        report = self.kaz("report")
        self.assertEqual((report["achieved"], report["dropped"], report["worker_starts"]["by_provider"]), ([], [], {"judge": 1}))
        with record.Record(self.home / "record.db") as book:
            state["worker"] |= {"ref": "task-5", "sent_at": "2020-01-01T00:00:00+00:00"}
            book.write([record.event("sent", "helper", "Again", task="SCOUT", data={"scout": "s1", "state": state})])
            self.assertEqual([(r["stage"], r["worker_ref"]) for r in self.kaz("overdue")["overdue"]], [("scout", "task-5")])
            book.write([record.event("received", "scout", "Done", task="SCOUT", data={"scout": "s1", "state": state | {"stage": "reviewed"}})])
        self.assertNotIn("other_workers", self.kaz("status"))
        self.assert_hold(self.kaz("sent", "--run", "s1", "--role", "scout", "--ref", "y"), "not waiting for a worker")

    def test_optional_roles(self):
        roles = {"build": {"instanceId": "a", "model": "a"}, "check": {"instanceId": "b", "model": "b"}}
        self.write_settings(roles=roles | {"audit": {"instanceId": "", "model": ""}, "scout": None})
        self.assertTrue(self.kaz("check")["ok"])
        self.write_settings(roles=roles | {"audit": {"instanceId": "c"}})
        self.assert_hold(self.kaz("check"), "roles.audit needs instanceId and model")

    def test_times(self):
        for text, length in (("45 minutes", 2700), ("1 hour 30 minutes", 5400), ("20m", 1200), ("90 s", 90), ("soon", 0)):
            self.assertEqual(kaz.seconds(text), length)
        roles = {"build": {"instanceId": "a", "model": "a", "timeout": "soon"}, "check": {"instanceId": "b", "model": "b"}}
        self.write_settings(roles=roles)
        self.assert_hold(self.kaz("check"), "roles.build.timeout")

    def test_two_instances_of_one_provider_are_one_provider(self):
        def roles(build, check):
            return {"build": {"instanceId": "one", "model": "a"} | build, "check": {"instanceId": "two", "model": "b"} | check}
        self.write_settings(roles=roles({"driver": "Same"}, {"driver": "same"}))
        self.assert_hold(self.kaz("check"), "must use different providers")
        self.write_settings(roles=roles({"driver": "x"}, {}))
        self.assertTrue(self.kaz("check")["ok"])
        self.prepare()
        self.assertEqual(self.state()["worker"]["runtimeMode"], "full-access")
        self.fix()
        self.write_settings(roles=roles({"driver": "y"}, {"driver": "x"}))  # its other instance wrote the code
        self.assert_hold(self.gate(), "cannot review it")


class RecordCommands(Case):
    def test_history_of_everything(self):
        self.assert_hold(self.kaz("gate", "--run", "nothere"), "There is no run")
        self.prepare()
        self.built()
        self.gate()
        events = self.kaz("history")["events"]
        self.assertEqual([e["kind"] for e in events], ["sent", "repair", "gate", "received", "sent", "start", "hold"])
        self.assertEqual((events[0]["task"], events[-1]["task"]), ("T001", None))
        self.assertEqual([e["kind"] for e in self.kaz("history", "--limit", 2)["events"]], ["sent", "repair"])
        self.assertEqual([e["kind"] for e in self.kaz("history", "--kinds", "gate, hold")["events"]], ["gate", "hold"])
        self.assertEqual(self.kaz("history", "--since", "2999-01-01")["events"], [])
        self.assert_hold(self.kaz("history", "--kinds", "guess"), "no event kind guess")
        self.assertEqual([e["kind"] for e in self.kaz("history", "--task", "T001", "--limit", 2)["events"]], ["repair", "sent"])

    def test_history_explains_a_hold_without_the_full_text(self):
        self.prepare()
        self.built()
        self.gate()
        self.fix()
        self.review(self.gate(), "HOLD", ["Is 5000 inclusive?", "No unit"])
        self.verdict()
        self.decide("--continue")
        self.built(blocked="Which currency?")
        self.gate()
        found = {(e["kind"], e["actor"]): e["findings"] for e in self.kaz("history", "--task", "T001")["events"] if "findings" in e}
        self.assertEqual(found, {("gate", "helper"): ["1. No change was made in the working copy."],
                                 ("verdict", "helper"): ["1. Is 5000 inclusive?", "2. No unit"],
                                 ("received", "build"): ["1. Which currency?"]})

    def test_run_mode_is_remembered(self):
        self.assertEqual(self.kaz("status")["run_mode"], "single")
        for _ in range(2):
            self.assertEqual(self.kaz("mode", "--run-until-blocked")["run_mode"], "run_until_blocked")
        self.assertEqual(len(self.events("mode")), 1)
        self.assertEqual((self.kaz("mode")["run_mode"], self.kaz("next")["run_mode"], self.kaz("status")["run_mode"]),
                         ("run_until_blocked",) * 3)
        self.assertEqual(self.kaz("mode", "--single")["run_mode"], "single")

    def test_report(self):
        self.write_tasks({}, {"id": "T002", "title": "Second", "areas": "docs/"}, {"id": "T003", "areas": "web/"})
        self.review(self.to_review())
        candidate = self.verdict()["candidate"]
        self.kaz("done", "T001")
        for key in ("T002", "T003"):
            self.run_id = self.kaz("prepare", "--task", key)["run"]
            self.build = Path(self.state()["folder"]) / "build"
            if key == "T002":
                self.built(blocked="Which guide?")
                self.gate()
            else:
                self.decide("--drop", reason="Later")
        report = self.kaz("report")
        self.assertEqual([(r["task"], r["candidate"], r["worker_starts"]) for r in report["achieved"]], [("T001", candidate, 2)])
        self.assertEqual([(r["task"], r["title"]) for r in report["waiting_for_owner"]], [("T002", "Second")])
        self.assertIn("Which guide?", report["waiting_for_owner"][0]["why"])
        self.assertEqual([r["task"] for r in report["dropped"]], ["T003"])
        self.assertEqual(report["worker_starts"], {"total": 4, "by_task": {"T001": 2, "T002": 1, "T003": 1},
                                                   "by_provider": {"maker": 3, "judge": 1}})
        later = self.kaz("report", "--since", "2999-01-01")
        self.assertEqual((later["achieved"], later["worker_starts"]["total"], len(later["waiting_for_owner"])), ([], 0, 1))
        self.assert_hold(self.kaz("report", "--since", "last week"), "needs a date")

    def test_notes_reach_later_build_briefs_only_once(self):
        for _ in range(2):
            self.kaz("note", "Prices are whole\ncents")
        text = (self.home / "notes.md").read_text(encoding="utf-8")
        self.assertEqual(text.count("- Prices are whole cents"), 1)
        self.assertIn("Prices are whole cents", self.brief(self.prepare()))
        self.assertEqual(len(self.events("note")), 1)

    def test_an_unknown_run_is_explained(self):
        self.assert_hold(self.kaz("gate", "--run", "nothere"), "There is no run")

    def test_changed_tool_files_are_reported(self):
        answer = self.prepare()
        self.assertNotIn("warning", answer)
        self.assertEqual(self.kaz("doctor")["changed_since_start"], [])
        self.write_settings(build_notes="Something else")
        self.fix()
        answer = self.gate()
        self.assertEqual(answer["stage"], "check")  # a warning, not a stop
        self.assertIn("the settings file changed", answer["warning"])
        self.assertIn(self.run_id, self.kaz("doctor")["changed_since_start"][0])


class Clean(Case):
    def folders(self):
        return sorted(p.name for p in (self.home / "work").iterdir() if p.name != ".locks")

    def test_saved_work_is_removed_and_active_work_kept(self):
        self.write_tasks({}, {"id": "T002", "areas": "docs/"}, {"id": "T003", "areas": "web/"})
        self.review(self.to_review())
        self.verdict()
        verified = self.build.parent.name
        dropped = self.kaz("prepare", "--task", "T002")["run"]
        self.kaz("decide", "--run", dropped, "--drop", "--reason", "No")
        running = self.kaz("prepare", "--task", "T003")["run"]
        before = self.folders()
        answer = self.kaz("clean", "--dry-run")
        self.assertEqual(sorted(answer["would_remove"]), sorted([verified, f"T002-r1-{dropped}"]))
        self.assertEqual(self.folders(), before)
        answer = self.kaz("clean")
        self.assertEqual(self.folders(), [f"T003-r1-{running}"])
        self.assertIn("being worked on", answer["kept"][0]["why"])
        self.assertEqual(self.kaz("clean")["removed"], [])
        self.assertEqual(self.prepare()["stage"], "verified")  # the record still knows
        self.assertTrue(git(self.project, "rev-parse", "refs/kazt3/T001-r1"))

    def test_unsaved_work_is_saved_in_git_and_the_folder_goes(self):
        self.prepare()
        self.edit("shop/shipping.py", FIXED)
        self.edit("shop/new.py", "NEW = 1\n")
        old, ref = self.run_id, f"refs/kazt3/abandoned/T001-r1-{self.run_id}"
        self.decide("--drop")
        before = self.folders()
        answer = self.kaz("clean", "--dry-run")
        self.assertEqual((answer["would_remove"], answer["saved_first"][0]["ref"]), (before, ref))
        self.assertFalse(git(self.project, "for-each-ref", "refs/kazt3"))
        answer = self.kaz("clean")
        self.assertEqual((answer["removed"], answer["kept"], self.folders()), (before, [], []))
        self.assertEqual(git(self.project, "show", f"{ref}:shop/shipping.py") + "\n", FIXED)
        self.assertEqual(git(self.project, "diff", "--name-only", self.base, ref).splitlines(), ["shop/new.py", "shop/shipping.py"])
        # It can be continued from there.
        self.prepare("--reuse", old, "--force")
        self.assertEqual((self.build / "shop/new.py").read_text(), "NEW = 1\n")
        self.assertEqual(git(self.build, "rev-parse", "HEAD"), self.base)
        self.assertEqual(self.kaz("clean", "--purge-abandoned-older-than", 30)["saved_work_purged"], [])
        self.assertEqual(self.kaz("clean", "--purge-abandoned-older-than", 0, "--dry-run")["saved_work_purged"], [ref])
        self.assertTrue(git(self.project, "for-each-ref", ref))
        self.assertEqual(self.kaz("clean", "--purge-abandoned-older-than", 0)["saved_work_purged"], [ref])
        self.assertFalse(git(self.project, "for-each-ref", ref))
        self.assert_hold(self.kaz("clean", "--purge-abandoned-older-than", -1), "0 or more")

    def test_work_is_unsaved_once_its_reference_is_gone(self):
        self.review(self.to_review())
        self.verdict()
        git(self.project, "update-ref", "-d", "refs/kazt3/T001-r1")
        self.assertEqual(len(self.kaz("clean")["saved_first"]), 1)
        self.assertEqual(self.folders(), [])

    def test_unknown_folders_stay_and_half_deleted_ones_go(self):
        self.prepare()
        self.decide("--drop")
        folder = self.build.parent
        folder.rename(folder.with_name(folder.name + ".deleting"))
        (self.home / "work/my own things").mkdir()
        answer = self.kaz("clean")
        self.assertEqual(answer["removed"], [folder.name])
        self.assertEqual(self.folders(), ["my own things"])


class Setup(Case):
    def test_settings_before_or_after_the_command(self):
        for argv in (["--settings", str(self.settings_path), "next"], ["next", "--settings", str(self.settings_path)],
                     ["--settings", str(self.settings_path), "clean"], ["--settings", str(self.settings_path), "doctor"]):
            with self.subTest(argv=argv), contextlib.redirect_stdout(io.StringIO()) as out:
                kaz.main(argv)
                self.assertNotIn("PROBLEM", out.getvalue())
                self.assertNotEqual(json.loads(out.getvalue()).get("stage"), "hold")
        with contextlib.redirect_stderr(io.StringIO()) as said, self.assertRaises(SystemExit):
            kaz.main(["next"])
        self.assertIn("--settings is required", said.getvalue())

    def test_an_older_python_is_refused_in_one_sentence(self):
        self.assertEqual(minimum.problem(), "")
        self.assertIn("needs Python 3.12 or newer, and this is Python 3.10", minimum.problem((3, 10, 4)))
        code = ("import runpy, sys; sys.version_info = (3, 10, 4, 'final', 0); "
                f"runpy.run_path({kaz.__file__!r}, run_name='__main__')")
        done = subprocess.run([sys.executable, "-B", "-c", code, "status"], capture_output=True, text=True, cwd=Path(kaz.__file__).parent)
        answer = json.loads(done.stdout)
        self.assertEqual((answer["stage"], done.returncode), ("hold", 0), done.stderr)
        self.assertIn("needs Python 3.12", answer["outcome"])

    def test_command_modules(self):
        folder = self.root / "modules"
        write(folder / "delivery.py", "import kaz\n\ndef hold(settings, args):\n    raise kaz.Hold('No', 'Do this', 'orchestrator')\n"
              "\nCOMMANDS = {'extra': (lambda p: p.add_argument('--word'), lambda s, a: {'word': a.word, 'home': s['home']}),\n"
              "            'refuse': (lambda p: None, hold), 'next': (lambda p: None, hold)}\n"
              "status = lambda record, since=None: {'extra': 'seen'}\n")
        write(folder / "scout.py", "def broken(\n")
        for name in ("kaz", "record", "tasks", "minimum"):
            shutil.copy(Path(kaz.__file__).parent / f"{name}.py", folder)

        def run(*args):
            done = subprocess.run([sys.executable, "-I", "-B", str(folder / "kaz.py"), "--settings", str(self.settings_path), *args],
                                  capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)
            return json.loads(done.stdout)
        self.assertEqual(run("extra", "--word", "x"), {"word": "x", "home": str(self.home.resolve())})
        answer = run("refuse")
        self.assertEqual((answer["stage"], answer["outcome"], answer["next"], answer["who_next"]), ("hold", "No", "Do this", "orchestrator"))
        self.assertIn("start", run("next"))  # the helper's own commands cannot be replaced
        self.assertEqual(run("status")["extra"], "seen")
        modules = run("doctor")["modules"]
        self.assertEqual((modules["delivery"], modules["cleanup"]), ("ready", "not installed"))
        self.assertIn("SyntaxError", modules["scout"])

    def test_settings(self):
        self.write_settings(roles={"build": {"instanceId": "x", "model": "a"}, "check": {"instanceId": "x", "model": "b"}})
        self.assertIn("different providers", self.kaz("check")["outcome"])
        self.write_settings(home=str(self.project / "inside"))
        self.assertIn("outside the project", self.kaz("check")["outcome"])
        self.assertFalse((self.project / "inside").exists())
        self.write_settings(home=None, work_dir=str(self.home))
        self.assertEqual(self.kaz("check")["runnable"], ["T001"])
        self.settings_path.write_text("{")
        self.assertIn("cannot be read", self.kaz("check")["outcome"])

    def test_a_damaged_record_is_explained(self):
        (self.home / "record.db").write_bytes(b"not a database, just text that is long enough" * 50)
        self.assert_hold(self.kaz("status"), "record in the home folder cannot be used")

    def test_doctor_looks_and_changes_nothing(self):
        session = self.root / "session/deep"
        write(session / "AGENTS.md", "x")
        write(session.parent / "CLAUDE.md", "x")
        self.write_settings(target="missing", checks=[{"name": "x", "argv": ["no-such-program-here"]}])
        before = sorted(self.home.rglob("*"))
        with contextlib.chdir(session):
            answer = self.kaz("doctor")
        self.assertEqual(answer["settings"], "valid")
        self.assertIn("PROBLEM", answer["target"])
        self.assertEqual(answer["programs_not_found"], ["no-such-program-here"])
        self.assertEqual([Path(p).name for p in answer["instruction_files"]][:2], ["AGENTS.md", "CLAUDE.md"])
        self.assertEqual(sorted(self.home.rglob("*")), before)
        self.settings_path.unlink()
        self.assertIn("PROBLEM", self.kaz("doctor")["settings"])

    def test_example_settings_are_complete(self):
        example = json.loads((Path(kaz.__file__).parent / "settings.example.json").read_text(encoding="utf-8"))
        example |= {"project": str(self.project), "home": str(self.home), "tasks": str(self.home / "tasks.csv")}
        self.settings_path.write_text(json.dumps(example))
        self.assertTrue(self.kaz("check")["ok"])
        self.assertEqual({r["runtimeMode"] for r in example["roles"].values()}, {"full-access"})

    def test_detect_reads_common_projects(self):
        write(self.project / "pyproject.toml", "[tool.pytest.ini_options]\n")
        write(self.project / "package.json", json.dumps({"scripts": {"test": "vitest run"}}))
        write(self.project / "pnpm-lock.yaml", "")
        write(self.project / ".github/workflows/ci.yml", "jobs:\n  a:\n    steps:\n      - run: pnpm lint\n      - run: echo hi\n")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            kaz.main(["detect", "--project", str(self.project)])
        found = json.loads(out.getvalue())
        self.assertEqual([c["name"] for c in found["checks"]], ["pytest", "pnpm test"])
        self.assertIn("{tests}", found["regression"]["argv"])
        self.assertEqual(found["ci_hints"], ["ci.yml: pnpm lint"])


if __name__ == "__main__":
    unittest.main(verbosity=1)
