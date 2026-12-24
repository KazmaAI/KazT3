"""Offline tests for scout.py. Real Git and files in temporary folders, no T3 and no AI.

The "worker" is the test writing `.kaz/result.json`. The project is an invented lending library.
"""
import argparse
import contextlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import intake  # noqa: E402
import kaz  # noqa: E402
import record  # noqa: E402
import scout  # noqa: E402
import tasks  # noqa: E402
from test_kaz import check_advice  # noqa: E402

PROJECT = {
    "README.md": "Lending library\n", "AGENTS.md": "Use four spaces.\n", ".gitignore": "*.log\n",
    "app/loans.py": "DAYS = 14\n", "app/fines.py": "RATE = 1\n", "web/list.py": "def show():\n    return []\n",
    "ci/build.yml": "steps: []\n", "tests/test_loans.py": "import unittest\n",
}
ROW = {"kind": "fix", "rev": "1", "state": "draft", "risk": "normal"}
LIST = [
    {"id": "T001", "title": "Fines are wrong on the due day", "order": "10", "note": "Status: seen twice"},
    {"id": "T002", "title": "Show the due date", "order": "20", "criteria": "The date shows", "areas": "web/"},
    {"id": "T003", "title": "Rework how loans are renewed", "kind": "new", "order": "30", "effort": "L"},
    {"id": "T004", "title": "Already confirmed", "order": "40", "state": "ready", "criteria": "x", "areas": "web/"},
    {"id": "T005", "title": "Old work", "order": "50", "note": "Section: Done"},
    {"id": "T006", "title": "Pick a default loan period", "order": "60", "criteria": "A period is chosen"},
]


def git(repo, *args):
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


def write(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8", newline="\n")


def proposal(**changes):
    return {"coding": True, "reason": "The comparison is off by one.", "criteria": ["No fine on the due day"],
            "areas": ["app/fines.py"], "tests": ["tests/test_fines.py"], "size": "S", "split": [], "depends": [],
            "questions": [], "confidence": "high", "evidence": ["app/fines.py"]} | changes


def part(title, *areas):
    return {"title": title, "criteria": [f"{title} works"], "areas": list(areas or ["app/loans.py"])}


GOOD = {
    "T001": proposal(),
    "T003": proposal(reason="Too big for one change.", size="L", criteria=[], areas=[],
                     split=[part("Count renewals"), part("Offer renewal", "web/")],
                     depends=[{"id": "T001", "why": "fines must be right first"}]),
    "T006": proposal(coding=False, reason="This is a choice, not code.", criteria=[], areas=[], tests=[],
                     questions=["14 or 21 days?"]),
}


class Case(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.template = Path(tempfile.mkdtemp(prefix="scout-template-"))
        cls.addClassCleanup(shutil.rmtree, cls.template, onexc=kaz._force_remove)
        for name, body in PROJECT.items():
            write(cls.template / name, body)
        git(cls.template, "init", "-q", "-b", "main")
        git(cls.template, "add", "-A")
        git(cls.template, "-c", "user.name=T", "-c", "user.email=t@example.invalid", "commit", "-qm", "start")

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="scout-test-")).resolve()
        self.addCleanup(shutil.rmtree, self.root, onexc=kaz._force_remove)
        self.project, self.home = self.root / "project", self.root / "home"
        shutil.copytree(self.template, self.project)
        self.home.mkdir()
        self.settings_path, self.list = self.home / "settings.json", self.home / "tasks.csv"
        self.write_settings()
        self.write_list(LIST)

    # ------------------------------------------------------------ the owner's side

    def write_settings(self, **changes):
        data = {"project": str(self.project), "home": str(self.home), "protected": ["ci/"],
                "roles": {"build": {"instanceId": "maker", "model": "m-build"},
                          "check": {"instanceId": "judge", "model": "m-check"}}}
        self.settings_path.write_text(json.dumps(data | changes), encoding="utf-8")

    def write_list(self, rows):
        self.list.unlink(missing_ok=True)
        tasks.write_new(self.list, [ROW | row for row in rows])

    def rows(self):
        return tasks.load(self.list)

    def backups(self):
        return list(self.home.glob("tasks.csv.*.bak"))

    # ------------------------------------------------------------ the Orchestrator's side

    def scout(self, command, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(scout.main([command, "--settings", str(self.settings_path), *map(str, args)]), 0)
        answer = json.loads(out.getvalue())
        check_advice(self, answer)
        return answer

    def kaz(self, command, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            kaz.main([command, "--settings", str(self.settings_path), *args])
        answer = json.loads(out.getvalue())
        check_advice(self, answer)
        return answer

    def prepare(self, *args):
        answer = self.scout("prepare", *args)
        self.run_id = answer.get("run")
        if "worker" in answer:
            self.copy = Path(answer["worker"]["folder"])
        return answer

    def review(self):
        return self.scout("review", "--run", self.run_id)

    def accept(self, *args, words="Yes, go ahead"):
        said = ("--owner-said", words) if words else ()
        return self.scout("accept", "--run", self.run_id, *args, *said)

    def events(self, *kinds):
        with record.Record(self.home / "record.db") as book:
            return book.events(kinds=kinds)

    # ------------------------------------------------------------ the worker's side

    def result(self, value):
        body = value if isinstance(value, str) else json.dumps({"tasks": value})
        write(self.copy / ".kaz" / "result.json", body)

    def brief(self):
        return (self.copy / ".kaz" / "brief.md").read_text(encoding="utf-8")

    def scouted(self, value=None):
        self.prepare()
        self.result(value or GOOD)
        answer = self.review()
        self.assertEqual(answer["stage"], "reviewed", answer)
        return answer

    def proposal_text(self, answer):
        return Path(answer["proposal"]).read_text(encoding="utf-8")


class Prepare(Case):
    def test_selects_drafts_that_lack_details_or_are_too_large(self):
        answer = self.prepare()
        # T002 is complete, T004 is confirmed, T005 is finished.
        self.assertEqual(answer["tasks"], ["T001", "T006", "T003"])  # fixes before new features
        self.assertEqual(answer["remaining"], 0)

    def test_cap_and_remaining(self):
        answer = self.prepare("--max", "2")
        self.assertEqual((answer["tasks"], answer["remaining"]), (["T001", "T006"], 1))
        self.assertIn("1 draft left", answer["outcome"])

    def test_named_tasks_only(self):
        self.assertEqual(self.prepare("--tasks", "T002")["tasks"], ["T002"])

    def test_a_named_task_must_be_a_draft_in_the_list(self):
        for key, text in (("T004", "not a draft"), ("T099", "no task")):
            answer = self.prepare("--tasks", key)
            self.assertEqual(answer["stage"], "hold")
            self.assertIn(text, answer["outcome"])

    def test_answer_has_the_shape_of_the_helper(self):
        answer = self.prepare()
        self.assertEqual((answer["task"], answer["stage"], answer["who_next"]), ("SCOUT", "scout", "scout"))
        self.assertLessEqual({"title", "run", "outcome", "next"}, set(answer))
        worker = answer["worker"]
        self.assertEqual(set(worker), {"role", "providerInstanceId", "model", "options", "runtimeMode", "timeout",
                                       "folder", "worker_message", "ref"})
        self.assertEqual((worker["role"], worker["providerInstanceId"], worker["model"]), ("scout", "judge", "m-check"))
        self.assertEqual(self.copy, self.home / "work" / f"scout-{self.run_id}" / "copy")
        for path in (self.copy, self.copy / ".kaz" / "brief.md", self.copy / ".kaz" / "result.json"):
            self.assertIn(str(path), worker["worker_message"])

    def test_scout_role_is_used_when_there_is_one(self):
        self.write_settings(roles={"build": {"instanceId": "maker", "model": "m-build"},
                                   "check": {"instanceId": "judge", "model": "m-check"},
                                   "scout": {"instanceId": "finder", "model": "m-scout", "timeout": "1 hour"}})
        worker = self.prepare()["worker"]
        self.assertEqual((worker["providerInstanceId"], worker["model"], worker["timeout"]),
                         ("finder", "m-scout", "1 hour"))

    def test_brief_holds_the_rules_and_the_tasks_as_data(self):
        self.prepare()
        brief = self.brief()
        for text in (str(self.copy), "AGENTS.md", "README.md", "DATA", "Do not delegate", "Do not change, create or delete",
                     "Fines are wrong on the due day", "seen twice", "ci/", "- T002: Show the due date"):
            self.assertIn(text, brief)
        self.assertNotIn("CLAUDE.md", brief)  # the project has none
        self.assertIn("personal to the computer's owner", brief)
        data = json.loads(brief.split("Tasks to examine (data):\n")[1].split("\n\nOther tasks")[0])
        self.assertEqual([row["id"] for row in data], ["T001", "T006", "T003"])
        self.assertIn("Git history, other branches", brief)
        self.assertIn("Never a commit, a branch or a command", brief)

    def test_copy_has_the_files_and_no_history(self):
        git(self.project, "branch", "unmerged-work")
        self.prepare()
        self.assertEqual(git(self.copy, "remote"), "")
        self.assertEqual(git(self.copy, "for-each-ref"), "")  # no commit, no branch of the project
        self.assertEqual(git(self.copy, "count-objects"), "0 objects, 0 kilobytes")
        listed = git(self.project, "ls-tree", "-r", "--name-only", "main").splitlines()
        self.assertTrue(listed and all((self.copy / name).is_file() for name in listed))
        self.assertEqual(scout.changed_by_worker({"project": str(self.project)}, {"copy": str(self.copy), "base": git(
            self.project, "rev-parse", "main")}), [])

    def test_repeating_prepare_starts_nothing_new(self):
        first = self.prepare()
        again = self.scout("prepare")
        self.assertEqual((again["run"], again["worker"]), (first["run"], first["worker"]))
        self.assertIn("Nothing new", again["outcome"])
        self.assertEqual(len(self.events("sent")), 1)

    def test_paused_work_starts_no_scout(self):
        self.kaz("pause")
        answer = self.scout("prepare")
        self.assertEqual((answer["stage"], answer["who_next"]), ("not_started", "owner"))
        self.assertEqual(list((self.home / "work").glob("scout-*")), [])

    def test_nothing_to_scout(self):
        self.write_list([LIST[1], LIST[3]])
        self.assertEqual(self.scout("prepare")["stage"], "nothing_to_do")


class Review(Case):
    def test_a_good_result_becomes_a_proposal_with_counts(self):
        answer = self.scouted()
        self.assertEqual((answer["ready_as_proposed"], answer["to_split"], answer["not_coding"], answer["has_questions"],
                          answer["rejected"]), (["T001"], ["T003"], ["T006"], [], []))
        self.assertEqual(answer["who_next"], "owner")
        text = self.proposal_text(answer)
        for expected in ("## T001 Fines are wrong on the due day", "The comparison is off by one.", "T003a", "T003b",
                         "fines must be right first", "14 or 21 days?", "Confidence: high",
                         "`tests/test_fines.py`"):
            self.assertIn(expected, text)
        machine = json.loads(Path(answer["proposal"]).with_suffix(".json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(machine["tasks"]), ["T001", "T003", "T006"])
        self.assertFalse(self.copy.parent.exists())  # the copy goes, the proposal stays
        self.assertEqual(self.rows()["T001"]["areas"], "")  # reviewing changes nothing in the list
        self.assertEqual(self.review(), answer)  # asking again answers the same
        self.assertEqual(len(self.events("received")), 1)

    def test_questions_new_paths_and_low_confidence_are_shown(self):
        answer = self.scouted({"T001": proposal(questions=["Also weekends?"], areas=["app/calendar.py"],
                                                confidence="low", evidence=["app/gone.py", "app/fines.py:1"])})
        self.assertEqual((answer["has_questions"], answer["low_confidence"]), (["T001"], ["T001"]))
        text = self.proposal_text(answer)
        self.assertIn("`app/calendar.py` (new)", text)
        self.assertIn("`app/gone.py` (not found)", text)
        self.assertIn("Looked at: `app/gone.py` (not found), `app/fines.py`", text)
        self.assertEqual([row["why"] for row in answer["rejected"]], ["SCOUT wrote nothing about it"] * 2)

    def assert_refused(self, change, text, value=None):
        self.prepare()
        self.result(value or {"T001": proposal(**change), "T006": GOOD["T006"]})
        answer = self.review()
        why = {row["task"]: row["why"] for row in answer["rejected"]}
        self.assertIn(text, why.get("T001", ""), (change, answer))
        self.assertNotIn("T001", answer["ready_as_proposed"] + answer["to_split"])
        self.assertEqual(answer["not_coding"], ["T006"])  # one bad entry does not spoil the others

    def test_absolute_path(self):
        self.assert_refused({"areas": ["/etc/passwd"]}, "not a path inside the project")

    def test_drive_path(self):
        self.assert_refused({"areas": ["C:\\Windows"]}, "not a path inside the project")

    def test_parent_path(self):
        self.assert_refused({"areas": ["app/../../x"]}, "not a path inside the project")

    def test_git_folder_in_any_case(self):
        self.assert_refused({"areas": [".GIT/config"]}, "not a path inside the project")

    def test_exchange_folder(self):
        self.assert_refused({"areas": [".kaz/"]}, "not a path inside the project")

    def test_whole_project(self):
        self.assert_refused({"areas": ["."]}, "not a path inside the project")

    def test_protected_path(self):
        self.assert_refused({"areas": ["ci/build.yml"]}, "protected")

    def test_protected_path_in_another_case(self):
        self.assert_refused({"areas": ["CI/"]}, "protected")

    def test_path_with_nowhere_to_go(self):
        self.assert_refused({"areas": ["nowhere/deep/file.py"]}, "neither it nor the folder")

    def test_path_in_the_wrong_case(self):
        self.assert_refused({"areas": ["App/fines.py"]}, "spelled")

    def test_wildcard(self):
        self.assert_refused({"areas": ["app/*.py"]}, "wildcards")

    def test_path_with_a_space(self):
        self.assert_refused({"areas": ["app/my file.py"]}, "space")

    def test_unsafe_test_and_evidence_paths(self):
        self.assert_refused({"tests": ["../outside.py"]}, "not a path inside the project")

    def test_cyclic_dependency(self):
        self.write_list([row | ({"depends": "T001"} if row["id"] == "T002" else {}) for row in LIST])
        self.assert_refused({"depends": [{"id": "T002", "why": "x"}]}, "wait for each other")

    def test_cycle_between_two_proposals(self):
        self.prepare()
        self.result({"T001": proposal(depends=[{"id": "T006", "why": "x"}]),
                     "T006": proposal(depends=[{"id": "T001", "why": "y"}])})
        answer = self.review()
        self.assertEqual(answer["ready_as_proposed"], ["T001"])
        self.assertIn("wait for each other", {r["task"]: r["why"] for r in answer["rejected"]}["T006"])

    def test_unknown_and_self_dependency(self):
        self.assert_refused({"depends": [{"id": "T099", "why": "x"}]}, "not in the list")

    def test_oversize_text(self):
        self.assert_refused({"reason": "x" * 601}, "longer than 600")

    def test_too_many_criteria(self):
        self.assert_refused({"criteria": ["x"] * 9}, "criteria must have")

    def test_wrong_types(self):
        for change, text in (({"coding": "yes"}, "true or false"), ({"criteria": "one text"}, "must be a list"),
                             ({"areas": [1]}, "must be a text"), ({"size": "huge"}, "XS, S, M"),
                             ({"confidence": 1}, "low, medium or high"), ({"depends": ["T002"]}, "id and why"),
                             ({"split": "no"}, "must be a list")):
            with self.subTest(change):
                self.write_list(LIST)
                shutil.rmtree(self.home / "work", ignore_errors=True)
                (self.home / "record.db").unlink(missing_ok=True)
                self.assert_refused(change, text)

    def test_missing_or_extra_field(self):
        value = proposal()
        del value["evidence"]
        self.assert_refused({}, "exactly the fields", value={"T001": value, "T006": GOOD["T006"]})

    def test_coding_task_without_criteria_or_areas(self):
        self.assert_refused({"areas": []}, "areas must have")

    def test_non_coding_task_with_areas(self):
        self.assert_refused({"coding": False}, "cannot have areas")

    def test_split_needs_two_valid_parts(self):
        self.assert_refused({"split": [part("Only one")]}, "split must have 2 to 6")

    def test_split_part_with_protected_area(self):
        self.assert_refused({"split": [part("A"), part("B", "ci/")]}, "protected")

    def test_split_whose_ids_are_taken(self):
        self.write_list([*LIST, {"id": "T001a", "title": "Taken", "order": "70", "criteria": "x", "areas": "web/"}])
        self.assert_refused({"split": [part("A"), part("B")]}, "cannot be used as an id")

    def test_unknown_task_id_is_ignored_and_said(self):
        self.prepare()
        self.result({"T001": proposal(), "T999": proposal()})
        answer = self.review()
        self.assertIn("not asked", {r["task"]: r["why"] for r in answer["rejected"]}["T999"])

    def test_refused_task_is_scouted_again_and_told_why(self):
        self.scouted({"T001": proposal(areas=["ci/"]), "T006": GOOD["T006"], "T003": GOOD["T003"]})
        refused = self.events("hold")
        self.assertIn("protected", refused[0]["summary"])
        answer = self.prepare()
        self.assertEqual(answer["tasks"], ["T001"])
        self.assertIn("refused_because", self.brief())


class BadResult(Case):
    def test_no_result_waits(self):
        self.prepare()
        answer = self.review()
        self.assertEqual((answer["stage"], answer["who_next"]), ("scout", "scout"))
        self.assertIn("has not written", answer["outcome"])
        self.assertIn("has not written", answer["note"])  # the wording the Orchestrator's instructions go by
        self.assertIn(f"kaz failed --run {self.run_id} --role scout", answer["note"])
        self.assertNotIn("start it again", answer["note"])
        answer = self.kaz("failed", "--run", self.run_id, "--role", "scout", "--reason", "ended without a result")
        self.assertEqual((answer["stage"], answer["worker"]["ref"]), ("scout", ""))

    def test_a_second_worker_for_the_same_instructions_counts_as_a_start(self):
        self.write_settings(limits={"starts": 2})
        self.prepare()
        for ref in ("w1", "w2"):
            self.kaz("sent", "--run", self.run_id, "--role", "scout", "--ref", ref)
        answer = self.kaz("failed", "--run", self.run_id, "--role", "scout", "--reason", "crashed")
        self.assertEqual(answer["stage"], "failed", answer)
        self.assertIn("started 2 times", answer["outcome"])

    def test_malformed_results_are_sent_back(self):
        self.prepare()
        for body, text in (("{nonsense", "not valid JSON"), ('{"tasks": []}', "at least one task"),
                           ('[1]', "one JSON object"), ('{"tasks": {"T001": 1, "T001": 2}}', "twice"),
                           ("x" * 300_000, "larger than")):
            with self.subTest(text):
                self.result(body)
                answer = self.review()
                self.assertEqual(answer["stage"], "scout", answer)
                self.assertIn(text, answer["outcome"])
                self.assertIn(text, self.brief())
                self.assertFalse((self.copy / ".kaz" / "result.json").exists())

    def test_retries_are_limited(self):
        self.write_settings(limits={"starts": 2})
        self.prepare()
        self.result("bad")
        self.review()
        self.result("bad")
        answer = self.review()
        self.assertEqual((answer["stage"], answer["who_next"]), ("failed", "owner"))
        self.assertFalse(self.copy.parent.exists())
        self.assertEqual(self.review(), answer)
        self.assertNotEqual(self.prepare()["run"], answer["run"])

    def test_silence_is_limited(self):
        self.write_settings(limits={"starts": 2})
        self.prepare()
        self.review()
        self.assertEqual(self.review()["stage"], "failed")


class Untouched(Case):
    def test_changes_to_project_files_are_reported_and_never_saved(self):
        self.prepare()
        write(self.copy / "app" / "fines.py", "RATE = 99  # edited by the worker\n")
        write(self.copy / "app" / "extra.py", "new\n")
        (self.copy / "web" / "list.py").unlink()
        write(self.copy / "noise.log", "ignored by the project\n")
        blob = git(self.copy, "hash-object", "app/fines.py")
        self.result(GOOD)
        answer = self.review()
        self.assertEqual(answer["stage"], "reviewed")
        for name in ("app/fines.py", "app/extra.py", "web/list.py"):
            self.assertIn(name, answer["warning"])
        self.assertNotIn("noise.log", answer["warning"])
        self.assertEqual(git(self.project, "status", "--porcelain"), "")
        self.assertEqual(git(self.project, "for-each-ref", "refs/kazt3"), "")
        missing = subprocess.run(["git", "cat-file", "-e", blob], cwd=self.project, capture_output=True)
        self.assertNotEqual(missing.returncode, 0)  # not even added to the project's Git
        self.assertIn("ignored", self.events("hold")[0]["summary"])

    def test_an_untouched_copy_raises_no_warning(self):
        self.assertNotIn("warning", self.scouted())
        self.assertEqual([e for e in self.events("hold") if e["data"].get("project_touched")], [])

    def touched(self):
        return [e["summary"] for e in self.events("hold") if e["data"].get("project_touched")]

    def test_scout_touching_the_owners_folder_is_reported(self):
        answer = self.prepare()
        self.assertNotIn("project_state", answer["worker"])  # marks for the helper, not for the reader
        write(self.project / "left-behind.txt", "a worker wrote into the owner's folder\n")
        self.result(GOOD)
        answer = self.review()
        self.assertEqual(answer["stage"], "reviewed")  # a warning, not a stop
        self.assertIn("The project folder itself changed while SCOUT was at work: files in it changed", answer["warning"])
        self.assertIn("tell them now", answer["warning"])
        self.assertEqual(self.review()["warning"], answer["warning"])
        self.assertEqual(len(self.touched()), 1)
        self.assertIn("while SCOUT was at work", self.touched()[0])

    def test_both_warnings_are_given_together(self):
        self.prepare()
        write(self.copy / "app" / "extra.py", "new\n")
        (self.project / ".git" / "hooks").mkdir(exist_ok=True)
        write(self.project / ".git" / "hooks" / "pre-commit", "#!/bin/sh\n")
        self.result(GOOD)
        warning = self.review()["warning"]
        self.assertIn("app/extra.py", warning)
        self.assertIn("its Git settings, hooks or private rules changed", warning)

    def test_scout_failed_reports_a_touched_folder(self):
        self.prepare()
        write(self.project / "left-behind.txt", "a worker wrote into the owner's folder\n")
        answer = self.kaz("failed", "--run", self.run_id, "--role", "scout", "--reason", "crashed")
        self.assertEqual(answer["stage"], "scout", answer)
        self.assertIn("The project folder itself changed while SCOUT was at work", answer["warning"])
        self.assertEqual(len(self.touched()), 1)
        # The next worker starts from the folder as it is now, so the same thing is not reported twice.
        self.result(GOOD)
        self.assertNotIn("warning", self.review())
        self.assertEqual(len(self.touched()), 1)

    def test_a_touched_folder_is_reported_when_the_run_is_closed_or_sent_again(self):
        self.prepare()
        write(self.project / "left-behind.txt", "one\n")
        self.result("bad")
        answer = self.review()
        self.assertEqual(answer["stage"], "scout", answer)
        self.assertIn("The project folder itself changed while SCOUT was at work", answer["warning"])
        write(self.project / "left-behind.txt", "one, and more\n")
        answer = self.kaz("failed", "--run", self.run_id, "--role", "scout", "--reason", "quota exceeded", "--provider-limit")
        self.assertEqual(answer["stage"], "failed", answer)
        self.assertIn("The project folder itself changed while SCOUT was at work", answer["warning"])
        self.assertEqual(len(self.touched()), 2)

    def test_a_touched_folder_is_reported_when_the_limit_closes_the_run(self):
        self.write_settings(limits={"repairs": 3, "starts": 1})
        self.prepare()
        write(self.project / "left-behind.txt", "one\n")
        self.result("bad")
        answer = self.review()
        self.assertEqual(answer["stage"], "failed", answer)
        self.assertIn("The project folder itself changed while SCOUT was at work", answer["warning"])
        self.assertEqual(len(self.touched()), 1)


class Accept(Case):
    def test_without_the_owners_words_everything_stays_draft(self):
        self.scouted()
        answer = self.accept(words="")
        rows = self.rows()
        self.assertEqual({rows[k]["state"] for k in ("T001", "T003a", "T003b", "T006")}, {"draft"})
        self.assertEqual((rows["T001"]["areas"], rows["T001"]["criteria"], rows["T001"]["effort"]),
                         ("app/fines.py", "No fine on the due day.", "S"))
        self.assertIn("stays a draft", answer["outcome"])
        self.assertEqual((answer["ready"], answer["who_next"]), ([], "owner"))
        self.assertNotIn("T001", answer["now_runnable"])

    def test_the_words_can_come_later(self):
        self.scouted()
        self.accept(words="")
        answer = self.accept()
        rows = self.rows()
        self.assertEqual([rows[k]["state"] for k in ("T001", "T003a", "T003b", "T006")],
                         ["ready", "ready", "ready", "decision"])
        self.assertIn("T001", answer["now_runnable"])

    def test_with_the_owners_words_tasks_become_runnable(self):
        self.scouted()
        answer = self.accept()
        self.assertEqual(sorted(answer["ready"]), ["T001", "T003a", "T003b"])
        rows = self.rows()
        picked = tasks.eligible(rows)
        self.assertIn("T001", picked.start)
        self.assertEqual(picked.status["T003b"]["status"], "waiting")
        self.assertEqual(rows["T006"]["state"], "decision")
        self.assertIn("SCOUT: This is a choice, not code.", rows["T006"]["note"])
        self.assertIn("14 or 21 days?", rows["T006"]["note"])
        said = [e for e in self.events("decision") if e["task"] == "T001"]
        self.assertIn("Yes, go ahead", said[0]["summary"])
        self.assertEqual(answer["left_to_scout"], 0)

    def test_a_split_gives_ordered_sub_tasks(self):
        self.write_list([*LIST, {"id": "T007", "title": "Print receipts", "order": "70", "depends": "T003",
                                 "criteria": "x", "areas": "web/"}])
        self.scouted()
        self.accept()
        rows = self.rows()
        self.assertNotIn("T003", rows)
        self.assertEqual((rows["T003a"]["depends"], rows["T003b"]["depends"], rows["T007"]["depends"]),
                         ("T001", "T003a", "T003b"))
        self.assertEqual((rows["T003a"]["title"], rows["T003a"]["areas"], rows["T003b"]["areas"]),
                         ("Count renewals", "app/loans.py", "web/"))

    def test_a_dependency_on_a_task_split_earlier_follows_its_last_part(self):
        self.scouted({"T003": proposal(split=[part("A"), part("B")])})
        self.accept()
        self.prepare()
        self.result({"T001": proposal(depends=[{"id": "T003b", "why": "x"}])})
        self.review()
        self.accept("--only", "T001")
        self.assertEqual(self.rows()["T001"]["depends"], "T003b")

    def test_only_and_except(self):
        self.scouted()
        self.accept("--only", "T001")
        self.assertEqual(self.rows()["T001"]["state"], "ready")
        self.assertIn("T003", self.rows())
        self.accept("--except", "T006")
        self.assertIn("T003a", self.rows())
        self.assertEqual(self.rows()["T006"]["state"], "draft")
        self.assertIn("no usable proposal", self.accept("--only", "T002")["outcome"])

    def test_set_corrects_before_writing(self):
        self.scouted()
        self.accept("--set", "T001", "areas=app/", "size=M", "criteria=No fine before midnight",
                    "--set", "T003a", "title=Count each renewal", "--set", "T006", "coding=yes", "areas=app/loans.py",
                    "criteria=The period is 21 days", "questions=")
        rows = self.rows()
        self.assertEqual((rows["T001"]["areas"], rows["T001"]["effort"], rows["T001"]["criteria"]),
                         ("app/", "M", "No fine before midnight."))
        self.assertEqual(rows["T003a"]["title"], "Count each renewal")
        self.assertEqual((rows["T006"]["state"], rows["T006"]["areas"]), ("ready", "app/loans.py"))

    def test_set_split_no_keeps_the_task_whole(self):
        self.scouted()
        self.accept("--set", "T003", "split=no", "areas=app/", "criteria=Loans renew")
        self.assertEqual(self.rows()["T003"]["state"], "ready")
        self.assertNotIn("T003a", self.rows())

    def test_set_can_correct_a_row_already_written(self):
        self.scouted()
        self.accept(words="")
        self.accept("--set", "T001", "areas=app/")
        self.assertEqual((self.rows()["T001"]["areas"], self.rows()["T001"]["state"]), ("app/", "ready"))

    def test_set_refuses_what_is_unsafe(self):
        self.scouted()
        for value, text in (("areas=../x", "not a path"), ("areas=ci/", "protected"), ("state=ready", "cannot change"),
                            ("areas", "Write --set")):
            with self.subTest(value):
                answer = self.accept("--set", "T001", value)
                self.assertEqual(answer["stage"], "hold")
                self.assertIn(text, answer["outcome"])
        self.assertEqual(self.backups(), [])

    def test_set_on_a_task_left_out_is_not_silently_lost(self):
        self.scouted()
        answer = self.accept("--only", "T006", "--set", "T001", "areas=app/")
        self.assertIn("left it out", answer["outcome"])

    def test_an_unanswered_question_keeps_the_task_out_of_the_way(self):
        self.scouted({"T001": proposal(questions=["Also weekends?"])})
        answer = self.accept()
        row = self.rows()["T001"]
        self.assertEqual((row["state"], row["areas"], row["criteria"]), ("draft", "", ""))
        self.assertIn("Also weekends?", answer["needs_owner"][0]["why"])
        self.assertEqual(answer["left_to_scout"], 2)  # T001 has its proposal; the two refused remain
        for _ in range(2):  # saying it twice must not write it twice
            self.accept("--set", "T001", "answer=Weekends count")
        row = self.rows()["T001"]
        self.assertEqual(row["state"], "ready")
        self.assertEqual(row["criteria"].count("Owner's answer: Weekends count"), 1)

    def test_backup_is_kept_and_nothing_else_is_rewritten(self):
        before = self.list.read_bytes()
        self.scouted()
        self.assertEqual((self.list.read_bytes(), self.backups()), (before, []))
        self.accept()
        self.assertEqual([p.read_bytes() for p in self.backups()], [before])
        untouched = [line for line in before.splitlines() if line.startswith((b"T002,", b"T004,", b"T005,"))]
        self.assertTrue(set(untouched) <= set(self.list.read_bytes().splitlines()))

    def test_repeating_accept_changes_nothing(self):
        self.scouted()
        self.accept()
        written, copies, decisions = self.list.read_bytes(), self.backups(), len(self.events("decision"))
        answer = self.accept()
        self.assertEqual((self.list.read_bytes(), self.backups()), (written, copies))
        self.assertEqual(len(self.events("decision")), decisions)
        self.assertEqual((answer["ready"], answer["outcome"]), ([], "Nothing new to write."))

    def test_a_list_written_before_the_record_is_recognised(self):
        self.scouted()
        intake.apply_corrections(self.list, {"T001": {"criteria": "No fine on the due day.", "areas": "app/fines.py"}})
        self.assertIn("T001", self.accept()["ready"])

    def test_a_task_edited_after_scouting_is_left_alone(self):
        self.scouted()
        intake.apply_corrections(self.list, {"T001": {"title": "Something else now"}})
        answer = self.accept()
        self.assertEqual((self.rows()["T001"]["areas"], self.rows()["T001"]["state"]), ("", "draft"))
        self.assertIn("changed in the list", {r["task"]: r["why"] for r in answer["needs_owner"]}["T001"])
        self.assertIn("T003a", answer["ready"])

    def test_an_edit_after_writing_is_not_confirmed_unseen(self):
        self.scouted()
        self.accept(words="")
        intake.apply_corrections(self.list, {"T001": {"criteria": "Changed by hand"}})
        self.accept()
        self.assertEqual(self.rows()["T001"]["state"], "draft")

    def test_an_unknown_dependency_in_the_list_keeps_a_task_draft(self):
        self.write_list([LIST[0] | {"depends": "Z9"}, *LIST[1:]])
        self.scouted()
        answer = self.accept()
        self.assertEqual(self.rows()["T001"]["state"], "draft")
        self.assertIn("Z9", {r["task"]: r["why"] for r in answer["needs_owner"]}["T001"])

    def test_accept_before_review_is_refused(self):
        self.prepare()
        self.assertEqual(self.accept()["stage"], "hold")


MINE = "No fine is charged on the due date"
OWNED = [
    {"id": "T001", "title": "Fines on the due day", "order": "10", "effort": "L", "criteria": MINE,
     "areas": "app/loans.py"},
    {"id": "T002", "title": "Show the due date", "order": "20", "criteria": "The date is visible"},
    {"id": "T003", "title": "Rework renewals", "order": "30", "effort": "L", "criteria": "Loans renew",
     "areas": "app/"},
]
THEIRS = {
    "T001": proposal(),
    "T002": proposal(criteria=["Each loan shows its due date"], areas=["web/"]),
    "T003": proposal(criteria=[], areas=[], split=[part("Count renewals"), part("Offer renewal", "web/")]),
}


class OwnersText(Case):
    def setUp(self):
        super().setUp()
        self.write_list(OWNED)

    def row(self, key):
        row = self.rows()[key]
        return row["criteria"], row["areas"], row["state"]

    def test_what_the_owner_wrote_is_kept_and_empty_fields_are_filled(self):
        self.scouted(THEIRS)
        answer = self.accept()
        self.assertEqual(self.row("T001"), (MINE, "app/loans.py", "ready"))
        self.assertEqual(self.row("T002"), ("The date is visible", "web/", "ready"))
        self.assertEqual(answer["differs_from_owner"], ["T001", "T002", "T003"])
        self.assertIn("yours was kept", answer["outcome"])
        self.assertIn("--use-proposal", answer["next"])

    def test_the_difference_is_reported_beside_the_owners_text(self):
        answer = self.scouted(THEIRS)
        self.assertEqual(answer["differs_from_owner"], ["T001", "T002", "T003"])
        self.assertIn("3 differ from what you wrote", answer["outcome"])
        text = self.proposal_text(answer)
        first = text.split("## T001")[1].split("## T002")[0]
        self.assertIn("### Differs from what you wrote", first)
        self.assertIn(f"You wrote: {MINE}", first)
        self.assertIn("SCOUT proposes: No fine on the due day.", first)
        self.assertIn("SCOUT proposes: `app/fines.py`", first)
        second = text.split("## T002")[1].split("## T003")[0]
        self.assertIn("May change: `web/`", second)  # the empty field, not a difference
        self.assertNotIn("- May change\n", second)
        machine = json.loads(Path(answer["proposal"]).with_suffix(".json").read_text(encoding="utf-8"))
        self.assertEqual(machine["differs_from_owner"]["T002"], ["criteria"])
        self.assertEqual(self.review(), answer)

    def test_the_same_text_written_differently_is_no_difference(self):
        self.write_list([OWNED[0] | {"criteria": "no fine  on the due day", "areas": "app/fines.py"}])
        answer = self.scouted({"T001": THEIRS["T001"]})
        self.assertEqual(answer["differs_from_owner"], [])
        self.assertNotIn("Differs from", self.proposal_text(answer))
        self.accept()
        self.assertEqual(self.row("T001"), ("no fine  on the due day", "app/fines.py", "ready"))

    def test_use_proposal_replaces_one_field(self):
        self.scouted(THEIRS)
        answer = self.accept("--use-proposal", "T001:areas")
        self.assertEqual(self.row("T001"), (MINE, "app/fines.py", "ready"))
        self.assertIn("T001", answer["differs_from_owner"])  # its criteria are still the owner's
        self.assertEqual(self.row("T002")[0], "The date is visible")

    def test_use_proposal_replaces_both_fields(self):
        self.scouted(THEIRS)
        answer = self.accept("--use-proposal", "T001", "--use-proposal", "T002:criteria")
        self.assertEqual(self.row("T001"), ("No fine on the due day.", "app/fines.py", "ready"))
        self.assertEqual(self.row("T002"), ("Each loan shows its due date.", "web/", "ready"))
        self.assertEqual(answer["differs_from_owner"], ["T003"])

    def test_use_proposal_can_come_after_the_row_was_written(self):
        self.scouted(THEIRS)
        self.accept(words="")
        self.assertEqual(self.row("T001"), (MINE, "app/loans.py", "draft"))
        self.accept("--use-proposal", "T001:criteria")
        self.assertEqual(self.row("T001"), ("No fine on the due day.", "app/loans.py", "ready"))
        self.accept("--use-proposal", "T001")
        self.assertEqual(self.row("T001"), ("No fine on the due day.", "app/fines.py", "ready"))
        self.assertEqual(self.accept("--use-proposal", "T001")["outcome"].split(".")[0], "Nothing new to write")

    def test_a_split_does_not_replace_the_owners_text_unasked(self):
        self.scouted(THEIRS)
        answer = self.accept()
        self.assertEqual(self.row("T003"), ("Loans renew", "app/", "draft"))
        why = {row["task"]: row["why"] for row in answer["needs_owner"]}
        self.assertIn("--use-proposal T003", why["T003"])
        answer = self.accept("--use-proposal", "T003")
        self.assertEqual([self.rows()[k]["state"] for k in ("T003a", "T003b")], ["ready", "ready"])
        self.assertNotIn("T003", answer["differs_from_owner"])
        self.assertEqual(self.accept("--use-proposal", "T003")["outcome"].split(".")[0], "Nothing new to write")

    def test_a_task_kept_whole_keeps_the_owners_text(self):
        self.scouted(THEIRS)
        self.accept("--set", "T003", "split=no")
        self.assertEqual(self.row("T003"), ("Loans renew", "app/", "ready"))

    def test_a_value_the_owner_sets_now_is_theirs(self):
        self.scouted(THEIRS)
        answer = self.accept("--set", "T001", "areas=web/")
        self.assertEqual(self.row("T001"), (MINE, "web/", "ready"))
        self.assertIn("T001", answer["differs_from_owner"])
        self.accept("--set", "T001", "criteria=Nothing is charged")
        self.assertEqual(self.row("T001")[0], "Nothing is charged")

    def test_an_answer_is_added_to_the_owners_criteria(self):
        self.scouted(THEIRS | {"T002": proposal(criteria=["Other"], areas=["web/"], questions=["Where?"])})
        for _ in range(2):
            self.accept("--set", "T002", "answer=On the list page")
        self.assertEqual(self.row("T002"),
                         ("The date is visible Owner's answer: On the list page.", "web/", "ready"))

    def test_wrong_use_proposal_changes_nothing(self):
        self.scouted(THEIRS | {"T002": proposal(coding=False, criteria=[], areas=[])})
        for args, text in ((["T099"], "no usable proposal"), (["T001:title"], "criteria or areas"),
                           (["T003:areas"], "replaces both"), (["T002"], "not a coding task"),
                           (["T001", "--except", "T001"], "left it out")):
            with self.subTest(args):
                answer = self.accept("--use-proposal", *args)
                self.assertEqual(answer["stage"], "hold")
                self.assertIn(text, answer["outcome"])
        self.assertEqual(self.backups(), [])


class TheWorker(Case):
    def about_worker(self, command, *args):
        return self.kaz(command, "--run", self.run_id, "--role", "scout", *args)

    def test_a_retry_is_not_taken_for_sent(self):
        self.prepare()
        self.about_worker("sent", "--ref", "task-1")
        self.assertEqual(self.prepare()["worker"]["ref"], "task-1")
        self.result("bad")
        self.assertEqual(self.review()["worker"]["ref"], "")
        self.assertIn("Nobody is reading", self.scout("status")["next"])
        self.assertIn("kaz scout-prepare", json.dumps(self.kaz("next")["open"]))
        self.about_worker("sent", "--ref", "task-2")
        self.assertIn("scout-review", self.scout("status")["next"])
        rows = self.kaz("report")["worker_times"]["SCOUT"]
        self.assertEqual([(r["role"], r["provider"], r["result"]) for r in rows],
                         [("scout", "judge", "unusable result"), ("scout", "judge", "still out")])

    def test_a_failed_scout_starts_again_until_the_limit(self):
        self.write_settings(limits={"starts": 2})
        self.prepare()
        self.about_worker("sent", "--ref", "task-1")
        answer = self.about_worker("failed", "--reason", "window closed")
        self.assertEqual((answer["stage"], answer["worker"]["ref"]), ("scout", ""))
        self.assertIn("window closed", answer["outcome"])
        self.assertEqual(self.about_worker("failed", "--reason", "again")["stage"], "failed")
        self.assertEqual(self.about_worker("failed", "--reason", "again")["stage"], "hold")
        self.assertEqual(self.kaz("report")["worker_starts"]["total"], 2)

    def test_what_it_left_is_judged_first(self):
        self.prepare()
        self.result(GOOD)
        self.assertIn("kaz scout-review", self.about_worker("failed", "--reason", "closed")["next"])

    def test_a_provider_limit_closes_the_run_and_is_remembered(self):
        self.prepare()
        answer = self.about_worker("failed", "--reason", "You've hit your usage limit")
        self.assertEqual((answer["stage"], answer["who_next"]), ("failed", "owner"))
        self.assertIn("kaz limit --provider judge --clear", answer["next"])
        self.assertFalse(self.copy.parent.exists())
        self.assertEqual(self.kaz("next")["provider_limits"], ["judge"])
        self.assertNotIn("kaz scout-prepare", [one["next"] for one in self.kaz("next")["open"]])
        answer = self.prepare()
        self.assertEqual((answer["stage"], answer["who_next"]), ("not_started", "owner"))
        self.kaz("limit", "--provider", "judge", "--clear")
        self.assertEqual(self.prepare()["stage"], "scout")

    def test_stop_names_it_and_its_end_is_noted(self):
        self.prepare()
        self.about_worker("sent", "--ref", "task-1")
        answer = self.kaz("pause", "--stop")
        self.assertEqual(answer["cancel"], [{"task": "SCOUT", "run": self.run_id, "role": "scout", "worker_ref": "task-1"}])
        self.assertIn("kaz scout-status", self.about_worker("cancelled")["next"])
        self.assertIn("Nothing was changed", self.about_worker("cancelled")["outcome"])
        self.kaz("continue")
        self.assertEqual(self.prepare()["worker"]["ref"], "")
        self.about_worker("sent", "--ref", "task-2")
        self.assertEqual(self.kaz("report")["worker_starts"]["total"], 2)


class StatusAndHelper(Case):
    def test_status_follows_the_runs(self):
        self.assertEqual(self.scout("status")["left_to_scout"], 3)
        self.prepare("--max", "1")
        self.assertEqual(self.scout("status")["runs"][0]["stage"], "scout is reading")
        self.result({"T001": proposal()})
        self.review()
        answer = self.scout("status")
        self.assertEqual((answer["runs"][0]["proposed"], answer["runs"][0]["accepted"], answer["left_to_scout"]),
                         (1, 0, 2))
        self.assertTrue(Path(answer["runs"][0]["proposal"]).is_file())
        self.accept()
        self.assertEqual(self.scout("status")["runs"][0]["accepted"], 1)
        self.assertEqual(self.scout("status"), self.scout("status"))

    def test_status_removes_left_over_copies(self):
        left = self.home / "work" / "scout-deadbeef" / "copy"
        write(left / "file", "x")
        self.scout("status")
        self.assertFalse(left.parent.exists())

    def test_the_helpers_own_commands_still_work(self):
        self.scouted()
        self.accept()
        report = self.kaz("report")
        self.assertEqual(report["worker_starts"]["by_task"], {"SCOUT": 1})
        self.assertEqual(report["worker_starts"]["by_provider"], {"judge": 1})
        for command in ("status", "next", "clean", "check"):
            self.assertNotEqual(self.kaz(command).get("stage"), "hold")
        self.assertIn("SCOUT", json.dumps(self.kaz("history", "--task", "T001")))


class Entries(Case):
    def test_plug_in_handlers_take_settings_and_args_and_return_one_answer(self):
        self.assertEqual(sorted(scout.COMMANDS), ["scout-accept", "scout-prepare", "scout-review", "scout-status"])
        settings = kaz.load_settings(self.settings_path)
        parser = argparse.ArgumentParser()
        add_arguments, handler = scout.COMMANDS["scout-prepare"]
        add_arguments(parser)
        answer = handler(settings, parser.parse_args(["--max", "1"]))
        self.assertEqual((answer["stage"], answer["tasks"]), ("scout", ["T001"]))

    def test_the_helper_offers_the_scout_commands(self):
        def run(*args):
            done = subprocess.run([sys.executable, "-I", "-B", str(HERE / "kaz.py"), *args], capture_output=True,
                                  timeout=120, cwd=self.root)
            self.assertEqual(done.returncode, 0, done.stderr.decode("utf-8", "replace"))
            return json.loads(done.stdout.decode("utf-8"))

        # kaz.py as the running program: the module must see the same helper, so a refusal is explained.
        refused = run("scout-review", "--settings", str(self.settings_path), "--run", "nope")
        self.assertEqual(refused["stage"], "hold", refused)
        self.assertIn("no scout run", refused["outcome"])
        answer = run("scout-prepare", "--settings", str(self.settings_path), "--max", "1")
        self.assertEqual((answer["stage"], answer["tasks"]), ("scout", ["T001"]), answer)
        self.assertEqual(run("status", "--settings", str(self.settings_path))["scout"], {"reading": answer["run"]})
        self.assertEqual(run("doctor", "--settings", str(self.settings_path))["modules"]["scout"], "ready")

    def test_status_of_the_helper_shows_what_waits_to_be_accepted(self):
        self.assertNotIn("scout", self.kaz("status"))
        self.scouted()
        self.assertEqual(self.kaz("status")["scout"]["proposals_not_accepted"],
                         [{"run": self.run_id, "tasks": ["T001", "T006", "T003"]}])
        self.accept()
        self.assertNotIn("scout", self.kaz("status"))

    def test_clean_leaves_an_open_scout_alone(self):
        self.prepare()
        settings = kaz.load_settings(self.settings_path)
        with kaz.open_record(settings) as book:
            self.assertIn("not been reviewed", scout.keep_folder(settings, book, f"scout-{self.run_id}"))
            self.assertEqual(scout.keep_folder(settings, book, "scout-00000000"), "")
            self.assertIsNone(scout.keep_folder(settings, book, "batch-1"))
        self.kaz("clean")
        self.assertTrue(self.copy.is_dir())

    def test_a_wrong_scout_role_is_named(self):
        self.write_settings(roles={"build": {"instanceId": "maker", "model": "m-build"},
                                   "check": {"instanceId": "judge", "model": "m-check"}, "scout": {"model": "m"}})
        self.assertIn("roles.scout", self.kaz("check")["outcome"])
        self.assertIn("roles.scout", self.scout("prepare")["outcome"])
        self.assertIn("roles.scout", json.dumps(self.kaz("next")["open"]))  # and the other tasks go on

    def test_standalone_command_line(self):
        def run(*args):
            done = subprocess.run([sys.executable, "-I", "-B", str(HERE / "scout.py"), *args], capture_output=True,
                                  timeout=120, cwd=self.root)
            self.assertEqual(done.returncode, 0, done.stderr.decode("utf-8", "replace"))
            return json.loads(done.stdout.decode("utf-8"))

        answer = run("prepare", "--settings", str(self.settings_path))
        self.assertEqual(answer["stage"], "scout")
        self.assertEqual(run("status", "--settings", str(self.settings_path))["runs"][0]["run"], answer["run"])
        self.assertEqual(run("review", "--settings", str(self.settings_path), "--run", "nope")["stage"], "hold")
        self.assertEqual(run("status", "--settings", str(self.root / "missing.json"))["stage"], "hold")

    def test_a_separate_draft_list(self):
        other = self.home / "tasks.import.csv"
        shutil.copy(self.list, other)
        self.prepare("--draft", other)
        self.result(GOOD)
        self.review()
        answer = self.accept()
        self.assertEqual(tasks.load(other)["T001"]["state"], "ready")
        self.assertEqual(self.rows()["T001"]["state"], "draft")  # the settings' list is another file
        self.assertEqual(answer["now_runnable"], [])


class KeptExchanges(Case):
    """ "keep_exchanges": what SCOUT was given and what it left, copied for the owner."""

    def setUp(self):
        super().setUp()
        self.addCleanup(kaz.exchanges.stop)

    def names(self):
        folder = self.home / "exchanges" / f"scout-{self.run_id}"
        return folder, sorted(p.name for p in folder.iterdir() if p.name != "index.md")

    def test_off_by_default_keeps_nothing(self):
        self.scouted()
        self.assertFalse((self.home / "exchanges").exists())

    def test_the_brief_and_every_result_are_kept(self):
        self.write_settings(keep_exchanges=True)
        self.prepare()
        expected = {"01-scout-brief.md": (self.copy / ".kaz/brief.md").read_bytes()}
        self.assertIn("has not written", self.review()["outcome"])
        self.assertIn("has not written", self.review()["outcome"])  # asked again: the one note is enough
        self.result("Here is what I found.")
        expected["03-scout-result.unusable.json"] = (self.copy / ".kaz/result.json").read_bytes()
        self.assertIn("not valid JSON", self.review()["outcome"])
        expected["04-scout-brief.md"] = (self.copy / ".kaz/brief.md").read_bytes()  # sent again, with the reason
        self.result(GOOD)
        expected["05-scout-result.json"] = (self.copy / ".kaz/result.json").read_bytes()
        self.assertEqual(self.review()["stage"], "reviewed")
        self.assertFalse(self.copy.parent.exists())  # the working copy goes, what was exchanged stays
        folder, names = self.names()
        self.assertEqual(names, sorted([*expected, "02-scout-no-result.txt"]))
        for name, data in expected.items():
            self.assertEqual((folder / name).read_bytes(), data, name)
        self.assertNotEqual(expected["01-scout-brief.md"], expected["04-scout-brief.md"])
        index = (folder / "index.md").read_text(encoding="utf-8")
        self.assertTrue(index.startswith("# Read the project and propose details for "), index[:80])
        self.assertIn("05-scout-result.json  the result SCOUT left: proposals for 3 task(s)", index)
        self.assertEqual(self.kaz("clean")["kept"], [])
        self.assertEqual(self.names()[1], names)

    def test_a_folder_that_cannot_be_written_breaks_nothing(self):
        self.write_settings(keep_exchanges=True)
        (self.home / "exchanges").write_text("a file where the folder should be")
        self.scouted()


if __name__ == "__main__":
    unittest.main()
