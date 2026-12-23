"""Offline tests for the KazT3 window: its logic on real files, and one walk through the widgets.

Everything is fictional and lives in temporary folders. Nothing here reads the real T3 settings,
runs `t3`, or starts a worker.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import panel_logic as logic  # noqa: E402
import tasks as tasklist  # noqa: E402
from panel_logic import SetupError  # noqa: E402

SECRET = "sk-fictional-not-a-real-key"
FAKE_T3 = {
    "theme": "dark",
    "providerInstances": {
        "claudeAgent": {"driver": "claudeAgent", "displayName": "Mine",
                        "environment": [{"name": "API_KEY", "value": SECRET, "sensitive": True}],
                        "config": {"homePath": "somewhere"}},
        "codex": {"driver": "codex", "config": {"token": SECRET}},
    },
}
SOURCE_LIST = """# Paper Kite Bakery

## Open work

| Id | Task | Queue | Status | Areas | Done when | Depends |
|----|------|-------|--------|-------|-----------|---------|
| B1 | Fix the oven timer rounding down | Fix 1 | open | oven/ | A 90 second timer shows 1:30. | - |
| B2 | Finish the flour stock report | Finish 2 | open | reports/ | The report lists each flour with its weight. | - |
| B3 | Add a pickup time picker | New 3 | open | | | B1 |
| B4 | Decide which loaf goes on the poster | New 4 | waiting on approval | web/ | | - |

## Done

| Id | Task |
|----|------|
| B0 | Set up the till |
"""


def make_env(root, commands=("git", "claude", "codex")):
    """A pretend computer under `root`."""
    real_git = shutil.which("git")

    def which(name):
        if name == "git":
            return real_git
        return str(root / "bin" / name) if name in commands else None

    t3 = root / "t3" / "userdata" / "settings.json"
    t3.parent.mkdir(parents=True)
    t3.write_text(json.dumps(FAKE_T3, indent=2), encoding="utf-8")
    (root / "user").mkdir()
    return logic.Env(root / "user", root / "pointer" / "home.txt", t3, {}, which)


def make_project(root):
    project = root / "bakery"
    (project / "oven").mkdir(parents=True)
    (project / "requirements.txt").write_text("", encoding="utf-8")
    (project / "oven" / "timer.py").write_text("SECONDS = 90\n", encoding="utf-8")
    env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
               GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid")
    for args in (["init", "-q", "-b", "main"], ["add", "."], ["commit", "-q", "-m", "start"],
                 ["branch", "next-release"]):
        subprocess.run(["git", *args], cwd=project, env=env, check=True, capture_output=True)
    return project


class Case(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.env = make_env(self.root)

    def filled_settings(self):
        """What the wizard would hold just before Finish."""
        project = make_project(self.root)
        home = self.root / "kite-home"
        logic.create_home(home, project, self.env)
        choices = logic.instance_choices(self.env)
        cfg = logic.with_home(logic.default_settings(), home)
        cfg.update(project=str(project), target="main", roles=logic.default_roles(choices),
                   checks=logic.checks_from_rows([("tests", "{python} -m unittest discover", "600")]),
                   regression=logic.regression_from_text("{python} -m unittest {tests}",
                                                         {"match": ["*.py"]}),
                   test_paths=["tests/", "**/test_*.py"])
        logic.start_from_example(home)
        return cfg, choices


# ---------------------------------------------------------------- settings

class SettingsTests(Case):
    def assert_shape(self, example, saved, where="settings"):
        for key, value in example.items():
            self.assertIn(key, saved, f"{where} lacks {key}")
            kinds = (int, float) if isinstance(value, (int, float)) and not isinstance(value, bool) else type(value)
            self.assertIsInstance(saved[key], kinds, f"{where}.{key}")
            if isinstance(value, dict):
                # "options" is the effort, which a provider may leave at its own default.
                self.assert_shape({k: v for k, v in value.items() if k != "options"}, saved[key], f"{where}.{key}")

    def test_saved_settings_have_the_shape_of_the_example(self):
        cfg, choices = self.filled_settings()
        path = logic.save_settings(cfg, choices)
        example = json.loads((HERE / "settings.example.json").read_text(encoding="utf-8-sig"))
        saved = json.loads(path.read_text(encoding="utf-8"))
        self.assert_shape(example, saved)
        for check in saved["checks"]:
            self.assertTrue({"name", "argv", "timeout"} <= set(check))
        self.assertEqual(path, Path(cfg["home"]) / "settings.json")

    def test_defaults_suggest_two_providers_and_a_clean_orchestrator(self):
        roles = logic.default_roles(logic.instance_choices(self.env))
        self.assertEqual((roles["build"]["instanceId"], roles["check"]["instanceId"]), ("codex", "claudeAgent"))
        self.assertEqual(roles["orchestrator"]["instanceId"], logic.CLEAN_INSTANCE)
        self.assertEqual(roles["build"]["options"], [{"id": "reasoningEffort", "value": "medium"}])
        self.assertEqual(roles["build"]["runtimeMode"], "full-access")
        self.assertEqual(logic.role_problems(roles, logic.instance_choices(self.env)), [])

    def test_helper_accepts_what_the_window_saves(self):
        cfg, choices = self.filled_settings()
        path = logic.save_settings(cfg, choices)
        result = logic.run_helper("check", settings=path)
        self.assertTrue(result.ok, result.problem)
        self.assertIs(result.data["ok"], True)

    def test_save_is_atomic_and_keeps_what_the_window_does_not_show(self):
        cfg, choices = self.filled_settings()
        cfg["env_drop"] = "(MY_OWN)"
        path = logic.save_settings(cfg, choices)
        loaded = logic.load_settings(cfg["home"])
        self.assertEqual((loaded["env_drop"], loaded["checks"]), ("(MY_OWN)", cfg["checks"]))
        before = path.read_bytes()
        loaded["max_changed_lines"] = 50
        with mock.patch.object(logic.os, "replace", side_effect=OSError("disk full")):
            with self.assertRaises(SetupError):
                logic.save_settings(loaded, choices)
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual([p.name for p in path.parent.glob("*.tmp")], [])
        logic.save_settings(loaded, choices)
        self.assertEqual(logic.load_settings(cfg["home"])["max_changed_lines"], 50)

    def test_incomplete_settings_are_not_written(self):
        cfg, choices = self.filled_settings()
        cfg.update(checks=[], max_changed_lines="many", target="gone")
        with self.assertRaises(SetupError) as caught:
            logic.save_settings(cfg, choices)
        for words in ("test command", "size limit", "“gone”"):
            self.assertIn(words, str(caught.exception))
        self.assertFalse(logic.settings_path(cfg["home"]).exists())

    def test_build_and_check_must_differ(self):
        choices = {"claudeAgent": "claudeAgent", "claudeWork": "claudeAgent", "codex": "codex"}

        def problems(build, check):
            roles = {name: {"instanceId": instance, "model": "m"} for name, instance in
                     (("orchestrator", "kazOrchestrator"), ("build", build), ("check", check))}
            return " ".join(logic.role_problems(roles, choices))

        self.assertIn("different providers", problems("codex", "codex"))
        self.assertIn("different providers", problems("claudeAgent", "claudeWork"))
        self.assertIn("different providers", problems("typedByHand", "typedByHand"))
        self.assertEqual(problems("codex", "claudeAgent"), "")
        self.assertIn("not allowed to edit", problems(logic.CLEAN_INSTANCE, "codex"))

    def test_role_form_round_trip_keeps_other_options(self):
        previous = {"instanceId": "codex", "model": "old", "timeout": "1 hour",
                    "options": [{"id": "fastMode", "value": True}, {"id": "reasoningEffort", "value": "low"}]}
        role = logic.role_from_form("check", {"instanceId": "claudeAgent", "model": "new", "effort": "high"},
                                    {"claudeAgent": "claudeAgent"}, previous)
        self.assertEqual(role["options"], [{"id": "fastMode", "value": True}, {"id": "effort", "value": "high"}])
        self.assertEqual(role["timeout"], "1 hour")
        self.assertEqual(logic.role_form(role), {"instanceId": "claudeAgent", "model": "new", "effort": "high"})

    def test_commands_survive_being_shown_as_text(self):
        for argv in (["{python}", "-m", "pytest", "-q", "{tests}"], ["C:\\Program Files\\node\\npm.cmd", "test"],
                     ["sh", "-c", 'echo "a b"'], ["x", ""]):
            self.assertEqual(logic.split_command(logic.join_command(argv)), argv)
        with self.assertRaises(SetupError):
            logic.split_command('pytest "unclosed')
        with self.assertRaises(SetupError):
            logic.checks_from_rows([("t", "pytest", "soon")])


# ---------------------------------------------------------------- the computer, T3 and the folders

class ComputerTests(Case):
    def test_t3_reader_returns_only_ids_and_drivers(self):
        found = logic.read_t3_instances(self.env.t3_settings)
        self.assertEqual(found, [{"id": "claudeAgent", "driver": "claudeAgent"}, {"id": "codex", "driver": "codex"}])
        self.assertNotIn(SECRET, repr(found))

    def test_t3_reader_tolerates_missing_and_broken_files(self):
        self.assertEqual(logic.read_t3_instances(self.root / "nowhere.json"), [])
        for content in (b"{not json", b"[]", b"\xff\xfe\x00", b'{"providerInstances": []}',
                        b'{"providerInstances": {"a": 5, "b": {}}}'):
            path = self.root / "broken.json"
            path.write_bytes(content)
            self.assertEqual(logic.read_t3_instances(path), [], content)

    def test_prerequisites_say_what_is_missing_and_how_to_get_it(self):
        self.env.which = lambda name: None
        self.env.t3_settings = self.root / "none.json"
        items = {item["id"]: item for item in logic.prerequisites(self.env)}
        for name in ("git", "t3", "providers"):
            self.assertEqual(items[name]["state"], "needs_you")
            self.assertTrue(items[name]["how"] and items[name]["purpose"])
        self.assertEqual(items["python"]["state"], "ready")

    def test_t3_is_found_in_the_usual_place(self):
        app = self.root / "local" / "Programs" / "t3code"
        app.mkdir(parents=True)
        (app / "Uninstall T3 Code.exe").write_text("")
        (app / "T3 Code (Beta).exe").write_text("")
        self.env.environ = {"LOCALAPPDATA": str(self.root / "local")}
        self.assertEqual(Path(logic.find_t3(self.env)).name, "T3 Code (Beta).exe")

    def test_project_must_be_the_top_of_a_git_repository(self):
        project = make_project(self.root)
        info = logic.git_info(project)
        self.assertEqual((info["ok"], info["default"]), (True, "main"))
        self.assertIn("next-release", info["branches"])
        self.assertIn("top folder", logic.git_info(project / "oven")["problem"])
        self.assertIn("not a Git repository", logic.git_info(self.root / "user")["problem"])

    def test_home_is_created_only_on_confirm(self):
        project = make_project(self.root)
        home = logic.default_home(project, self.env)
        self.assertEqual(home, self.root / "bakery-kazt3")
        logic.home_problems(home, project, self.env)
        self.assertFalse(home.exists())
        self.assertIsNone(logic.read_pointer(self.env))
        logic.create_home(home, project, self.env)
        self.assertTrue((home / "work").is_dir())
        self.assertEqual(logic.read_pointer(self.env), home)

    def test_bad_home_folders_are_refused(self):
        project = make_project(self.root)
        dirty = self.root / "dirty"
        dirty.mkdir()
        (dirty / "AGENTS.md").write_text("do things", encoding="utf-8")
        for home, words in ((project / "kazt3", "inside your project"), (self.root, "inside this folder"),
                            (dirty, "AGENTS.md"), (Path("relative"), "full path")):
            with self.assertRaises(SetupError) as caught:
                logic.create_home(home, project, self.env)
            self.assertIn(words, str(caught.exception))
        self.assertFalse((project / "kazt3").exists())
        _, warnings = logic.home_problems(dirty / "sub", project, self.env)
        self.assertIn("AGENTS.md", " ".join(warnings))


# ---------------------------------------------------------------- the task list

class ListTests(Case):
    def setUp(self):
        super().setUp()
        self.home = self.root / "home"
        self.home.mkdir()
        self.source = self.root / "bakery-plans.md"
        self.source.write_text(SOURCE_LIST, encoding="utf-8")
        self.path = self.home / "tasks.csv"

    def rows(self, report):
        return {r["id"]: r for r in logic.report_rows(report, tasklist.load(self.path))}

    def test_migration_round_trip_leaves_the_source_alone(self):
        before = self.source.read_bytes()
        report = logic.import_list(self.source, self.home)
        rows = self.rows(report)
        self.assertEqual(rows["B1"]["group"], "ready_after_confirm")
        self.assertEqual(rows["B3"]["group"], "needs_input")
        self.assertEqual(rows["B0"]["group"], "not_for_pipeline")
        summary = logic.report_summary(report)
        self.assertIn("5 tasks", summary["headline"])
        self.assertIn("missing acceptance criteria: 2", summary["blocking"])

        report = logic.correct_row(self.path, "B3", {"criteria": "A time can be chosen.", "areas": "web/pickup/",
                                                     "kind": "new", "order": "30", "state": "ready"})
        self.assertEqual(self.rows(report)["B3"]["state"], "ready")
        report = logic.split_row(self.path, "B2", "Weigh the flour\n\nPrint the report\n")
        self.assertEqual([k for k in self.rows(report) if k.startswith("B2")], ["B2a", "B2b"])
        report = logic.drop_row(self.path, "B4")
        self.assertNotIn("B4", self.rows(report))
        report = logic.confirm_ready(self.path, report)
        self.assertEqual(tasklist.load(self.path)["B1"]["state"], "ready")
        self.assertIn("B1", tasklist.eligible(tasklist.load(self.path), {}, {}).start)
        self.assertEqual(self.source.read_bytes(), before)
        self.assertEqual([p.name for p in self.home.glob("tasks.import*")], [])

    def test_replacing_a_list_needs_a_yes_and_keeps_the_old_one(self):
        logic.start_from_example(self.home)
        old = self.path.read_bytes()
        with self.assertRaises(SetupError):
            logic.import_list(self.source, self.home)
        with self.assertRaises(SetupError):
            logic.start_from_example(self.home)
        bad = self.root / "empty.md"
        bad.write_text("nothing here", encoding="utf-8")
        with self.assertRaises(tasklist.TaskError):
            logic.import_list(bad, self.home, replace=True)
        self.assertEqual(self.path.read_bytes(), old)
        logic.import_list(self.source, self.home, replace=True)
        self.assertEqual([p.read_bytes() for p in self.home.glob("tasks.csv.*.bak")], [old])
        with self.assertRaises(SetupError):
            logic.import_list(self.path, self.home, replace=True)

    def test_a_row_cannot_be_ready_without_criteria_and_areas(self):
        logic.import_list(self.source, self.home)
        before = self.path.read_bytes()
        with self.assertRaises(tasklist.TaskError):
            logic.correct_row(self.path, "B3", {"state": "ready"})
        with self.assertRaises(SetupError):
            logic.split_row(self.path, "B2", "only one")
        with self.assertRaises(tasklist.TaskError):
            logic.drop_row(self.path, "B1")  # B3 depends on it
        self.assertEqual(self.path.read_bytes(), before)

    def test_editing_postponing_moving_and_finishing(self):
        logic.start_from_example(self.home)
        with self.assertRaises(SetupError):
            logic.edit_task(self.path, "T004", {"state": "ready"})
        logic.edit_task(self.path, "T001", {"state": "ready"})
        logic.edit_task(self.path, "T001", {"order": "15"})
        self.assertEqual(tasklist.load(self.path)["T001"]["rev"], "1")
        logic.edit_task(self.path, "T001", {"criteria": "Exactly the threshold ships free."})
        self.assertEqual(tasklist.load(self.path)["T001"]["rev"], "2")
        self.assertEqual(logic.edit_task(self.path, "T001", {"order": "15"}), [])

        logic.move_step(self.path, "T002", -1)
        self.assertEqual([t["id"] for t in tasklist.ordered(tasklist.load(self.path))][:2], ["T002", "T001"])
        logic.move_step(self.path, "T002", 1)
        self.assertEqual([t["id"] for t in tasklist.ordered(tasklist.load(self.path))][:2], ["T001", "T002"])
        with self.assertRaises(SetupError):
            logic.move_step(self.path, "T001", -1)
        with self.assertRaises(SetupError):
            logic.move_step(self.path, "T002", 1)  # features never come before fixes

        logic.list_action(self.path, "postpone", "T001", "2999-01-01")
        self.assertEqual(tasklist.load(self.path)["T001"]["until"], "2999-01-01")
        logic.list_action(self.path, "resume", "T001")
        logic.list_action(self.path, "done", "T001")
        self.assertEqual(tasklist.load(self.path)["T001"]["state"], "done")

    def test_overview_shows_what_the_record_knows(self):
        logic.start_from_example(self.home)
        logic.edit_task(self.path, "T001", {"state": "ready"})
        logic.edit_task(self.path, "T002", {"state": "ready"})
        cfg = logic.with_home(logic.default_settings(), self.home)
        report = {"achieved": [{"task": "T001", "title": "x", "when": "2027-01-01 10:00"}], "dropped": []}
        status = {"working": [{"task": "T002", "stage": "build"}], "waiting_for_owner": [],
                  "counts": {"verified": 1}}
        sections = {name: [row[0] for row in rows] for name, rows in logic.overview(cfg, [report, status])}
        self.assertEqual(sections["In progress"], ["T001", "T002"])
        self.assertEqual(sections["Needs you"], ["T004"])
        status = {"waiting_for_owner": [{"task": "T002", "stage": "parked", "outcome": "Needs a folder."}]}
        rows = {r["id"]: r["status"] for r in logic.task_rows(cfg, [status, None, "text"])}
        self.assertEqual(rows["T002"], "Needs you: Needs a folder.")


# ---------------------------------------------------------------- the helper

FAKE_HELPER = """
import sys, json, argparse
parser = argparse.ArgumentParser(prog="kaz")
parser.add_argument("command", choices=["words", "json", "hold", "crash", "silent", "slow", "detect"])
command = parser.parse_args().command
if command == "words": print("Nothing is running.")
if command == "json": print(json.dumps({"achieved": [], "note": "héllo — ok"}, ensure_ascii=False))
if command == "hold": print(json.dumps({"stage": "hold", "outcome": "The list has a mistake."}))
if command == "crash": sys.exit("boom: the disk went away")
if command == "slow":
    import time; time.sleep(30)
if command == "detect": print(json.dumps({"surprise": True}))
"""


class HelperTests(Case):
    def setUp(self):
        super().setUp()
        self.helper = self.root / "fake_kaz.py"
        self.helper.write_text(FAKE_HELPER, encoding="utf-8")

    def run_fake(self, command, **options):
        return logic.run_helper(command, helper=self.helper, **options)

    def test_answers_and_failures_become_plain_words(self):
        self.assertEqual(logic.answer_text(self.run_fake("words")), "Nothing is running.")
        self.assertIn("héllo — ok", logic.answer_text(self.run_fake("json")))
        missing = self.run_fake("doctor")
        self.assertFalse(missing.ok)
        self.assertIn("no “doctor” command", missing.problem)
        held = self.run_fake("hold")
        self.assertFalse(held.ok)
        self.assertIn("The list has a mistake.", held.problem)
        self.assertIn("boom", self.run_fake("crash").problem)
        self.assertIn("answered nothing", self.run_fake("silent").problem)
        self.assertIn("did not finish", self.run_fake("slow", timeout=2).problem)
        self.assertIn("missing", logic.run_helper("status", helper=self.root / "gone.py").problem)

    def test_unexpected_answers_are_not_guessed_at(self):
        for command in ("detect", "words", "crash"):
            with self.assertRaises(SetupError):
                logic.proposal(self.run_fake(command))
        self.assertFalse(logic.cleanup_preview(self.run_fake("words"))["understood"])
        self.assertEqual(logic.log_entries(None), [])

    def test_real_helper_answers_are_understood(self):
        cfg, choices = self.filled_settings()
        path = logic.save_settings(cfg, choices)
        found = logic.proposal(logic.run_helper("detect", "--project", cfg["project"]))
        self.assertEqual(found["checks"][0]["name"], "unittest")
        doctor = logic.run_helper("doctor", settings=path, cwd=cfg["home"])
        self.assertTrue(doctor.ok, doctor.problem)
        for command in ("status", "report"):
            result = logic.run_helper(command, settings=path)
            self.assertIsInstance(result.data, dict, result.problem)
        history = logic.run_helper("history", "--task", "T001", settings=path)
        self.assertIsInstance(history.data["events"], list, history.problem)
        cleanup = logic.run_helper("clean", "--dry-run", settings=path)
        self.assertTrue(logic.cleanup_preview(cleanup)["understood"], cleanup.problem or cleanup.text)

    def test_a_real_run_shows_up_in_overview_log_and_cleanup(self):
        """`prepare` and `gate` are local and deterministic, so this starts no AI worker."""
        cfg, choices = self.filled_settings()
        logic.edit_task(cfg["tasks"], "T001", {"state": "ready"})
        path = logic.save_settings(cfg, choices)

        def views():
            report, status = (logic.run_helper(name, settings=path) for name in ("report", "status"))
            sections = logic.overview(cfg, [report.data, status.data])
            return {name: [row[0] for row in rows] for name, rows in sections}

        started = logic.run_helper("prepare", "--task", "T001", settings=path)
        self.assertTrue(started.ok, started.problem)
        self.assertIn("T001", views()["In progress"])

        answer = {"summary": "", "regression_tests": [], "blocked": "The oven sensor is not in this project."}
        result_file = Path(started.data["worker"]["folder"]) / ".kaz" / "result.json"
        result_file.write_text(json.dumps(answer), encoding="utf-8")
        gated = logic.run_helper("gate", "--run", started.data["run"], settings=path)
        self.assertTrue(gated.ok, gated.problem)

        self.assertIn("T001", views()["Needs you"])
        history = logic.run_helper("history", "--task", "T001", settings=path)
        entries = logic.log_entries([history.data])
        self.assertIn("parked", [e["kind"] for e in entries])
        self.assertEqual({e["task"] for e in entries}, {"T001"})
        self.assertIn("oven sensor", " ".join(e["summary"] for e in entries))
        report = logic.run_helper("report", settings=path)
        status = logic.run_helper("status", settings=path)
        self.assertEqual(logic.tasks_with_history(report.data, status.data), ["T001"])
        preview = logic.cleanup_preview(logic.run_helper("clean", "--dry-run", settings=path))
        self.assertEqual((preview["remove"], len(preview["keep"])), ([], 1))
        self.assertIn("decision", preview["keep"][0][1])

    def test_log_keeps_problems_and_puts_the_newest_first(self):
        data = [{"task": "T001", "events": [
            {"time": "2027-01-01 09:00", "kind": "sent", "summary": "Handed to BUILD"},
            {"time": "2027-01-01 09:10", "kind": "gate", "summary": "Passed"},
            {"time": "2027-01-01 09:20", "kind": "gate", "summary": "Not accepted, 2 finding(s)"},
            {"time": "2027-01-01 09:20", "kind": "repair", "summary": "Repair 1 of 3"}]},
            {"waiting_for_owner": [{"task": "T002", "why": "Needs a folder.", "since": "2027-01-02 08:00"}]}]
        entries = logic.log_entries(data)
        self.assertEqual([e["kind"] for e in entries], ["parked", "repair", "gate"])
        self.assertEqual([e["task"] for e in entries], ["T002", "T001", "T001"])
        self.assertEqual(len(logic.log_entries(data, problems_only=False)), 5)
        self.assertEqual([e["task"] for e in logic.log_entries(data, task="T002")], ["T002"])
        self.assertEqual(logic.tasks_with_history({"worker_starts": {"by_task": {"T009": 2}}},
                                                  {"working": [{"task": "T001"}]}), ["T001", "T009"])

    def test_cleanup_preview_lists_both_sides(self):
        answer = {"outcome": "Would remove 1, kept 1.", "would_remove": ["T001-r1-ab"],
                  "kept": [{"folder": "T002-r1-cd", "why": "It waits for the owner."}]}
        found = logic.cleanup_preview(logic.Result(True, answer))
        self.assertEqual(found["remove"], [("T001-r1-ab", "")])
        self.assertEqual(found["keep"], [("T002-r1-cd", "It waits for the owner.")])


# ---------------------------------------------------------------- the Orchestrator

class OrchestratorTests(Case):
    def setUp(self):
        super().setUp()
        self.home = self.root / "home"
        self.home.mkdir()
        self.profile = self.root / "user" / ".claude-kazt3"

    def test_adding_the_provider_is_a_dry_run_until_applied(self):
        before = self.env.t3_settings.read_bytes()
        change = logic.add_provider_instance(self.env, self.home, self.profile)
        self.assertIn(logic.CLEAN_INSTANCE, change)
        self.assertNotIn(SECRET, change)
        self.assertEqual(self.env.t3_settings.read_bytes(), before)
        self.assertEqual(len(list(self.env.t3_settings.parent.iterdir())), 1)

        logic.add_provider_instance(self.env, self.home, self.profile, apply=True)
        after = json.loads(self.env.t3_settings.read_text(encoding="utf-8"))
        added = after["providerInstances"].pop(logic.CLEAN_INSTANCE)
        self.assertEqual(after, FAKE_T3)  # everything else as it was
        self.assertEqual(added["config"]["homePath"], str(self.profile))
        self.assertIn("orchestrator.md", added["config"]["launchArgs"])
        self.assertEqual([p.read_bytes() for p in self.env.t3_settings.parent.glob("*.bak")], [before])
        with self.assertRaises(SetupError):
            logic.add_provider_instance(self.env, self.home, self.profile, apply=True)

    def test_provider_is_never_added_to_settings_that_are_not_understood(self):
        self.env.t3_settings.write_bytes(b"{broken")
        with self.assertRaises(SetupError):
            logic.add_provider_instance(self.env, self.home, self.profile, apply=True)
        self.assertEqual(self.env.t3_settings.read_bytes(), b"{broken")
        self.env.t3_settings.unlink()
        with self.assertRaises(SetupError):
            logic.add_provider_instance(self.env, self.home, self.profile, apply=True)
        self.assertFalse(self.env.t3_settings.exists())

    def test_adding_the_project_is_a_dry_run_until_applied(self):
        calls = []

        def runner(argv, **_):
            calls.append(argv)
            return subprocess.CompletedProcess(argv, 0, "Added project.", "")

        self.env = make_env(self.root / "other", ("git", "t3"))
        change = logic.register_project(self.env, self.home, runner=runner)
        self.assertEqual(calls, [])
        self.assertIn("project add", change)
        logic.register_project(self.env, self.home, apply=True, runner=runner)
        self.assertEqual(calls[0][1:], ["project", "add", str(self.home), "--title", "KazT3"])
        with self.assertRaises(SetupError):
            logic.register_project(self.env, self.home, apply=True,
                                   runner=lambda argv, **_: subprocess.CompletedProcess(argv, 1, "", "no server"))
        with self.assertRaises(SetupError):
            logic.register_project(self.env, self.root / "a&b", apply=True, runner=runner)
        self.env.which = lambda name: None
        with self.assertRaises(SetupError):
            logic.register_project(self.env, self.home)

    def test_the_everyday_profile_is_never_touched(self):
        everyday = self.env.user_home / ".claude"
        with self.assertRaises(SetupError):
            logic.create_profile(everyday, self.env)
        self.assertFalse(everyday.exists())
        path = logic.create_profile(self.profile, self.env)
        self.assertTrue(logic.profile_ready(self.profile))
        path.write_text('{"mine": 1}', encoding="utf-8")
        with self.assertRaises(SetupError):
            logic.create_profile(self.profile, self.env)
        self.assertEqual(path.read_text(encoding="utf-8"), '{"mine": 1}')
        self.assertFalse(logic.profile_ready(self.profile))

    def test_instructions_point_at_this_helper(self):
        text = logic.install_instructions(self.home).read_text(encoding="utf-8")
        self.assertNotIn("<KAZ>", text)
        self.assertIn(logic.slashed(HERE / "kaz.py"), text)
        self.assertIn(logic.slashed(self.home / "settings.json"), text)

    def test_steps_show_their_state(self):
        cfg = logic.with_home(logic.default_settings(), self.home)
        cfg["roles"] = logic.default_roles(logic.instance_choices(self.env))
        setup = {"draft": {}, "profile": str(self.profile), "confirmed": {}}

        def states():
            return {s["id"]: s["state"] for s in logic.orchestrator_steps(self.env, cfg, setup)}

        self.assertEqual(states()["instructions"], "not_set_up")
        self.assertEqual(states()["provider"], "not_set_up")
        self.assertEqual(states()["signin"], "needs_you")
        logic.install_instructions(self.home)
        logic.create_profile(self.profile, self.env)
        logic.add_provider_instance(self.env, self.home, self.profile, apply=True)
        setup["confirmed"] = {"signed_in": True, "project_added": True}
        now = states()
        for name in ("home", "instructions", "profile", "signin", "provider", "project"):
            self.assertEqual(now[name], "ready", name)
        (self.home / "orchestrator.md").write_text("old", encoding="utf-8")
        self.assertEqual(states()["instructions"], "needs_you")
        self.assertNotIn("orchestrator.md", logic.first_message(self.home, cfg))

        cfg["roles"]["orchestrator"]["instanceId"] = "claudeAgent"
        self.assertNotIn("signin", states())
        self.assertIn("orchestrator.md", logic.first_message(self.home, cfg))


# ---------------------------------------------------------------- the widgets

def tk_root():
    try:
        import tkinter
        root = tkinter.Tk()
    except Exception as exc:  # no display, or Python without Tk
        raise unittest.SkipTest(f"no window can be opened here: {exc}") from None
    root.withdraw()
    return root


class WindowTests(Case):
    def open_app(self):
        root = tk_root()
        self.addCleanup(root.destroy)
        import panel
        self.errors = []
        app = panel.App(root, self.env, threaded=False)
        app.confirm = lambda *_: True
        app.confirm_change = lambda *_: False  # never changes T3
        root.report_callback_exception = lambda kind, value, trace: self.errors.append(value)
        return panel, root, app

    def next_start(self, panel):
        """A second window, standing for the next start of the program."""
        root = tk_root()
        self.addCleanup(root.destroy)
        return panel.App(root, self.env, threaded=False)

    def step(self, app, root, expected):
        self.assertEqual(app.view.key, expected, app.message.cget("text"))
        root.update()
        return app.view.section

    def test_window_opens_and_closes(self):
        _, root, app = self.open_app()
        root.update()
        self.assertEqual(app.view.key, "parts")
        self.assertEqual(self.errors, [])

    def test_a_whole_setup_and_every_tab(self):
        project = make_project(self.root)
        source = self.root / "bakery-plans.md"
        source.write_text(SOURCE_LIST, encoding="utf-8")
        home = self.root / "kite-home"
        panel, root, app = self.open_app()

        self.step(app, root, "parts")
        app.view.advance()
        section = self.step(app, root, "project")
        app.view.advance()
        self.step(app, root, "project")  # nothing chosen, so it stays and says why
        self.assertIn("Choose your project", app.message.cget("text"))
        section.path.insert(0, str(project))
        app.view.advance()
        section = self.step(app, root, "home")
        section.set(home)
        self.assertFalse(home.exists())
        app.view.advance()
        section = self.step(app, root, "tests")
        self.assertEqual(section.rows[0][1].get(), "unittest")
        app.view.advance()
        self.step(app, root, "workers")
        app.view.advance()
        self.step(app, root, "rules")
        app.view.advance()
        section = self.step(app, root, "tasks")
        section.import_file(source)
        section.table.view.selection_set("B1")
        root.update()
        section.save_row()
        section.confirm_all()
        self.assertEqual(tasklist.load(home / "tasks.csv")["B1"]["state"], "ready")
        app.view.advance()
        section = self.step(app, root, "orchestrator")
        for key in ("copy_instructions", "create_profile", "copy_provider", "add_provider", "copy_signin",
                    "copy_message", "confirm:signed_in"):
            section.act(key)
            self.assertNotEqual(str(app.message.cget("foreground")), panel.TONES["error"],
                                f"{key}: {app.message.cget('text')}")
        self.assertEqual(json.loads(self.env.t3_settings.read_text(encoding="utf-8")), FAKE_T3)
        app.view.advance()
        root.update()
        self.assertIn("Setup is complete", app.message.cget("text"))
        saved = logic.load_settings(home)
        self.assertEqual(saved["project"], str(project))
        self.assertEqual(logic.read_pointer(self.env), home)

        app.view.primary.invoke()  # the button now opens the everyday view
        self.assertIsInstance(app.view, panel.OverviewTab)
        for key, _, _ in panel.TABS:
            app.show_tab(key)
            root.update()
            self.assertEqual(self.errors, [], key)
            self.assertNotEqual(str(app.message.cget("foreground")), panel.TONES["error"],
                                f"{key}: {app.message.cget('text')}")

        app.show_tab("tasks")
        tab = app.view
        tab.table.view.selection_set("B1")
        root.update()
        before = (home / "tasks.csv").read_bytes()
        tab.save()
        self.assertEqual((home / "tasks.csv").read_bytes(), before)
        tab.postpone()
        self.assertEqual(tasklist.load(home / "tasks.csv")["B1"]["state"], "postponed")
        tab.table.view.selection_set("B1")
        tab.simple("resume")
        self.assertEqual(tasklist.load(home / "tasks.csv")["B1"]["state"], "ready")

        app.show_tab("settings")
        app.view.sections[3].numbers["parallel"].set("4")
        app.view.save()
        self.assertEqual(logic.load_settings(home)["parallel"], 4)
        self.assertEqual(logic.load_settings(home)["checks"], saved["checks"])

        app.show_setup("parts")
        for index, (key, _, _) in enumerate(panel.STEPS):
            app.view.jump(index)
            self.step(app, root, key)
        self.assertEqual(self.errors, [])

        # opening the window again goes straight to the everyday view
        again = self.next_start(panel)
        self.assertIsInstance(again.view, panel.OverviewTab)

    def test_closing_the_wizard_midway_loses_nothing(self):
        project = make_project(self.root)
        panel, root, app = self.open_app()
        app.view.advance()
        app.view.section.path.insert(0, str(project))
        app.view.advance()
        app.view.section.set(self.root / "kite-home")
        app.view.advance()
        app.view.advance()  # tests confirmed
        self.assertEqual(app.view.key, "workers")
        again = self.next_start(panel)
        self.assertEqual(again.view.key, "workers")
        self.assertEqual(again.cfg["project"], str(project))
        self.assertTrue(again.cfg["checks"])


if __name__ == "__main__":
    unittest.main()
