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
import threading
import time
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


def set_fields(path, key, **fields):
    """Put a list into the state a test needs, without the helper."""
    tasklist.TaskFile(path).rewrite({key: fields})


def commit_folders(project, *folders):
    for folder in folders:
        (project / folder).mkdir(parents=True)
        (project / folder / "README.md").write_text("One file per change.\n", encoding="utf-8")
    for args in (["add", "."], ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "notes"]):
        subprocess.run(["git", *args], cwd=project, check=True, capture_output=True)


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

    def test_the_debug_switch_is_off_until_it_is_saved_on(self):
        cfg, choices = self.filled_settings()
        home = Path(cfg["home"])
        self.assertIs(logic.default_settings()["debug"], False)
        path = logic.save_settings(cfg, choices)
        self.assertIs(json.loads(path.read_text(encoding="utf-8"))["debug"], False)
        self.assertTrue(logic.run_helper("doctor", settings=path).data["debug"].startswith("off"))
        self.assertFalse(logic.debug_file(home).exists())
        loaded = logic.load_settings(home)
        loaded["debug"] = True
        logic.save_settings(loaded, choices)
        self.assertIs(logic.load_settings(home)["debug"], True)
        # The helper writes where the window looks.
        self.assertEqual(logic.run_helper("doctor", settings=path).data["debug"], f"on, writing to {logic.debug_file(home)}")
        self.assertIn(" start    doctor ", logic.debug_file(home).read_text(encoding="utf-8"))

    def test_keeping_every_input_and_output_is_off_until_it_is_saved_on(self):
        cfg, choices = self.filled_settings()
        home = Path(cfg["home"])
        self.assertIs(logic.default_settings()["keep_exchanges"], False)
        path = logic.save_settings(cfg, choices)
        self.assertIs(json.loads(path.read_text(encoding="utf-8"))["keep_exchanges"], False)
        self.assertTrue(logic.run_helper("doctor", settings=path).data["keep_exchanges"].startswith("off"))
        loaded = logic.load_settings(home)
        loaded["keep_exchanges"] = True
        logic.save_settings(loaded, choices)
        self.assertIs(logic.load_settings(home)["keep_exchanges"], True)
        # The helper keeps them where the window looks.
        said = logic.run_helper("doctor", settings=path).data["keep_exchanges"]
        self.assertTrue(said.startswith("on") and str(logic.exchanges_folder(home)) in said, said)
        self.assertIn("exchanges", logic.HOME_ITEMS)  # removing KazT3 offers the folder with the rest

    def test_the_newest_kept_run_of_a_task_is_found(self):
        home = self.root / "home"
        self.assertIsNone(logic.newest_exchange(home, "T001"))
        kept = logic.exchanges_folder(home)
        for age, name in enumerate(("T001-r1-aaaa1111", "T001-r2-bbbb2222", "T0010-r1-cccc3333", "T001-notes", "scout-dddd4444")):
            (kept / name).mkdir(parents=True)
            os.utime(kept / name, (1_700_000_000 + age, 1_700_000_000 + age))
        (kept / "T001-r3-eeee5555").write_text("a file, not a run's folder")
        self.assertEqual(logic.newest_exchange(home, "T001"), kept / "T001-r2-bbbb2222")
        self.assertEqual(logic.newest_exchange(home, "T0010"), kept / "T0010-r1-cccc3333")
        self.assertIsNone(logic.newest_exchange(home, "T002"))
        self.assertIsNone(logic.newest_exchange(home, "T00."))  # an id is a name, not a pattern

    def test_an_error_of_the_window_goes_to_the_debug_log_when_it_is_on(self):
        cfg, _ = self.filled_settings()
        log = logic.debug_file(cfg["home"])

        def crash():
            try:
                raise ValueError("the Walnut list broke")
            except ValueError as exc:
                logic.note_crash(cfg, (type(exc), exc, exc.__traceback__))

        crash()
        self.assertFalse(log.exists())
        cfg.update(debug=True, never_publish=["walnut"])
        crash()
        text = log.read_text(encoding="utf-8")
        self.assertRegex(text, r" error    window: unexpected error\n    \| Traceback")
        self.assertIn("ValueError: the *** list broke", text)
        logic.note_crash({"debug": True, "home": str(self.root / "no" / "such" / "\0folder")}, (None, None, None))  # never raises

    def test_every_role_driver_and_delivery_setting_survives_a_round_trip(self):
        cfg, choices = self.filled_settings()
        cfg["roles"]["scout"] = logic.role_from_form(
            "scout", {"instanceId": "codex", "model": "gpt-x", "effort": "high", "timeout": "1 hour",
                      "access": "auto"}, choices, cfg["roles"]["scout"])
        cfg.update(publish="task", auto_merge=True)
        cfg["delivery"] = {"remote": "upstream", "branch_prefix": "work/kite-", "batch_size": 3,
                           "pre_publish": {"argv": ["make", "test"], "timeout": 60}, "merge_method": "squash",
                           "routine": {"max_changed_lines": 25, "kinds": ["fix"]},
                           "ci": {"rerun_failed": 2, "required_checks": ["build / tests"], "none_after_minutes": 3},
                           "gh": ["gh"]}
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
        self.assertEqual(loaded["delivery"]["ci"],
                         {"rerun_failed": 0, "required_checks": [], "none_after_minutes": 10})
        self.assertEqual(loaded["audit"], "risk")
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
        cfg["delivery"]["ci"].update(rerun_failed=-1, none_after_minutes="soon")
        self.assertEqual(len(logic.delivery_problems(cfg)), 10)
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

    def t3_offers(self, name, models):
        """T3's own file about one provider, as far as the window reads it."""
        folder = self.env.t3_settings.parent.parent / "caches"
        folder.mkdir(exist_ok=True)
        (folder / f"{name}.json").write_text(json.dumps({"models": [
            {"slug": slug, "capabilities": {"optionDescriptors": [
                {"id": "fastMode", "type": "boolean"},
                *([{"id": option, "type": "select", "options": [{"id": one} for one in levels]}] if option else [])]}}
            for slug, (option, levels) in models.items()]}), encoding="utf-8")

    def test_models_and_efforts_come_from_t3(self):
        choices = {"kites": "antigravity", "kites-2": "antigravity", "loaves": "opencode", "codex": "codex"}
        self.assertEqual(logic.t3_models(self.env, "kites", choices), {})
        self.t3_offers("kites", {"kite-4": ("thought_level", ["low", "high"]), "kite-plain": ("", [])})
        self.t3_offers("loaves", {"rye": ("variant", ["t3:default", "low"])})
        kites = logic.t3_models(self.env, "kites", choices)
        self.assertEqual(kites, {"kite-4": ("thought_level", ["low", "high"]), "kite-plain": ("", [])})
        self.assertEqual(logic.t3_models(self.env, "kites-2", choices), kites)  # same provider, no file of its own
        self.assertEqual(logic.t3_models(self.env, "../kites", choices), {})
        self.assertEqual(logic.effort_choices(kites, "kite-4", "antigravity"), ("thought_level", ["", "low", "high"]))
        self.assertEqual(logic.effort_choices(kites, "kite-plain", "antigravity"), ("", [""]))
        self.assertEqual(logic.effort_choices(logic.t3_models(self.env, "loaves", choices), "rye", "opencode"),
                         ("variant", ["", "low"]))
        self.assertEqual(logic.effort_choices({}, "any", "codex"), ("", logic.EFFORT_LEVELS["codex"]))

    def test_names_are_shown_readable_and_lead_back_to_the_id(self):
        for ident, shown in (("kazOrchestrator", "KazOrchestrator"), ("claude-sonnet-5-6", "Claude-Sonnet-5-6"),
                             ("gpt-6.3-astra", "GPT-6.3-Astra"), ("opencode/x-4b:latest", "OpenCode/X-4b:Latest"), ("", "")):
            self.assertEqual(logic.shown_name(ident), shown)
            self.assertEqual(logic.real_name(shown, ["other", ident]), ident)
        self.assertEqual(logic.real_name(" my-New-model ", ["other"]), "my-New-model")

    def test_a_saved_model_that_no_list_has_keeps_its_id(self):
        self.assertEqual(logic.real_name(logic.shown_name("gpt-old"), ["gpt-new"], ["gpt-old"]), "gpt-old")

    def test_an_id_saved_with_other_capitals_is_put_right(self):
        self.assertEqual(logic.real_name("KazOrchestrator", ["kazOrchestrator"], ["KazOrchestrator"]), "kazOrchestrator")

    def test_an_unreadable_t3_model_list_is_left_out(self):
        self.t3_offers("codex", {})
        path = self.env.t3_settings.parent.parent / "caches" / "codex.json"
        for content in (b"{not json", b"[]", b"{}", b'{"models": 5}', b'{"models": [5]}', b"\xff\xfe\x00",
                        b'{"models": [{"slug": "a", "capabilities": {"optionDescriptors": [{"id": "effort", "type": "select", "options": [5]}]}}]}'):
            path.write_bytes(content)
            self.assertEqual(logic.t3_models(self.env, "codex", {"codex": "codex"}), {}, content)

    def test_an_effort_is_saved_under_the_name_t3_knows(self):
        choices = {"kites": "antigravity"}
        form = {"instanceId": "kites", "model": "kite-4", "effort": "high"}
        role = logic.role_from_form("check", {**form, "effort_option": "thought_level"}, choices)
        self.assertEqual(role["options"], [{"id": "thought_level", "value": "high"}])
        self.assertEqual(logic.role_form(role), form)
        again = logic.role_from_form("check", {**form, "effort": "low"}, choices, role)  # T3's list is gone meanwhile
        self.assertEqual(again["options"], [{"id": "thought_level", "value": "low"}])
        self.assertNotIn("options", logic.role_from_form("check", {**form, "effort": ""}, choices, role))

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
    def test_the_launcher_works_from_another_folder_and_from_a_path_with_spaces(self):
        program = self.root / "Kite Tools (new)" / "native"
        shutil.copytree(HERE, program, ignore=shutil.ignore_patterns("local", "__pycache__", "test_*"))
        elsewhere = self.root / "some other folder"
        elsewhere.mkdir()
        # files in the current folder must not stand in for parts of Python
        (elsewhere / "tkinter.py").write_text("raise SystemExit(3)", encoding="utf-8")
        project = make_project(self.root)
        home = self.root / "kite home"
        logic.create_home(home, project, self.env)
        cfg = logic.with_home(logic.default_settings(), home)
        cfg.update(project=str(project), roles=logic.default_roles(logic.instance_choices(self.env)),
                   checks=logic.checks_from_rows([("tests", "{python} -m unittest discover", "600")]))
        logic.start_from_example(home)
        path = logic.save_settings(cfg, logic.instance_choices(self.env))
        for command in ("check", "doctor", "next"):
            done = subprocess.run(f'cmd /s /c ""{program / "kazt3.cmd"}" {command} --settings "{path}""',
                                  cwd=elsewhere, capture_output=True, text=True, timeout=120, encoding="utf-8")
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            answer = json.loads(done.stdout)
            self.assertNotIn("hold", (answer.get("stage"),), f"{command}: {answer}")
        self.assertNotRegex((HERE / "kazt3.cmd").read_text(encoding="ascii"), r"%(PY|OLD)% -c ")

    @unittest.skipUnless(os.name == "nt", "the launcher is for Windows")
    def test_the_launcher_finds_python_when_it_is_started_with_a_short_path(self):
        system = Path(os.environ["SystemRoot"])
        places = [Path(os.environ["LOCALAPPDATA"]) / "Programs" / "Python" / "Launcher", system]
        if not any((place / "py.exe").is_file() for place in places):
            self.skipTest("this computer has no Python launcher in a usual place")
        done = subprocess.run([str(system / "System32" / "cmd.exe"), "/c", str(HERE / "kazt3.cmd"), "--help"],
                              capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL,
                              env={**os.environ, "PATH": str(system / "System32")})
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

    def test_a_remote_the_project_does_not_have_is_never_left_chosen(self):
        url = "https://example.invalid/kite/bakery.git"
        self.assertEqual(logic.chosen_remote([("upstream", url)], "origin"), "upstream")
        self.assertEqual(logic.chosen_remote([("origin", url), ("fork", url)], "fork"), "fork")
        self.assertEqual(logic.chosen_remote([("backup", url), ("fork", url)], ""), "backup")
        self.assertEqual(logic.chosen_remote([], "origin"), "origin")  # no remote: publishing is off, which is allowed
        self.assertEqual(logic.remote_problems([], "origin"), [])
        self.assertEqual(logic.remote_problems([("upstream", url)], "upstream"), [])
        self.assertIn("no remote called “origin”", logic.remote_problems([("upstream", url)], "origin")[0])

    def test_the_text_about_single_tests_says_what_the_helper_does(self):
        self.assertNotIn("cannot pass", logic.REGRESSION_HELP)
        self.assertIn("no new test is demanded", logic.REGRESSION_HELP)
        self.assertIn("nothing merges by itself", logic.REGRESSION_HELP)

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
        self.assertIn("not been asked", logic.scout_view({"runs": []})["line"])
        written = self.root / "elsewhere" / "proposal.md"
        data = {"runs": [{"run": "ab12", "stage": "reviewed", "asked": 4, "proposed": 3, "accepted": 1,
                          "refused": 1, "proposal": str(written)}], "left_to_scout": 2}
        self.assertIsNone(logic.scout_view(data)["proposal"])  # no file written
        written.parent.mkdir()
        written.write_text("# Proposal", encoding="utf-8")
        found = logic.scout_view(data)
        self.assertEqual(found["proposal"], written)  # the place the helper names, not one worked out here
        for words in ("4 draft(s) asked", "3 proposed", "1 written", "1 refused", "2 draft(s) not looked at",
                      "proposal.md"):
            self.assertIn(words, found["line"])
        data["runs"].append({"run": "cd34", "stage": "scout is reading", "asked": 2})
        later = logic.scout_view(data)
        self.assertIn("reading 2 draft(s)", later["line"])
        self.assertEqual(later["proposal"], written)  # the last finished one stays reachable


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

        report = logic.split_row(self.path, "B2", "Weigh the flour\n\nPrint the report\n")
        self.assertEqual([k for k in self.rows(report) if k.startswith("B2")], ["B2a", "B2b"])
        report = logic.drop_row(self.path, "B4")
        self.assertNotIn("B4", self.rows(report))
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

    def test_only_a_draft_is_split_or_dropped(self):
        logic.import_list(self.source, self.home)
        before = self.path.read_bytes()
        with self.assertRaises(SetupError):
            logic.split_row(self.path, "B2", "only one")
        with self.assertRaises(tasklist.TaskError):
            logic.drop_row(self.path, "B1")  # B3 depends on it
        self.assertEqual(self.path.read_bytes(), before)
        set_fields(self.path, "B2", state="ready")
        before = self.path.read_bytes()
        for act in (lambda: logic.split_row(self.path, "B2", "a\nb"), lambda: logic.drop_row(self.path, "B2")):
            with self.assertRaises(SetupError) as caught:
                act()
            self.assertIn("Only a draft", str(caught.exception))
        self.assertEqual(self.path.read_bytes(), before)

    def test_overview_shows_what_the_record_knows(self):
        logic.start_from_example(self.home)
        set_fields(self.path, "T001", state="ready")
        set_fields(self.path, "T002", state="ready")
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
        self.assertIn("not been asked", logic.scout_view(scout.data)["line"])

    def test_a_real_run_shows_up_in_overview_log_and_cleanup(self):
        """`prepare` and `gate` are local and deterministic, so this starts no AI worker."""
        cfg, choices = self.filled_settings()
        set_fields(cfg["tasks"], "T001", state="ready")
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
                         ["--kinds", "decision,paused,continued,mode,note,limit", "--since", "2027-03-10"])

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

    def signed_in_profile(self):
        """As a setup made by an earlier version left it."""
        self.profile.mkdir(parents=True, exist_ok=True)
        (self.profile / "settings.json").write_text(json.dumps(logic.profile_settings()), encoding="utf-8")
        (self.profile / ".credentials.json").write_text("{}", encoding="utf-8")

    def test_adding_the_provider_is_a_dry_run_until_applied(self):
        before = self.env.t3_settings.read_bytes()
        change = logic.add_provider_instance(self.env, self.home)
        self.assertIn(logic.CLEAN_INSTANCE, change)
        self.assertNotIn(SECRET, change)
        self.assertEqual(self.env.t3_settings.read_bytes(), before)
        self.assertEqual(len(list(self.env.t3_settings.parent.iterdir())), 1)

        logic.add_provider_instance(self.env, self.home, apply=True)
        after = json.loads(self.env.t3_settings.read_text(encoding="utf-8"))
        added = after["providerInstances"].pop(logic.CLEAN_INSTANCE)
        self.assertEqual(after, FAKE_T3)  # everything else as it was
        self.assertNotIn("homePath", added["config"])  # so it uses the owner's own sign-in
        for part in ("orchestrator.md", "claude-settings.json", "--setting-sources project,local", "--strict-mcp-config"):
            self.assertIn(part, added["config"]["launchArgs"])
        self.assertEqual([p.read_bytes() for p in self.env.t3_settings.parent.glob("*.bak")], [before])
        with self.assertRaises(SetupError):
            logic.add_provider_instance(self.env, self.home, apply=True)

    def add_by_hand(self, instance, home, profile):
        """As an earlier KazT3, or the owner in T3, wrote it."""
        data = json.loads(self.env.t3_settings.read_text(encoding="utf-8"))
        data["providerInstances"][instance] = {
            "driver": "claudeAgent", "displayName": "KazT3 Orchestrator",
            "config": {"homePath": str(profile),
                       "launchArgs": f'--append-system-prompt-file "{logic.slashed(Path(home) / "orchestrator.md")}"'}}
        self.env.t3_settings.write_text(json.dumps(data), encoding="utf-8")

    def instances(self):
        return json.loads(self.env.t3_settings.read_text(encoding="utf-8"))["providerInstances"]

    def test_every_home_folder_gets_its_own_instance(self):
        first, second = self.home, self.root / "shop-kazt3"
        logic.add_provider_instance(self.env, first, apply=True)
        before = self.instances()[logic.CLEAN_INSTANCE]
        own = logic.clean_instance(self.env, second)
        self.assertNotEqual(own, logic.CLEAN_INSTANCE)
        self.assertTrue(logic.is_clean_instance(own))
        self.assertEqual(logic.provider_state(self.env, second), "absent")
        change = logic.add_provider_instance(self.env, second)
        self.assertIn(own, change)
        self.assertIn("KazT3 Orchestrator (shop ", change)
        logic.add_provider_instance(self.env, second, apply=True)
        found = self.instances()
        self.assertEqual(found[logic.CLEAN_INSTANCE], before)  # the first setup's instance was not touched
        self.assertEqual(logic.clean_instance(self.env, first), logic.CLEAN_INSTANCE)
        self.assertEqual(logic.clean_instance(self.env, second), own)
        for home, instance in ((first, logic.CLEAN_INSTANCE), (second, own)):
            self.assertEqual(logic.provider_state(self.env, home), "ready")
            self.assertIn(logic.slashed(home / "orchestrator.md"), found[instance]["config"]["launchArgs"])
        self.assertNotEqual(found[own]["displayName"], found[logic.CLEAN_INSTANCE]["displayName"])
        with self.assertRaisesRegex(SetupError, own):  # adding twice changes nothing
            logic.add_provider_instance(self.env, second, apply=True)
        self.assertEqual(self.instances(), found)

    def test_a_setup_of_an_earlier_version_keeps_working(self):
        self.signed_in_profile()
        self.add_by_hand(logic.CLEAN_INSTANCE, self.home, self.profile)
        self.assertEqual(logic.clean_instance(self.env, self.home), logic.CLEAN_INSTANCE)
        self.assertEqual(logic.provider_state(self.env, self.home), "ready")
        self.assertEqual(logic.provider_entry(self.home)["displayName"], logic.CLEAN_NAME)
        cfg = logic.with_home(logic.default_settings(), self.home)
        cfg["roles"] = {"orchestrator": {"instanceId": "kazOrchestrator", "model": "m", "driver": "claudeAgent"}}
        setup = {"draft": {}, "profile": str(self.profile), "confirmed": {}}
        self.assertNotIn("provider", [key for key, _ in logic.connection_plan(self.env, cfg, setup)])
        with self.assertRaisesRegex(SetupError, "already has an instance called kazOrchestrator"):
            logic.add_provider_instance(self.env, self.home, apply=True)
        # Never signed in: it is corrected, not doubled, and then needs no sign-in of its own.
        (self.profile / ".credentials.json").unlink()
        self.assertEqual(logic.provider_state(self.env, self.home), "other")
        self.assertIn("Correct one provider", logic.add_provider_instance(self.env, self.home, apply=True))
        self.assertEqual(logic.provider_state(self.env, self.home), "ready")
        self.assertEqual([key for key in self.instances() if logic.is_clean_instance(key)], [logic.CLEAN_INSTANCE])
        self.assertNotIn("homePath", self.instances()[logic.CLEAN_INSTANCE]["config"])

    def test_the_instance_of_a_folder_is_found_whatever_its_id(self):
        self.signed_in_profile()
        self.assertEqual(logic.clean_instance(self.env, self.home), logic.CLEAN_INSTANCE)  # T3 has none yet
        self.add_by_hand(logic.CLEAN_INSTANCE, self.root / "deep" / "home", self.profile)  # a path that ends the same
        marked = logic.clean_instance(self.env, self.home)
        self.assertRegex(marked, r"^kazOrchestrator-[0-9a-f]{6}$")
        self.assertEqual(marked, logic.clean_instance(self.env, str(self.home) + os.sep))
        self.add_by_hand("kazOrchestrator2", self.home, self.profile)
        self.assertEqual(logic.clean_instance(self.env, self.home), "kazOrchestrator2")
        self.assertEqual(logic.provider_state(self.env, self.home), "ready")
        self.env.t3_settings.write_text('{"providerInstances": {"kazOrchestrator": 5}}', encoding="utf-8")
        self.assertEqual(logic.clean_instance(self.env, self.home), marked)  # not understood: left alone
        self.assertEqual(logic.provider_state(self.env, self.home), "absent")

    def test_any_clean_instance_counts_as_the_clean_profile(self):
        choices = {**logic.instance_choices(self.env), "kazOrchestrator-0a1b2c": "claudeAgent"}
        roles = logic.default_roles(choices)
        self.assertEqual(roles["orchestrator"]["instanceId"], logic.CLEAN_INSTANCE)
        self.assertEqual((roles["build"]["instanceId"], roles["check"]["instanceId"]), ("codex", "claudeAgent"))
        roles["orchestrator"]["instanceId"] = "kazOrchestrator-0a1b2c"
        self.assertTrue(logic.uses_clean_profile({"roles": roles}))
        self.assertEqual(logic.role_problems(roles, choices), [])
        roles["build"]["instanceId"] = "kazOrchestrator-0a1b2c"
        self.assertIn("not allowed to edit", " ".join(logic.role_problems(roles, choices)))
        self.assertFalse(logic.uses_clean_profile({"roles": {"orchestrator": {"instanceId": "claudeAgent"}}}))

    def test_provider_is_never_added_to_settings_that_are_not_understood(self):
        self.env.t3_settings.write_bytes(b"{broken")
        with self.assertRaises(SetupError):
            logic.add_provider_instance(self.env, self.home, apply=True)
        self.assertEqual(self.env.t3_settings.read_bytes(), b"{broken")
        self.env.t3_settings.unlink()
        with self.assertRaises(SetupError):
            logic.add_provider_instance(self.env, self.home, apply=True)
        self.assertFalse(self.env.t3_settings.exists())

    def orchestrator_cfg(self):
        cfg = logic.with_home(logic.default_settings(), self.home)
        cfg["roles"] = logic.default_roles(logic.instance_choices(self.env))
        cfg["roles"]["orchestrator"]["options"] = [{"id": "effort", "value": "high"}]
        return cfg, {"draft": {}, "profile": "", "confirmed": {}, "made_profile": ""}

    def t3(self, code=0, out="Added project.", mode="full-access"):
        """A pretend t3 command that notes what it was asked."""
        self.calls = []

        def runner(argv, **options):
            self.calls.append((argv[1:], options.get("input")))
            said = {"start": '{"threadId": "t-1"}', "show": json.dumps({"thread": {"runtimeMode": mode}})}.get(argv[2], out)
            return subprocess.CompletedProcess(argv, code, said if not code else "", "" if not code else "no server")
        return runner

    @staticmethod
    def closed_t3(argv, **_):
        """T3 adds a project also when it is closed, but starts no thread."""
        return subprocess.CompletedProcess(argv, int(argv[1] == "thread"), "", "No running T3 Code server")

    def test_one_step_connects_everything_and_a_second_run_only_what_is_missing(self):
        self.env = make_env(self.root / "other", ("git", "t3", "claude"))
        cfg, setup = self.orchestrator_cfg()
        before = self.env.t3_settings.read_bytes()
        self.assertEqual([key for key, _ in logic.connection_plan(self.env, cfg, setup)], ["files", "provider", "project"])
        self.assertEqual((self.env.t3_settings.read_bytes(), list(self.home.iterdir())), (before, []))  # only a plan
        with self.assertRaisesRegex(SetupError, "no server"):
            logic.connect(self.env, cfg, setup, runner=self.t3(1))
        self.assertEqual([key for key, _ in logic.connection_plan(self.env, cfg, setup)], ["project"])
        logic.connect(self.env, cfg, setup, runner=self.t3())
        self.assertEqual(self.calls, [(["project", "add", str(self.home), "--title", "KazT3"], None)])
        self.assertEqual(logic.connection_plan(self.env, cfg, setup), [])
        self.assertEqual(json.loads((self.home / "claude-settings.json").read_text(encoding="utf-8")), logic.profile_settings())
        (self.home / "orchestrator.md").write_text("old", encoding="utf-8")
        self.assertEqual([key for key, _ in logic.connection_plan(self.env, cfg, setup)], ["files"])

    def test_the_t3_command_must_be_there_and_take_the_folder(self):
        self.env = make_env(self.root / "other", ("git", "t3"))
        with self.assertRaises(SetupError):
            logic.register_project(self.env, self.root / "a&b", runner=self.t3())
        self.assertEqual(self.calls, [])
        self.env.which = lambda name: None
        with self.assertRaisesRegex(SetupError, "Add project"):
            logic.register_project(self.env, self.home, runner=self.t3())

    def test_the_session_is_started_with_its_first_message(self):
        self.env = make_env(self.root / "other", ("git", "t3", "claude"))
        cfg, _ = self.orchestrator_cfg()
        self.assertIn("with Full access", logic.start_session(self.env, cfg, runner=self.t3()))
        self.assertEqual(self.calls[0][0][:2], ["project", "add"])
        argv, message = self.calls[1]
        self.assertEqual(argv[:4], ["thread", "start", str(self.home), "-"])
        for pair in (("--provider", logic.CLEAN_INSTANCE), ("--model", cfg["roles"]["orchestrator"]["model"]),
                     ("--option", "effort=high")):
            self.assertEqual(argv[argv.index(pair[0]) + 1], pair[1])
        self.assertEqual(message, logic.first_message(self.home, cfg))
        self.assertIn("Set its Permissions", logic.start_session(self.env, cfg, runner=self.t3(mode="auto")))
        with self.assertRaisesRegex(SetupError, "Is T3 Code open"):
            logic.start_session(self.env, cfg, runner=self.closed_t3)

    def test_tools_are_found_although_the_path_does_not_name_their_folder(self):
        tools = self.root / "user" / ".local" / "bin"
        tools.mkdir(parents=True)
        own = str(self.root / "mine")
        self.assertEqual(logic.full_path({"PATH": own}, self.root / "user"), os.pathsep.join([own, str(tools)]))
        self.assertEqual(logic.full_path({"PATH": str(tools)}, self.root / "user"), str(tools))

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

    def test_the_steps_offer_only_what_can_be_done_now(self):
        self.env = make_env(self.root / "other", ("git", "t3", "claude"))
        cfg, setup = self.orchestrator_cfg()

        def steps():
            return {s["id"]: (s["state"], [key for key, _ in s["actions"]], s["detail"])
                    for s in logic.orchestrator_steps(self.env, cfg, setup)}

        now = steps()
        self.assertEqual(list(now), ["parts", "connect", "session"])
        self.assertEqual(now["connect"][:2], ("needs_you", ["connect"]))
        self.assertEqual(now["session"][:2], ("needs_you", []))
        self.assertIn("sign-in you already have", now["connect"][2])
        logic.connect(self.env, cfg, setup, runner=self.t3())
        now = steps()
        self.assertEqual(now["connect"][:2], ("ready", []))
        self.assertEqual(now["session"][1][0], "start_session")
        self.assertNotIn("orchestrator.md", logic.first_message(self.home, cfg))
        setup["confirmed"]["session"] = True
        self.assertTrue(logic.orchestrator_ready(logic.orchestrator_steps(self.env, cfg, setup)), steps())

        cfg["roles"]["orchestrator"]["instanceId"] = "claudeAgent"
        self.assertIn("personal instruction files and memory reach it", steps()["connect"][2])
        self.assertIn("orchestrator.md", logic.first_message(self.home, cfg))
        cfg["roles"]["orchestrator"]["instanceId"] = logic.CLEAN_INSTANCE
        self.env.t3_settings.write_bytes(b"{broken")
        self.assertEqual(steps()["connect"][:2], ("needs_you", ["connect", "copy_provider"]))
        self.assertIn("could not be understood", steps()["connect"][2])


# ---------------------------------------------------------------- where things are kept, and removal

class RemovalTests(Case):
    def setUp(self):
        super().setUp()
        self.cfg, self.choices = self.filled_settings()
        logic.save_settings(self.cfg, self.choices)
        self.home, self.project = Path(self.cfg["home"]), Path(self.cfg["project"])
        self.setup = {"draft": {}, "profile": "", "confirmed": {}, "made_profile": ""}
        self.profile = logic.default_profile(self.env)
        self.profile.mkdir(parents=True)  # as an earlier version made it
        (self.profile / "settings.json").write_text(json.dumps(logic.profile_settings()), encoding="utf-8")
        self.setup["made_profile"] = str(self.profile)
        (self.profile / ".credentials.json").write_text("{}", encoding="utf-8")
        (self.home / "work" / "T001-r1-ab").mkdir()
        locked = self.home / "work" / "T001-r1-ab" / "object"  # as Git leaves its files
        locked.write_text("x", encoding="utf-8")
        locked.chmod(0o444)
        logic.add_provider_instance(self.env, self.home, apply=True)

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
        self.assertTrue(logic.home_keep_reason(self.env, {**self.cfg, "home": str(self.root)}))


# ---------------------------------------------------------------- a finished setup with real helper data

TIMER_TEST = """import unittest
from oven.timer import SECONDS


class Timer(unittest.TestCase):
    def test_length(self):
        self.assertGreaterEqual(SECONDS, 90)
"""
# a made-up list: two fixes, one marked risky, a draft, and one that waits for a decision
BAKERY = [
    {"id": "K001", "title": "Show 90 seconds as 1:30", "kind": "fix", "order": "10", "state": "ready",
     "areas": "oven/", "criteria": "A 90 second timer shows 1:30.", "risk": "high"},
    {"id": "K002", "title": "List each flour with its weight", "kind": "finish", "order": "20", "state": "ready",
     "areas": "reports/", "criteria": "The report lists each flour with its weight.", "depends": "K001"},
    {"id": "K003", "title": "Add a pickup time picker", "kind": "new", "order": "10", "state": "draft"},
    {"id": "K004", "title": "Choose the loaf for the poster", "kind": "new", "order": "20", "state": "decision",
     "areas": "web/", "criteria": "The poster shows one loaf."},
]


class Workshop(Case):
    """A finished setup whose helper is the real one. A "worker" is this test writing files."""

    def setUp(self):
        super().setUp()
        self.cfg, self.choices = self.filled_settings()
        project = Path(self.cfg["project"])
        (project / "tests").mkdir()
        (project / "tests" / "__init__.py").write_text("", encoding="utf-8")
        (project / "tests" / "test_timer.py").write_text(TIMER_TEST, encoding="utf-8")
        for args in (["add", "."], ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "t"]):
            subprocess.run(["git", *args], cwd=project, check=True, capture_output=True)
        self.cfg["require_regression_for"] = []
        self.path = Path(self.cfg["tasks"])
        self.path.unlink()
        tasklist.write_new(self.path, [dict.fromkeys(tasklist.FIELDS, "") | {"rev": "1"} | one for one in BAKERY])
        self.settings = logic.save_settings(self.cfg, self.choices)
        self.cfg = logic.load_settings(self.cfg["home"])

    def helper(self, command, *args, **options):
        return logic.run_helper(command, *args, **options)

    def kaz(self, command, *args):
        result = self.helper(command, *args, settings=self.settings)
        self.assertTrue(result.ok, f"{command}: {result.problem}")
        return result.data

    def task(self, key):
        return tasklist.load(self.path)[key]

    def decisions(self, key):
        events = self.kaz("history", f"--task={key}")["events"]
        return [e["summary"] for e in events if e["kind"] == "decision" and e["actor"] == "owner"]

    def build(self, key="K001"):
        """BUILD changes the timer and reports; the helper's answer to `gate` comes back."""
        started = self.kaz("prepare", f"--task={key}")
        self.kaz("sent", "--run", started["run"], "--role", "build", "--ref", f"{key}-build")
        folder = Path(started["worker"]["folder"])
        (folder / "oven" / "timer.py").write_text("SECONDS = 90  # shown as 1:30\n", encoding="utf-8")
        self.report(folder, {"summary": "shows 1:30", "regression_tests": [], "blocked": ""})
        return self.kaz("gate", "--run", started["run"])

    def report(self, folder, answer):
        (Path(folder) / ".kaz" / "result.json").write_text(json.dumps(answer), encoding="utf-8")

    def review(self, answer, role="check", verdict="PASS", findings=()):
        folder = Path(answer["worker"]["folder"])
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=folder, check=True, capture_output=True,
                              text=True).stdout.strip()
        self.kaz("sent", "--run", answer["run"], "--role", role, "--ref", f"{answer['task']}-{role}")
        self.report(folder, {"commit": head, "verdict": verdict, "findings": list(findings)})
        return self.kaz("verdict", "--run", answer["run"])


class AuditTests(Workshop):
    def test_audit_is_a_setting_the_helper_accepts(self):
        self.assertEqual(json.loads(self.settings.read_text(encoding="utf-8"))["audit"], "risk")
        for value in logic.AUDIT_CHOICES:
            self.cfg["audit"] = value
            logic.save_settings(self.cfg, self.choices)
            self.assertTrue(self.kaz("check")["audit"].startswith(value + ":"))
        self.cfg["audit"] = "sometimes"
        with self.assertRaises(SetupError) as caught:
            logic.save_settings(self.cfg, self.choices)
        self.assertIn("when AUDIT looks", str(caught.exception))

    def test_audit_may_not_be_the_builders_provider_unless_it_never_runs(self):
        roles = self.cfg["roles"]
        roles["audit"] = {**roles["audit"], "instanceId": "codex", "driver": "codex"}
        for when in ("risk", "always"):
            self.assertIn("AUDIT must be on a different provider",
                          " ".join(logic.role_problems(roles, self.choices, when)))
            self.cfg["audit"] = when
            with self.assertRaises(SetupError):
                logic.save_settings(self.cfg, self.choices)
        self.cfg["audit"] = "never"
        logic.save_settings(self.cfg, self.choices)
        self.assertTrue(self.kaz("check")["ok"])
        shared = {"codex": "codex", "codexToo": "codex", "claudeAgent": "claudeAgent"}
        roles["audit"] = {"instanceId": "codexToo", "model": "m"}
        self.assertIn("AUDIT", " ".join(logic.role_problems(roles, shared)))  # two instances of one provider
        del roles["audit"]
        self.assertEqual(logic.role_problems(roles, self.choices), [])

    def test_an_audit_shows_as_work_in_progress_with_its_time_and_findings(self):
        answer = self.build()
        answer = self.review(answer)
        self.assertEqual(answer["stage"], "audit", answer)
        self.kaz("sent", "--run", answer["run"], "--role", "audit", "--ref", "K001-audit")
        status, report = self.kaz("status"), self.kaz("report")
        sections = {name: rows for name, rows in logic.overview(self.cfg, [report, status])}
        self.assertEqual([(r[0], r[2]) for r in sections["In progress"]], [("K001", "AUDIT is looking at it.")])
        upcoming = self.kaz("next")
        self.assertIn(("AUDIT (looking)", False), [(r["who"], r["yours"]) for r in logic.open_rows(upcoming)])
        rows = logic.open_rows(upcoming)
        self.assertEqual([r["yours"] for r in rows], sorted([r["yours"] for r in rows], reverse=True))  # yours first
        self.assertTrue(rows[0]["yours"] and "K004" in rows[0]["what"])
        self.assertIn("Verified and waiting to be published: 0. A batch holds up to 5. KazT3 asks you once for each "
                      "batch. Auto-merge is off.", logic.publishing_line(upcoming))

        long = "The pickup screen breaks. " + "It was tried with an order of seven loaves. " * 30 + "END"
        folder = Path(answer["worker"]["folder"])
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=folder, check=True, capture_output=True,
                              text=True).stdout.strip()
        self.report(folder, {"commit": head, "verdict": "FIX", "findings": [long]})
        self.kaz("verdict", "--run", answer["run"])
        everything = self.kaz("history", *logic.history_args("", "Everything"))
        row = next(r for r in logic.log_rows(everything, "Everything") if r["event"].get("findings")
                   and r["kind"] == "Review")
        self.assertNotIn("END", logic.log_detail(row))  # the list of all tasks shortens it
        detail = logic.log_detail(row, self.kaz("history", "--task=K001"))
        self.assertIn("END", detail)
        self.assertIn("Findings:", detail)

        cost = logic.time_cost(self.kaz("report"))
        self.assertEqual([one["task"] for one in cost["tasks"]], ["K001"])
        self.assertEqual([r["role"] for r in cost["tasks"][0]["rows"]][:3], ["BUILD", "CHECK", "AUDIT"])
        self.assertEqual({r["provider"] for r in cost["tasks"][0]["rows"]}, {"codex", "claudeAgent"})
        self.assertEqual({r["provider"]: r["starts"] for r in cost["providers"]},
                         self.kaz("report")["worker_starts"]["by_provider"])


class ListEditTests(Workshop):
    """Every change the window can make through the helper is kept as the owner's decision."""

    def test_adding_a_task(self):
        form = {"title": "-v is printed twice", "kind": "fix", "criteria": "It is printed once.",
                "areas": "oven/ reports/", "depends": "K001"}
        key, said = logic.add_task(self.cfg, form, self.helper)
        self.assertEqual((self.task(key)["state"], self.task(key)["areas"], self.task(key)["depends"]),
                         ("ready", "oven/ reports/", "K001"))
        self.assertIn("ready to run", said)
        self.assertIn(logic.OWNER_SAID, self.decisions(key)[0])
        key, said = logic.add_task(self.cfg, {"title": "Print the labels", "kind": "new"}, self.helper)
        self.assertEqual(self.task(key)["state"], "draft")
        self.assertIn("prepare the list", said)
        before = self.path.read_bytes()
        for form, words in (({"title": "  "}, "title"), ({"title": "x", "depends": "K999"}, "K999")):
            with self.assertRaises(SetupError) as caught:
                logic.add_task(self.cfg, form, self.helper)
            self.assertIn(words, str(caught.exception))
            self.assertNotIn("kaz ", str(caught.exception))  # commands are for the Orchestrator
        self.assertEqual(self.path.read_bytes(), before)

    def test_editing_goes_through_the_helper(self):
        self.assertEqual(logic.save_task(self.cfg, "K001", {"title": self.task("K001")["title"]}, self.helper), "")
        said = logic.save_task(self.cfg, "K001", {"criteria": "It shows 1:30, never 90."}, self.helper)
        self.assertIn("new revision", said)
        self.assertEqual(self.task("K001")["rev"], "2")
        self.assertIn("Changed in the list: criteria.", self.decisions("K001")[0])
        said = logic.save_task(self.cfg, "K003", {"criteria": "A time can be chosen.", "areas": "web/",
                                                  "state": "draft"}, self.helper)
        self.assertEqual(self.task("K003")["state"], "draft")  # only the owner releases a draft
        self.assertIn("still a draft", said)
        logic.save_task(self.cfg, "K003", {"state": "ready"}, self.helper)
        self.assertEqual(self.task("K003")["state"], "ready")
        logic.save_task(self.cfg, "K003", {"depends": "K001"}, self.helper)
        logic.save_task(self.cfg, "K003", {"depends": ""}, self.helper)
        self.assertEqual(self.task("K003")["depends"], "")
        logic.save_task(self.cfg, "K003", {"state": "postponed"}, self.helper)
        logic.save_task(self.cfg, "K003", {"state": "ready"}, self.helper)
        self.assertEqual(self.task("K003")["state"], "ready")
        logic.save_task(self.cfg, "K004", {"state": "ready"}, self.helper)
        self.assertEqual(self.task("K004")["state"], "ready")
        logic.save_task(self.cfg, "K004", {"state": "draft", "areas": ""}, self.helper)
        self.assertEqual((self.task("K004")["state"], self.task("K004")["areas"]), ("draft", ""))
        logic.save_task(self.cfg, "K004", {"state": "ready", "areas": "web/"}, self.helper)
        self.assertEqual(self.task("K004")["state"], "ready")
        before = self.path.read_bytes()
        with self.assertRaises(SetupError):
            logic.save_task(self.cfg, "K001", {"state": "ready", "areas": ""}, self.helper)
        self.assertEqual(self.path.read_bytes(), before)

    def test_a_draft_is_confirmed_as_written(self):
        set_fields(self.path, "K003", criteria="A time can be chosen.", areas="web/")
        logic.save_task(self.cfg, "K003", {"state": "ready"}, self.helper)
        self.assertEqual(self.task("K003")["state"], "ready")
        self.assertEqual(len(self.decisions("K003")), 1)
        set_fields(self.path, "K003", state="draft")
        report = logic.confirm_recorded(self.cfg, logic.analyse_list(self.path), self.helper)
        self.assertEqual(report["groups"]["ready_after_confirm"], [])
        self.assertEqual(len(self.decisions("K003")), 2)

    def test_postpone_resume_move_and_skip(self):
        self.assertIn("until 2999-01-01", logic.postpone(self.cfg, "K001", "2999-01-01", self.helper))
        self.assertEqual(self.task("K001")["until"], "2999-01-01")
        with self.assertRaises(SetupError) as caught:
            logic.postpone(self.cfg, "K001", "2001-01-01", self.helper)
        self.assertIn("not in the future", str(caught.exception))
        logic.resume(self.cfg, "K001", self.helper)
        self.assertEqual(self.task("K001")["state"], "ready")
        self.assertIn("not postponed", logic.resume(self.cfg, "K001", self.helper))

        order = lambda: [t["id"] for t in tasklist.ordered(tasklist.load(self.path))]
        logic.move_step(self.cfg, "K002", -1, self.helper)
        self.assertEqual(order()[:2], ["K002", "K001"])
        logic.move_step(self.cfg, "K002", 1, self.helper)
        self.assertEqual(order()[:2], ["K001", "K002"])
        for key, direction in (("K001", -1), ("K002", 1)):  # features never come before fixes
            with self.assertRaises(SetupError):
                logic.move_step(self.cfg, key, direction, self.helper)

        self.assertEqual(logic.dependents(self.path, "K001"), ["K002"])
        self.assertIn("K001, K002", logic.skip(self.cfg, "K001", True, self.helper))
        self.assertEqual([self.task(k)["state"] for k in ("K001", "K002")], ["postponed", "postponed"])
        self.assertIn("Skipped", self.decisions("K002")[-1])

    def test_a_task_that_is_being_worked_on(self):
        started = self.kaz("prepare", "--task=K001")
        self.kaz("sent", "--run", started["run"], "--role", "build", "--ref", "K001-build")
        self.assertEqual(logic.open_run_stage(self.cfg, "K001", self.helper), "working")
        self.assertEqual(logic.open_run_stage(self.cfg, "K002", self.helper), "")
        before = self.path.read_bytes()
        with self.assertRaises(SetupError) as caught:
            logic.save_task(self.cfg, "K001", {"title": "Another"}, self.helper)
        self.assertIn("being worked on", str(caught.exception))
        self.assertNotIn("kaz ", str(caught.exception))
        with self.assertRaises(SetupError) as caught:
            logic.save_task(self.cfg, "K001", {"state": "postponed"}, self.helper)
        self.assertIn("use the Postpone button", str(caught.exception))
        self.assertIsNone(logic.mark_done(self.cfg, "K001", self.helper))  # it asks first
        self.assertEqual(self.path.read_bytes(), before)
        said = logic.mark_done(self.cfg, "K001", self.helper, drop_run=True)
        self.assertIn("unfinished work was dropped", said)
        self.assertIn("Orchestrator has to stop it", said)
        self.assertNotIn("Status K001", said)
        self.assertEqual(logic.cancel_rows(self.kaz("next"), self.kaz("status")),
                         [{"ref": "K001-build", "what": "K001: BUILD worker (K001-build)"}])
        self.assertEqual(self.task("K001")["state"], "done")
        self.assertEqual(logic.open_run_stage(self.cfg, "K001", self.helper), "")
        self.assertEqual(self.kaz("status")["counts"], {"dropped": 1})

    def test_a_parked_task_and_a_provider_at_its_limit(self):
        started = self.kaz("prepare", "--task=K001")
        self.kaz("sent", "--run", started["run"], "--role", "build", "--ref", "K001-build")
        self.kaz("failed", "--run", started["run"], "--role", "build", "--reason", "usage limit, resets at 5pm")
        self.assertEqual(logic.open_run_stage(self.cfg, "K001", self.helper), "parked")
        limits = self.kaz("limit")
        self.assertEqual([r["provider"] for r in logic.limit_rows(limits)], ["codex"])
        self.assertIn("usage limit", logic.limit_rows(limits)[0]["reason"])
        blocked = logic.blocked_reason(self.cfg, limits)
        rows = {r["id"]: r["status"] for r in logic.task_rows(self.cfg, [self.kaz("status")], blocked)}
        self.assertIn("usage limit", rows["K001"])
        logic.save_task(self.cfg, "K003", {"criteria": "A time can be chosen.", "areas": "web/", "state": "ready"},
                        self.helper)
        rows = {r["id"]: r["status"] for r in logic.task_rows(self.cfg, [self.kaz("status")], blocked)}
        self.assertEqual(rows["K003"], blocked)
        said = logic.clear_limit(self.cfg, "codex", self.helper)
        self.assertIn("working again", said)
        self.assertIn("carries on with K001", said)
        self.assertEqual(logic.limit_rows(self.kaz("limit")), [])


class SharedFolderTests(Case):
    def test_folders_are_suggested_by_name_only_near_the_top(self):
        project = make_project(self.root)
        self.assertEqual(logic.shared_suggestions(project, "main"), [])
        commit_folders(project, "changelog.d", "docs/newsfragments", "a/b/changes", "exchanges")
        (project / "news.d").mkdir()  # not in Git, so no worker would see it
        self.assertEqual(logic.shared_suggestions(project, "main"), ["changelog.d/", "docs/newsfragments/"])
        self.assertEqual(logic.shared_suggestions(project, "next-release"), [])
        self.assertEqual(logic.shared_suggestions(self.root / "nowhere"), [])

    def test_shared_folders_survive_a_round_trip_and_the_helper_accepts_them(self):
        cfg, choices = self.filled_settings()
        self.assertEqual(json.loads(logic.save_settings(cfg, choices).read_text(encoding="utf-8"))["shared_areas"], [])
        cfg["shared_areas"] = logic.shared_lines("changelog.d/\n\n.\\docs\\changes/\n./.changeset/\nchangelog.d/")
        self.assertEqual(cfg["shared_areas"], ["changelog.d/", ".\\docs\\changes/".replace("\\", "/")[2:],
                                               ".changeset/"])
        path = logic.save_settings(cfg, choices)
        self.assertEqual(logic.load_settings(cfg["home"])["shared_areas"], cfg["shared_areas"])
        self.assertTrue(logic.run_helper("check", settings=path).ok)
        before = path.read_bytes()
        cfg["shared_areas"] = ["../elsewhere/"]
        with self.assertRaises(SetupError) as caught:
            logic.save_settings(cfg, choices)
        self.assertIn("Shared folders", str(caught.exception))
        self.assertEqual(path.read_bytes(), before)


class MergeAndSaveTests(Workshop):
    """Importing into a list in use, saving a task, and workers left behind."""

    MORE = """| Id | Task | Areas | Done when |
|----|------|-------|-----------|
| K001 | A title the source words differently | oven/ | A 90 second timer shows 1:30. |
| K009 | Label the sample bags | web/ | Each bag has a label. |
"""

    def recorded_helper(self):
        self.calls = []

        def helper(command, *args, **options):
            self.calls.append((command, *args))
            return logic.run_helper(command, *args, **options)

        return helper

    def no_direct_writes(self):
        """Fail if this process writes the list itself. The helper is another process, so it still can."""
        refuse = mock.Mock(side_effect=AssertionError("the window wrote the list itself"))
        for owner, name in ((tasklist.TaskFile, "rewrite"), (tasklist.TaskFile, "_save"),
                            (logic.intake, "apply_corrections"), (logic.intake, "convert"), (logic, "_save_text")):
            patcher = mock.patch.object(owner, name, refuse)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_importing_again_adds_only_what_is_new(self):
        source = self.root / "more.md"
        source.write_text(self.MORE, encoding="utf-8")
        before, title = list(tasklist.load(self.path)), self.task("K001")["title"]
        helper = self.recorded_helper()
        self.no_direct_writes()
        headline, said = logic.merge_list(self.cfg, source, helper)
        self.assertEqual(self.calls, [("import", f"--source={source}", f"--owner-said={logic.IMPORT_SAID}")])
        self.assertEqual(headline, "1 added as drafts, 1 already in the list.")
        self.assertEqual(list(tasklist.load(self.path)), [*before, "K009"])
        self.assertEqual((self.task("K001")["title"], self.task("K009")["state"]), (title, "draft"))
        self.assertIn("K009  Label the sample bags", said)
        self.assertRegex(said, r"K001: Already in the list\. The source's .*title.* differ")
        self.assertEqual(self.decisions("K009"), ["Added to the list as a draft from more.md."])  # the owner's
        everything = self.kaz("history", "--kinds", "decision")["events"]
        self.assertTrue(any(logic.IMPORT_SAID in event["summary"] for event in everything))
        headline, _ = logic.merge_list(self.cfg, source, helper)
        self.assertEqual(headline, "0 added as drafts, 2 already in the list.")
        unreadable = self.root / "empty.md"
        unreadable.write_text("nothing here", encoding="utf-8")
        written = self.path.read_bytes()
        with self.assertRaises(SetupError) as caught:
            logic.merge_list(self.cfg, unreadable, helper)
        self.assertIn("No tasks were found", str(caught.exception))
        self.assertEqual(self.path.read_bytes(), written)

    def test_saving_a_task_is_one_edit_call_and_never_a_direct_write(self):
        helper = self.recorded_helper()
        self.no_direct_writes()
        said = logic.save_task(self.cfg, "K003", {"title": "Pick a pickup time", "criteria": "A time can be chosen.",
                                                  "areas": "web/ reports/", "order": "5", "state": "draft"}, helper)
        self.assertEqual([call[0] for call in self.calls], ["edit"])
        for part in ("K003", "--order=5", "--state=draft", "--areas=web/", "--areas=reports/"):
            self.assertIn(part, self.calls[0])
        self.assertEqual((self.task("K003")["state"], self.task("K003")["order"]), ("draft", "5"))
        self.assertIn("still a draft", said)
        self.calls.clear()
        logic.save_task(self.cfg, "K003", {"areas": "", "criteria": "", "order": "7"}, helper)
        self.assertEqual([call[0] for call in self.calls], ["edit"])
        self.assertIn("--areas=", self.calls[0])
        self.assertEqual((self.task("K003")["areas"], self.task("K003")["criteria"], self.task("K003")["state"]),
                         ("", "", "draft"))
        self.calls.clear()
        self.assertEqual(logic.save_task(self.cfg, "K003", {"title": "Pick a pickup time"}, helper), "")
        self.assertEqual(self.calls, [])
        self.assertFalse(logic.unfinished_before_done(self.cfg, "K001", {"state": "done"}, helper))
        self.calls.clear()
        logic.save_task(self.cfg, "K001", {"state": "done"}, helper)
        self.assertEqual(self.calls, [("edit", "K001", "--state=done", f"--owner-said={logic.OWNER_SAID}")])
        self.assertEqual(self.task("K001")["state"], "done")

    def test_done_with_unfinished_work_is_asked_for_on_its_own(self):
        self.kaz("prepare", "--task=K001")
        self.assertTrue(logic.unfinished_before_done(self.cfg, "K001", {"state": "done"}, self.helper))
        with self.assertRaises(SetupError) as caught:
            logic.unfinished_before_done(self.cfg, "K001", {"state": "done", "title": "Other"}, self.helper)
        self.assertIn("Nothing was saved", str(caught.exception))

    def test_changes_before_setup_is_finished_are_recorded_too(self):
        self.settings.unlink()
        draft = Path(self.cfg["home"]) / logic.DRAFT_SETTINGS
        with logic.recording(self.cfg, self.choices) as cfg:
            self.assertTrue(draft.is_file())
            logic.save_task(cfg, "K001", {"title": "Show 1:30"}, self.helper)
        self.assertFalse(draft.exists())
        self.assertFalse(self.settings.exists())
        self.assertEqual(self.task("K001")["title"], "Show 1:30")
        logic.save_settings(self.cfg, self.choices)
        self.assertIn(logic.OWNER_SAID, self.decisions("K001")[0])
        self.settings.unlink()
        self.cfg["checks"] = []
        with self.assertRaises(SetupError) as caught:
            with logic.recording(self.cfg, self.choices):
                pass
        self.assertIn("Finish the steps before", str(caught.exception))

    def test_workers_to_stop_are_listed_once(self):
        row = {"task": "K001", "run": "r1", "role": "build", "worker_ref": "b-1"}
        answer = {"cancel": [row, {"task": "SCOUT", "run": "s1", "role": "scout", "worker_ref": "s-1"}],
                  "open": [{"who_next": "orchestrator", "what": "Cancel the BUILD worker of K001 (b-1) if it is still "
                                                                "running."},
                           {"who_next": "owner", "what": "K004 waits for you."}]}
        rows = logic.cancel_rows(answer, {"cancel": [row]}, None)
        self.assertEqual([one["what"] for one in rows], ["K001: BUILD worker (b-1)", "SCOUT worker (s-1)"])
        self.assertEqual([one["what"] for one in logic.open_rows(answer, rows)], ["K004 waits for you."])
        self.assertEqual(logic.cancel_rows({}, "text"), [])


class AttentionTests(Case):
    def test_late_workers_are_named_once(self):
        note = "BUILD of K001 has been out for 50 minutes; its limit is 45 minutes."
        upcoming = {"late": note}
        status = {"late": note, "working": [{"task": "K002", "late": "CHECK took 30 minutes; its limit is 20."}]}
        self.assertEqual(logic.late_notes(upcoming, status, None),
                         [note, "K002: CHECK took 30 minutes; its limit is 20."])
        self.assertEqual([r[1] for r in logic.attention_rows(status)], ["Took too long"])
        self.assertEqual((logic.open_rows(None), logic.limit_rows({}), logic.publishing_line({})), ([], [], ""))
        wrong = {"verified_waiting": 1, "publishing_problem": "publish must be batch."}
        self.assertIn("publish must be batch", logic.publishing_line(wrong))

    def test_time_and_cost_add_up(self):
        def start(role, provider, minutes, **more):
            return {"role": role, "provider": provider, "minutes": minutes, "started": "s", "result": "reported", **more}

        report = {"worker_times": {"K002": [start("build", "codex", 50, late="its limit is 45 minutes")],
                                   "K001": [start("build", "codex", 10), start("check", "claudeAgent", 5)]},
                  "worker_starts": {"by_provider": {"codex": 2, "claudeAgent": 1}}}
        found = logic.time_cost(report)
        self.assertEqual([(t["task"], t["minutes"], t["late"]) for t in found["tasks"]],
                         [("K001", 15, 0), ("K002", 50, 1)])
        self.assertEqual(found["providers"], [{"provider": "claudeAgent", "starts": 1, "minutes": 5, "late": 0},
                                              {"provider": "codex", "starts": 2, "minutes": 60, "late": 1}])
        self.assertEqual(logic.time_cost(report, "K001")["providers"][1]["minutes"], 10)
        self.assertEqual(logic.time_cost(None), {"tasks": [], "providers": []})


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

    def test_changing_the_look_redraws_the_window_where_it_was(self):
        panel, root, app = self.open_app()
        root.update()
        try:
            for look in ("light", "dark"):
                app.set_theme(look)
                root.update()
                self.assertEqual((panel.THEME, app.view.key), (look, "parts"))
                self.assertEqual(logic.read_theme(self.env), look)
        finally:
            panel.use_theme("dark")
        self.assertEqual(self.errors, [])

    def test_window_opens_and_closes(self):
        _, root, app = self.open_app()
        root.update()
        self.assertEqual(app.view.key, "parts")
        self.assertEqual(self.errors, [])

    def test_the_waiting_line_goes_away_when_work_ends_in_another_order(self):
        _, root, app = self.open_app()
        app.threaded = True
        first, second = threading.Event(), threading.Event()
        self.addCleanup(first.set)
        self.addCleanup(second.set)

        def until(busy):
            end = time.monotonic() + 10
            while app.busy != busy and time.monotonic() < end:
                root.update()
                time.sleep(0.01)
            self.assertEqual(app.busy, busy)

        app.background(lambda: first.wait(10), lambda _: None, "First…")
        app.background(lambda: second.wait(10), lambda _: None, "Second…")
        second.set()
        until(1)
        self.assertEqual(app.message.cget("text"), "Second…")
        first.set()
        until(0)
        self.assertEqual(app.message.cget("text"), "")
        # Anything said in the meantime is not a waiting line, and stays.
        app.background(lambda: None, lambda _: None, "Third…")
        app.say("Saved.", "ok")
        until(0)
        self.assertEqual(app.message.cget("text"), "Saved.")
        self.assertEqual(self.errors, [])

    def test_lists_and_small_windows_follow_the_look(self):
        panel, root, app, cfg, _ = self.finished_app({})
        for look in ("dark", "light"):
            with self.subTest(look):
                app.set_theme(look)
                section = panel.TestsSection(app, app.body, cfg)
                self.assertEqual(str(section.hints.cget("background")), panel.FIELD)
                self.assertEqual(str(section.hints.cget("foreground")), panel.INK)
                for opens in (lambda: app.show_text("Health check", "All fine."), lambda: app.ask_new_task({}),
                              app.ask_removal):
                    with mock.patch.object(app, "dark_title_bar") as coloured, \
                            mock.patch.object(root, "wait_window", lambda window: window.destroy()):
                        opens()
                    coloured.assert_called_once()
                    self.assertEqual(coloured.call_args.args[0].widgetName, "toplevel")
        self.assertEqual(self.errors, [])

    def test_a_new_folder_named_at_start_is_the_one_the_wizard_offers(self):
        import panel
        root = tk_root()
        self.addCleanup(root.destroy)
        wanted = self.root / "named-home"
        app = panel.App(root, self.env, home=str(wanted), threaded=False)
        root.update()
        self.assertEqual(app.view.key, "parts")  # still the first step of the wizard
        self.assertEqual(Path(app.cfg["home"]), wanted)
        self.assertFalse(wanted.exists())  # nothing is created before the owner confirms the folder

    def test_importance_is_read_from_the_value_column(self):
        self.assertEqual(logic.importance({"value": "High · predictable replies"}), "high")
        self.assertEqual(logic.importance({"value": "critical"}), "critical")
        self.assertEqual(logic.importance({"value": "Highly wanted"}), "")
        self.assertEqual(logic.importance({"value": ""}), "")

    def test_lock_files_are_not_protected_by_default(self):
        import kaz
        for cfg in (logic.default_settings(), json.loads((HERE / "settings.example.json").read_text(encoding="utf-8"))):
            for name in ("poetry.lock", "sub/yarn.lock", "Cargo.lock"):
                self.assertFalse(kaz.matches(name, cfg["protected"]), (name, cfg["protected"]))

    def test_the_guide_says_when_nothing_can_merge_by_itself(self):
        home = self.root / "merge-home"
        (home / "work").mkdir(parents=True)
        cfg = logic.with_home(logic.default_settings(), home) | {"project": str(self.root), "auto_merge": True}
        logic.tasklist.write_new(cfg["tasks"], [])

        def said():
            return {one["id"]: one for one in logic.guide(self.env, cfg, {"confirmed": {}})}["delivery"]["detail"]
        self.assertIn("no regression test command is set", said())
        cfg["regression"] = {"argv": ["{python}", "-m", "unittest", "{tests}"]}
        self.assertIn("bring a test of their own merge by themselves", said())
        cfg["auto_merge"] = False
        self.assertIn("Every merge waits for your word.", said())

    def test_the_guide_follows_the_list(self):
        home = self.root / "guide-home"
        (home / "work").mkdir(parents=True)
        cfg = logic.with_home(logic.default_settings(), home)
        cfg["project"] = str(self.root)
        step = {one["id"]: one for one in logic.guide(self.env, cfg, {"confirmed": {}})}["list"]  # no list yet
        self.assertEqual((step["state"], step["go"][1]), ("not_set_up", ("setup", "tasks")))
        self.assertIn("There is no task list yet at", step["detail"])
        self.assertIn('setup step "Task list"', step["detail"])
        self.assertNotIn("cannot be read", step["detail"])
        Path(cfg["tasks"]).mkdir()  # another problem keeps its wording
        step = {one["id"]: one for one in logic.guide(self.env, cfg, {"confirmed": {}})}["list"]
        self.assertEqual(step["state"], "needs_you")
        self.assertIn("The list cannot be read: ", step["detail"])
        Path(cfg["tasks"]).rmdir()
        logic.tasklist.write_new(cfg["tasks"], [])
        steps = {one["id"]: one for one in logic.guide(self.env, cfg, {"confirmed": {}})}
        self.assertEqual([steps[key]["state"] for key in ("list", "prepare", "confirm", "start")],
                         ["not_set_up"] * 4)
        self.assertEqual(steps["list"]["go"][1], ("setup", "tasks"))
        row = dict.fromkeys(logic.tasklist.FIELDS, "") | {"id": "T001", "title": "A", "kind": "fix", "order": "10", "rev": "1"}
        Path(cfg["tasks"]).unlink()
        logic.tasklist.write_new(cfg["tasks"], [row | {"state": "draft"}])
        steps = {one["id"]: one for one in logic.guide(self.env, cfg, {"confirmed": {}})}
        self.assertEqual((steps["prepare"]["state"], steps["confirm"]["state"]), ("needs_you", "needs_you"))
        self.assertEqual(steps["prepare"]["copy"][1], "Prepare the list")
        self.assertEqual(steps["confirm"]["go"][1], ("task", "T001"))
        Path(cfg["tasks"]).unlink()
        logic.tasklist.write_new(cfg["tasks"], [row | {"state": "ready", "criteria": "It works", "areas": "app/"}])
        steps = {one["id"]: one for one in logic.guide(self.env, cfg, {"confirmed": {"session": True}})}
        self.assertEqual((steps["prepare"]["state"], steps["confirm"]["state"], steps["start"]["state"]),
                         ("ready", "ready", "ready"))
        self.assertEqual(steps["start"]["copy"][1], "Run until blocked")

    def test_arranging_puts_fixes_first_and_the_important_ones_before_the_rest(self):
        def row(key, kind, order, value="", state="ready"):
            return dict.fromkeys(logic.tasklist.FIELDS, "") | {"id": key, "title": key, "kind": kind, "order": str(order),
                                                      "rev": "1", "state": state, "value": value,
                                                      "criteria": "c", "areas": "a/"}
        rows = [row("N1", "new", 10), row("F1", "finish", 20), row("X1", "fix", 30), row("X2", "fix", 40, "Critical"),
                row("D1", "fix", 5, state="done")]
        listed = {one["id"]: one for one in rows}
        moves = logic.arrangement(listed)
        placed = sorted(moves, key=lambda key: int(moves[key]))
        self.assertEqual(placed, ["X2", "X1", "F1", "N1"])
        self.assertNotIn("D1", moves)  # a finished task keeps its place
        for key, number in moves.items():
            listed[key]["order"] = number
        self.assertEqual(logic.arrangement(listed), {})

    def test_requirements_say_how_to_get_what_is_missing(self):
        found = {one["id"]: one for one in logic.requirements(self.env)}
        self.assertEqual(set(found), {"python", "git", "t3", "providers", "gh"})
        for one in found.values():
            self.assertTrue(one["state"] == "ready" or one["how"], one["name"])

    def test_the_look_is_remembered_and_both_looks_are_complete(self):
        import panel
        self.assertEqual(logic.read_theme(self.env), "system")
        logic.write_theme(self.env, "light")
        self.assertEqual(logic.read_theme(self.env), "light")
        with self.assertRaises(SetupError):
            logic.write_theme(self.env, "pink")
        self.assertEqual(set(panel.THEMES["dark"]), set(panel.THEMES["light"]))
        for look in panel.THEMES.values():
            self.assertEqual({key: set(tags) for key, tags in look["TAGS"].items()},
                             {"kind": set(logic.tasklist.KINDS), "importance": set(logic.IMPORTANCE),
                              "state": set(logic.tasklist.STATES)})
        try:
            panel.use_theme("light")
            self.assertEqual((panel.THEME, panel.PAGE), ("light", "#FFFFFF"))
        finally:
            panel.use_theme("dark")

    def test_importance_is_saved_as_its_own_option(self):
        task = {"id": "T001", "title": "A", "value": "High · worth it"}
        self.assertEqual(logic.changed_fields(task, {"title": "A", "importance": "high"}), {})
        self.assertEqual(logic.changed_fields(task, {"title": "A", "importance": "low"}), {"importance": "low"})
        self.assertEqual(logic._field_args({"importance": "low"}), ["--importance=low"])
        self.assertEqual(logic._field_args({"importance": ""}), ["--importance=none"])

    def test_last_changes_reads_the_record_without_writing(self):
        import record
        home = self.root / "timed-home"
        home.mkdir()
        self.assertEqual(logic.last_changes({"home": str(home)}), {})
        with record.Record(home / "record.db") as book:
            book.write([record.event("note", "owner", "first", task="T001"),
                        record.event("note", "owner", "second", task="T001"),
                        record.event("note", "owner", "no task")])
        before = (home / "record.db").stat().st_mtime_ns
        found = logic.last_changes({"home": str(home)})
        self.assertEqual(list(found), ["T001"])
        self.assertRegex(found["T001"], r"^\d{4}-\d\d-\d\d \d\d:\d\d$")
        self.assertEqual((home / "record.db").stat().st_mtime_ns, before)

    def test_the_suggested_build_model_is_the_newest(self):
        roles = logic.default_roles({"codex": "codex", "claudeAgent": "claudeAgent"})
        self.assertEqual(roles["build"]["model"], logic.MODEL_SUGGESTIONS["codex"][0])
        self.assertEqual(logic.MODEL_SUGGESTIONS["codex"][0], "gpt-6.3-astra")

    def test_the_workers_page_offers_what_t3_offers(self):
        ComputerTests.t3_offers(self, "claudeAgent", {"kite-4": ("effort", ["low", "max"]), "kite-plain": ("", [])})
        panel, root, app = self.open_app()
        section = panel.WorkersSection(app, panel.ttk.Frame(root), {})
        provider, model, effort = section.fields["check"]
        provider.set("claudeAgent")
        section.changed("check", provider)
        self.assertEqual((list(model.cget("values")), model.get()), (["Kite-4", "Kite-Plain"], "Kite-4"))
        self.assertIn("ClaudeAgent", provider.cget("values"))
        provider.set("ClaudeAgent")  # as it is after a choice from the list
        section.changed("check", provider)
        self.assertEqual([str(one) for one in effort.cget("values")], ["", "low", "max"])
        effort.set("max")
        section.changed("check", effort)
        self.assertEqual(section.cfg["roles"]["check"]["options"], [{"id": "effort", "value": "max"}])
        self.assertEqual((section.cfg["roles"]["check"]["instanceId"], section.cfg["roles"]["check"]["model"]),
                         ("claudeAgent", "kite-4"))  # T3 needs the real ids
        model.set("kite-plain")
        section.changed("check", model)
        self.assertEqual(effort.get(), "")
        self.assertNotIn("options", section.cfg["roles"]["check"])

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
        self.assertEqual(section.remote.get(), "origin")
        url = "https://example.invalid/kite/bakery.git"
        subprocess.run(["git", "remote", "add", "upstream", url], cwd=project, check=True, capture_output=True)
        section.look()  # the only remote is not called origin: it is chosen, not left to fail at the first push
        self.assertEqual(section.remote.get(), "upstream")
        self.assertIn("published to upstream", section.remote_note.cget("text"))
        section.collect()
        self.assertEqual(section.problems(), [])
        section.remotes = [("fork", url)]  # the remotes changed since the section looked
        self.assertIn("no remote called “upstream”", " ".join(section.problems()))
        subprocess.run(["git", "remote", "remove", "upstream"], cwd=project, check=True, capture_output=True)
        section.look()
        section.remote.set("origin")
        section.collect()
        self.assertEqual(section.problems(), [])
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
        self.assertFalse(logic.settings_path(home).exists())  # setup is not finished by editing the list
        self.assertFalse((home / logic.DRAFT_SETTINGS).exists())
        self.assertIn("Prepare with SCOUT", all_text(section.scout))
        self.assertEqual(tasklist.load(home / "tasks.csv")["B1"]["state"], "ready")
        app.view.advance()
        section = self.step(app, root, "orchestrator")
        for key in ("copy_provider", "connect", "copy_message"):  # nothing is done without a yes
            section.act(key)
            self.assertNotEqual(str(app.message.cget("foreground")), panel.TONES["error"],
                                f"{key}: {app.message.cget('text')}")
        self.assertEqual(json.loads(self.env.t3_settings.read_text(encoding="utf-8")), FAKE_T3)
        # Another setup already has the plain id. Once the owner agrees, this folder gets an instance of its own.
        older = logic.provider_entry(self.root / "older-home")
        taken = {**FAKE_T3, "providerInstances": {**FAKE_T3["providerInstances"], logic.CLEAN_INSTANCE: older}}
        self.env.t3_settings.write_text(json.dumps(taken), encoding="utf-8")
        own = logic.clean_instance(self.env, home)
        app.confirm_change = lambda *_: True
        with mock.patch.object(logic, "register_project"):
            section.act("connect")
        app.confirm_change = lambda *_: False
        self.assertIn("Connected.", app.message.cget("text"))
        with mock.patch.object(logic, "start_session", return_value="The session is started, with Full access."), \
                mock.patch.object(logic, "open_in_t3") as opened:
            section.act("start_session")
        self.assertTrue(opened.called and logic.settings_path(home).is_file())  # it reads the settings at once
        self.assertTrue(app.setup["confirmed"]["session"])
        instances = json.loads(self.env.t3_settings.read_text(encoding="utf-8"))["providerInstances"]
        self.assertEqual(instances[logic.CLEAN_INSTANCE], older)
        self.assertIn(logic.slashed(home / "orchestrator.md"), instances[own]["config"]["launchArgs"])
        self.assertNotEqual(own, logic.CLEAN_INSTANCE)
        app.view.advance()
        root.update()
        self.assertIn("Setup is complete", app.message.cget("text"))
        saved = logic.load_settings(home)
        self.assertEqual(saved["roles"]["orchestrator"]["instanceId"], own)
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
        tab.resume()
        self.assertEqual(tasklist.load(home / "tasks.csv")["B1"]["state"], "ready")
        history = logic.run_helper("history", "--task=B1", settings=logic.settings_path(home))
        self.assertEqual([e["actor"] for e in history.data["events"] if e["kind"] == "decision"],
                         ["owner", "owner", "owner"])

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
        app.view.sections[2].audit.set("always")
        delivery.none_after.set("5")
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
        self.assertEqual(now["delivery"]["ci"],
                         {"rerun_failed": 3, "required_checks": ["unit", "lint"], "none_after_minutes": 5})
        self.assertEqual(now["audit"], "always")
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

    def test_a_suggested_shared_folder_counts_only_once_accepted(self):
        cfg, choices = self.filled_settings()
        commit_folders(Path(cfg["project"]), "changelog.d")
        logic.save_settings(cfg, choices)
        logic.write_pointer(self.env, cfg["home"])
        panel, root, app = self.open_app()
        saved = lambda: logic.load_settings(cfg["home"])["shared_areas"]

        app.show_setup("rules")
        section = app.view.section
        self.assertEqual((section.typed_shared(), saved()), (["changelog.d/"], []))
        self.assertIn("Suggested", section.shared_note.cget("text"))
        app.view.jump(app.view.index - 1)  # leaving the page accepts nothing
        self.assertEqual(app.cfg["shared_areas"], [])
        app.view.jump(app.view.index + 1)
        app.view.advance()
        self.assertEqual(saved(), ["changelog.d/"])

        app.setup["confirmed"].pop("shared")
        cfg["shared_areas"] = []
        logic.save_settings(cfg, choices)
        app.show_main("settings")
        asked = []
        app.confirm = lambda title, text: asked.append(title) and False
        app.view.save()
        self.assertEqual((asked, saved()), (["Shared folders"], []))
        app.show_tab("settings")
        rules = app.view.sections[3]
        self.assertEqual((rules.typed_shared(), rules.suggestion), ([], []))  # not offered again
        app.view.save()
        self.assertEqual(len(asked), 1)
        self.assertEqual(self.errors, [])

    def test_the_debug_switch_in_settings(self):
        panel, root, app, cfg, _ = self.finished_app({})
        home = Path(cfg["home"])
        app.show_tab("settings")
        root.update()
        tab = app.view
        self.assertIn("Troubleshooting", tab.anchors)
        self.assertIn("Open the debug log", all_text(tab))
        self.assertIn(str(logic.debug_file(home)), all_text(tab))
        self.assertIs(tab.debug.get(), False)
        opened = []
        with mock.patch.object(panel, "open_folder", opened.append):
            link = next(w for w in tab.page.inner.winfo_children() for w in [w, *w.winfo_children()]
                        if w.winfo_class() == "TButton" and w.cget("text") == "Open the debug log")
            link.invoke()
            self.assertEqual(opened, [])
            self.assertIn("does not exist yet", app.message.cget("text"))
            tab.debug.set(True)
            tab.save()
            self.assertIs(logic.load_settings(home)["debug"], True)
            app.crash(ValueError, ValueError("a fictional crash"), None)
            link.invoke()
        self.assertEqual(opened, [logic.debug_file(home)])
        self.assertIn("ValueError: a fictional crash", logic.debug_file(home).read_text(encoding="utf-8"))
        app.show_tab("settings")
        self.assertIs(app.view.debug.get(), True)
        self.assertEqual(self.errors, [])

    def test_keeping_every_input_and_output_in_settings(self):
        panel, root, app, cfg, _ = self.finished_app({})
        home = Path(cfg["home"])
        kept = logic.exchanges_folder(home)
        app.show_tab("settings")
        root.update()
        tab = app.view
        self.assertIn("Keep every task's input and output", [w.cget("text") for w in tab.page.inner.winfo_children()
                                                             if w.winfo_class() == "TCheckbutton"])
        self.assertIn(str(kept), all_text(tab))
        self.assertIn("Nothing is masked", all_text(tab))
        self.assertIs(tab.keep_exchanges.get(), False)
        opened = []
        with mock.patch.object(panel, "open_folder", opened.append):
            link = next(w for w in tab.page.inner.winfo_children() for w in [w, *w.winfo_children()]
                        if w.winfo_class() == "TButton" and (w.cget("text"), w.cget("style")) == ("Open the folder", "Link.TButton"))
            link.invoke()
            self.assertEqual(opened, [])
            self.assertIn("does not exist yet", app.message.cget("text"))
            tab.keep_exchanges.set(True)
            tab.save()
            self.assertIs(logic.load_settings(home)["keep_exchanges"], True)
            self.assertIs(logic.load_settings(home)["debug"], False)
            kept.mkdir()
            link.invoke()
        self.assertEqual(opened, [kept])
        app.show_tab("settings")
        self.assertIs(app.view.keep_exchanges.get(), True)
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


class WorkshopWindowTests(Workshop):
    """The everyday window against the real helper."""

    def open_app(self):
        root = tk_root()
        self.addCleanup(root.destroy)
        import panel
        self.errors, self.asked = [], []
        app = panel.App(root, self.env, threaded=False)
        app.confirm = lambda title, text: self.asked.append(text) or self.answer
        self.answer = True
        root.report_callback_exception = lambda kind, value, trace: self.errors.append(value)
        return panel, root, app

    def select(self, app, root, key):
        app.view.table.view.selection_set(key)
        root.update()

    def test_marking_done_work_in_progress_asks_plainly(self):
        self.kaz("prepare", "--task=K001")
        _, root, app = self.open_app()
        app.show_tab("tasks")
        self.select(app, root, "K001")
        self.answer = False
        app.view.done()
        self.assertEqual(self.asked, ["This task is being worked on. Marking it done will stop that work and drop "
                                      "it. Continue?"])
        self.assertEqual(self.task("K001")["state"], "ready")
        self.answer = True
        self.select(app, root, "K001")
        app.view.done()
        self.assertEqual(self.task("K001")["state"], "done")
        self.assertIn("unfinished work was dropped", app.message.cget("text"))
        self.select(app, root, "K002")
        app.view.done()  # nothing open: the ordinary question
        self.assertIn("Tasks that need it may then start", self.asked[-1])
        self.assertEqual(self.errors, [])

    def test_a_list_that_is_not_there_yet_has_nothing_to_fix(self):
        path = Path(self.cfg["tasks"])
        saved = path.read_bytes()
        path.unlink()
        _, root, app = self.open_app()
        app.show_tab("tasks")
        root.update()
        said = app.view.note.cget("text")
        self.assertIn("There is no task list yet at", said)
        self.assertIn('setup step "Task list"', said)
        self.assertNotIn("fix tasks.csv", said)
        path.mkdir()  # a list that is there and cannot be read is still one to fix
        app.view.draw()
        self.assertIn("Open the folder, fix tasks.csv, then Refresh.", app.view.note.cget("text"))
        path.rmdir()
        path.write_bytes(saved)

    def test_a_task_with_kept_inputs_and_outputs_has_a_link_to_them(self):
        kept = logic.exchanges_folder(self.cfg["home"]) / "K001-r1-abcd1234"
        kept.mkdir(parents=True)
        panel, root, app = self.open_app()
        app.show_tab("tasks")
        root.update()
        link = app.view.kept
        self.assertEqual(link.cget("text"), "Open its inputs and outputs")
        self.assertFalse(link.winfo_manager())  # nothing is selected
        self.select(app, root, "K002")
        self.assertFalse(link.winfo_manager())  # nothing was kept of this one
        self.select(app, root, "K001")
        self.assertEqual(link.winfo_manager(), "pack")
        with mock.patch.object(panel, "open_folder") as opened:
            link.invoke()
        opened.assert_called_once_with(kept)
        self.select(app, root, "K002")
        self.assertFalse(link.winfo_manager())
        self.assertEqual(self.errors, [])

    def test_adding_and_skipping_from_the_tasks_tab(self):
        _, root, app = self.open_app()
        app.show_tab("tasks")
        typed = [{"title": "Print labels", "kind": "fix", "criteria": "", "areas": "", "depends": "K999"},
                 {"title": "Print labels", "kind": "fix", "criteria": "A label prints.", "areas": "reports/",
                  "depends": ""}]
        shown = []
        app.ask_new_task = lambda values, problem="": shown.append((values, problem)) or typed.pop(0)
        app.view.add()
        self.assertIn("K999", shown[1][1])  # refused, and asked again with what was typed
        self.assertEqual(shown[1][0]["title"], "Print labels")
        key = app.view.table.selected()
        self.assertEqual(self.task(key)["state"], "ready")
        self.select(app, root, "K001")
        app.view.skip()
        self.assertIn("K002 need(s) it", self.asked[-1])
        self.assertEqual(self.task("K002")["state"], "postponed")
        self.assertEqual(self.errors, [])

    def test_the_add_task_window(self):
        panel, root, app = self.open_app()

        def fill(window):
            frame = window.winfo_children()[0]
            form = next(w for w in frame.winfo_children() if isinstance(w, panel.TaskForm))
            form.title.insert(0, "Sweep the floor")
            line = next(w for w in frame.winfo_children() if "Add task" in all_text(w))
            next(w for w in line.winfo_children() if w.cget("text") == "Add task").invoke()

        with mock.patch.object(root, "wait_window", fill):
            values = app.ask_new_task({"kind": "new"})
        self.assertEqual((values["title"], values["kind"]), ("Sweep the floor", "new"))
        self.assertNotIn("state", values)
        with mock.patch.object(root, "wait_window", lambda window: window.destroy()):
            self.assertIsNone(app.ask_new_task({}))

    def test_overview_reliability_and_time_show_the_record(self):
        answer = self.review(self.build())
        self.kaz("failed", "--run", answer["run"], "--role", "audit", "--reason", "quota reached")
        _, root, app = self.open_app()
        for tab in ("overview", "reliability"):
            app.show_tab(tab)
            root.update()
            now = app.view.open_now
            self.assertIn("ClaudeAgent is at its limit", all_text(now.limits))
            self.assertIn("You", [r["who"] for r in now.rows])
            now.table.view.selection_set("0")
            root.update()
            self.assertIn("Your move", now.detail.cget("text"))
        app.show_tab("overview")
        self.assertIn("A batch holds up to 5", app.view.publishing.cget("text"))
        self.answer = False
        app.view.open_now.clear("claudeAgent")
        self.assertEqual(len(logic.limit_rows(self.kaz("limit"))), 1)
        self.answer = True
        app.view.open_now.clear("claudeAgent")
        self.assertEqual(logic.limit_rows(self.kaz("limit")), [])
        self.assertIn("working again", app.message.cget("text"))
        self.assertNotIn("is at its limit", all_text(app.view.open_now.limits))

        app.show_tab("log")
        app.view.mode.set("time")
        app.view.switch()
        root.update()
        tasks = app.view.times.view.get_children()
        self.assertIn("K001", app.view.times.view.item(tasks[0], "text"))
        self.assertEqual(len(app.view.totals.view.get_children()), 2)
        app.view.mode.set("events")
        app.view.switch()
        app.view.show_kinds.set("Everything")
        app.view.refresh()
        index = next(i for i, e in enumerate(app.view.entries) if e["event"].get("findings") or e["kind"] == "Failed")
        app.view.table.view.selection_set(str(index))
        root.update()
        self.assertIn("quota reached", app.view.detail.get("1.0", "end"))
        self.assertEqual(self.errors, [])

    def test_importing_adds_and_replacing_is_its_own_confirmed_choice(self):
        source = self.root / "more.md"
        source.write_text(MergeAndSaveTests.MORE, encoding="utf-8")
        _, root, app = self.open_app()
        app.show_setup("tasks")
        section = app.view.section
        root.update()
        self.assertTrue(section.replace_button.winfo_ismapped() or section.replace_button.winfo_manager() == "pack")
        section.import_file(source)
        root.update()
        self.assertEqual(self.asked, [])  # adding needs no question
        self.assertIn("K009", tasklist.load(self.path))
        self.assertIn("K001", tasklist.load(self.path))
        self.assertIn("1 already in the list", section.imported.cget("text"))
        self.assertIn("differ", section.imported.cget("text"))
        self.assertIn("K009", section.rows)
        before = self.path.read_bytes()
        self.answer = False
        section.replace_file(source)
        self.assertIn("Every task now in KazT3's list is taken out", self.asked[-1])
        self.assertEqual(self.path.read_bytes(), before)
        self.answer = True
        section.replace_file(source)
        self.assertEqual(list(tasklist.load(self.path)), ["K001", "K009"])
        self.assertEqual([p.read_bytes() for p in self.path.parent.glob("tasks.csv.*.bak")].count(before), 1)
        self.assertEqual(section.imported.cget("text"), "")
        self.assertEqual(self.errors, [])

    def test_workers_to_stop_are_on_top_of_the_overview(self):
        started = self.kaz("prepare", "--task=K001")
        self.kaz("sent", "--run", started["run"], "--role", "build", "--ref", "K001-build")
        _, root, app = self.open_app()
        app.show_tab("overview")
        self.assertEqual(app.view.cancels.winfo_manager(), "")
        self.kaz("postpone", "K001")
        app.view.refresh()
        root.update()
        self.assertEqual(app.view.cancels.winfo_manager(), "pack")
        said = all_text(app.view.cancels)
        for words in ("The Orchestrator must stop these workers", "K001: BUILD worker (K001-build)",
                      "Whose move: Orchestrator"):
            self.assertIn(words, said)
        self.assertNotIn("Cancel the", " ".join(row["what"] for row in app.view.open_now.rows))
        self.kaz("cancelled", "--run", started["run"], "--role", "build")
        app.view.refresh()
        root.update()
        self.assertEqual(app.view.cancels.winfo_manager(), "")
        self.assertEqual(self.errors, [])

    def test_the_list_step_records_edits_once_setup_is_finished(self):
        _, root, app = self.open_app()
        app.show_setup("tasks")
        section = app.view.section
        section.table.view.selection_set("K001")
        root.update()
        section.form.title.delete(0, "end")
        section.form.title.insert(0, "Show ninety seconds as 1:30")
        section.save_row()
        self.assertIn("Changed in the list: title.", self.decisions("K001")[0])
        self.assertEqual(self.errors, [])


if __name__ == "__main__":
    unittest.main()
