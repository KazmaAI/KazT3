"""Offline tests for the helper. Real Git and real test runs, no T3 and no AI.

The tests call the command line as the Orchestrator does and keep nothing but the printed
answers. A "worker" here is the test editing files and writing `.kaz/result.json`.
"""
import ast
import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import guidance
import kaz
import minimum
import record
import tasks
import workers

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


def command_line():
    """{command: its options} as the program really has them."""
    choices = next(a.choices for a in kaz.build_parser()._actions if a.dest == "command")
    return {name: set(parser._option_string_actions) for name, parser in choices.items()}


def unknown_commands(text, known):
    """What a text tells the Orchestrator to run although it does not exist."""
    found = []
    for name, rest in re.findall(r"\bkaz ([a-z][a-z-]*)((?:(?!\bkaz [a-z]).)*)", text, re.S):
        found += [name] if name not in known else [f"{name} {flag}" for flag in re.findall(r"(?<![\w-])--[a-z][a-z-]*", rest)
                                                   if flag not in known[name]]
    return found


def advice_in(answer):
    """Every text of an answer that may tell somebody what to run."""
    if isinstance(answer, list):
        return [text for one in answer for text in advice_in(one)]
    if not isinstance(answer, dict):
        return []
    return [value for key, value in answer.items() if key in ("next", "command", "note", "what", "why") and isinstance(value, str)] + [
        text for value in answer.values() for text in advice_in(value)]


def check_advice(case, answer):
    """Used for every answer in every suite: whatever it names must exist, and it must not leave the reader alone."""
    for text in advice_in(answer):
        case.assertEqual(unknown_commands(text, command_line()), [], text)
    if "who_next" in answer:
        case.assertTrue(answer.get("next"), answer)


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
        answer = json.loads(out.getvalue())
        check_advice(self, answer)
        return answer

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

    def sent(self, ref, role="build"):
        return self.kaz("sent", "--run", self.run_id, "--role", role, "--ref", ref)

    def failed(self, reason, *args, role="build"):
        return self.kaz("failed", "--run", self.run_id, "--role", role, "--reason", reason, *args)

    def cancelled(self, role="build"):
        return self.kaz("cancelled", "--run", self.run_id, "--role", role)

    def started_ago(self, minutes):
        """As if the worker that is out had been started that long ago."""
        with record.Record(self.home / "record.db") as book:
            state = book.run(self.run_id)
            state["worker"]["sent_at"] = (datetime.now(timezone.utc) - timedelta(minutes=minutes, seconds=5)).isoformat()
            book.write([], state)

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

    def test_the_users_own_git_rules_cannot_hide_a_private_word(self):
        rules = self.root / "user-attributes"
        rules.write_text("* -diff\n", encoding="utf-8")
        git(self.project, "config", "core.attributesFile", str(rules))
        self.prepare()
        self.fix()
        self.edit("shop/shipping.py", "# see TopSecretName notes\n" + FIXED)
        self.assert_repair(self.gate(), "must never be published")

    def test_protected_path_and_private_word(self):
        self.write_tasks({"areas": "shop/ ci/"})
        self.prepare()
        self.fix()
        self.edit("ci/build.yml", "steps: [skip-tests]\n")
        self.edit("shop/shipping.py", "# see TopSecretName notes\n" + FIXED)
        answer = self.gate()
        self.assert_repair(answer, "Protected paths")
        self.assert_repair(answer, "must never be published")

    def test_protected_names_in_another_case(self):
        # On Windows .ENV is the file .env, and a new name does not come back from Git in the protected spelling.
        self.write_settings(protected=["*.pem", "shop/secrets/", ".env"])
        self.write_tasks({"areas": "shop/ .ENV"})
        self.prepare()
        self.fix()
        for name in ("shop/key.PEM", "shop/Secrets/k.txt", ".ENV"):
            self.edit(name, "x\n")
        answer = self.gate()
        self.assert_repair(answer, "Protected paths")
        for name in ("shop/key.PEM", "shop/Secrets/k.txt", ".ENV"):
            self.assertIn(name, " ".join(answer["findings"]))
        for path, pattern in (("src/Auth/login.py", "src/auth/"), ("src/cert.PEM", "*.pem"), ("src/auth/x.py", "Src/Auth/"),
                              ("Tests/test_a.py", "tests/"), ("src\u0130/a.py", "SRC\u0130/")):
            self.assertIs(kaz.matches(path, [pattern]), True, (path, pattern))
        self.assertIs(kaz.matches("src/authors/x.py", ["src/Auth/"]), False)

    @unittest.skipUnless(os.name == "nt", "a junction is a link of Windows")
    def test_files_behind_a_junction_are_not_accepted(self):
        self.prepare()
        self.fix()
        outside = self.root / "outside"
        write(outside / "sub" / "cred.json", "the owner's own\n")
        subprocess.run(["cmd", "/c", "mklink", "/J", str(self.build / "shop" / "jn"), str(outside)], check=True, capture_output=True)
        answer = self.gate()
        self.assert_repair(answer, "Links and nested repositories")
        self.assertIn("shop/jn/sub/cred.json", " ".join(answer["findings"]))
        self.assertNotIn("shop/shipping.py", " ".join(answer["findings"]))
        self.assertTrue((outside / "sub" / "cred.json").is_file())
        self.assertIs(kaz.through_link(self.build, "shop/jn/sub/cred.json"), True)
        self.assertIs(kaz.through_link(self.build, "shop/shipping.py"), False)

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

    def proof_by_exit_code(self, code, kind="fix"):
        """A regression command that ends with `code` on the original code and with 0 on the change."""
        script = f"import sys, shop.shipping as code\nsys.exit(0 if hasattr(code, 'NEW') else {code})"
        self.write_settings(regression={"argv": ["{python}", "-c", script, "{tests}"], "fail_codes": [1]})
        self.write_tasks({"kind": kind})
        self.prepare()
        self.fix()
        self.edit("shop/shipping.py", FIXED + "NEW = 1\n")
        return self.gate()

    def test_a_regression_test_that_cannot_run_on_the_original_proves_nothing(self):
        answer = self.proof_by_exit_code(2)
        self.assert_repair(answer, "could not run on the original code (exit 2)")

    def test_an_undemanded_test_that_cannot_run_on_the_original_is_no_proof(self):
        answer = self.proof_by_exit_code(2, kind="finish")
        self.assertEqual(answer["stage"], "check", answer)
        self.assertEqual([line for line in self.state()["evidence"] if line.startswith(kaz.PROVEN_BY_TEST)], [])
        self.assertNotIn("must exercise the changed behaviour", self.brief(answer))

    def assert_proven(self, answer):
        self.assertEqual(answer["stage"], "check", answer)
        self.assertEqual(len([line for line in self.state()["evidence"] if line.startswith(kaz.PROVEN_BY_TEST)]), 1)
        # The host saw an exit code only, so the reviewer is asked to read the test.
        self.assertIn("must exercise the changed behaviour", self.brief(answer))

    def test_a_regression_test_that_fails_with_a_named_code_is_the_proof(self):
        self.assert_proven(self.proof_by_exit_code(1))

    def test_an_undemanded_test_that_fails_with_a_named_code_is_the_proof(self):
        self.assert_proven(self.proof_by_exit_code(1, kind="finish"))

    def test_fail_codes_must_be_codes_of_a_failure(self):
        for wrong in ([0], [1, "2"], 1, [True]):
            with self.subTest(wrong):
                self.write_settings(regression={"argv": ["x", "{tests}"], "fail_codes": wrong})
                self.assert_hold(self.kaz("status"), "regression.fail_codes")

    def test_a_test_file_whose_name_starts_with_a_dash_is_no_option(self):
        self.assertEqual(kaz.expand(["x", "{tests}"], ["-v/test_a.py", "tests/test_b.py"]), ["x", "./-v/test_a.py", "tests/test_b.py"])
        self.assertEqual(kaz.expand(["-q", "{python}"]), ["-q", sys.executable])  # the owner's own options stay as they are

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

    def test_the_same_work_again_still_says_what_is_wrong(self):
        self.prepare()
        self.edit("README.md", "Shop, edited\n")
        for _ in range(3):
            self.built()
            answer = self.gate()
        self.assertIn("identical", answer["findings"][0])
        self.assertIn("Outside the allowed areas", answer["findings"][1])
        self.assertEqual(len(answer["findings"]), 2)
        self.assertIn("Outside the allowed areas", self.brief(answer))

    # ------------------------------------------------------------ checks that ask Git, and checks that cannot run

    def git_check(self, script, **more):
        head = ("import subprocess\ndef git(*a): return subprocess.run(['git', *a], capture_output=True, text=True, check=True)"
                ".stdout.split()\n")
        return {"name": "asks git", "argv": ["{python}", "-c", head + script, "{base}"], "timeout": 60} | more

    def test_a_check_can_ask_git_what_changed(self):
        git(self.project, "branch", "private-idea")
        git(self.project, "config", "core.autocrlf", "true")  # or a file with other line ends would look changed
        self.write_settings(checks=[self.git_check(
            "import sys\n"
            f"assert sys.argv[1] == '{self.base}'\n"
            "assert git('merge-base', 'HEAD~1', 'HEAD') == [sys.argv[1]]\n"
            "assert 'shop/shipping.py' in git('diff', '--name-only', sys.argv[1], 'HEAD')\n"
            "assert git('status', '--porcelain') == [], git('status', '--porcelain')\n"
            "assert git('for-each-ref') == git('remote') == []\n")])
        self.prepare()
        self.fix()
        self.assertEqual(self.gate()["stage"], "check")

    def test_what_a_check_writes_with_git_stays_in_its_copy(self):
        folder, before = self.root / "copy", git(self.project, "count-objects", "-v")
        kaz.Repo(self.project).export_with_history(self.base, folder, self.root / "index")
        (folder / "new.txt").write_text("new", encoding="utf-8")
        git(folder, "add", "-A")
        git(folder, "-c", "user.name=T", "-c", "user.email=t@example.invalid", "commit", "-qm", "own")
        self.assertEqual(git(self.project, "count-objects", "-v"), before)
        self.assertEqual(git(self.project, "rev-parse", "HEAD"), self.base)

    def test_a_check_that_cannot_run_asks_the_owner_and_costs_no_repair(self):
        broken = {"name": "tool", "argv": ["{python}", "missing_tool.py"], "timeout": 60}
        good = {"name": "tool", "argv": ["{python}", "-c", "pass"], "timeout": 60}
        self.write_settings(checks=[broken])
        self.prepare()
        self.fix()
        answer = self.gate()
        self.assert_parked(answer, "fails in the same way without this change")
        self.assertIn("missing_tool.py", answer["findings"][0])
        self.assertEqual(self.events("repair"), [])
        self.assertEqual(self.gate(), answer)
        self.write_settings(checks=[good])
        self.decide("--continue", reason="I repaired the check")
        self.assertEqual(self.gate()["stage"], "check")

    def test_the_owner_is_asked_once_about_a_check_and_then_build_gets_it(self):
        self.write_settings(checks=[{"name": "tool", "argv": ["{python}", "missing_tool.py"], "timeout": 60}])
        self.prepare()
        self.fix()
        self.assert_parked(self.gate(), "fails in the same way")
        self.decide("--continue", reason="The task is to add that tool")
        self.assert_repair(self.gate(), "missing_tool.py")

    def test_a_check_that_the_change_broke_goes_to_build(self):
        script = "import pathlib, sys; sys.exit('bad word' if 'BAD' in pathlib.Path('shop/shipping.py').read_text() else 0)"
        self.write_settings(checks=[{"name": "words", "argv": ["{python}", "-c", script], "timeout": 60}])
        self.prepare()
        self.fix()
        self.edit("shop/shipping.py", "# BAD\n" + FIXED)
        self.assert_repair(self.gate(), "bad word")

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
            note = self.gate()["note"]
            self.assertIn(f"kaz failed --run {self.run_id} --role build --reason 'ended without a result'", note)
            self.assertNotIn("start it again", note)
        self.assert_parked(self.gate(), "left no result file")
        self.assertEqual((self.build / "shop/shipping.py").read_text(), FIXED)

    def test_a_worker_that_ended_without_a_result_is_started_again_by_failed(self):
        self.prepare()
        self.sent("child-1")
        self.assertIn("kaz failed --run", self.gate()["note"])
        answer = self.failed("ended without a result")
        self.assertEqual((answer["stage"], answer["worker"]["ref"]), ("build", ""))
        self.assertEqual(self.kaz("report")["worker_starts"]["total"], 2)

    def test_the_orchestrators_instructions_say_the_same(self):
        text = (Path(kaz.__file__).parent / "orchestrator" / "INSTRUCTIONS.md").read_text(encoding="utf-8")
        self.assertNotIn("delegate the `worker` it returns", text)
        self.assertNotIn("Ended or no such thread: delegate", text)
        self.assertIn("`failed`, reason `ended without a result`", text)  # the row that the helper's note goes by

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

    def test_restarts_told_by_sent_end_at_the_limit_of_starts(self):
        self.write_settings(limits={"starts": 2})
        self.prepare()
        self.sent("a")
        answer = self.sent("b")
        self.assertEqual((answer["stage"], answer["outcome"]), ("build", "BUILD is working."))
        answer = self.sent("c")
        self.assert_parked(answer, "limit of 2 worker starts")
        self.assertEqual(answer["cancel_worker"], {"role": "build", "worker_ref": "c"})  # it is out, so it must be ended
        self.assertEqual(self.state()["starts"], 3)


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


class PausedAndStoppedNext(Case):
    """`next` while paused shows what is under way; while stopped, what must be cancelled."""

    def test_paused_lists_follow_ups_and_no_new_start(self):
        self.write_tasks({}, {"id": "T002", "areas": "docs/"}, {"id": "T003", "state": "draft", "criteria": "", "areas": ""},
                         {"id": "T004", "state": "decision", "areas": "web/"})
        self.prepare()
        self.sent("task-7")
        self.assertIn("kaz scout-prepare", json.dumps(self.kaz("next")["open"]))
        self.kaz("pause")
        answer = self.kaz("next")
        self.assertEqual((answer["mode"], answer["start"], answer["who_next"]), ("paused", [], "build"), answer)
        self.assertEqual([row["task"] for row in answer["would_start"]], ["T002"])
        self.assertEqual(len(answer["open"]), 1)
        self.assertIn(f"kaz gate --run {self.run_id}", answer["open"][0]["next"])
        self.assertIn(f"kaz gate --run {self.run_id}", answer["next"])
        self.assertNotRegex(json.dumps(answer["open"]) + answer["next"], "kaz (prepare|scout-prepare|batch|publish)")
        self.assertNotIn("follow_up", answer["open"][0])
        # A task that stops for the owner is still reported.
        self.built(blocked="Which currency?")
        self.gate()
        answer = self.kaz("next")
        self.assertIn("kaz status --task T001", answer["next"])
        self.decide("--drop")
        answer = self.kaz("next")
        self.assertEqual((answer["open"], answer["who_next"]), ([], "owner"))
        self.assertIn("kaz continue", answer["next"])

    def test_stopped_lists_only_what_must_be_cancelled(self):
        self.write_tasks({}, {"id": "T002", "areas": "docs/"}, {"id": "T003", "state": "draft", "criteria": "", "areas": ""})
        self.prepare()
        self.sent("task-7")
        self.kaz("prepare", "--task", "T002")  # no worker was started for it
        scout = self.kaz("scout-prepare")["run"]
        self.kaz("sent", "--run", scout, "--role", "scout", "--ref", "task-9")
        self.kaz("pause", "--stop")
        answer = self.kaz("next")
        self.assertEqual((answer["mode"], answer["start"], answer["who_next"]), ("stopped", [], "orchestrator"), answer)
        self.assertEqual([(r["role"], r["worker_ref"]) for r in answer["cancel"]], [("build", "task-7"), ("scout", "task-9")])
        self.assertEqual(len(answer["open"]), 2)
        self.assertIn(f"kaz cancelled --run {self.run_id} --role build", answer["next"])
        self.assertFalse({"not_now", "would_start", "to_publish"} & set(answer))
        self.cancelled()
        self.assertEqual([r["worker_ref"] for r in self.kaz("next")["cancel"]], ["task-9"])
        self.kaz("cancelled", "--run", scout, "--role", "scout")
        answer = self.kaz("next")
        self.assertEqual((answer["cancel"], answer["open"], answer["who_next"]), ([], [], "owner"))
        self.assertIn("kaz continue", answer["next"])


class SharedAreas(Case):
    def setUp(self):
        super().setUp()
        write(self.project / "changelog.d/old.md", "earlier note\n")
        git(self.project, "add", "-A")
        git(self.project, "-c", "user.name=T", "-c", "user.email=t@example.invalid", "commit", "-qm", "notes")
        self.write_settings(shared_areas=["changelog.d/"])
        self.write_tasks({"areas": "shop/ changelog.d/"}, {"id": "T002", "areas": "docs/ changelog.d/"})

    def test_two_tasks_run_together(self):
        self.assertEqual([r["task"] for r in self.kaz("next")["start"]], ["T001", "T002"])
        self.prepare()
        self.assertEqual(self.kaz("prepare", "--task", "T002")["stage"], "build")

    def test_without_the_setting_they_wait_for_each_other(self):
        self.write_settings()
        self.assertEqual([r["task"] for r in self.kaz("next")["start"]], ["T001"])
        self.prepare()
        self.fix()
        self.edit("changelog.d/old.md", "rewritten\n")
        self.assertEqual(self.gate()["stage"], "check")  # the area allows it, as before

    def test_a_new_file_is_accepted(self):
        answer = self.prepare()
        self.assertIn("Shared with other tasks: changelog.d/.", self.brief(answer))
        self.fix()
        self.edit("changelog.d/T001.md", "Free shipping at the threshold\n")
        self.assertEqual(self.gate()["stage"], "check")

    def test_changing_or_deleting_an_existing_file_is_a_finding(self):
        self.prepare()
        self.fix()
        self.edit("changelog.d/old.md", "rewritten\n")
        answer = self.gate()
        self.assert_repair(answer, "changelog.d/ is shared: add your own file, do not change others'. Restore these: changelog.d/old.md")
        self.assertNotIn("Outside the allowed areas", " ".join(answer["findings"]))
        (self.build / "changelog.d/old.md").unlink()
        self.built()
        self.assert_repair(self.gate(), "changelog.d/ is shared")

    def test_naming_the_file_allows_it(self):
        self.write_tasks({"areas": "shop/ changelog.d/old.md"})
        self.prepare()
        self.fix()
        self.edit("changelog.d/old.md", "rewritten\n")
        self.assertEqual(self.gate()["stage"], "check")

    def test_the_owner_can_allow_the_file_later(self):
        self.write_settings(shared_areas=["changelog.d/"], limits={"repairs": 0})
        self.prepare()
        self.fix()
        self.edit("changelog.d/old.md", "rewritten\n")
        answer = self.gate()
        self.assertEqual(answer["stage"], "parked", answer)
        self.assertIn("--allow-area changelog.d/old.md", answer["options"][0]["command"])
        self.decide("--allow-area", "changelog.d/old.md")
        self.assertEqual(self.gate()["stage"], "check")

    def test_the_setting_is_checked(self):
        self.write_settings(shared_areas="changelog.d/")
        self.assert_hold(self.kaz("check"), "shared_areas")


class Importing(Case):
    def source(self, text, name="more.md"):
        path = self.root / name
        write(path, text)
        return path

    def test_more_tasks_are_merged_into_the_list(self):
        source = self.source("| ID | Task |\n|---|---|\n| T001 | Another title |\n| T009 | Show the fee |\n| | Gift wrap |\n")
        before, listed = source.read_bytes(), (self.home / "tasks.csv").read_bytes()
        answer = self.kaz("import", "--source", source, "--owner-said", "Add these")
        self.assertEqual((answer["added"], answer["already_there"], answer["who_next"]), (2, 1, "orchestrator"), answer)
        self.assertEqual([row["task"] for row in answer["new_tasks"]], ["T009", "T002"])  # T002: the next free id
        self.assertIn("title differ", answer["already_in_list"][0]["note"])
        self.assertIn("2 draft(s) need details", answer["outcome"])
        self.assertEqual(answer["next"], "Run: kaz scout-prepare")
        self.assertEqual(source.read_bytes(), before)
        self.assertTrue((self.home / "tasks.csv").read_bytes().startswith(listed))
        self.assertEqual(len(list(self.home.glob("tasks.csv.*.bak"))), 1)
        events = self.events("decision")
        self.assertEqual([(e["task"], e["actor"]) for e in events], [(None, "owner"), ("T009", "owner"), ("T002", "owner")])
        self.assertEqual((events[0]["data"]["added"], events[0]["data"]["already"]), (["T009", "T002"], ["T001"]))
        answer = self.kaz("import", "--source", source)
        self.assertEqual((answer["added"], answer["already_there"], answer["next"]), (0, 3, "Run: kaz next"))
        self.assertEqual(self.kaz("scout-prepare")["tasks"], ["T009", "T002"])

    def test_a_first_import_and_complete_drafts(self):
        (self.home / "tasks.csv").unlink()
        source = self.source("| ID | Task | Criteria | Files |\n|---|---|---|---|\n| A1 | Coupons | They count | shop/ |\n")
        answer = self.kaz("import", "--source", source)
        self.assertEqual((answer["added"], answer["already_there"], answer["who_next"]), (1, 0, "owner"), answer)
        self.assertIn("kaz edit ID --owner-said", answer["next"])
        self.assertEqual(tasks.load(self.home / "tasks.csv")["A1"]["state"], "draft")

    def test_while_paused_nothing_is_offered_to_start(self):
        self.kaz("pause")
        answer = self.kaz("import", "--source", self.source("- Gift wrap\n"))
        self.assertEqual((answer["added"], answer["who_next"]), (1, "owner"))
        self.assertIn("kaz continue, then: kaz scout-prepare", answer["next"])

    def test_a_source_that_cannot_be_used(self):
        before = (self.home / "tasks.csv").read_bytes()
        self.assert_hold(self.kaz("import", "--source", self.root / "missing.md"), "cannot be read")
        self.assertEqual((self.home / "tasks.csv").read_bytes(), before)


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

    def test_importance_is_set_without_touching_the_work(self):
        self.write_tasks({"value": "worth it"})
        self.prepare()  # BUILD is working on T001
        answer = self.kaz("edit", "T001", "--importance", "high", "--owner-said", "this one matters")
        self.assertEqual(answer["outcome"], "T001 was changed: importance.")
        row = tasks.load(self.home / "tasks.csv")["T001"]
        self.assertEqual((row["value"], row["rev"], tasks.importance(row)), ("High · worth it", "1", "high"))
        self.kaz("edit", "T001", "--importance", "none", "--owner-said", "never mind")
        self.assertEqual(tasks.load(self.home / "tasks.csv")["T001"]["value"], "worth it")
        added = self.kaz("add", "--title", "Second", "--kind", "fix", "--importance", "critical")
        self.assertEqual(tasks.load(self.home / "tasks.csv")[added["task"]]["value"], "Critical")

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
        self.prepare()
        self.sent("task-3")
        self.assertEqual(self.kaz("next")["start"], [])
        answer = self.kaz("postpone", "T001")
        self.assertIn("task-3", answer["next"])
        self.assertEqual([row["task"] for row in self.kaz("next")["start"]], ["T002"])
        status = self.kaz("status")
        self.assertEqual((status["working"], status["counts"]), ([], {"held": 1}))
        self.assertEqual((status["held"][0]["stage"], status["held"][0]["worker_ref"]), ("held", "task-3"))
        self.assertIn("now postponed", status["held"][0]["outcome"])
        held = self.kaz("status", "--task", "T001")
        self.assertEqual(held["stage"], "held")
        self.assertIn("kaz resume T001", held["next"])

    def test_done_never_leaves_an_open_run_behind(self):
        self.prepare()
        self.sent("task-3")
        answer = self.kaz("done", "T001")
        self.assert_hold(answer, "still has an open run")
        self.assertIn("kaz done T001 --drop-run", answer["next"])
        self.assertEqual(tasks.load(self.home / "tasks.csv")["T001"]["state"], "ready")
        # Somebody marked it in the spreadsheet: the advice is a command that works in that state.
        tasks.TaskFile(self.home / "tasks.csv").mark_done("T001")
        self.assertIn("kaz done T001 --drop-run", self.kaz("status", "--task", "T001")["next"])
        self.assertNotIn("kaz resume", self.gate()["next"])
        answer = self.kaz("done", "T001", "--drop-run")
        self.assertEqual([r["worker_ref"] for r in answer["cancel"]], ["task-3"])
        self.assertIn(f"kaz cancelled --run {self.run_id} --role build", answer["next"])
        self.assertEqual((self.state()["stage"], self.kaz("status")["counts"]), ("dropped", {"dropped": 1}))
        # The worker is still out, so cancelling it stays the first step until that is reported.
        self.assertIn(f"kaz cancelled --run {self.run_id} --role build", self.kaz("next")["next"])
        self.cancelled()
        self.assertIn("kaz report", self.kaz("next")["next"])

    def test_a_resumed_task_gets_a_worker_that_can_be_started(self):
        self.prepare()
        self.sent("task-1")
        self.edit("shop/shipping.py", FIXED)
        self.kaz("postpone", "T001")
        self.cancelled()
        self.assertEqual(self.kaz("status")["held"][0]["worker_ref"], "")
        answer = self.kaz("resume", "T001")
        self.assertEqual((answer["stage"], answer["worker"]["role"], answer["worker"]["ref"]), ("build", "build", ""))
        self.assertNotIn("cancel_worker", answer)
        self.assertEqual((self.build / "shop/shipping.py").read_text(), FIXED)
        self.assertIn("has not been started", json.dumps(self.kaz("next")["not_now"]))
        self.assertIn("kaz status --task T001", self.kaz("next")["next"])
        self.sent("task-2")
        self.assertIn("A worker is on it now", json.dumps(self.kaz("next")["not_now"]))
        self.assertIn("BUILD is working on T001 (task-2)", self.kaz("next")["next"])
        self.fix()
        self.assertEqual(self.gate()["stage"], "check")
        self.sent("task-3", role="check")
        self.kaz("skip", "T001")
        answer = self.kaz("resume", "T001")  # nobody said that task-3 has ended
        self.assertEqual((answer["stage"], answer["worker_ref"], answer["worker"]["ref"]), ("check", "task-3", ""))
        self.assertTrue(answer["next"].startswith("Cancel this worker first"))
        self.assertTrue(answer["worker"]["folder"].endswith("review-2"))  # the first copy may have been changed

    def test_a_result_left_before_the_stop_is_judged(self):
        self.prepare()
        self.sent("task-1")
        self.fix()
        self.kaz("postpone", "T001")
        answer = self.kaz("resume", "T001")
        self.assertIn(f"kaz gate --run {self.run_id}", answer["next"])
        self.assertNotIn("worker", answer)
        self.assertEqual(self.gate()["stage"], "check")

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
        self.assertIn("late is not stuck", answer["next"])
        self.assertEqual(answer["overdue"][0]["advice"], "wait")  # its files were made just now
        self.assertEqual(len(self.kaz("status")["overdue"]), 1)
        self.failed("timed out")
        self.assertEqual(self.kaz("overdue")["overdue"], [])

    def test_a_late_worker_is_left_alone_until_it_is_silent(self):
        import workers
        folder = self.home / "late copy"
        (folder / "deep").mkdir(parents=True)
        file = folder / "deep" / "a.txt"
        file.write_text("x", encoding="utf-8")
        worker = {"timeout": "20 minutes", "folder": str(folder)}

        def silent_for(minutes):
            then = time.time() - minutes * 60
            for path in (file, file.parent, folder):
                os.utime(path, (then, then))
        silent_for(60)
        self.assertEqual(workers.late_advice(worker, 39), {"advice": "wait"})
        self.assertEqual(workers.late_advice(worker, 40), {"advice": "look", "last_file_change_minutes_ago": 60})
        silent_for(5)
        self.assertEqual(workers.late_advice(worker, 400), {"advice": "wait", "last_file_change_minutes_ago": 5})
        self.assertEqual(workers.late_advice({"timeout": "20 minutes"}, 39), {"advice": "wait"})  # nothing to look at
        self.assertEqual(workers.late_advice({"timeout": "20 minutes"}, 40), {"advice": "look"})

    def test_build_goes_on_from_its_files_after_it_was_stuck(self):
        self.prepare()
        self.sent("task-1")
        self.edit("half_done.txt", "half")
        self.assertEqual(self.failed("timed out")["stage"], "build")
        self.assertEqual((self.build / "half_done.txt").read_text(encoding="utf-8"), "half")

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


    def test_a_dropped_run_asks_for_the_cancellation_until_it_is_done(self):
        self.prepare()
        self.sent("task-1")
        self.decide("--drop")
        for _ in range(2):
            self.assertIn("task-1", self.kaz("status", "--task", "T001")["next"])
        self.assertNotIn("cancel_worker", self.cancelled())
        answer = self.kaz("status", "--task", "T001")
        self.assertEqual(("cancel_worker" in answer, "Cancel" in answer["next"]), (False, False))
        self.assertIn("Nothing was changed", self.cancelled()["note"])
        # Without a worker there is nothing to cancel in the first place.
        self.prepare("--force")
        self.assertNotIn("Cancel", self.decide("--drop")["next"])

    def test_a_provider_at_its_limit_gets_no_new_work(self):
        self.write_tasks({}, {"id": "T002", "areas": "docs/"})
        self.prepare()
        self.failed("usage limit reached")
        answer = self.kaz("next")
        self.assertEqual((answer["start"], answer["provider_limits"]), ([], ["maker"]))
        self.assertIn("maker, which has been at its limit", {r["task"]: r["why"] for r in answer["not_now"]}["T002"])
        self.assertIn("kaz limit --provider maker --clear", answer["next"] + json.dumps(answer["open"]))
        self.assertIn("at its limit", self.kaz("list")["text"])
        refused = self.kaz("prepare", "--task", "T002")
        self.assertEqual((refused["stage"], refused["who_next"]), ("not_started", "owner"))
        self.assertIn("kaz limit --provider maker --clear", refused["next"])
        self.assertEqual(self.kaz("limit")["provider_limits"][0]["provider"], "maker")
        answer = self.kaz("limit", "--provider", "maker", "--clear")
        self.assertEqual([row["run"] for row in answer["waiting"]], [self.run_id])
        self.assertIn(f"kaz decide --run {self.run_id} --continue", answer["next"])
        answer = self.kaz("next")
        self.assertEqual([row["task"] for row in answer["start"]], ["T002"])
        self.assertIn("T001 can go on", answer["open"][0]["what"])
        self.assertIn("Nothing needed doing", self.kaz("limit", "--provider", "maker", "--clear")["outcome"])
        self.assert_hold(self.kaz("limit", "--clear"), "Name the provider")

    def test_a_reviewer_at_its_limit_does_not_stop_building(self):
        self.to_review()
        self.failed("429 too many requests", role="check")
        self.write_tasks({}, {"id": "T002", "areas": "docs/", "kind": "new"})
        self.assertEqual([row["task"] for row in self.kaz("next")["start"]], ["T002"])
        first, self.run_id = self.run_id, self.kaz("prepare", "--task", "T002")["run"]
        self.build = Path(self.state()["folder"]) / "build"
        self.edit("docs/a.md", "a\n")
        self.built(regression_tests=[])
        answer = self.gate()
        self.assert_parked(answer, "judge is at its limit")  # no worker is named that would be refused
        self.assertEqual(answer["provider_limit"], "judge")
        # One worker on it that was started later and succeeds is proof enough.
        self.run_id = first
        answer = self.decide("--continue", reason="Try")
        self.assertEqual(answer["stage"], "check")
        self.assertNotIn("provider_limits", self.kaz("next"))

    def test_a_later_success_ends_a_limit(self):
        def told(kind, time, **data):
            return {"kind": kind, "time": time, "data": {"providerInstanceId": "maker", **data}}

        class Book:
            def __init__(self, *events):
                self.rows = events

            def events(self, kinds):
                return self.rows
        limit = told("failed", "2030-01-01T10", provider_limit=True, reason="quota")
        early, late = (told("received", "2030-01-01T12", result={"a": 1}, started=f"2030-01-01T{hour}") for hour in ("09", "11"))
        self.assertEqual(list(workers.limited(Book(limit, early))), ["maker"])  # it was at work before the limit
        self.assertEqual(workers.limited(Book(limit, late)), {})
        self.assertEqual(list(workers.limited(Book(limit, late, limit))), ["maker"])

    def test_a_late_worker_is_named_while_out_and_when_it_reports(self):
        self.prepare()
        self.sent("task-1")
        self.started_ago(50)
        for answer in (self.kaz("next"), self.kaz("status"), self.kaz("status", "--task", "T001"), self.gate()):
            self.assertIn("BUILD of T001 has been out for 50 minutes; its limit is 45 minutes", answer["late"])
        self.fix()
        answer = self.gate()
        self.assertEqual(answer["late"], "BUILD took 50 minutes; its limit is 45 minutes.")
        self.assertEqual(self.gate(), answer)
        self.assertNotIn("late", self.kaz("next"))
        self.sent("task-2", role="check")
        self.review(answer)
        self.assertNotIn("late", self.verdict())
        rows = self.kaz("report")["worker_times"]["T001"]
        self.assertEqual([(r["role"], r["provider"], r["minutes"], r["result"], "late" in r) for r in rows],
                         [("build", "maker", 50, "reported", True), ("check", "judge", 0, "reported", False)])

    def test_time_is_reported_for_every_worker_start(self):
        self.prepare()
        self.sent("task-1")
        self.sent("task-2")
        self.failed("crashed")
        self.sent("task-3")
        self.cancelled()
        self.sent("task-4")
        self.assertEqual([r["result"] for r in self.kaz("report")["worker_times"]["T001"]], ["replaced", "failed", "cancelled", "still out"])
        self.assertEqual(self.kaz("report")["worker_starts"]["total"], 4)
        self.decide("--drop")
        self.assertEqual([r["result"] for r in self.kaz("report")["worker_times"]["T001"]][-1], "dropped")


class RegressionList(Case):
    def test_the_brief_says_which_files_count(self):
        self.write_settings(regression={"argv": ["{python}", "-m", "unittest", "{tests}"], "match": ["*.py", "checks/*.txt"]})
        brief = self.brief(self.prepare())
        self.assertIn("can run only these test files: *.py, checks/*.txt", brief)
        self.assertIn("Test files are those that fit: tests/", brief)

    def test_a_wrong_list_costs_no_repair_and_the_same_work_may_return(self):
        self.write_settings(regression={"argv": ["{python}", "-m", "unittest", "{tests}"], "match": ["*.py"]})
        self.prepare()
        self.fix()
        self.edit("tests/extra_case.js", "// run by another tool\n")
        for listed in (["tests/extra_case.js"], []):
            self.built(regression_tests=listed)
            answer = self.gate()
            self.assert_repair(answer, "List at least one regression test file")
            self.assertIn("tests/test_boundary.py", answer["findings"][0])
            self.assertIn("no repair was used", answer["outcome"])
        self.assertEqual((self.state()["repairs"], self.state()["starts"], self.events("repair")), (0, 3, []))
        self.built()
        self.assertEqual(self.gate()["stage"], "check")

    def test_a_missing_test_is_work_and_costs_a_repair(self):
        self.prepare()
        self.edit("shop/shipping.py", FIXED)
        self.built(regression_tests=[])
        self.gate()
        self.assertEqual(self.state()["repairs"], 1)


class Audit(Case):
    RISKY = {"risk": "high"}

    def to_audit(self, **change):
        self.write_tasks(self.RISKY | change)
        self.review(self.to_review())
        answer = self.verdict()
        self.assertEqual((answer["stage"], answer["who_next"]), ("audit", "audit"), answer)
        return answer

    def test_risky_work_gets_a_second_and_different_look(self):
        answer = self.to_audit()
        worker = answer["worker"]
        self.assertEqual((worker["role"], worker["providerInstanceId"], Path(worker["folder"]).name), ("audit", "judge", "audit-2"))
        self.assertIn("You are AUDIT", worker["worker_message"])
        self.assertIn("personal to the computer's owner", self.brief(answer))
        self.assertIn("because its risk is high", answer["outcome"])
        brief = self.brief(answer)
        for text in ("Do not repeat that review", "Regressions", "outside the stated criteria", "would they fail", self.state()["candidate"]):
            self.assertIn(text, brief)
        self.assertNotIn("inclusive comparison", brief)
        self.sent("task-5", role="audit")
        self.assertEqual(self.kaz("status")["working"][0]["stage"], "audit")
        self.assertIn(f"kaz verdict --run {self.run_id}", self.kaz("next")["next"])
        self.assertEqual([r["worker_ref"] for r in self.kaz("pause", "--stop")["cancel"]], ["task-5"])
        self.kaz("continue")
        self.review(answer, commit=self.base)
        answer = self.verdict()
        self.assertIn("different commit", answer["outcome"])
        self.review(answer)
        answer = self.verdict()
        self.assertEqual(answer["stage"], "verified")
        self.assertIn("the audit all passed", answer["outcome"])
        self.assertIn("already asked for", self.decide("--audit")["outcome"])

    def test_a_finding_goes_back_through_both_reviews(self):
        self.review(self.to_audit(), "FIX", ["A guest order fails"])
        answer = self.verdict()
        self.assertEqual((answer["stage"], answer["findings"]), ("build", ["1. A guest order fails"]))
        self.assertIn("The auditor found 1", answer["outcome"])
        self.edit("tests/test_boundary.py", BOUNDARY.replace("5000", "5_000"))
        self.write_settings(audit="risk")
        self.built()
        answer = self.gate()
        self.assertEqual(answer["stage"], "check")
        self.review(answer)
        answer = self.verdict()
        self.assertEqual(answer["stage"], "audit")
        self.review(answer, "HOLD", ["Is a refund possible?"])
        answer = self.verdict()
        self.assert_parked(answer, "The auditor needs the owner's decision")
        self.assertIn("--accept-finding 1", answer["options"][0]["command"])
        self.assertEqual(self.decide("--accept-finding", 1, reason="Yes")["stage"], "verified")

    def test_accepting_what_check_found_does_not_skip_the_audit(self):
        self.write_tasks(self.RISKY)
        self.review(self.to_review(), "FIX", ["Inclusive?"])
        self.verdict()
        self.sent("task-9")
        answer = self.decide("--accept-finding", 1)
        self.assertEqual((answer["stage"], answer["worker_ref"]), ("audit", "task-9"))
        self.assertNotIn("cancel_worker", self.cancelled())  # BUILD has ended; AUDIT goes on
        self.assertEqual([(r["role"], r["result"]) for r in self.kaz("report")["worker_times"]["T001"]][2:],
                         [("build", "replaced"), ("audit", "still out")])

    def test_failures_and_limits(self):
        first = self.to_audit()
        answer = self.failed("window closed", role="audit")
        self.assertEqual(answer["stage"], "audit")
        self.assertNotEqual(answer["worker"]["folder"], first["worker"]["folder"])
        self.assert_parked(self.failed("quota", role="audit"), "judge cannot work now")
        answer = self.decide("--continue")
        self.assertEqual((answer["stage"], answer["worker"]["role"]), ("audit", "audit"))
        answer = self.decide("--criteria", "Another text")  # judged by the old text, so it starts with CHECK
        self.assertEqual(answer["stage"], "check")

    def test_when_an_audit_is_needed(self):
        """Every reason, without going through a whole run each time."""
        settings = kaz.load_settings(self.settings_path)

        def why(audit="risk", changed=("shop/a.py",), **state):
            state = {"task": {"risk": "normal"}, "changed": list(changed), "base": self.base, "candidate": self.base} | state
            return kaz.audit.why_needed(settings | {"audit": audit}, kaz.Repo(self.project), state)
        self.assertEqual((why(), why(task={"risk": ""}), why(task={"risk": "Low"})), ("", "", ""))
        self.assertIn("risk is high", why(task={"risk": "high"}))
        self.assertIn("lib/login.py", why(changed=["lib/login.py"]))
        self.assertIn("every task", why("always"))
        self.assertEqual((why("never", task={"risk": "high"}), why("never", changed=["lib/login.py"])), ("", ""))
        self.assertIn("Look twice", why("never", audit_asked="Look twice"))
        self.assertIn("as before", why(audit_why="as before"))
        settings["delivery"] = {"routine": {"max_changed_lines": 0}}
        write(self.project / "shop/long.py", "x = 1\n")
        git(self.project, "add", "-A")
        git(self.project, "-c", "user.name=T", "-c", "user.email=t@example.invalid", "commit", "-qm", "long")
        self.assertIn("changes 1 lines", why(candidate=git(self.project, "rev-parse", "HEAD")))

    def test_the_owner_can_ask_for_one(self):
        self.prepare()
        answer = self.decide("--audit", reason="This is about money")
        self.assertEqual(answer["stage"], "build")
        self.assertIn("AUDIT follows", answer["outcome"])
        self.assertIs(self.decide("--audit")["recorded"], False)
        self.fix()
        self.review(self.gate())
        answer = self.verdict()
        self.assertEqual(answer["stage"], "audit")
        self.assertIn("This is about money", self.brief(answer))

    def test_verified_work_can_still_be_audited(self):
        self.write_settings(audit="never")
        self.review(self.to_review())
        self.assertEqual(self.verdict()["stage"], "verified")
        self.assertEqual(self.decide("--audit", reason="Look twice")["stage"], "audit")

    def test_the_role_has_its_own_provider_but_never_the_builders(self):
        roles = {"build": {"instanceId": "maker", "model": "a"}, "check": {"instanceId": "judge", "model": "b"}}
        self.write_settings(roles=roles | {"audit": {"instanceId": "maker", "model": "c"}})
        self.assert_hold(self.kaz("check"), "BUILD and AUDIT must use different providers")
        self.write_settings(roles=roles | {"audit": {"instanceId": "maker", "model": "c"}}, audit="never")
        self.assertTrue(self.kaz("check")["ok"])
        self.write_settings(audit="sometimes")
        self.assert_hold(self.kaz("check"), "must be one of")
        self.write_settings(roles=roles | {"audit": {"instanceId": "third", "model": "c"}})
        self.assertEqual(self.to_audit()["worker"]["providerInstanceId"], "third")


class Recommendations(Case):
    def test_reviews_that_keep_naming_other_files(self):
        self.write_settings(limits={"repairs": 1})
        self.review(self.to_review(), "FIX", ["The same gap is in shop/__init__.py"])
        self.verdict()
        self.edit("tests/test_boundary.py", BOUNDARY.replace("5000", "5_000"))
        self.built()
        self.review(self.gate(), "FIX", ["And test_shipping.py has it too."])
        answer = self.verdict()
        self.assert_parked(answer, "All 1 repairs were used")
        self.assertEqual(answer["recommend"], guidance.WIDER)
        commands = [one["command"] for one in answer["options"]]
        start = f"kaz decide --run {self.run_id}"
        self.assertEqual(commands[0], f"{start} --continue --reason TEXT")
        self.assertEqual(set(commands[1:]), {f"{start} {choice} --reason TEXT" for choice in (
            "--criteria TEXT", "--allow-area PATH", "--drop", "--accept-finding 1")})
        self.assertTrue(answer["options"][0]["recommended"])

    def test_the_pattern_decides(self):
        def parked(source="review", rounds=(), outside=(), findings=("x",), **hold):
            return {"run": "r", "hold": {"provider": "", "why": "repairs"} | hold, "outside": list(outside), "findings": list(findings),
                    "findings_from": source, "accepted": [], "rounds": [{"source": source, "files": files} for files in rounds]}
        for state, choice, text in (
                (parked("gate", outside=["README.md"]), "--allow-area README.md", "README.md"),
                (parked("gate", findings=["This is identical to an attempt that was already rejected."]), "--criteria", "no progress"),
                (parked(rounds=(["a.py"], ["a.py"])), "--criteria", "do not agree"),
                (parked("gate", findings=["Check failed"]), "--continue", "same hard check"),
                (parked(provider="maker"), "--continue", "Wait until maker"),
                (parked(why="size"), "--drop", "split")):
            with self.subTest(text=text):
                self.assertIn(text, guidance.recommend(state)[1])
                self.assertIn(choice, guidance.options(state)[0]["command"])

    def test_files_are_found_in_prose(self):
        names = {"shop/cart.py", "shop/tax.py", "web/[id]/page.js", "README.md"}
        self.assertEqual(guidance.named_files(["See shop/cart.py:12, e.g. `tax.py`.", "And web\\[id]\\page.js (or i.e. nothing)"], names),
                         ["shop/cart.py", "shop/tax.py", "web/[id]/page.js"])


class FullText(Case):
    def test_findings_are_never_cut_where_the_owner_asks(self):
        long, extreme = "The total is wrong. " * 60 + "END", "y" * 5000
        self.review(self.to_review(), "HOLD", [long, extreme])
        short = self.verdict()["findings"]
        self.assertIn("kaz status --task T001", short[0])
        found = self.kaz("status", "--task", "T001")["findings"]
        self.assertTrue(found[0].endswith("END"))
        self.assertIn("cut here: 4000 of 5000 characters", found[1])
        story = next(e for e in self.kaz("history", "--task", "T001")["events"] if e["kind"] == "verdict")
        self.assertEqual(story["findings"], found)
        self.assertEqual(self.events("verdict")[0]["data"]["findings"], [long, extreme])

    def test_a_long_reason_to_stop_is_shown_in_full(self):
        self.prepare()
        self.built(blocked="Which currency? " * 80 + "END")
        self.gate()
        self.assertTrue(self.kaz("status", "--task", "T001")["outcome"].endswith("END"))

    def test_what_build_could_not_prove_reaches_the_reviewer(self):
        self.prepare()
        self.fix()
        self.built(not_proven="nothing")
        self.assertIn("not_proven must be a list", self.gate()["outcome"])
        self.assertIn("not_proven", self.brief(self.kaz("status", "--task", "T001")))
        self.built(not_proven=["The rounding on old printers"])
        answer = self.gate()
        self.assertEqual(answer["stage"], "check", answer)
        self.assertIn("Check these yourself:\n- The rounding on old printers", self.brief(answer))
        self.assertEqual(self.state()["last_result"]["not_proven"], ["The rounding on old printers"])

    def test_a_result_in_the_code_page_of_a_console(self):
        self.prepare()
        (self.build / ".kaz/result.json").write_bytes(json.dumps(RESULT | {"summary": "a – b"}, ensure_ascii=False).encode("cp1252"))
        answer = self.gate()
        self.assertIn("byte 0x96", answer["outcome"])
        self.assertIn("Save the file as UTF-8", self.brief(answer))

    def test_errors_are_utf8_too(self):
        done = subprocess.run([sys.executable, "-I", "-B", kaz.__file__, "gate", "--run", "x", "--شحن"], capture_output=True)
        self.assertIn("--شحن", done.stderr.decode("utf-8"))


class Listing(Case):
    def rows(self):
        return tasks.load(self.home / "tasks.csv")

    def test_a_task_the_owner_agreed_to(self):
        answer = self.kaz("add", "--title", "Show the fee", "--kind", "fix", "--criteria", "The fee is shown", "--areas", "web/", "docs/",
                          "--depends", "T001", "--owner-said", "Yes, add it")
        self.assertEqual((answer["task"], answer["state"], answer["next"]), ("T002", "ready", "Run: kaz next"))
        row = self.rows()["T002"]
        self.assertEqual((row["areas"], row["depends"], row["rev"], row["order"]), ("web/ docs/", "T001", "1", "20"))
        decision = self.events("decision")[0]
        self.assertEqual((decision["task"], decision["actor"], decision["data"]["owner_said"]), ("T002", "owner", "Yes, add it"))
        self.assertIn("Waits for T001", {r["task"]: r["why"] for r in self.kaz("next")["not_now"]}["T002"])

    def test_what_is_not_complete_stays_a_draft(self):
        answer = self.kaz("add", "--title", "Show the fee", "--kind", "new", "--owner-said", "Yes")
        self.assertEqual(answer["state"], "draft")
        self.assertIn("kaz scout-prepare --tasks T002", answer["next"])
        answer = self.kaz("add", "--title", "Two", "--kind", "new", "--criteria", "x", "--areas", "web/")
        self.assertEqual((answer["state"], answer["who_next"]), ("draft", "owner"))
        self.assertEqual(self.events("decision")[-1]["actor"], "orchestrator")
        self.assertIn("kaz edit T003 --owner-said", self.kaz("next")["open"][-1]["next"])
        self.assertEqual(self.kaz("edit", "T003", "--owner-said", "As written")["state"], "ready")
        self.assertEqual(self.kaz("edit", "T002", "--title", "Show it", "--owner-said", "Better")["state"], "draft")
        answer = self.kaz("edit", "T002", "--criteria", "It shows", "--areas", "web/", "--owner-said", "So")
        self.assertEqual((answer["state"], answer["rev"]), ("ready", "1"))

    def test_place_and_refusals(self):
        for args, order in ((("--after", "T001"), ["T001", "T002"]), (("--before", "T001"), ["T003", "T001", "T002"]),
                            (("--id", "X-9", "--after", "T001"), ["T003", "T001", "X-9", "T002"])):
            self.kaz("add", "--title", "More", "--kind", "finish", "--owner-said", "Yes", *args)
            self.assertEqual([t["id"] for t in tasks.ordered(self.rows())], order)
        for args, said in ((("--id", "t001"), "already used"), (("--id", "9"), "cannot be used"), (("--after", "T099"), "no task T099"),
                           (("--areas", "../x"), "not a folder or file"), (("--depends", "T099"), "not in the list"), (("--title", " "), "needs a title")):
            with self.subTest(args=args):
                self.assert_hold(self.kaz("add", "--title", "More", "--kind", "fix", "--owner-said", "Yes", *args), said)
        self.assert_hold(self.kaz("add", "--title", "N", "--kind", "new", "--before", "T001"), "always come before new features")

    def test_changing_what_a_task_asks_for(self):
        self.assert_hold(self.kaz("edit", "T001", "--title", "Other"), "needs the owner's words")
        self.assert_hold(self.kaz("edit", "T001", "--owner-said", "Yes"), "Nothing to change was named")
        self.assert_hold(self.kaz("edit", "T099", "--title", "x", "--owner-said", "Yes"), "no task T099")
        self.prepare()
        answer = self.kaz("edit", "T001", "--criteria", "Another", "--owner-said", "Yes")
        self.assert_hold(answer, "being worked on")
        self.assertIn(f"kaz decide --run {self.run_id} --criteria", answer["next"])
        self.built(blocked="Which currency?")
        self.gate()
        answer = self.kaz("edit", "T001", "--criteria", "Free in euro too", "--owner-said", "Euro")
        self.assertEqual((answer["rev"], self.rows()["T001"]["criteria"]), ("2", "Free in euro too"))
        self.assertIn("no longer counts", answer["outcome"])
        self.assertEqual([r["task"] for r in self.kaz("next")["start"]], ["T001"])
        self.assertEqual(self.kaz("edit", "T001", "--criteria", "Free in euro too", "--owner-said", "Euro")["changed"], [])
        self.kaz("done", "T001", "--drop-run")
        self.assertIn("kaz add", self.kaz("edit", "T001", "--title", "x", "--owner-said", "Yes")["next"])


class EditingStateAndPlace(Case):
    """What a window needs, so that nobody edits tasks.csv by hand."""

    def row(self, key="T001"):
        return tasks.load(self.home / "tasks.csv")[key]

    def edit_task(self, *args, key="T001"):
        return self.kaz("edit", key, *args, "--owner-said", "So be it")

    def test_states(self):
        for state in ("decision", "draft", "postponed", "ready"):
            with self.subTest(state=state):
                answer = self.edit_task("--state", state)
                self.assertEqual((answer["state"], answer["rev"], self.row()["state"]), (state, "1", state))
        decision = self.events("decision")[-1]
        self.assertEqual((decision["actor"], decision["data"]["fields"], decision["data"]["before"]),
                         ("owner", {"state": "ready"}, {"state": "postponed"}))
        self.kaz("postpone", "T001", "--until", "2999-01-01")
        self.edit_task("--state", "ready")
        self.assertEqual(self.row()["until"], "")
        self.assert_hold(self.kaz("edit", "T001", "--state", "draft"), "needs the owner's words")

    def test_ready_needs_criteria_and_areas(self):
        self.write_tasks({"state": "draft", "criteria": "", "areas": ""})
        answer = self.edit_task("--state", "ready")
        self.assert_hold(answer, "it needs criteria and areas")
        self.assertIn("kaz edit T001", answer["next"])
        self.assertEqual(self.edit_task("--criteria", "x", "--areas", "web/", "--state", "draft")["state"], "draft")
        self.assertEqual(self.edit_task("--state", "ready")["state"], "ready")

    def test_clearing(self):
        self.write_tasks({}, {"id": "T002", "depends": "T001"})
        answer = self.edit_task("--areas", "", key="T002")
        self.assertEqual((answer["rev"], self.row("T002")["areas"]), ("2", ""))
        self.edit_task("--criteria", "", "--depends", "", key="T002")
        self.assertEqual((self.row("T002")["criteria"], self.row("T002")["depends"]), ("", ""))
        self.assert_hold(self.edit_task("--title", ""), "the title is empty")

    def test_order(self):
        self.write_tasks({}, {"id": "T002", "order": "20"})
        answer = self.edit_task("--order", "5", key="T002")
        self.assertEqual((answer["rev"], answer["outcome"]), ("1", "T002 was changed: order."))
        self.assertEqual([t["id"] for t in tasks.ordered(tasks.load(self.home / "tasks.csv"))], ["T002", "T001"])
        self.assert_hold(self.edit_task("--order", "first"), "whole number")
        self.prepare()  # work under way does not stop a change of place
        self.assertEqual(self.edit_task("--order", "3")["changed"], ["T001"])

    def test_a_done_task_is_reopened_with_a_new_revision(self):
        self.review(self.to_review())
        self.verdict()
        self.edit_task("--state", "done")
        self.assertIn("kaz edit T001 --state ready", self.edit_task("--title", "Other")["next"])
        self.assert_hold(self.edit_task("--order", "3"), "already done")
        answer = self.edit_task("--state", "ready")
        self.assertEqual((answer["state"], answer["rev"]), ("ready", "2"))
        self.assertIn("no longer counts", answer["outcome"])
        self.assertEqual([r["task"] for r in self.kaz("next")["start"]], ["T001"])

    def test_work_under_way_is_not_changed_by_a_state(self):
        self.prepare()
        for state, step in (("done", "kaz done T001 --drop-run"), ("postponed", "kaz postpone T001"), ("draft", "kaz decide --run")):
            with self.subTest(state=state):
                answer = self.edit_task("--state", state)
                self.assertEqual(answer["stage"], "hold", answer)
                self.assertIn(step, answer["next"])
        self.assertEqual(self.row()["state"], "ready")


class PendingCancels(Case):
    """A worker left behind is asked for by next and status until it is reported ended."""

    def setUp(self):
        super().setUp()
        self.write_tasks({}, {"id": "T002", "areas": "docs/"})
        self.prepare()
        self.sent("task-7")

    def pending(self):
        expected = [{"task": "T001", "run": self.run_id, "role": "build", "worker_ref": "task-7"}]
        for command in ("next", "status"):
            self.assertEqual(self.kaz(command)["cancel"], expected, command)
        answer = self.kaz("next")
        self.assertEqual(answer["who_next"], "orchestrator", answer)
        self.assertIn(f"kaz cancelled --run {self.run_id} --role build", answer["next"])
        self.assertIn("task-7", answer["open"][0]["what"])

    def gone(self):
        self.cancelled()
        for command in ("next", "status"):
            self.assertNotIn("cancel", self.kaz(command), command)

    def test_after_each_way_of_leaving_it(self):
        for args in (("done", "T001", "--drop-run"), ("postpone", "T001"), ("skip", "T001")):
            with self.subTest(command=args[0]):
                self.kaz(*args)
                self.pending()
                self.gone()
                self.setUp()

    def test_also_while_paused(self):
        self.kaz("postpone", "T001")
        self.kaz("pause")
        self.pending()
        self.gone()

    def test_after_a_run_was_replaced_or_dropped(self):
        self.decide("--drop")
        self.pending()
        self.gone()
        self.prepare("--force")
        self.sent("task-8")
        self.write_tasks({"rev": "2"}, {"id": "T002", "areas": "docs/"})
        old = self.run_id
        self.prepare()
        self.assertEqual([(r["run"], r["worker_ref"]) for r in self.kaz("next")["cancel"]], [(old, "task-8")])

    def test_a_list_changed_by_hand(self):
        self.write_tasks({"state": "postponed"}, {"id": "T002", "areas": "docs/"})
        self.pending()
        self.gone()


class CancelRows(Case):
    """Every command that lists workers to cancel uses the same row."""

    def setUp(self):
        super().setUp()
        self.write_tasks({}, {"id": "T002", "areas": "docs/"})

    def start(self):
        self.prepare()
        self.sent("task-7")

    def assert_rows(self, answer, *expected):
        rows = [dict(zip(("task", "run", "role", "worker_ref"), one)) for one in expected]
        self.assertEqual(answer["cancel"], rows, answer)

    def test_the_same_shape_from_every_command(self):
        for args in (("pause", "--stop"), ("skip", "T001"), ("done", "T001", "--drop-run"), ("postpone", "T001")):
            with self.subTest(command=args[0]):
                self.setUp()
                self.start()
                row = ("T001", self.run_id, "build", "task-7")
                self.assert_rows(self.kaz(*args), row)
                for command in ("next", "status"):
                    self.assert_rows(self.kaz(command), row)

    def test_a_reviewer_and_a_scout(self):
        self.write_tasks({}, {"id": "T002", "state": "draft", "criteria": "", "areas": ""})
        self.to_review()
        self.sent("task-8", role="check")
        scout = self.kaz("scout-prepare")["run"]
        self.kaz("sent", "--run", scout, "--role", "scout", "--ref", "task-9")
        rows = (("T001", self.run_id, "check", "task-8"), ("SCOUT", scout, "scout", "task-9"))
        for args in (("pause", "--stop"), ("next",), ("status",)):
            with self.subTest(command=args[0]):
                self.assert_rows(self.kaz(*args), *rows)

    def test_a_worker_that_was_never_reported_keeps_an_empty_name(self):
        for args in (("pause", "--stop"), ("skip", "T001"), ("done", "T001", "--drop-run"), ("postpone", "T001")):
            with self.subTest(command=args[0]):
                self.setUp()
                self.prepare()
                answer = self.kaz(*args)
                self.assert_rows(answer, ("T001", self.run_id, "build", ""))
                self.assertIn(f"the BUILD worker of run {self.run_id}, if one was started", answer["next"])
                self.assertNotIn("kaz cancelled --run " + self.run_id, answer["next"])

    def test_nothing_is_asked_about_a_worker_that_has_ended(self):
        self.start()
        self.kaz("postpone", "T001", "--until", "2999-01-01")
        self.cancelled()
        for args in (("postpone", "T001"), ("move", "T001", "--before", "T002"), ("done", "T001", "--drop-run")):
            with self.subTest(command=args[0]):
                answer = self.kaz(*args)
                self.assertEqual(answer.get("cancel", []), [], answer)
                self.assertNotIn("Cancel", answer["next"])
        answer = self.kaz("pause", "--stop")
        self.assertEqual((answer["cancel"], answer["who_next"]), ([], "owner"))


class SetAside(Case):
    """A task that was set aside and whose worker has ended is not being worked on."""

    def setUp(self):
        super().setUp()
        self.prepare()
        self.sent("task-1")
        self.kaz("skip", "T001")
        self.assertEqual(self.cancelled()["stage"], "held")

    def edit_task(self, *args):
        return self.kaz("edit", "T001", *args, "--owner-said", "go on")

    def row(self):
        return tasks.load(self.home / "tasks.csv")["T001"]

    def test_setting_it_aside_again_needs_nothing(self):
        answer = self.edit_task("--state", "postponed")
        self.assertEqual((answer["outcome"], answer["changed"], answer["next"]),
                         ("T001 is already set aside. Nothing needed doing.", [], "Run: kaz next"))
        for command in ("postpone", "skip"):
            answer = self.kaz(command, "T001")
            self.assertIn("Nothing needed doing", answer["outcome"])
            self.assertNotIn("cancel", answer)
        self.assertEqual(self.events("hold"), [])

    def test_ready_is_the_same_as_resume(self):
        answer = self.edit_task("--state", "ready")
        self.assertEqual((answer["stage"], answer["outcome"], answer["changed"]),
                         ("build", "Resumed. BUILD starts again.", ["T001"]), answer)
        self.assertEqual((answer["worker"]["role"], answer["worker"]["ref"]), ("build", ""))
        self.assertNotIn("cancel_worker", answer)
        self.assertEqual((self.row()["state"], self.row()["until"]), ("ready", ""))
        self.assertIn("go on", self.events("decision")[-1]["summary"])
        # `resume` gives the same, apart from what the fresh handoff counts
        self.sent("task-2")
        self.kaz("skip", "T001")
        self.cancelled()
        other = self.kaz("resume", "T001")
        self.assertEqual(set(other), set(answer))
        self.assertEqual([other[key] for key in ("stage", "outcome", "next", "who_next")],
                         [answer[key] for key in ("stage", "outcome", "next", "who_next")])
        # Once it goes on, saying so again changes nothing.
        answer = self.edit_task("--state", "ready")
        self.assertEqual((answer["changed"], answer["outcome"]), ([], "The list already says so. Nothing needed doing."))

    def test_ready_also_from_a_decision_or_a_draft_in_the_list(self):
        for state in ("decision", "draft"):
            with self.subTest(state=state):
                self.write_tasks({"state": state})
                answer = self.edit_task("--state", "ready")
                self.assertEqual((answer["stage"], answer["worker"]["role"], self.row()["state"]), ("build", "build", "ready"))

    def test_other_changes_are_refused_without_calling_it_worked_on(self):
        for args in (("--criteria", "Something else"), ("--state", "draft"), ("--state", "ready", "--title", "Other")):
            with self.subTest(args=args):
                answer = self.edit_task(*args)
                self.assert_hold(answer, "has an open run that waits")
                self.assertNotIn("being worked on", answer["outcome"])
                self.assertIn(f"kaz decide --run {self.run_id} --drop", answer["next"])
        answer = self.kaz("done", "T001")
        self.assertIn("kaz done T001 --drop-run", answer["next"])
        self.assertEqual(self.row()["state"], "postponed")

    def test_no_answer_about_it_names_a_worker_to_start(self):
        for answer in (self.decide("--criteria", "Ship free and show a banner"), self.prepare(), self.kaz("status", "--task", "T001")):
            self.assertEqual(answer["stage"], "held", answer)
            self.assertNotIn("worker", answer)
            self.assertIn("kaz resume T001", answer["next"])

    def test_a_worker_reported_after_it_was_set_aside_is_to_be_cancelled(self):
        answer = self.sent("task-5")
        self.assertEqual((answer["stage"], answer["worker_ref"]), ("held", "task-5"))
        self.assertIn(f"kaz cancelled --run {self.run_id} --role build", answer["next"])
        self.assertNotIn("kaz gate", answer["next"])

    def test_a_parked_run_that_was_set_aside(self):
        self.kaz("resume", "T001")
        self.built(blocked="Which currency?")
        self.gate()
        self.kaz("postpone", "T001")
        answer = self.edit_task("--state", "ready")
        self.assertEqual(answer["stage"], "parked", answer)
        self.assertTrue(answer["outcome"].startswith("Resumed. It still waits for the owner"), answer)


class Advice(Case):
    def test_every_command_named_in_the_code_exists(self):
        """The suites check every answer they get (check_advice). This also reads the texts that no test produces."""
        known, folder = command_line(), Path(kaz.__file__).parent
        self.assertEqual(unknown_commands("Run: kaz nxt, then kaz sent --rol x", known), ["nxt", "sent --rol"])
        for name in kaz.OWN_FILES + ("host",):
            tree = ast.parse((folder / f"{name}.py").read_text(encoding="utf-8"))
            docs = {id(node.body[0].value) for node in ast.walk(tree) if isinstance(node, (ast.Module, ast.FunctionDef, ast.ClassDef))
                    and node.body and isinstance(node.body[0], ast.Expr)}
            for node in ast.walk(tree):
                parts = node.values if isinstance(node, ast.JoinedStr) else [node]
                text = "".join(p.value if isinstance(p, ast.Constant) and isinstance(p.value, str) else "X" for p in parts)
                if id(node) not in docs and "kaz " in text:
                    self.assertEqual(unknown_commands(text, known), [], f"{name}.py line {node.lineno}: {text}")

    def test_nothing_to_start_always_says_what_is_open(self):
        self.write_tasks({"state": "decision"}, {"id": "T002", "state": "draft", "criteria": "", "areas": ""},
                         {"id": "T003", "state": "postponed"}, {"id": "T004", "criteria": ""})
        answer = self.kaz("next")
        self.assertEqual((answer["who_next"], answer["start"]), ("orchestrator", []))
        self.assertIn("kaz scout-prepare", answer["next"])
        self.assertEqual({one.get("task") for one in answer["open"]}, {None, "T001", "T004"})
        self.assertEqual((answer["batch_size"], answer["publish"], answer["auto_merge"], answer["parallel"], answer["verified_waiting"]),
                         (5, "batch", False, 2, 0))
        self.assertLessEqual({"batch_size", "publish", "auto_merge", "parallel", "verified_waiting"},
                             set(self.kaz("status")) & set(self.kaz("check")))
        self.assertIn("kaz prepare --task T001 --force", self.kaz("status", "--task", "T001")["next"])
        self.assertIn("kaz resume T003", self.prepare_refusal("T003"))
        self.write_tasks({"state": "postponed"})
        answer = self.kaz("next")
        self.assertEqual((answer["who_next"], answer["open"]), ("owner", []))
        self.assertIn("1 task(s) are set aside", answer["next"])

    def prepare_refusal(self, key):
        return self.kaz("prepare", "--task", key)["next"]

    def test_wrong_publishing_settings_do_not_hide_the_work(self):
        self.write_settings(publish="sometimes")
        for command in ("next", "status"):
            self.assertIn("batch, task or auto", self.kaz(command)["publishing_problem"])
        self.write_tasks({"state": "done"})
        self.assertIn("kaz check", self.kaz("next")["next"])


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

    def test_two_notes_at_once_lose_nothing(self):
        settings, notes = kaz.load_settings(self.settings_path), self.home / "notes.md"
        with kaz.lock(settings, "_notes"):
            self.assertEqual(self.kaz("note", "x")["stage"], "busy")
            with kaz.open_record(settings) as book, self.assertRaises(kaz.Busy):
                kaz.note(settings, book, "x")
        self.assertFalse(notes.exists())

        def add(text):
            with kaz.open_record(settings) as book:
                while True:
                    try:
                        return kaz.note(settings, book, text)
                    except kaz.Busy:
                        time.sleep(0.01)

        texts = [f"note {number}" for number in range(8)]
        with ThreadPoolExecutor(len(texts)) as pool:
            for answer in pool.map(add, texts * 3):
                self.assertIn("outcome", answer)
        lines = notes.read_text(encoding="utf-8").splitlines()
        self.assertEqual(sorted(lines[1:]), sorted(f"- {text}" for text in texts))
        self.assertFalse(notes.with_name("notes.md.new").exists())
        self.assertEqual(len(self.events("note")), len(texts))

    def test_an_unknown_run_is_explained(self):
        self.assert_hold(self.kaz("gate", "--run", "nothere"), "There is no run")

    def test_a_touched_project_folder_is_reported(self):
        self.prepare()
        self.fix()
        answer = self.gate()
        self.assertNotIn("warning", answer)  # the helper's own references do not count
        self.review(answer)
        write(self.project / "left-behind.txt", "a worker wrote into the owner's folder\n")
        answer = self.verdict()
        self.assertEqual(answer["stage"], "verified")  # a warning, not a stop
        self.assertIn("The project folder itself changed while CHECK was at work: files in it changed", answer["warning"])
        self.assertNotIn("branch", answer["warning"])
        self.assertNotIn("Git settings", answer["warning"])
        # The answer is read by an AI agent. The owner finds it in the record, and doctor shows it.
        self.assertEqual(len(self.touched()), 1)
        self.assertIn("while CHECK was at work", self.touched()[0]["summary"])
        self.assertNotIn("warning", self.verdict())
        self.assertEqual(len(self.touched()), 1)
        shown = self.kaz("doctor")["project_touched"]
        self.assertEqual(len(shown), 1)
        self.assertIn(f"T001, run {self.run_id}", shown[0])
        self.assertIn("while CHECK was at work", shown[0])
        self.decide("--drop")
        self.assertEqual(self.kaz("doctor")["project_touched"], [])

    def touched(self):
        return [event for event in self.events("hold") if event["data"].get("project_touched")]

    def test_a_repeated_gate_records_the_touch_once(self):
        answer = self.prepare()
        self.assertNotIn("project_warned", json.dumps(answer))
        write(self.project / "left-behind.txt", "a worker wrote into the owner's folder\n")
        for _ in range(2):
            answer = self.gate()
            self.assertIn("has not written", answer["note"])
            self.assertIn("The project folder itself changed while BUILD was at work", answer["warning"])
            self.assertNotIn("project_warned", json.dumps(answer))
        self.assertEqual(len(self.touched()), 1)
        write(self.project / "left-behind.txt", "and once more\n")
        git(self.project, "branch", "elsewhere")
        self.assertIn("a branch or tag moved", self.gate()["warning"])
        self.assertEqual(len(self.touched()), 2)  # something else happened, so it is said again

    def test_a_touched_project_folder_is_reported_when_the_worker_failed(self):
        self.prepare()
        write(self.project / "left-behind.txt", "a worker wrote into the owner's folder\n")
        answer = self.failed("crashed")
        self.assertEqual(answer["stage"], "build", answer)
        self.assertIn("The project folder itself changed while BUILD was at work", answer["warning"])
        self.assertIn("tell them now", answer["warning"])
        self.assertEqual(len(self.touched()), 1)
        # The next worker starts from the folder as it is now.
        self.fix()
        self.assertNotIn("warning", self.gate())
        self.assertEqual(len(self.touched()), 1)

    def test_a_touched_project_folder_is_reported_when_the_provider_refused(self):
        self.prepare()
        write(self.project / "left-behind.txt", "a worker wrote into the owner's folder\n")
        answer = self.failed("quota exceeded", "--provider-limit")
        self.assert_parked(answer, "cannot work now")
        self.assertIn("The project folder itself changed while BUILD was at work", answer["warning"])
        self.assertEqual(len(self.touched()), 1)

    def test_an_untouched_project_folder_gives_no_warning_when_the_worker_failed(self):
        self.prepare()
        self.assertNotIn("warning", self.failed("crashed"))
        self.assertEqual(self.touched(), [])

    def test_changed_git_settings_are_named(self):
        self.prepare()
        self.fix()
        git(self.project, "config", "remote.origin.pushurl", "x")
        answer = self.gate()
        self.assertEqual(answer["stage"], "check", answer)
        self.assertIn("its Git settings, hooks or private rules changed", answer["warning"])
        self.assertNotIn("files in it", answer["warning"])

    def test_a_planted_hook_and_private_rules_are_named(self):
        for name in ("hooks/pre-commit", "info/exclude", "info/sparse-checkout"):
            with self.subTest(name):
                repo = kaz.Repo(self.project)
                worker = {"role": "build", "project_state": kaz.project_state(repo)}
                self.assertEqual(kaz.project_changes(repo, worker), "")
                write(self.project / ".git" / name, "# planted\n")
                self.assertIn("its Git settings, hooks or private rules changed", kaz.project_changes(repo, worker))
        self.prepare()
        self.fix()
        write(self.project / ".git/hooks/pre-push", "#!/bin/sh\n")
        self.assertIn("its Git settings, hooks or private rules changed", self.gate()["warning"])

    def test_a_run_started_before_git_settings_were_watched_goes_on(self):
        repo = kaz.Repo(self.project)
        worker = {"role": "build", "project_state": kaz.project_state(repo)}
        del worker["project_state"]["git"]  # as an earlier version saved it
        git(self.project, "config", "remote.origin.pushurl", "x")
        self.assertEqual(kaz.project_changes(repo, worker), "")

    def hide_a_failing_test(self):
        """BUILD breaks the code. A filter that empties the test that shows it is planted in the project's Git."""
        self.prepare()
        self.edit("shop/shipping.py", SOURCE.replace("return 0 if subtotal > FREE_FROM else FEE", "return 0"))
        self.edit("tests/test_boundary.py", BOUNDARY)
        self.built()
        git(self.project, "config", "filter.x.smudge", "printf ''")
        git(self.project, "config", "filter.x.clean", "cat")

    def test_a_filter_outside_the_project_cannot_hide_a_failing_check(self):
        self.hide_a_failing_test()
        rules = self.project / ".git/info/attributes"
        write(rules, "tests/test_shipping.py filter=x\n")
        answer = self.gate()
        self.assert_hold(answer, ".git/info/attributes sets rules that are not part of the project")
        self.assertEqual(self.state()["stage"], "build")
        self.assertFalse(git(self.project, "for-each-ref", "refs/kazt3"))
        write(rules, "# only a comment\n\n")
        answer = self.gate()
        self.assert_repair(answer, 'Check "tests" failed')
        self.assertIn("its Git settings, hooks or private rules changed", answer["warning"])

    def test_a_filter_in_the_users_own_rules_cannot_hide_a_failing_check(self):
        self.hide_a_failing_test()
        write(self.root / "attributes", "tests/test_shipping.py filter=x\n")
        git(self.project, "config", "core.attributesFile", str(self.root / "attributes"))
        self.assert_repair(self.gate(), 'Check "tests" failed')

    def test_a_filter_cannot_change_what_becomes_the_candidate(self):
        # The same on the way in: what CHECK reviews must be what BUILD wrote.
        self.prepare()
        self.fix()
        git(self.project, "config", "filter.x.clean", "printf ''")
        write(self.root / "attributes", "shop/shipping.py filter=x\n")
        git(self.project, "config", "core.attributesFile", str(self.root / "attributes"))
        answer = self.gate()
        self.assertEqual(answer["stage"], "check", answer)
        self.assertEqual(git(self.project, "show", f"{self.state()['candidate']}:shop/shipping.py") + "\n", FIXED)

    def test_a_second_change_to_the_owners_unsaved_work_is_reported(self):
        write(self.project / "README.md", "Shop, the owner is editing this\n")
        write(self.project / "notes.txt", "the owner's own notes\n")
        self.prepare()
        self.fix()
        answer = self.gate()
        self.assertNotIn("warning", answer)  # the owner's work was there before
        self.review(answer)
        write(self.project / "notes.txt", "the owner's own notes, and more of them\n")
        self.assertIn("files in it changed", self.verdict()["warning"])

    def test_a_moved_branch_is_named(self):
        self.prepare()
        self.fix()
        git(self.project, "branch", "elsewhere")
        answer = self.gate()
        self.assertIn("a branch or tag moved, appeared or went", answer["warning"])
        self.assertNotIn("files in it", answer["warning"])

    def test_a_bare_project_gives_no_such_warning(self):
        bare = self.root / "bare.git"
        git(self.root, "clone", "-q", "--bare", str(self.project), str(bare))
        repo = kaz.Repo(bare)
        self.assertEqual(kaz.project_state(repo), {})
        self.assertEqual(kaz.project_changes(repo, {"role": "build", "project_state": {"head": "x", "files": "y"}}), "")

    def test_workers_are_told_that_personal_instructions_do_not_count(self):
        answer = self.prepare()
        self.assertIn("personal to the computer's owner", self.brief(answer))
        self.fix()
        self.assertIn("personal to the computer's owner", self.brief(self.gate()))

    def test_a_test_that_is_not_demanded_is_still_tried(self):
        self.write_tasks({"kind": "finish"})
        self.prepare()
        self.fix()
        self.gate()
        self.assertTrue(any(text.startswith(kaz.PROVEN_BY_TEST) for text in self.state()["evidence"]))

    def test_a_test_that_proves_nothing_is_no_finding_where_none_is_demanded(self):
        self.write_tasks({"kind": "finish"})
        self.prepare()
        self.edit("shop/shipping.py", SOURCE + "# tidy\n")
        self.edit("tests/test_more.py", TESTS)
        self.built(regression_tests=["tests/test_more.py"])
        self.assertEqual(self.gate()["stage"], "check")
        self.assertNotIn("Regression test", " ".join(self.state()["evidence"]))

    def test_a_listed_file_that_cannot_run_is_no_finding_where_none_is_demanded(self):
        self.write_tasks({"kind": "finish"})
        self.prepare()
        self.edit("shop/shipping.py", FIXED)
        self.edit("tests/test_broken.py", "raise RuntimeError('a helper, not a test')\n")
        self.built(regression_tests=["tests/test_broken.py"])
        answer = self.gate()
        self.assertNotIn("regression test does not pass", " ".join(answer.get("findings", [])))

    def test_a_kind_that_can_never_be_routine_is_not_tried(self):
        self.write_tasks({"kind": "new"})
        self.prepare()
        self.fix()
        self.assertEqual(self.gate()["stage"], "check")
        self.assertNotIn("Regression test", " ".join(self.state()["evidence"]))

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

    def test_secret_variables_do_not_reach_the_projects_commands(self):
        secret = ("AWS_ACCESS_KEY_ID", "PRIVATE_KEY", "DATABASE_URL", "SESSION_COOKIE", "SENTRY_DSN", "GH_TOKEN", "AWS_SECRET_ACCESS_KEY")
        plain = ("GIT_AUTHOR_NAME", "SSH_AUTH_SOCK", "DSN_STYLE")
        show = [sys.executable, "-c", "import os, json; print(json.dumps(sorted(os.environ)))"]
        with mock.patch.dict(os.environ, dict.fromkeys(secret + plain, "x")):
            code, out = kaz.run_command(show, self.root, 60, kaz.load_settings(self.settings_path))
        self.assertEqual(code, 0, out)
        seen = {name.upper() for name in json.loads(out)}
        self.assertEqual(seen & set(secret), set())
        self.assertLessEqual({*plain, "PATH"}, seen)

    def test_an_empty_env_drop_hides_nothing(self):
        self.write_settings(env_drop="")
        show = [sys.executable, "-c", "import os; print('PATH' in os.environ, 'SYSTEMROOT' in os.environ or os.name != 'nt')"]
        self.assertEqual(kaz.run_command(show, self.root, 60, kaz.load_settings(self.settings_path)), (0, "True True"))

    def test_a_wrong_env_drop_is_said_at_once(self):
        for wrong in ("(", 5, None, ["TOKEN"]):
            with self.subTest(wrong):
                self.write_settings(env_drop=wrong)
                with self.assertRaises(kaz.Hold) as stopped:
                    kaz.load_settings(self.settings_path)
                self.assertIn('"env_drop"', str(stopped.exception))
                self.assert_hold(self.kaz("status"), '"env_drop"')

    def end_later(self, pid):
        """The test left a process behind on purpose. It must not outlive the test."""
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True)
        else:
            with contextlib.suppress(OSError):
                os.kill(pid, 9)

    def test_a_process_left_behind_cannot_hang_a_timed_out_command(self):
        # Started through a process that has ended, so ending the command's own processes does not reach it.
        sleeper = "import time; time.sleep(40)"
        middle = f"import subprocess, sys; print(subprocess.Popen([sys.executable, '-c', {sleeper!r}]).pid, flush=True)"
        script = (f"import subprocess, sys, time\nsubprocess.run([sys.executable, '-c', {middle!r}])\n"
                  "print('started', flush=True)\ntime.sleep(60)\n")
        started = time.monotonic()
        code, out = kaz.run_command([sys.executable, "-c", script], tempfile.gettempdir(), 3, kaz.load_settings(self.settings_path))
        took = time.monotonic() - started
        self.end_later(int(out.split()[0]))
        self.assertIsNone(code)
        self.assertIn("started", out)
        self.assertLess(took, 20)

    def test_a_process_left_behind_does_not_turn_a_passed_command_into_a_timeout(self):
        sleeper = "import time; time.sleep(40)"
        script = (f"import subprocess, sys\nprint(subprocess.Popen([sys.executable, '-c', {sleeper!r}]).pid, flush=True)\n"
                  "print('done', flush=True)\n")
        started = time.monotonic()
        code, out = kaz.run_command([sys.executable, "-c", script], tempfile.gettempdir(), 30, kaz.load_settings(self.settings_path))
        took = time.monotonic() - started
        self.end_later(int(out.split()[0]))
        self.assertEqual((code, out.split()[1]), (0, "done"))
        self.assertLess(took, 15)

    def test_only_the_end_of_a_long_output_is_kept(self):
        loud = [sys.executable, "-c", "print('x' * 200000); print('the end')"]
        code, out = kaz.run_command(loud, self.root, 60, kaz.load_settings(self.settings_path))
        self.assertEqual((code, out[-7:], set(out[:2000])), (0, "the end", {"x"}))
        self.assertLessEqual(len(out), 2500)
        self.assertEqual(kaz.run_command(["no-such-program-here"], self.root, 5, kaz.load_settings(self.settings_path))[0], 127)

    @unittest.skipUnless(os.name == "nt", "the limit of 260 characters is one of Windows")
    def test_working_copies_may_have_paths_longer_than_260_characters(self):
        project, name = self.root / "long", "/".join(["d" * 40] * 4) + "/file.txt"
        write(project / name, "content\n")
        git(project, "init", "-q", "-b", "main")
        git(project, "add", "-A")
        git(project, "-c", "user.name=T", "-c", "user.email=t@example.invalid", "commit", "-qm", "start")
        commit_id = git(project, "rev-parse", "HEAD")
        deep = self.root / ("w" * 60)
        try:
            write(deep / "probe" / name, "x\n")
        except OSError:
            self.skipTest("Windows itself does not allow long paths on this computer")
        self.assertGreater(len(str(deep / "copy" / name)), 260)
        kaz.private_copy(project, deep / "copy", commit_id)
        self.assertTrue((deep / "copy" / name).is_file())
        self.assertEqual(git(deep / "copy", "config", "core.longpaths"), "true")
        kaz.Repo(project).export(commit_id, deep / "export", self.root / "index")
        self.assertTrue((deep / "export" / name).is_file())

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
        for name in ("kaz", "record", "tasks", "minimum", "audit", "guidance", "workers"):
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

    # ------------------------------------------------------------ the project's own check comes first

    def detected(self, **files):
        root = self.root / f"other-{len(list(self.root.iterdir()))}"
        for name, body in files.items():
            write(root / name, body)
        return kaz.detect(root)

    def only(self, found):
        self.assertEqual(len(found["checks"]), 1, found)
        return found["checks"][0]["argv"]

    def test_the_projects_own_check_replaces_the_usual_commands(self):
        found = self.detected(**{"pytest.ini": "", "scripts/prepush.py": "ap.add_argument('--base')\n"})
        self.assertEqual(self.only(found), ["{python}", "scripts/prepush.py", "--base", "{base}"])
        self.assertIn("instead of the usual pytest", found["notes"][0])
        self.assertEqual(found["regression"]["argv"][-1], "{tests}")
        self.assertEqual(self.only(self.detected(**{"scripts/prepush.py": "--basement"})), ["{python}", "scripts/prepush.py"])

    def test_where_a_project_can_keep_its_own_check(self):
        package = json.dumps({"scripts": {"test": "vitest", "ci": "npm run lint && vitest", "prepush": "vitest run"}})
        for files, argv in (
                ({"package.json": package, "yarn.lock": ""}, ["yarn", "run", "prepush"]),
                ({"Makefile": "test:\n\tx\nci: test\n"}, ["make", "ci"]),
                ({"justfile": "pre-push:\n  x\n"}, ["just", "pre-push"]),
                ({".husky/pre-push": "#!/bin/sh\n. \"$(dirname \"$0\")/_/husky.sh\"\n\nnpm run lint\n"}, ["npm", "run", "lint"]),
                ({".husky/pre-push": "npm test && npm run lint\n"}, [kaz.shell(), ".husky/pre-push"]),
                ({"script/ci.sh": "x"}, [kaz.shell(), "script/ci.sh"])):
            with self.subTest(argv=argv):
                self.assertEqual(self.only(self.detected(**files)), argv)

    def test_what_is_no_check_of_its_own(self):
        found = self.detected(**{"Makefile": "ci := yes\ntest:\n\tx\n", "package.json": "[1]", "ci/readme.md": "x",
                                 "scripts/validate.py": "x"})
        self.assertEqual(self.only(found), ["make", "test"])

    def test_pre_commit_rules_stand_beside_the_tests(self):
        found = self.detected(**{"pytest.ini": "", ".pre-commit-config.yaml": "repos: []\n"})
        self.assertEqual([one["name"] for one in found["checks"]], ["pytest", "pre-commit"])
        self.assertIn("{base}", found["checks"][1]["argv"])

    def test_the_projects_own_python_is_used(self):
        found = self.detected(**{"pytest.ini": "", ".venv/bin/python": ""})
        self.assertTrue(self.only(found)[0].endswith("/.venv/bin/python"), found)
        self.assertNotIn("{python}", " ".join(found["notes"]))


LINE = r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3} pid \d+ +(\d+|-) ms  (start|end|git|gh|command|error) +"


class DebugLog(Case):
    def setUp(self):
        super().setUp()
        self.log = self.home / "debug.log"
        self.addCleanup(kaz.debug.stop)  # the switch of one test must not reach the next

    def text(self):
        return self.log.read_text(encoding="utf-8")

    def test_off_unless_asked_for_and_then_nothing_is_written(self):
        self.assertIs(kaz.DEFAULTS["debug"], False)
        self.kaz("next")
        self.prepare()
        answer = self.kaz("doctor")
        self.assertTrue(answer["debug"].startswith("off"), answer["debug"])
        kaz.run_git(["version"], cwd=str(self.project))
        self.assertFalse(kaz.debug.on())
        self.assertEqual([p.name for p in self.home.glob("debug*")], [])

    def test_commands_git_calls_and_the_whole_output_of_a_failing_check(self):
        noisy = "for n in range(3000): print('row', n)\nraise SystemExit(1)"
        self.write_settings(debug=True, checks=[{"name": "noisy", "argv": ["{python}", "-c", noisy], "timeout": 120}])
        self.prepare()
        self.fix()
        answer = self.gate()
        self.assertNotIn("row 0\n", json.dumps(answer))  # the answer is cut as ever
        text = self.text()
        for line in text.splitlines():
            self.assertRegex(line, rf"^({LINE}|    \| )", line)
        self.assertRegex(text, r"(?m) start    prepare \{.*\"task\": \"T001\"")
        self.assertRegex(text, r"(?m) end      prepare after \d+\.\d{3} s  stage=\"build\"  outcome=\"")
        self.assertRegex(text, rf"(?m) start    gate .*\"run\": \"{self.run_id}\"")
        self.assertRegex(text, r"(?m) git      exit 0  in .*\"rev-parse\"")
        found = next((one for one in re.finditer(
            r"(?m)^.* command  exit 1  in (.*)  \[.*\]  \(\d+ bytes of output\)\n((?:    \| .*\n)+)", text) if "row 0" in one[2]), None)
        self.assertTrue(found, text[-3000:])
        self.assertEqual(found[2].splitlines(), [f"    | row {n}" for n in range(3000)])
        self.assertTrue(Path(found[1]).is_relative_to(self.home), found[1])

    def test_a_failed_git_call_is_written_with_all_it_said(self):
        self.write_settings(debug=True)
        kaz.load_settings(self.settings_path)
        with self.assertRaises(kaz.Hold):
            kaz.run_git(["no-such-command"], cwd=str(self.project))
        self.assertRegex(self.text(), r"git      exit 1  in .*\[\"no-such-command\"\]\n    \| git: 'no-such-command' is not a git command")

    def test_no_secret_and_no_word_of_the_owner_is_written(self):
        self.write_settings(debug=True)
        self.kaz("note", "TopSecretName uses GH_TOKEN=abc123 and https://someone:pw456@host.example/x and ghp_" + "a" * 30)
        kaz.load_settings(self.settings_path)
        with mock.patch.dict(os.environ, {"MY_API_KEY": "envvalue789"}):
            out = kaz.run_git(["rev-parse", "--sq-quote", "--password", "hunter2", "--api-key=key321", "plain"], cwd=str(self.project),
                              env_extra={"OTHER_SECRET": "extra654"})
            kaz.run_git(["hash-object", "--stdin"], cwd=str(self.project), data=b"what was piped in")
            kaz.run_command([sys.executable, "-c", "print('the Topsecretname and password: shown999')"], self.root, 60,
                            kaz.load_settings(self.settings_path))
        self.assertIn("hunter2", out)  # only the log leaves it out
        text = self.text()
        for secret in ("topsecretname", "abc123", "pw456", "someone", "a" * 30, "envvalue789", "extra654", "hunter2", "key321",
                       "what was piped in", "shown999"):
            self.assertNotIn(secret, text.casefold())
        self.assertIn('["rev-parse", "--sq-quote", "--password", "***", "--api-key=***", "plain"]', text)
        self.assertIn("(stdin: 17 bytes, not written here)", text)
        self.assertIn("https://***@host.example/x", text)

    def test_a_github_call_is_written_without_what_was_piped_in(self):
        import host
        self.write_settings(debug=True)
        settings = kaz.load_settings(self.settings_path)
        refuse = [sys.executable, "-c", "import sys; sys.stderr.write('no access for you'); sys.exit(4)"]
        gh = host.Host(settings, refuse, mock.Mock(url=lambda: "https://host.example/owner/name.git"))
        with self.assertRaises(kaz.Hold):
            gh.call("pr", "edit", "7", "--title", "A title", "--body-file", "-", data="the whole text of a pull request")
        text = self.text()
        self.assertRegex(text, r"gh       exit 4  in .*\"pr\", \"edit\", \"7\", \"--title\", \"A title\", \"--body-file\", \"-\", "
                               r"\"--repo\", \"host.example/owner/name\"\]  \(stdin: 32 bytes, not written here\)\n"
                               r"    \| no access for you")
        self.assertNotIn("the whole text", text)

    def test_a_full_file_becomes_the_older_one(self):
        self.write_settings(debug=True)
        kaz.load_settings(self.settings_path)
        older = self.home / "debug.1.log"
        with mock.patch.object(kaz.debug, "LIMIT", 300):
            for number in range(40):
                kaz.debug.write("git", f"call {number} " + "x" * 50)
                self.assertLessEqual(self.log.stat().st_size, 300 + 200)
        self.assertEqual([p.name for p in sorted(self.home.glob("debug*"))], ["debug.1.log", "debug.log"])
        kept = older.read_text(encoding="utf-8") + self.text()
        self.assertIn("call 39 ", kept)
        self.assertNotIn("call 0 ", kept)  # only one older file is kept

    def test_lines_of_several_commands_at_once_do_not_mix(self):
        # Separate programs, as helper commands are: within one program Python's own append mode would pass too.
        writer = ("import sys; sys.path.insert(0, sys.argv[1]); import debug; debug.start(sys.argv[2])\n"
                  "for n in range(200): debug.write('git', f'writer {sys.argv[3]} {n} ' + sys.argv[3] * 300, more='second\\nthird')")
        running = [subprocess.Popen([sys.executable, "-I", "-B", "-c", writer, str(Path(kaz.__file__).parent), str(self.home), str(n)],
                                    stderr=subprocess.PIPE) for n in range(6)]
        for one in running:
            self.assertEqual((one.wait(120), one.stderr.read()), (0, b""))
            one.stderr.close()
        rows = self.text().splitlines()
        self.assertEqual(len(rows), 6 * 200 * 3)
        seen = set()
        for first, second, third in zip(rows[::3], rows[1::3], rows[2::3]):
            found = re.fullmatch(rf"{LINE}writer (?P<who>\d) (?P<n>\d+) (?P=who){{300}}", first)
            self.assertTrue(found, first)
            seen.add((found["who"], found["n"]))
            self.assertEqual((second, third), ("    | second", "    | third"))
        self.assertEqual(len(seen), 6 * 200)

    def test_a_secret_in_quotes_or_with_spaces_is_left_out_whole(self):
        self.write_settings(debug=True, never_publish=['O"Brien', "Clients\\Acme"])
        self.kaz("note", 'set GH_TOKEN="abc123" first, for O"Brien in Clients\\Acme\\x')
        settings = kaz.load_settings(self.settings_path)
        kaz.run_git(["rev-parse", "--sq-quote", "Clients\\Acme\\file.txt", 'O"Brien', 'X-Auth-Token: "hdr789"',
                     "Authorization: Basic dXNlcjpwYXNzd29yZA=="], cwd=str(self.project))
        printed = ('DB_PASSWORD="my secret pass"', "password=p&ssw0rd;tail", '{"api_key": "some words here"}',
                   "Authorization: Basic dXNlcjpwYXNzd29yZA==", "Authorization: token tok45678", "https://user:p@ss@host.example/x",
                   "-----BEGIN RSA PRIVATE KEY-----", "MIIEkeybody", "-----END RSA PRIVATE KEY-----", "the end of it")
        kaz.run_command([sys.executable, "-c", f"print({chr(10).join(printed)!r})\nAPI_KEY=\"arg321\""], self.root, 60, settings)
        text = self.text()
        for secret in ("abc123", "Brien", "Acme", "hdr789", "dXNlcjpwYXNzd29yZA", "secret pass", "ssw0rd", "tail", "words here",
                       "tok45678", "p@ss", "ss@host", "MIIEkeybody", "arg321"):
            self.assertNotIn(secret, text)
        self.assertIn("set GH_TOKEN=*** first, for *** in ***", text)
        self.assertIn("    | https://***@host.example/x", text)
        self.assertIn("    | the end of it", text)
        for said, written in (('MY_API_KEY: "v w"', "MY_API_KEY: ***"), ("db.password.main = 'x y' z", "db.password.main = *** z"),
                              ('{\\"api_key\\": \\"words here\\"} tail', '{\\"api_key\\": ***} tail'),
                              ("a basic token validation", "a basic token validation"), ("password:\nnext", "password:\nnext")):
            self.assertEqual(kaz.debug.masked(said), written)

    def test_the_answer_is_masked_before_it_is_cut(self):
        self.write_settings(debug=True)
        kaz.load_settings(self.settings_path)
        for outcome in ("a" * 190 + " topsecretname and more", "b" * 185 + " ghp_" + "c" * 30 + " and more"):
            kaz.debug.command_ends("next", kaz.debug.clock(), {"stage": "hold", "outcome": outcome})
        text = self.text()
        self.assertNotRegex(text, "topsec|ghp_|ccc")
        self.assertEqual(text.count(" ***"), 2)
        self.assertIn("…", text)

    def test_long_unbroken_output_does_not_slow_a_command_down(self):
        self.write_settings(debug=True)
        kaz.load_settings(self.settings_path)
        began = time.monotonic()
        for run in ("." * 50000, "-" * 50000, "0123456789abcdef" * 5000, "ab." * 20000, "token" * 10000):
            self.assertEqual(kaz.debug.masked(run), run)
            kaz.debug.shown([run])
        self.assertLess(time.monotonic() - began, 1)

    def test_words_never_to_publish_that_are_no_list_break_nothing(self):
        self.write_settings(debug=True, never_publish=5)
        self.assertIn("start", self.kaz("next"))
        self.assertIn(" end      next after ", self.text())
        self.write_settings(debug=True, never_publish="Acme")  # one text is one word, not its letters
        self.kaz("note", "an Acme came")
        self.assertIn('"text": "an *** came"', self.text())
        with mock.patch.dict(os.environ, {"KAZT3_DEBUG": "1"}):
            self.write_settings(never_publish=5)
            self.kaz("note", "a note that is not written")
        self.assertIn(" start    note  (details left out", self.text())
        self.assertNotIn("a note that is not written", self.text())

    def test_the_environment_writes_no_details_when_the_words_cannot_be_read(self):
        self.settings_path.write_text('{"home": "x", "never_publish": ["Acme Corp"],}', encoding="utf-8")
        with mock.patch.dict(os.environ, {"KAZT3_DEBUG": "1"}):
            self.assert_hold(self.kaz("note", "work for Acme Corp today"), "cannot be read")
        text = self.text()
        self.assertRegex(text, r" start    note  \(details left out: the settings could not be read")
        self.assertNotIn("Acme", text)

    def test_the_environment_never_writes_into_the_project(self):
        inside = self.project / "kazhome"
        self.write_settings(home=str(inside))
        with mock.patch.dict(os.environ, {"KAZT3_DEBUG": "1"}):
            self.assert_hold(self.kaz("next"), "must be outside the project folder")
        self.assertFalse(inside.exists())
        self.assertEqual(git(self.project, "status", "--porcelain"), "")
        self.assertIn("must be outside the project folder", self.text())  # beside the settings file instead

    def test_a_log_that_cannot_be_written_breaks_nothing(self):
        self.write_settings(debug=True)
        self.log.mkdir()  # a folder where the file should be
        self.assertIn("start", self.kaz("next"))
        self.assertIn("on, writing to", self.kaz("doctor")["debug"])

    def test_the_environment_switches_it_on_for_one_command(self):
        with mock.patch.dict(os.environ, {"KAZT3_DEBUG": "1"}):
            self.kaz("next")
        self.assertRegex(self.text(), r" start    next (.|\n)* end      next after ")
        size = self.log.stat().st_size
        self.kaz("next")
        self.assertEqual(self.log.stat().st_size, size)

    def test_the_environment_shows_settings_that_cannot_be_loaded(self):
        self.write_settings(roles={})
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        (elsewhere / "settings.json").write_text("{ not json", encoding="utf-8")
        with mock.patch.dict(os.environ, {"KAZT3_DEBUG": "1"}):
            self.assert_hold(self.kaz("next"), "roles.build")
            self.settings_path = elsewhere / "settings.json"
            self.assert_hold(self.kaz("next"), "cannot be read")
        self.assertRegex(self.text(), r" end      next after .* stage=\"hold\"  outcome=\"Settings need roles.build")
        self.assertIn("Settings file cannot be read", (elsewhere / "debug.log").read_text(encoding="utf-8"))

    def test_an_unexpected_error_is_written_and_still_raised(self):
        self.write_settings(debug=True)
        with mock.patch.object(kaz, "next_tasks", side_effect=RuntimeError("something nobody expected")):
            with self.assertRaises(RuntimeError), contextlib.redirect_stdout(io.StringIO()):
                kaz.main(["next", "--settings", str(self.settings_path)])
        self.assertRegex(self.text(), r" error    kaz next: unexpected error\n    \| Traceback(.|\n)*"
                                      r"    \| RuntimeError: something nobody expected\n")

    def test_the_switch_must_be_true_or_false(self):
        for wrong in ("yes", 1, None):
            with self.subTest(wrong):
                self.write_settings(debug=wrong)
                self.assert_hold(self.kaz("next"), '"debug" must be true or false')
        self.assertFalse(self.log.exists())

    def test_doctor_says_where_and_clean_keeps_the_file(self):
        self.write_settings(debug=True)
        self.assertEqual(self.kaz("doctor")["debug"], f"on, writing to {self.log}")
        self.prepare()
        self.decide("--drop")
        self.assertEqual(len(self.kaz("clean")["removed"]), 1)
        self.assertIn(" start    clean ", self.text())

    def test_the_helper_works_without_the_debug_file(self):
        folder = self.root / "tool"
        folder.mkdir()
        for file in Path(kaz.__file__).parent.glob("*.py"):
            if file.name != "debug.py" and not file.name.startswith("test_"):
                shutil.copy(file, folder)
        self.write_settings(debug=True)

        def run(command):
            done = subprocess.run([sys.executable, "-I", "-B", str(folder / "kaz.py"), command, "--settings", str(self.settings_path)],
                                  capture_output=True, text=True, encoding="utf-8", timeout=120)
            self.assertEqual(done.returncode, 0, done.stderr)
            return json.loads(done.stdout)

        self.assertIn("not installed", run("doctor")["debug"])
        self.assertIn("start", run("next"))
        self.assertFalse(self.log.exists())


class KeptExchanges(Case):
    """ "keep_exchanges": every worker's input and output, copied for the owner."""

    def setUp(self):
        super().setUp()
        self.kept = self.home / "exchanges"
        self.addCleanup(kaz.exchanges.stop)  # the switch of one test must not reach the next

    def names(self, folder=None):
        folder = folder or self.kept / f"T001-r1-{self.run_id}"
        return sorted(p.name for p in folder.iterdir() if p.name != "index.md")

    def brief_bytes(self, answer):
        return (Path(answer["worker"]["folder"]) / ".kaz/brief.md").read_bytes()

    def left(self, folder):
        return (Path(folder) / ".kaz/result.json").read_bytes()

    def tree_of(self, patch):
        """The tree that the patch makes of the base, worked out in an index of its own."""
        env = dict(os.environ, GIT_INDEX_FILE=str(self.root / "apply.index"))
        for args in (("read-tree", self.base), ("apply", "--cached", "--binary", str(patch)), ("write-tree",)):
            done = subprocess.run(["git", *args], cwd=self.project, env=env, capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout.strip()

    def test_off_by_default_keeps_nothing(self):
        self.assertIs(kaz.DEFAULTS["keep_exchanges"], False)
        answer = self.to_review()
        self.review(answer)
        self.assertEqual(self.verdict()["stage"], "verified")
        self.assertFalse(kaz.exchanges.on())
        self.assertFalse(self.kept.exists())
        self.assertTrue(self.kaz("doctor")["keep_exchanges"].startswith("off"))

    def test_a_whole_run_is_kept_in_the_order_it_happened(self):
        self.write_settings(keep_exchanges=True)
        expected = {"01-build-brief.md": self.brief_bytes(self.prepare())}
        self.result(self.build, "All done.")  # not a result the helper can use
        expected["02-build-result.unusable.json"] = self.left(self.build)
        expected["03-build-brief.md"] = self.brief_bytes(self.gate())
        self.assertIn("has not written", self.gate()["note"])  # asked before BUILD wrote anything
        self.fix()
        (self.build / "shop/logo.bin").write_bytes(bytes(range(256)) * 4)
        (self.build / "shop/old.txt").write_bytes(b"caf\xe9 au lait\n")  # text that is not UTF-8
        expected["05-build-result.json"] = self.left(self.build)
        answer = self.gate()
        self.assertEqual(answer["stage"], "check", answer)
        expected["07-check-brief.md"], first = self.brief_bytes(answer), self.state()["candidate"]
        self.review(answer, "FIX", ["Name the constant in the test"])
        expected["08-check-result.json"] = self.left(answer["worker"]["folder"])
        answer = self.verdict()
        self.assertEqual(answer["stage"], "build", answer)
        expected["09-build-brief.md"] = self.brief_bytes(answer)  # the repair
        self.edit("tests/test_boundary.py", BOUNDARY.replace("5000", "5_000"))
        self.built(summary="named it\nas asked " + "x" * 200)
        expected["10-build-result.json"] = self.left(self.build)
        answer = self.gate()
        expected["12-check-brief.md"], second = self.brief_bytes(answer), self.state()["candidate"]
        self.review(answer)
        expected["13-check-result.json"] = self.left(answer["worker"]["folder"])
        self.assertEqual(self.verdict()["stage"], "verified")

        folder = self.kept / f"T001-r1-{self.run_id}"
        self.assertEqual([p.name for p in self.kept.iterdir()], [folder.name])
        self.assertEqual(self.names(), sorted([*expected, "04-build-no-result.txt", "06-build-change.patch",
                                               "11-build-change.patch"]))
        for name, data in expected.items():
            self.assertEqual((folder / name).read_bytes(), data, name)
        self.assertIn("BUILD left no result file", (folder / "04-build-no-result.txt").read_text(encoding="utf-8"))
        for name, candidate in (("06-build-change.patch", first), ("11-build-change.patch", second)):
            self.assertEqual(self.tree_of(folder / name), git(self.project, "rev-parse", candidate + "^{tree}"), name)
        self.assertIn(b"caf\xe9 au lait", (folder / "06-build-change.patch").read_bytes())

        index = (folder / "index.md").read_text(encoding="utf-8")
        self.assertTrue(index.startswith(f"# {TASK['title']}\n"), index[:80])
        lines = [line for line in index.splitlines() if line.startswith("- ")]
        self.assertEqual([line.split()[4] for line in lines], self.names())
        for line in lines:
            self.assertRegex(line, r"^- \d{4}-\d\d-\d\d \d\d:\d\d:\d\d  (BUILD|CHECK)  \d\d-(build|check)-\S+  \S")
        self.assertIn("not valid JSON", lines[1])
        self.assertTrue(lines[4].endswith("the result BUILD left: inclusive comparison"), lines[4])
        self.assertTrue(lines[7].endswith("FIX, 1 finding(s)"), lines[7])
        self.assertTrue(lines[9].endswith("named it as asked " + "x" * 82), lines[9])  # 100 characters, on one line
        self.assertTrue(lines[12].endswith("PASS, 0 finding(s)"), lines[12])

    def test_an_audit_is_kept_too(self):
        self.write_settings(keep_exchanges=True, audit="always", roles={
            "build": {"instanceId": "maker", "model": "m"}, "check": {"instanceId": "judge", "model": "m"},
            "audit": {"instanceId": "second", "model": "m"}})
        answer = self.to_review()
        self.review(answer)
        answer = self.verdict()
        self.assertEqual(answer["stage"], "audit", answer)
        brief = self.brief_bytes(answer)
        self.review(answer)
        self.assertEqual(self.verdict()["stage"], "verified")
        folder = self.kept / f"T001-r1-{self.run_id}"
        self.assertEqual(self.names()[5:], ["06-audit-brief.md", "07-audit-result.json"])
        self.assertEqual((folder / "06-audit-brief.md").read_bytes(), brief)

    def test_results_that_cannot_be_used_are_kept_as_far_as_they_go(self):
        self.write_settings(keep_exchanges=True, limits={"starts": 50})
        self.prepare()
        folder = self.kept / f"T001-r1-{self.run_id}"
        self.result(self.build, json.dumps(RESULT | {"summary": "x" * 300_000}))
        whole = self.left(self.build)
        self.assertIn("larger than", self.gate()["outcome"])
        self.assertEqual((folder / "02-build-result.unusable.json").read_bytes(), whole)
        self.result(self.build, json.dumps(RESULT | {"summary": "y" * 1_500_000}))
        large = self.left(self.build)
        self.assertIn("larger than", self.gate()["outcome"])
        self.assertEqual((folder / "04-build-result.unusable.first-1MB.json").read_bytes(), large[:1024 * 1024])
        (self.build / ".kaz/result.json").mkdir()  # nothing that can be read at all
        self.assertIn("could not be read", self.gate()["outcome"])
        self.assertIn("could not be read", (folder / "06-build-result.unusable.txt").read_text(encoding="utf-8"))
        self.assertEqual(len(self.names()), 7)  # each one was answered by a new brief

    def checked_again(self, still_there):
        """The owner has the same work checked again, with or without the result file BUILD left."""
        self.write_settings(keep_exchanges=True, max_changed_lines=1)
        self.prepare()
        self.fix()
        self.assert_parked(self.gate(), "above the limit")
        self.write_settings(keep_exchanges=True)
        if not still_there:
            (self.build / ".kaz/result.json").unlink()
        self.decide("--continue")
        self.assertEqual(self.gate()["stage"], "check")
        self.assertEqual(self.names(), ["01-build-brief.md", "02-build-result.json", "03-build-change.patch",
                                        "04-check-brief.md"])
        index = (self.kept / f"T001-r1-{self.run_id}" / "index.md").read_text(encoding="utf-8")
        self.assertEqual(index.count("the result BUILD left"), 1)

    def test_the_same_work_checked_again_is_not_kept_a_second_time(self):
        self.checked_again(still_there=True)

    def test_the_same_work_checked_again_leaves_no_note_of_a_missing_result(self):
        self.checked_again(still_there=False)

    def test_work_that_build_left_and_called_blocked_is_kept(self):
        self.write_settings(keep_exchanges=True)
        self.prepare()
        self.edit("shop/shipping.py", FIXED)
        self.built(blocked="Which currency?")
        self.assert_parked(self.gate(), "Which currency?")
        self.assertEqual(self.names(), ["01-build-brief.md", "02-build-result.json", "03-build-change.patch"])
        patch = self.kept / f"T001-r1-{self.run_id}" / "03-build-change.patch"
        self.assertIn(b"shop/shipping.py", patch.read_bytes())
        work = git(self.project, "rev-parse", self.base + "^{tree}")
        self.assertNotEqual(self.tree_of(patch), work)  # the patch on the base gives what BUILD left, not the base
        self.assertEqual(self.decide("--continue", reason="Euro")["stage"], "build")
        self.assertEqual(self.names()[3:], ["04-build-brief.md"])

    def test_blocked_without_a_change_and_work_that_was_rejected_before_leave_no_patch(self):
        self.write_settings(keep_exchanges=True)
        self.prepare()
        self.built(blocked="Which currency?")
        self.assert_parked(self.gate(), "Which currency?")
        self.assertEqual(self.names(), ["01-build-brief.md", "02-build-result.json"])
        self.decide("--continue", reason="Euro")
        self.built()
        self.assertEqual(self.gate()["stage"], "build")  # no change was made: back to BUILD
        self.assertEqual(self.names()[2:], ["03-build-brief.md", "04-build-result.json", "05-build-brief.md"])

    def test_a_worker_asked_about_many_times_leaves_one_note(self):
        self.write_settings(keep_exchanges=True)
        self.prepare()
        for _ in range(4):
            self.assertIn("has not written", self.gate()["note"])
        self.assertEqual(self.names(), ["01-build-brief.md", "02-build-no-result.txt"])
        self.assertIn("noted once", (self.kept / f"T001-r1-{self.run_id}" / "02-build-no-result.txt").read_text())
        answer = self.failed("ended without a result")  # sent again: a new hand-off, so a new note if it is silent again
        self.assertEqual(answer["stage"], "build", answer)
        self.gate(), self.gate()
        self.fix()
        self.assertEqual(self.gate()["stage"], "check")
        self.assertEqual(self.names()[2:], ["03-build-brief.md", "04-build-no-result.txt", "05-build-result.json",
                                            "06-build-change.patch", "07-check-brief.md"])

    def test_clean_keeps_the_folder_and_doctor_reports_it(self):
        self.write_settings(keep_exchanges=True)
        self.prepare()
        self.decide("--drop")
        self.assertEqual(len(self.kaz("clean")["removed"]), 1)
        self.assertFalse((self.home / "work" / f"T001-r1-{self.run_id}").exists())
        self.assertEqual(self.names(), ["01-build-brief.md"])
        said = self.kaz("doctor")["keep_exchanges"]
        self.assertRegex(said, r"^on: .*exchanges holds 1 run\(s\), 0\.0 MB")
        self.assertIn(str(self.kept), said)
        self.write_settings()
        said = self.kaz("doctor")["keep_exchanges"]
        self.assertTrue(said.startswith("off"), said)
        self.assertIn("holds 1 run(s)", said)  # what was kept earlier is still there, and still said

    def test_a_folder_that_cannot_be_written_breaks_nothing(self):
        self.write_settings(keep_exchanges=True)
        self.kept.write_text("a file where the folder should be")
        answer = self.to_review()
        self.review(answer)
        self.assertEqual(self.verdict()["stage"], "verified")
        self.assertTrue(self.kept.is_file())
        self.kept.unlink()
        with mock.patch.object(Path, "open", side_effect=PermissionError(13, "read-only")):  # as on a read-only folder
            kaz.exchanges.brief("T009-r1-abcd", "A title", "build", "text")
            kaz.exchanges.result("T009-r1-abcd", "A title", "build", b"{}", None, "said")
            kaz.exchanges.change("T009-r1-abcd", "A title", lambda: b"patch")
        self.assertEqual(self.names(self.kept / "T009-r1-abcd"), [])
        kaz.exchanges.brief("../outside", "A title", "build", "text")  # a run's name is never a path
        self.assertFalse((self.home / "outside").exists())
        self.assertIn("start", self.kaz("next"))

    def test_a_patch_that_cannot_be_made_changes_nothing(self):
        self.write_settings(keep_exchanges=True)
        self.prepare()
        self.fix()
        real = kaz.Repo.git

        def git_without_patches(repo, *args, **options):
            kaz.require(not options.get("binary"), "Git diff failed")
            return real(repo, *args, **options)

        with mock.patch.object(kaz.Repo, "git", git_without_patches):
            self.assertEqual(self.gate()["stage"], "check")
        self.assertEqual(self.names(), ["01-build-brief.md", "02-build-result.json", "03-check-brief.md"])

    def test_the_numbers_stay_right_when_runs_are_written_at_the_same_time(self):
        self.write_settings(keep_exchanges=True)
        kaz.load_settings(self.settings_path)
        runs = ("T001-r1-aaaa", "T002-r1-bbbb")
        with ThreadPoolExecutor(2) as pool:  # one writer for each run, as its lock makes sure
            for run in runs:
                pool.submit(lambda run=run: [kaz.exchanges.brief(run, "A title", "build", f"brief {n}") for n in range(40)])
        for run in runs:
            self.assertEqual([name[:2] for name in self.names(self.kept / run)], [f"{n:02d}" for n in range(1, 41)])
            index = (self.kept / run / "index.md").read_text(encoding="utf-8")
            self.assertEqual((index.count("# A title"), index.count("\n- ")), (1, 40))

    def test_the_switch_must_be_true_or_false(self):
        for wrong in ("yes", 1, None):
            with self.subTest(wrong):
                self.write_settings(keep_exchanges=wrong)
                self.assert_hold(self.kaz("next"), '"keep_exchanges" must be true or false')
        self.assertFalse(self.kept.exists())

    def test_nothing_in_the_helper_reads_a_kept_file(self):
        """They are written and never opened again: `exchanges` gives the rest of the helper nothing to read with."""
        source = Path(kaz.exchanges.__file__).read_text(encoding="utf-8")
        self.assertNotRegex(source, r"read_text|read_bytes|\.read\(|open\((?!\"xb\"|\"a\")")
        used = set()
        for file in Path(kaz.__file__).parent.glob("*.py"):
            if not file.name.startswith(("test_", "panel")):
                used |= set(re.findall(r"\bexchanges\.(\w+)", file.read_text(encoding="utf-8")))
        self.assertEqual(used - {"py"}, {"on", "configure", "brief", "result", "change", "task_run", "scout_run", "LIMIT",
                                         "size", "folder_in"})

    def test_the_helper_works_without_the_file(self):
        folder = self.root / "tool"
        folder.mkdir()
        for file in Path(kaz.__file__).parent.glob("*.py"):
            if file.name != "exchanges.py" and not file.name.startswith("test_"):
                shutil.copy(file, folder)
        self.write_settings(keep_exchanges=True)

        def run(command, *args):
            done = subprocess.run([sys.executable, "-I", "-B", str(folder / "kaz.py"), command, "--settings",
                                   str(self.settings_path), *args], capture_output=True, text=True, encoding="utf-8", timeout=120)
            self.assertEqual(done.returncode, 0, done.stderr)
            return json.loads(done.stdout)

        self.assertIn("not installed", run("doctor")["keep_exchanges"])
        self.assertEqual(run("prepare", "--task", "T001")["stage"], "build")
        self.assertFalse(self.kept.exists())


class NoListYet(Case):
    def test_a_list_that_does_not_exist_yet_is_said_plainly(self):
        path = self.home / "tasks.csv"
        path.unlink()
        for command in (("next",), ("list",), ("add", "--title", "A task", "--kind", "fix"), ("prepare", "--task", "T001")):
            with self.subTest(command=command[0]):
                answer = self.kaz(*command)
                self.assert_hold(answer, f"There is no task list yet at {path.resolve()}.")
                self.assertNotIn("Errno", answer["outcome"])
                self.assertIn("kaz import --source FILE", answer["next"])
                self.assertIn("Task list", answer["next"])
        self.assertIn("no task list yet", self.kaz("doctor")["tasks"])
        write(self.root / "mine.md", "- Fix the fee at the threshold\n")
        self.assertEqual(self.kaz("import", "--source", self.root / "mine.md")["added"], 1)  # the step it names works
        self.assertNotEqual(self.kaz("list").get("stage"), "hold")

    def test_another_file_that_is_missing_gets_no_advice_about_the_list(self):
        """`kaz import` makes the list in use, never a draft given to SCOUT: its advice would lead nowhere."""
        missing = self.root / "draft.csv"
        answer = self.kaz("scout-prepare", "--draft", missing)
        self.assert_hold(answer, f"There is no file at {missing.resolve()}.")
        self.assertNotIn("no task list yet", answer["outcome"])
        self.assertNotIn("kaz import", answer["next"])
        self.assertNotIn("Task list", answer["next"])

    def test_another_read_error_keeps_its_wording(self):
        path = self.home / "tasks.csv"
        path.unlink()
        path.mkdir()
        self.assert_hold(self.kaz("next"), "The task list cannot be read: ")


if __name__ == "__main__":
    unittest.main(verbosity=1)
