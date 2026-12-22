"""Offline tests for the native helper. Real Git and real test runs, no T3 and no AI.
A "worker" here is the test editing files in the working copy, as a real BUILD would."""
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

SOURCE = "FREE_FROM = 5000\nFEE = 500\n\n\ndef shipping_fee(subtotal):\n    return 0 if subtotal > FREE_FROM else FEE\n"
TESTS = ("import unittest\nfrom shop.shipping import shipping_fee\n\n\nclass Fee(unittest.TestCase):\n"
         "    def test_below(self):\n        self.assertEqual(shipping_fee(4999), 500)\n\n"
         "    def test_above(self):\n        self.assertEqual(shipping_fee(6000), 0)\n")
BOUNDARY = ("import unittest\nfrom shop.shipping import shipping_fee\n\n\nclass Boundary(unittest.TestCase):\n"
            "    def test_exact(self):\n        self.assertEqual(shipping_fee(5000), 0)\n")
HEADER = "id,title,kind,order,rev,state,areas,criteria,depends,risk,value,impact,effort\n"
ROW = "T001,Free shipping at the threshold,fix,10,1,ready,shop/,Orders at exactly the threshold ship free,,normal,High,Fees,XS\n"
GOOD = json.dumps({"summary": "inclusive comparison", "regression_tests": ["tests/test_boundary.py"]})


def git(repo, *args):
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


class Native(unittest.TestCase):
    def setUp(self):
        temp = tempfile.mkdtemp(prefix="kaz-test-")
        self.addCleanup(shutil.rmtree, temp, onerror=kaz._force_remove)
        self.root = Path(temp)
        self.project = self.root / "project"
        for name, body in (("shop/__init__.py", ""), ("shop/shipping.py", SOURCE), ("tests/__init__.py", ""),
                           ("tests/test_shipping.py", TESTS), ("README.md", "Shop\n"), ("ci/build.yml", "steps: []\n")):
            path = self.project / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body, encoding="utf-8", newline="\n")
        git(self.project, "init", "-q", "-b", "main")
        git(self.project, "add", "-A")
        git(self.project, "-c", "user.name=T", "-c", "user.email=t@example.invalid", "commit", "-qm", "start")
        self.base = git(self.project, "rev-parse", "HEAD")
        self.tasks = self.root / "tasks.csv"
        self.tasks.write_text(HEADER + ROW, encoding="utf-8")
        self.settings_path = self.root / "settings.json"
        self.write_settings()
        self.run_id = "run0001abcdef"

    def write_settings(self, **changes):
        py = "{python}"
        data = {
            "project": str(self.project), "tasks": str(self.tasks), "work_dir": str(self.root / "work"),
            "roles": {"build": {"instanceId": "claudeAgent", "model": "m-build"},
                      "check": {"instanceId": "codex", "model": "m-check"}},
            "checks": [{"name": "tests", "argv": [py, "-m", "unittest", "discover", "-s", "tests", "-t", "."], "timeout": 120}],
            "regression": {"argv": [py, "-m", "unittest", "{tests}"], "timeout": 120},
            "test_paths": ["tests/"], "protected": ["ci/"], "never_publish": ["topsecretname"],
        }
        data.update(changes)
        self.settings_path.write_text(json.dumps(data), encoding="utf-8")
        self.settings = kaz.load_settings(self.settings_path)

    def start(self):
        out = kaz.prepare(self.settings, {"task": "T001", "run": self.run_id})
        self.build = Path(out["agent"]["project"])
        return out

    def edit(self, name, body):
        path = self.build / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8", newline="\n")

    def fix(self):
        self.edit("shop/shipping.py", SOURCE.replace("subtotal > FREE_FROM", "subtotal >= FREE_FROM"))
        self.edit("tests/test_boundary.py", BOUNDARY)

    def gate(self, out, reply=GOOD):
        return kaz.gate(self.settings, {"ctx": out["ctx"], "reply": reply})

    def passed(self, out):
        return json.dumps({"commit": out["ctx"]["candidate"], "verdict": "PASS", "findings": []})

    # ------------------------------------------------------------ the normal path

    def test_real_fix_reaches_a_verified_candidate(self):
        out = self.start()
        self.assertEqual(out["agent"]["role"], "build")
        self.assertEqual(out["agent"]["model"], {"instanceId": "claudeAgent", "model": "m-build"})
        self.assertFalse(git(self.build, "remote"))
        self.fix()
        out = self.gate(out)
        self.assertEqual(out["agent"]["role"], "check")
        candidate = out["ctx"]["candidate"]
        self.assertIn("fails on the base and passes on the candidate", " ".join(out["ctx"]["evidence"]))
        self.assertIn(candidate, out["agent"]["brief"])
        self.assertNotIn("inclusive comparison", out["agent"]["brief"])  # reviewer never sees the builder's claim
        review = Path(out["agent"]["project"])
        self.assertEqual(git(review, "rev-parse", "HEAD"), candidate)
        done = kaz.verdict(self.settings, {"ctx": out["ctx"], "reply": self.passed(out)})["done"]
        self.assertEqual(done["status"], "verified")
        self.assertEqual(git(self.project, "rev-parse", "refs/kazt3/T001-r1"), candidate)
        self.assertEqual(git(self.project, "show", "-s", "--format=%P", candidate), self.base)
        self.assertEqual(sorted(git(self.project, "diff", "--name-only", self.base, candidate).splitlines()),
                         ["shop/shipping.py", "tests/test_boundary.py"])
        # The owner's checkout was never touched.
        self.assertEqual(git(self.project, "rev-parse", "HEAD"), self.base)
        self.assertFalse(git(self.project, "status", "--porcelain"))
        events = [json.loads(line)["event"] for line in
                  (self.root / "work/events.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(events, ["start", "candidate", "verified"])

    def test_replayed_steps_give_the_same_result(self):
        first = self.start()
        again = self.start()
        self.assertEqual(first["ctx"]["base"], again["ctx"]["base"])
        self.fix()
        ctx = json.dumps(first["ctx"])
        one = kaz.gate(self.settings, {"ctx": json.loads(ctx), "reply": GOOD})
        two = kaz.gate(self.settings, {"ctx": json.loads(ctx), "reply": GOOD})
        self.assertEqual(one["ctx"]["candidate"], two["ctx"]["candidate"])

    def test_worker_commits_and_git_settings_do_not_matter(self):
        out = self.start()
        self.fix()
        marker = self.root / "hook-ran"
        hooks = self.build / ".git/hooks"
        hooks.mkdir(exist_ok=True)
        (hooks / "pre-commit").write_text(f"#!/bin/sh\ntouch '{marker.as_posix()}'\n", newline="\n")
        git(self.build, "add", "-A")
        git(self.build, "-c", "user.name=W", "-c", "user.email=w@example.invalid", "commit", "-qm", "worker", "--no-verify")
        # Set after the worker's own commit, so only the gate could trigger it.
        git(self.build, "config", "core.fsmonitor", f"touch '{marker.as_posix()}'")
        out = self.gate(out)
        self.assertEqual(out["agent"]["role"], "check")
        self.assertFalse(marker.exists())
        self.assertEqual(git(self.project, "show", "-s", "--format=%an", out["ctx"]["candidate"]), "KazT3")

    # ------------------------------------------------------------ refusals that go back to BUILD

    def assert_repair(self, out, text):
        self.assertEqual(out["agent"]["role"], "build")
        self.assertIn(text, " ".join(out["ctx"]["feedback"]))
        self.assertNotIn("candidate", out["ctx"])

    def test_no_change(self):
        self.assert_repair(self.gate(self.start()), "No change")

    def test_outside_allowed_area(self):
        out = self.start()
        self.fix()
        self.edit("README.md", "Shop, edited\n")
        self.assert_repair(self.gate(out), "Outside the allowed areas")

    def test_protected_path(self):
        self.tasks.write_text(HEADER + ROW.replace("shop/", "shop/ ci/"), encoding="utf-8")
        out = self.start()
        self.fix()
        self.edit("ci/build.yml", "steps: [skip-tests]\n")
        self.assert_repair(self.gate(out), "Protected paths")

    def test_deleted_test(self):
        out = self.start()
        self.fix()
        (self.build / "tests/test_shipping.py").unlink()
        self.assert_repair(self.gate(out), "Existing tests were deleted")

    def test_fix_without_regression_test(self):
        out = self.start()
        self.edit("shop/shipping.py", SOURCE.replace("subtotal > FREE_FROM", "subtotal >= FREE_FROM"))
        self.assert_repair(self.gate(out, json.dumps({"summary": "x", "regression_tests": []})), "needs a regression test")

    def test_regression_test_that_passes_on_the_original(self):
        out = self.start()
        self.edit("shop/shipping.py", SOURCE.replace("subtotal > FREE_FROM", "subtotal >= FREE_FROM"))
        self.edit("tests/test_boundary.py", BOUNDARY.replace("shipping_fee(5000), 0", "shipping_fee(9000), 0"))
        self.assert_repair(self.gate(out), "passes without your change")

    def test_wrong_fix_fails_its_own_regression_test(self):
        out = self.start()
        self.edit("shop/shipping.py", SOURCE.replace("FEE = 500", "FEE = 501"))
        self.edit("tests/test_boundary.py", BOUNDARY)
        self.assert_repair(self.gate(out), "does not pass on your change")

    def test_change_that_breaks_an_existing_test(self):
        out = self.start()
        self.edit("shop/shipping.py", SOURCE.replace("subtotal > FREE_FROM else FEE", "subtotal >= FREE_FROM else 0"))
        self.edit("tests/test_boundary.py", BOUNDARY)
        self.assert_repair(self.gate(out), 'Check "tests" failed')

    def test_untracked_file_needed_by_tests_is_caught_on_a_clean_copy(self):
        out = self.start()
        self.fix()
        (self.build / ".gitignore").write_text("local_only.py\n", newline="\n")
        self.edit("shop/local_only.py", "VALUE = 1\n")
        self.edit("shop/shipping.py", "from shop.local_only import VALUE\n" + SOURCE.replace(">", ">="))
        self.tasks.write_text(HEADER + ROW.replace("shop/", "shop/ .gitignore"), encoding="utf-8")
        out["ctx"]["signature"] = kaz.signature(kaz.load_tasks(self.tasks)["T001"])
        self.assertEqual(self.gate(out)["agent"]["role"], "build")

    def test_private_word(self):
        out = self.start()
        self.fix()
        self.edit("shop/shipping.py", "# see TopSecretName notes\n" + SOURCE.replace("subtotal > FREE_FROM", "subtotal >= FREE_FROM"))
        self.assert_repair(self.gate(out), "must never be published")

    def test_bad_reply_format(self):
        out = self.start()
        self.fix()
        self.assert_repair(self.gate(out, "All done, the fix is in."), "not the single JSON object")

    def test_builder_can_say_it_is_blocked(self):
        out = self.start()
        with self.assertRaisesRegex(kaz.Hold, "already handled"):
            self.gate(out, json.dumps({"blocked": "This case is already handled in the code."}))

    def test_only_runnable_regression_files_reach_the_command(self):
        self.write_settings(regression={"argv": ["{python}", "-m", "unittest", "{tests}"], "match": ["*.py"]})
        out = self.start()
        self.fix()
        self.edit("tests/extra_case.js", "// run by another tool\n")
        reply = {"summary": "s", "regression_tests": ["tests/extra_case.js", "tests/test_boundary.py"], "blocked": ""}
        self.assertEqual(self.gate(out, reply)["agent"]["role"], "check")

    def test_interrupted_work_can_be_continued_by_a_new_run(self):
        self.start()
        self.fix()
        out = kaz.prepare(self.settings, {"task": "T001", "run": "run0002zzzzzz", "reuse": self.run_id})
        self.assertIn("earlier, interrupted attempt", out["agent"]["brief"])
        self.assertNotEqual(out["agent"]["project"], str(self.build))
        self.assertEqual(kaz.gate(self.settings, {"ctx": out["ctx"], "reply": GOOD})["agent"]["role"], "check")

    def test_repeated_attempt_and_repair_limit(self):
        out = self.start()
        self.edit("README.md", "Shop, edited\n")
        out = self.gate(out)
        self.assert_repair(out, "Outside the allowed areas")
        out = self.gate(out)
        self.assert_repair(out, "identical to an attempt")
        out = self.gate(out)
        self.assertEqual(out["ctx"]["repairs"], 3)
        with self.assertRaisesRegex(kaz.Hold, "repairs exhausted"):
            self.gate(out)

    # ------------------------------------------------------------ review

    def reviewed(self):
        out = self.start()
        self.fix()
        return self.gate(out)

    def test_reviewer_fix_returns_to_build_then_new_candidate(self):
        out = self.reviewed()
        first = out["ctx"]["candidate"]
        reply = json.dumps({"commit": first, "verdict": "FIX", "findings": ["Name the constant in the test"]})
        out = kaz.verdict(self.settings, {"ctx": out["ctx"], "reply": reply})
        self.assertEqual(out["agent"]["role"], "build")
        self.assertIn("Name the constant", out["agent"]["brief"])
        self.edit("tests/test_boundary.py", BOUNDARY.replace("5000", "5_000"))
        out = self.gate(out)
        self.assertEqual(out["agent"]["role"], "check")
        self.assertNotEqual(out["ctx"]["candidate"], first)
        self.assertTrue(out["agent"]["project"].endswith("review-1"))

    def test_reviewer_about_another_commit_is_refused(self):
        out = self.reviewed()
        reply = json.dumps({"commit": self.base, "verdict": "PASS", "findings": []})
        with self.assertRaisesRegex(kaz.Hold, "different commit"):
            kaz.verdict(self.settings, {"ctx": out["ctx"], "reply": reply})

    def test_pass_with_findings_and_prose_are_refused(self):
        out = self.reviewed()
        bad = json.dumps({"commit": out["ctx"]["candidate"], "verdict": "PASS", "findings": ["but"]})
        for reply in (bad, "PASS, looks good"):
            with self.assertRaises(kaz.Hold):
                kaz.verdict(self.settings, {"ctx": out["ctx"], "reply": reply})

    def test_reviewer_hold_stops_with_its_reason(self):
        out = self.reviewed()
        reply = json.dumps({"commit": out["ctx"]["candidate"], "verdict": "HOLD", "findings": ["Is 5000 inclusive by policy?"]})
        with self.assertRaisesRegex(kaz.Hold, "inclusive by policy"):
            kaz.verdict(self.settings, {"ctx": out["ctx"], "reply": reply})

    def test_moved_candidate_reference_is_refused(self):
        out = self.reviewed()
        git(self.project, "update-ref", "refs/kazt3/T001-r1", self.base)
        with self.assertRaisesRegex(kaz.Hold, "reference moved"):
            kaz.verdict(self.settings, {"ctx": out["ctx"], "reply": self.passed(out)})

    # ------------------------------------------------------------ list and settings

    def test_task_changed_while_running(self):
        out = self.start()
        self.fix()
        self.tasks.write_text(HEADER + ROW.replace("ship free", "ship free and show a banner"), encoding="utf-8")
        with self.assertRaisesRegex(kaz.Hold, "changed while it was running"):
            self.gate(out)

    def test_reordering_does_not_disturb_a_running_task(self):
        out = self.start()
        self.fix()
        self.tasks.write_text(HEADER + ROW.replace(",10,1,", ",99,1,"), encoding="utf-8")
        self.assertEqual(self.gate(out)["agent"]["role"], "check")

    def test_tasks_that_cannot_run(self):
        for change, reason in ((("ready", "postponed"), "not ready"), (("shop/", ""), "needs the areas"),
                               (("Orders at exactly the threshold ship free", ""), "acceptance criteria")):
            self.tasks.write_text(HEADER + ROW.replace(*change), encoding="utf-8")
            with self.assertRaisesRegex(kaz.Hold, reason):
                self.start()

    def test_same_provider_for_both_roles_is_refused(self):
        with self.assertRaisesRegex(kaz.Hold, "different providers"):
            self.write_settings(roles={"build": {"instanceId": "codex", "model": "a"},
                                       "check": {"instanceId": "codex", "model": "b"}})

    def test_start_limit(self):
        self.write_settings(limits={"starts": 1})
        out = self.start()
        self.fix()
        with self.assertRaisesRegex(kaz.Hold, "start limit"):
            self.gate(out)

    def test_size_limit_asks_the_owner(self):
        self.write_settings(max_changed_lines=2)
        out = self.start()
        self.fix()
        with self.assertRaisesRegex(kaz.Hold, "above the limit"):
            self.gate(out)

    def test_command_line_and_workflow_file(self):
        def call(*args, data=None):
            done = subprocess.run([sys.executable, "-I", "-B", str(Path(kaz.__file__)), *args],
                                  input=json.dumps(data) if data is not None else None, capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)
            return json.loads(done.stdout)
        self.assertEqual(call("check", "--settings", str(self.settings_path))["runnable"], ["T001"])
        self.assertIn("not in the list", call("prepare", "--settings", str(self.settings_path),
                                              data={"task": "NOPE", "run": self.run_id})["hold"])
        target = self.root / "kaz-task.ts"
        call("workflow", "--settings", str(self.settings_path), "--out", str(target))
        code = target.read_text(encoding="utf-8")
        self.assertNotIn('"KAZ_', code)
        self.assertIn(json.dumps(str(self.settings_path.resolve())), code)
        found = call("detect", "--project", str(self.project))
        self.assertEqual(found["checks"], [])

    def test_detect_reads_common_projects(self):
        (self.project / "pyproject.toml").write_text("[tool.pytest.ini_options]\n")
        (self.project / "package.json").write_text(json.dumps({"scripts": {"test": "vitest run"}}))
        (self.project / "pnpm-lock.yaml").write_text("")
        flows = self.project / ".github/workflows"
        flows.mkdir(parents=True)
        (flows / "ci.yml").write_text("jobs:\n  a:\n    steps:\n      - run: pnpm lint\n      - run: echo hi\n")
        found = kaz.detect(self.project)
        self.assertEqual([c["name"] for c in found["checks"]], ["pytest", "pnpm test"])
        self.assertIn("{tests}", found["regression"]["argv"])
        self.assertEqual(found["ci_hints"], ["ci.yml: pnpm lint"])


if __name__ == "__main__":
    unittest.main(verbosity=1)
