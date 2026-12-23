"""Offline tests for the KazT3 window: its logic on real files, and one walk through the widgets.

Everything is fictional and lives in temporary folders. Nothing here reads the real T3 settings,
runs `t3`, or starts a worker.
"""
import datetime as dt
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
import minimum  # noqa: E402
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
        cfg["delivery"]["pre_publish"] = logic.pre_publish_from_text("{python} -m unittest discover", "900")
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

    def test_every_role_driver_and_delivery_setting_survives_a_round_trip(self):
        cfg, choices = self.filled_settings()
        cfg["roles"]["scout"] = logic.role_from_form(
            "scout", {"instanceId": "codex", "model": "gpt-x", "effort": "high", "timeout": "1 hour",
                      "access": "auto"}, choices, cfg["roles"]["scout"])
        cfg.update(publish="task", auto_merge=True)
        cfg["delivery"] = {"remote": "upstream", "branch_prefix": "work/kite-", "batch_size": 3,
                           "pre_publish": {"argv": ["make", "test"], "timeout": 60}, "merge_method": "squash",
                           "routine": {"max_changed_lines": 25, "kinds": ["fix"]},
                           "ci": {"rerun_failed": 2, "required_checks": ["build / tests"]}, "gh": ["gh"]}
        logic.save_settings(cfg, choices)
        loaded = logic.load_settings(cfg["home"])
        self.assertEqual(loaded["delivery"], cfg["delivery"])
        self.assertEqual((loaded["publish"], loaded["auto_merge"]), ("task", True))
        self.assertEqual({name: role["driver"] for name, role in loaded["roles"].items()},
                         {"orchestrator": "claudeAgent", "build": "codex", "check": "claudeAgent",
                          "scout": "codex", "audit": "claudeAgent"})
        scout = loaded["roles"]["scout"]
        self.assertEqual((scout["timeout"], scout["runtimeMode"]), ("1 hour", "auto"))
        self.assertEqual(scout["options"], [{"id": "reasoningEffort", "value": "high"}])
        result = logic.run_helper("check", settings=logic.settings_path(cfg["home"]))
        self.assertTrue(result.ok, result.problem)

    def test_optional_roles_can_be_left_out(self):
        cfg, choices = self.filled_settings()
        for name in logic.OPTIONAL_ROLES:
            del cfg["roles"][name]
        saved = json.loads(logic.save_settings(cfg, choices).read_text(encoding="utf-8"))
        self.assertEqual(set(saved["roles"]), {"orchestrator", "build", "check"})
        self.assertTrue(logic.run_helper("check", settings=logic.settings_path(cfg["home"])).ok)
        cfg["roles"]["scout"] = {"instanceId": "codex", "model": ""}
        self.assertIn("SCOUT", " ".join(logic.role_problems(cfg["roles"], choices)))
        cfg["roles"]["scout"] = {"instanceId": "codex", "model": "m", "timeout": "soon"}
        self.assertIn("time limit of SCOUT", " ".join(logic.role_problems(cfg["roles"], choices)))

    def test_earlier_settings_gain_delivery_and_drivers(self):
        cfg, choices = self.filled_settings()
        old = {key: value for key, value in cfg.items() if key not in ("delivery", "publish", "auto_merge")}
        old["roles"] = {name: {k: v for k, v in role.items() if k != "driver"} for name, role in cfg["roles"].items()}
        old["delivery"] = {"publish": "per_task", "auto_merge": True, "remote": "fork", "ci": {"rerun_failed": 0}}
        logic.settings_path(cfg["home"]).write_text(json.dumps(old), encoding="utf-8")
        loaded = logic.load_settings(cfg["home"])
        self.assertEqual((loaded["publish"], loaded["auto_merge"], loaded["delivery"]["remote"]), ("task", True, "fork"))
        self.assertEqual(loaded["delivery"]["ci"], {"rerun_failed": 0, "required_checks": []})
        self.assertNotIn("publish", loaded["delivery"])
        saved = json.loads(logic.save_settings(loaded, choices).read_text(encoding="utf-8"))
        self.assertEqual(saved["roles"]["build"]["driver"], "codex")

    def test_delivery_mistakes_are_named_in_plain_words(self):
        cfg = logic.default_settings()
        self.assertEqual(logic.delivery_problems(cfg), [])
        cfg.update(publish="never")
        cfg["delivery"].update(remote="", branch_prefix="/x", batch_size=0, merge_method="octopus", gh=[],
                               pre_publish={"timeout": 5})
        cfg["delivery"]["routine"]["max_changed_lines"] = "many"
        cfg["delivery"]["ci"]["rerun_failed"] = -1
        self.assertEqual(len(logic.delivery_problems(cfg)), 9)
        copy = logic.merge(cfg)
        copy["delivery"]["routine"]["kinds"].append("new")
        self.assertNotIn("new", cfg["delivery"]["routine"]["kinds"])  # an edited copy changes nothing else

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

    def test_an_older_git_is_usable_but_named_for_publishing(self):
        for said, warned in (("git version 2.39.1", True), ("git version 2.40.0.windows.1", False)):
            with mock.patch.object(logic, "_version_of", return_value=said):
                item = next(one for one in logic.prerequisites(self.env) if one["id"] == "git")
            self.assertEqual((item["state"], "2.40" in item["how"]), ("ready", warned), said)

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


    def test_the_minimum_python_comes_from_one_place(self):
        self.assertEqual(logic.MIN_PYTHON, minimum.MINIMUM_PYTHON)
        older = (minimum.MINIMUM_PYTHON[0], minimum.MINIMUM_PYTHON[1] - 1, 0)
        item = logic.python_item(older)
        self.assertEqual(item["state"], "needs_you")
        self.assertEqual(item["detail"], minimum.problem(older))
        self.assertTrue(item["how"])
        self.assertEqual(logic.python_item((*minimum.MINIMUM_PYTHON, 0))["state"], "ready")
        launcher = (HERE / "kazt3.cmd").read_text(encoding="ascii")
        self.assertIn("minimum.py", launcher)
        self.assertNotRegex(launcher, r"\b3\.\d")

    def test_the_window_says_so_when_python_is_too_old(self):
        import panel
        shown = []
        with mock.patch.object(panel.minimum, "problem", return_value="KazT3 needs a newer Python."), \
                mock.patch.object(panel.tk, "Tk"), \
                mock.patch.object(panel.messagebox, "showerror", lambda *a, **k: shown.append(a[1])):
            self.assertEqual(panel.too_old(), 1)
        self.assertEqual(len(shown), 1)
        self.assertIn("KazT3 needs a newer Python.", shown[0])

    @unittest.skipUnless(os.name == "nt", "the launcher is for Windows")
    def test_the_launcher_reaches_the_helper(self):
        done = subprocess.run(["cmd", "/c", str(HERE / "kazt3.cmd"), "--help"], capture_output=True, text=True,
                              timeout=60)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("usage: kaz", done.stdout)

    @unittest.skipUnless(os.name == "nt", "the launcher is for Windows")
    def test_the_launcher_says_in_one_sentence_that_python_is_too_old(self):
        shutil.copy2(HERE / "kazt3.cmd", self.root)
        rule = (HERE / "minimum.py").read_text(encoding="utf-8")
        raised = rule.replace("MINIMUM_PYTHON = %r" % (minimum.MINIMUM_PYTHON,), "MINIMUM_PYTHON = (99, 0)")
        self.assertNotEqual(raised, rule)
        (self.root / "minimum.py").write_text(raised, encoding="utf-8")
        done = subprocess.run(["cmd", "/c", str(self.root / "kazt3.cmd"), "status"], capture_output=True, text=True,
                              timeout=60, stdin=subprocess.DEVNULL)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn("KazT3 needs Python 99.0 or newer", done.stdout)


# ---------------------------------------------------------------- delivery

FAKE_GH = """
import sys
print("Logged in to github.com account fictional-person (token gho_fictional)")
sys.exit(0 if sys.argv[1:] == ["signed-in", "auth", "status"] else 1)
"""


class DeliveryTests(Case):
    def test_remotes_are_listed_without_their_secrets(self):
        project = make_project(self.root)
        self.assertEqual(logic.remote_list(project), [])
        tone, words = logic.remote_state([], "origin")
        self.assertEqual(tone, "needs_you")
        self.assertIn("Publishing is off", words)
        self.assertIn("git remote add origin", words)
        for name, url in (("origin", f"https://someone:{SECRET}@example.invalid/kite/bakery.git"),
                          ("backup", "git@example.invalid:kite/bakery.git")):
            subprocess.run(["git", "remote", "add", name, url], cwd=project, check=True, capture_output=True)
        remotes = logic.remote_list(project)
        self.assertEqual([name for name, _ in remotes], ["backup", "origin"])
        self.assertNotIn(SECRET, repr(remotes))
        self.assertEqual(dict(remotes)["origin"], "https://example.invalid/kite/bakery.git")
        self.assertEqual(logic.remote_state(remotes, "origin")[0], "ok")
        self.assertIn("no remote called “gone”", logic.remote_state(remotes, "gone")[1])
        self.assertEqual(logic.remote_list(""), [])

    def test_the_github_cli_state_never_shows_the_account(self):
        fake = self.root / "fake_gh.py"
        fake.write_text(FAKE_GH, encoding="utf-8")
        for argument, state, words in (("signed-in", "ready", "Found and signed in."),
                                       ("signed-out", "needs_you", "not signed in")):
            found = logic.gh_state(self.env, ["{python}", str(fake), argument])
            self.assertEqual(found["state"], state)
            self.assertIn(words, found["text"])
            self.assertNotIn("fictional", found["text"])
        missing = logic.gh_state(self.env, ["gh"])  # the pretend computer has no gh
        self.assertEqual(missing["state"], "not_set_up")
        self.assertIn("cli.github.com", missing["text"])

        def slow(*args, **kwargs):
            raise subprocess.TimeoutExpired(args[0], 30)

        self.env.which = lambda name: name
        self.assertIn("could not be checked", logic.gh_state(self.env, ["gh"], runner=slow)["text"])

    def test_the_check_before_publishing(self):
        cfg = {"checks": [{"name": "tests", "argv": ["make", "test"]}]}
        self.assertEqual(logic.check_suggestions(cfg, ["ci.yml: make test", "ci.yml: make lint"]),
                         ["make test", "make lint"])
        self.assertIsNone(logic.pre_publish_from_text("  ", "60"))
        self.assertEqual(logic.pre_publish_from_text("make test", "", {"argv": ["old"], "timeout": 5}),
                         {"argv": ["make", "test"], "timeout": 1800})
        with self.assertRaises(SetupError):
            logic.pre_publish_from_text("make test", "soon")

    def test_batches_say_what_they_wait_for(self):
        report = {"batches": [
            {"batch": "a1", "stage": "merged", "tasks": [{"task": "T000"}], "pull_request": "https://example.invalid/1"},
            {"batch": "b2", "stage": "proposed", "waits_for": "publishing", "tasks": [{"task": "T001"}]}]}
        status = {"batches": [{"batch": "b2", "stage": "published", "waits_for": "the merge",
                               "tasks": [{"task": "T001"}, {"task": "T002"}], "pull_request": "file:///etc"}]}
        rows = logic.batch_rows({"auto_merge": False}, report, status)
        self.assertEqual([(r["batch"], r["tasks"], r["stage"], r["waits"]) for r in rows],
                         [("a1", "T000", "Merged", "Nothing"),
                          ("b2", "T001, T002", "Published", "Your yes to merge")])
        self.assertEqual((rows[0]["url"], rows[1]["url"]), ("https://example.invalid/1", ""))
        self.assertEqual(logic.batch_rows({"publish": "batch"}, report)[1]["waits"], "Your yes to publish")
        self.assertEqual(logic.batch_rows({"publish": "auto"}, report)[1]["waits"], "Publishing")
        self.assertEqual(logic.batch_rows({}, None, "text"), [])

    def test_the_run_mode_and_pause_are_said_plainly(self):
        self.assertIn("asks you before each new task",
                      logic.mode_line({"mode": "running", "run_mode": "single"})[0])
        line, attention = logic.mode_line({"mode": "paused", "run_mode": "run_until_blocked"})
        self.assertTrue(attention and line.startswith("Paused") and "until nothing can start" in line)
        self.assertTrue(logic.mode_line({"mode": "stopped"})[0].startswith("Stopped"))
        self.assertIn("not known", logic.mode_line(None)[0])


class ReliabilityTests(Case):
    def test_flaky_checks_keep_the_helpers_ranking(self):
        data = {"checks": [{"check": "unit / windows", "flaky": 3, "failed": 1, "not_known_yet": 0, "last": "today"},
                           {"check": "lint", "flaky": 0, "failed": 2}]}
        self.assertEqual(logic.flaky_rows(data),
                         [("unit / windows", 3, 1, 0, "today"), ("lint", 0, 2, 0, "")])
        self.assertEqual(logic.flaky_rows(None), [])

    def test_late_and_held_work(self):
        status = {"overdue": [{"task": "T001", "title": "Oven", "minutes": 50, "timeout": "45 minutes"}],
                  "held": [{"task": "T002", "title": "Flour", "outcome": "You postponed it."}],
                  "waiting_for_owner": [{"task": "T003"}]}
        rows = logic.attention_rows(status)
        self.assertEqual([(r[0], r[1]) for r in rows],
                         [("T001  Oven", "Late: 50 minutes"), ("T002  Flour", "On hold")])
        self.assertIn("45 minutes", rows[0][2])
        self.assertEqual(logic.waiting_count(status), 1)
        self.assertEqual(logic.attention_rows({}), [])


class ScoutTests(Case):
    def test_drafts_that_lack_details_are_counted(self):
        source = self.root / "bakery-plans.md"
        source.write_text(SOURCE_LIST, encoding="utf-8")
        logic.import_list(source, self.root)
        # B0 was finished in the source list, so it is left out. B1 and B2 are complete; B3 and B4 are not.
        self.assertEqual(logic.draft_gaps(self.root / "tasks.csv"), (4, 2))

    def test_the_latest_proposal_is_shown_with_its_file(self):
        self.assertIn("not been asked", logic.scout_view(self.root, {"runs": []})["line"])
        folder = self.root / "scout" / "ab12"
        data = {"runs": [{"run": "ab12", "stage": "reviewed", "asked": 4, "proposed": 3, "accepted": 1,
                          "refused": 1}], "left_to_scout": 2}
        self.assertIsNone(logic.scout_view(self.root, data)["proposal"])  # no file written
        folder.mkdir(parents=True)
        (folder / "proposal.md").write_text("# Proposal", encoding="utf-8")
        found = logic.scout_view(self.root, data)
        self.assertEqual(found["proposal"], folder / "proposal.md")
        for words in ("4 draft(s) asked", "3 proposed", "1 written", "1 refused", "2 draft(s) not looked at",
                      "proposal.md"):
            self.assertIn(words, found["line"])
        data["runs"].append({"run": "cd34", "stage": "scout is reading", "asked": 2})
        later = logic.scout_view(self.root, data)
        self.assertIn("reading 2 draft(s)", later["line"])
        self.assertEqual(later["proposal"], folder / "proposal.md")  # the last finished one stays reachable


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
        self.assertEqual(logic.log_rows(None), [])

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
        for view in logic.LOG_VIEWS:  # every filter the Log tab offers is one the helper takes
            for period in logic.LOG_PERIODS:
                args = logic.history_args("", view, period)
                history = logic.run_helper("history", *args, settings=path)
                self.assertTrue(history.ok, f"{view}/{period}: {history.problem}")
        flaky = logic.run_helper("flaky", settings=path)
        self.assertEqual(logic.flaky_rows(flaky.data), [], flaky.problem)
        scout = logic.run_helper("scout-status", settings=path)
        self.assertTrue(scout.ok, scout.problem)
        self.assertIn("not been asked", logic.scout_view(cfg["home"], scout.data)["line"])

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
        for task in ("T001", ""):
            history = logic.run_helper("history", *logic.history_args(task), settings=path)
            entries = logic.log_rows(history.data)
            self.assertIn("Needs you", [e["kind"] for e in entries])
            self.assertEqual({e["task"] for e in entries}, {"T001"})
            self.assertIn("oven sensor", " ".join(e["summary"] for e in entries))
        everything = logic.run_helper("history", *logic.history_args("", "Everything"), settings=path)
        self.assertGreater(len(logic.log_rows(everything.data, "Everything")), len(entries))
        self.assertEqual(logic.log_rows(everything.data, "Everything")[-1]["kind"], "Started")  # oldest last
        preview = logic.cleanup_preview(logic.run_helper("clean", "--dry-run", settings=path))
        self.assertEqual((preview["remove"], len(preview["keep"])), ([], 1))
        self.assertIn("decision", preview["keep"][0][1])

    def test_the_log_asks_once_with_the_chosen_filters(self):
        day = dt.date(2027, 3, 10)
        self.assertEqual(logic.history_args(today=day),
                         ["--limit", "200", "--kinds", ",".join(logic.LOG_VIEWS["Failures and holds"])])
        self.assertEqual(logic.history_args("T001", "Everything", "Last 7 days", today=day),
                         ["--limit", "200", "--task", "T001", "--since", "2027-03-04"])
        self.assertEqual(logic.history_args("", "Decisions", "Today", today=day)[2:],
                         ["--kinds", "decision,paused,continued,mode,note", "--since", "2027-03-10"])

    def test_log_keeps_what_did_not_pass_and_the_order_given(self):
        newest_first = [
            {"time": "2027-01-01 09:30", "task": "T001", "kind": "verdict", "summary": "FIX for 0123456789"},
            {"time": "2027-01-01 09:25", "task": "T001", "kind": "verdict", "summary": "PASS for 0123456789"},
            {"time": "2027-01-01 09:20", "task": "T001", "kind": "gate", "summary": "Not accepted, 2 finding(s)"},
            {"time": "2027-01-01 09:20", "task": "T001", "kind": "gate", "summary": "Passed"},
            {"time": "2027-01-01 09:10", "task": None, "kind": "ci", "summary": "Batch a1: CI is green"},
            {"time": "2027-01-01 09:05", "task": None, "kind": "ci", "summary": "Batch a1: CI is green; flaky: unit"}]
        rows = logic.log_rows({"events": newest_first})
        self.assertEqual([(r["kind"], r["summary"]) for r in rows],
                         [("Review", "FIX for 0123456789"), ("Tests", "Not accepted, 2 finding(s)"),
                          ("CI", "Batch a1: CI is green; flaky: unit")])
        self.assertEqual(len(logic.log_rows({"events": newest_first}, "Everything")), 6)
        one_task = {"task": "T002", "events": [{"time": "1", "kind": "sent", "summary": "first"},
                                               {"time": "2", "kind": "hold", "summary": "second"}]}
        rows = logic.log_rows(one_task, "Everything")
        self.assertEqual([(r["task"], r["summary"]) for r in rows], [("T002", "second"), ("T002", "first")])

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

    def test_the_installed_command_line_runs_both_ways(self):
        cfg, choices = self.filled_settings_elsewhere()
        text = logic.install_instructions(cfg["home"]).read_text(encoding="utf-8")
        line = next(one.strip() for one in text.splitlines() if "kaz.py" in one and one.startswith("    "))
        words = logic.split_command(line)
        self.assertEqual(words[-2], "--settings")
        for argv in ([*words, "status"], [*words[:-2], "status", *words[-2:]]):
            done = subprocess.run(argv, capture_output=True, timeout=60)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual(json.loads(done.stdout.decode("utf-8"))["mode"], "running")

    def filled_settings_elsewhere(self):
        cfg, choices = self.filled_settings()
        logic.save_settings(cfg, choices)
        return cfg, choices

    def test_steps_do_not_claim_more_than_is_true(self):
        cfg = logic.with_home(logic.default_settings(), self.home)
        cfg["roles"] = logic.default_roles(logic.instance_choices(self.env))
        setup = {"draft": {}, "profile": str(self.profile), "confirmed": {}}

        def steps():
            return {s["id"]: s for s in logic.orchestrator_steps(self.env, cfg, setup)}

        self.assertFalse(logic.orchestrator_ready(steps().values()))
        self.profile.mkdir(parents=True)
        (self.profile / "settings.json").write_text("{}", encoding="utf-8")
        self.assertEqual((steps()["profile"]["state"], steps()["profile"]["actions"]), ("needs_you", []))
        (self.profile / "settings.json").unlink()
        logic.create_profile(self.profile, self.env)
        self.assertEqual(steps()["profile"]["actions"], [])
        setup["confirmed"]["signed_in"] = str(self.root / "another-profile")
        self.assertEqual(steps()["signin"]["state"], "needs_you")
        setup["confirmed"]["signed_in"] = str(self.profile)
        self.assertEqual(steps()["signin"]["state"], "ready")
        logic.add_provider_instance(self.env, self.root / "another-home", self.profile, apply=True)
        self.assertEqual(steps()["provider"]["state"], "needs_you")
        self.assertIn("points at another", steps()["provider"]["detail"])
        cfg["roles"]["orchestrator"]["instanceId"] = "claudeAgent"
        self.assertTrue(steps()["profile"]["skipped"])
        logic.install_instructions(self.home)
        setup["confirmed"].update(project_added=True, project_settings=True, session=True, message=True)
        now = steps()
        with mock.patch.object(logic, "find_t3", return_value="t3"):
            self.assertTrue(logic.orchestrator_ready(steps().values()), {k: v["state"] for k, v in now.items()})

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


# ---------------------------------------------------------------- where things are kept, and removal

class RemovalTests(Case):
    def setUp(self):
        super().setUp()
        self.cfg, self.choices = self.filled_settings()
        logic.save_settings(self.cfg, self.choices)
        self.home, self.project = Path(self.cfg["home"]), Path(self.cfg["project"])
        self.setup = {"draft": {}, "profile": "", "confirmed": {}, "made_profile": ""}
        self.profile = logic.default_profile(self.env)
        logic.create_profile(self.profile, self.env, self.setup)
        (self.profile / ".credentials.json").write_text("{}", encoding="utf-8")
        (self.home / "work" / "T001-r1-ab").mkdir()
        locked = self.home / "work" / "T001-r1-ab" / "object"  # as Git leaves its files
        locked.write_text("x", encoding="utf-8")
        locked.chmod(0o444)
        logic.add_provider_instance(self.env, self.home, self.profile, apply=True)

    def snapshot(self):
        return {str(p) for p in self.root.rglob("*")}

    def plan(self, **wanted):
        return logic.uninstall_plan(self.env, self.cfg, self.setup, **wanted)

    def test_the_three_places_are_shown(self):
        places = {p["name"]: p for p in logic.kept_places(self.env, self.cfg, self.setup)}
        self.assertEqual([p["path"] for p in places.values()],
                         [self.env.pointer, self.profile, self.env.t3_settings.parent])
        self.assertIn("1 copy", places["Copies of T3's settings"]["note"])

    def test_the_plan_lists_exactly_what_goes_and_changes_nothing(self):
        before = self.snapshot()
        only = self.plan()
        self.assertEqual(only["delete"], [("pointer", self.env.pointer)])
        both = self.plan(profile=True, home=True)
        self.assertEqual({(kind, path.name) for kind, path in both["delete"]},
                         {("pointer", "home.txt"), ("profile", ".claude-kazt3"), ("home", "settings.json"),
                          ("home", "tasks.csv"), ("home", "work"), ("home_folder", "kite-home")})
        shown = logic.plan_text(both)
        for _, path in both["delete"]:
            self.assertIn(str(path), shown)
        self.assertIn("Cleanup first", shown)
        self.assertIn(str(self.env.t3_settings), shown.split("STAYS")[1])
        self.assertIn(str(self.project), shown.split("STAYS")[1])
        self.assertNotIn(str(self.project), [str(path) for _, path in both["delete"]])
        with self.assertRaises(SetupError):
            logic.uninstall(both)
        with self.assertRaises(SetupError):
            logic.uninstall(both, confirmed=True)  # the KazT3 folder needs its own yes
        self.assertEqual(self.snapshot(), before)

    def test_removal_deletes_only_what_was_listed(self):
        project_before = sorted(p.name for p in self.project.rglob("*") if p.is_file())
        t3_before = sorted((p.name, p.read_bytes()) for p in self.env.t3_settings.parent.iterdir())
        (self.home / "my-own-notes.txt").write_text("mine", encoding="utf-8")
        plan = self.plan(profile=True, home=True)
        self.assertNotIn("home_folder", [kind for kind, _ in plan["delete"]])
        self.assertIn("my-own-notes.txt", logic.plan_text(plan))
        self.assertEqual(logic.uninstall(plan, confirmed=True, confirmed_home=True), [])
        self.assertFalse(self.env.pointer.exists() or self.profile.exists())
        self.assertEqual([p.name for p in self.home.iterdir()], ["my-own-notes.txt"])
        self.assertEqual(sorted(p.name for p in self.project.rglob("*") if p.is_file()), project_before)
        self.assertEqual(sorted((p.name, p.read_bytes()) for p in self.env.t3_settings.parent.iterdir()), t3_before)

    def test_a_folder_kazt3_did_not_make_is_never_offered(self):
        self.setup["made_profile"] = ""
        self.assertIn("did not create", logic.profile_keep_reason(self.env, self.cfg, self.setup))
        self.assertEqual([kind for kind, _ in self.plan(profile=True)["delete"]], ["pointer"])
        for dangerous in (self.env.user_home, self.env.user_home / ".claude", self.project, self.home, self.root):
            dangerous.mkdir(exist_ok=True)
            setup = {**self.setup, "profile": str(dangerous), "made_profile": str(dangerous)}
            self.assertIn("must not be deleted", logic.profile_keep_reason(self.env, self.cfg, setup), dangerous)
        mine = self.root / "has-files"
        mine.mkdir()
        (mine / "letter.txt").write_text("keep", encoding="utf-8")
        setup = {}
        logic.create_profile(mine, self.env, setup)
        self.assertNotIn("made_profile", setup)
        self.assertTrue(logic.home_keep_reason(self.env, {**self.cfg, "home": str(self.root)}))


# ---------------------------------------------------------------- the widgets

def tk_root():
    try:
        import tkinter
        root = tkinter.Tk()
    except Exception as exc:  # no display, or Python without Tk
        raise unittest.SkipTest(f"no window can be opened here: {exc}") from None
    root.withdraw()
    return root


def all_text(widget):
    """Every label and button text inside a widget."""
    own = [str(widget.cget("text"))] if widget.winfo_class() in ("TLabel", "TButton") else []
    return " ".join(own + [all_text(child) for child in widget.winfo_children()])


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
        section = self.step(app, root, "delivery")
        self.assertIn("Publishing is off", section.remote_note.cget("text"))
        self.assertIn("Not found", section.gh_note.cget("text"))
        self.assertEqual(section.check.get(), "")
        self.assertTrue(section.check.cget("values"))
        app.view.advance()
        section = self.step(app, root, "tasks")
        section.import_file(source)
        section.table.view.selection_set("B1")
        root.update()
        section.save_row()
        section.confirm_all()
        self.assertIn("Prepare with SCOUT", all_text(section.scout))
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
        delivery = app.view.sections[4]
        delivery.publish.set("auto")
        delivery.merge.set(True)
        delivery.prefix.delete(0, "end")
        delivery.prefix.insert(0, "kite/")
        delivery.batch.set("2")
        delivery.check.set("make test")
        delivery.method.set(logic.MERGE_METHODS["rebase"])
        delivery.kinds["finish"].set(False)
        delivery.rerun.set("3")
        delivery.required.insert("1.0", "unit\nlint")
        app.view.sections[1].proof["new"].set(True)
        limit, access = app.view.sections[2].extras["build"]
        limit.set("2 hours")
        app.view.sections[2].fields["audit"][0].set("")
        for title in app.view.anchors:
            app.view.jump(title)
            root.update()
        app.view.save()
        now = logic.load_settings(home)
        self.assertEqual((now["publish"], now["auto_merge"]), ("auto", True))
        self.assertEqual(now["delivery"]["branch_prefix"], "kite/")
        self.assertEqual((now["delivery"]["batch_size"], now["delivery"]["merge_method"]), (2, "rebase"))
        self.assertEqual(now["delivery"]["pre_publish"], {"argv": ["make", "test"], "timeout": 1800})
        self.assertEqual(now["delivery"]["routine"]["kinds"], ["fix"])
        self.assertEqual(now["delivery"]["ci"], {"rerun_failed": 3, "required_checks": ["unit", "lint"]})
        self.assertEqual(now["require_regression_for"], ["fix", "new"])
        self.assertEqual(now["roles"]["build"]["timeout"], "2 hours")
        self.assertNotIn("audit", now["roles"])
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

    def finished_app(self, answers):
        """The everyday window on a finished setup, with a helper that gives the prepared answers."""
        cfg, choices = self.filled_settings()
        logic.save_settings(cfg, choices)
        logic.write_pointer(self.env, cfg["home"])
        panel, root, app = self.open_app()
        asked = []

        def helper(command, *args, **kwargs):
            asked.append((command, *args))
            return logic.Result(True, answers.get(command, {}), "{}")

        app.helper = helper
        return panel, root, app, cfg, asked

    def test_batches_reliability_log_and_scout_are_shown(self):
        proposal = self.root / "proposal.md"
        answers = {
            "status": {"mode": "paused", "run_mode": "run_until_blocked",
                       "batches": [{"batch": "b2", "stage": "published", "waits_for": "CI",
                                    "tasks": [{"task": "T001"}], "pull_request": "https://example.invalid/7"}],
                       "held": [{"task": "T002", "title": "Flour", "outcome": "You postponed it."}]},
            "report": {}, "flaky": {"checks": [{"check": "unit", "flaky": 2, "failed": 0}]},
            "history": {"events": [{"time": "t", "task": "T001", "kind": "hold", "summary": "Stopped here"}]},
            "scout-status": {"runs": [{"run": "ab", "stage": "reviewed", "asked": 1, "proposed": 1, "accepted": 0,
                                       "refused": 0, "proposal": str(proposal)}]},
        }
        proposal.write_text("# Proposal", encoding="utf-8")
        panel, root, app, cfg, asked = self.finished_app(answers)

        app.show_tab("overview")
        root.update()
        view = app.view
        self.assertIn("Paused", view.mode.cget("text"))
        self.assertEqual(view.batches.view.item("b2", "values")[2], "CI")
        view.batches.view.selection_set("b2")
        root.update()
        with mock.patch.object(panel.webbrowser, "open") as opened:
            view.open_pull_request()
        opened.assert_called_once_with("https://example.invalid/7")

        app.show_tab("reliability")
        root.update()
        self.assertEqual(len(app.view.late.view.get_children()), 1)
        self.assertEqual(app.view.flaky.view.item("0", "text"), "unit")

        asked.clear()
        app.show_tab("log")
        root.update()
        self.assertEqual([one[0] for one in asked], ["history"])  # one call
        self.assertEqual(app.view.entries[0]["summary"], "Stopped here")
        app.view.task.set("T001")
        app.view.show_kinds.set("Everything")
        app.view.refresh()
        self.assertEqual(asked[-1], ("history", "--limit", "200", "--task", "T001"))

        app.show_tab("tasks")
        root.update()
        box = app.view.scout
        self.assertEqual(box.proposal, proposal)
        with mock.patch.object(panel, "open_folder") as opened:
            box.open()
        opened.assert_called_once_with(proposal)
        box.copy()
        self.assertEqual(root.clipboard_get(), "prepare the list")
        self.assertNotIn("scout-prepare", [one[0] for one in asked])  # the window never starts a worker
        self.assertEqual(self.errors, [])

    def test_removing_kazt3_from_the_window_needs_each_yes(self):
        panel, root, app, cfg, _ = self.finished_app({})
        home = Path(cfg["home"])
        app.show_tab("settings")
        root.update()
        app.ask_removal = lambda: None
        app.remove_kazt3()
        self.assertTrue(self.env.pointer.is_file())
        app.ask_removal = lambda: {"profile": False, "home": True}
        app.confirm = lambda *_: False  # the second question, about the KazT3 folder
        app.remove_kazt3()
        self.assertTrue(self.env.pointer.is_file() and (home / "settings.json").is_file())
        app.ask_removal = lambda: {"profile": False, "home": False}
        app.remove_kazt3()
        root.update()
        self.assertFalse(self.env.pointer.exists())
        self.assertTrue((home / "settings.json").is_file())
        self.assertEqual(app.view.key, "parts")
        self.assertIn("removed", app.message.cget("text"))
        self.assertEqual(self.errors, [])

    def test_the_removal_window_lists_what_it_will_delete(self):
        panel, root, app, cfg, _ = self.finished_app({})
        seen = []

        def look(window):
            boxes = [w for w in window.winfo_children()[0].winfo_children() if w.winfo_class() == "Text"]
            seen.append(boxes[0].get("1.0", "end"))
            window.destroy()

        with mock.patch.object(root, "wait_window", look):
            self.assertIsNone(app.ask_removal())
        self.assertIn(str(self.env.pointer), seen[0])
        self.assertTrue(self.env.pointer.is_file())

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
