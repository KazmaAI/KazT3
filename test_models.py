"""Offline picker, dispatch policy and provider metadata regressions."""
import gc
from pathlib import Path
import sys
import tempfile
import tkinter as tk
import unittest
from unittest.mock import patch
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
import backlog as b
import desk_ui
import model_picker
import worker_models as m
from checks import Hold


class Models(unittest.TestCase):
    def test_catalog_round_trip(self):
        keys = [key for choices in m.GROUPS.values() for key in choices.values()]
        self.assertCountEqual(keys, list(m.WORKERS))
        self.assertEqual(len(set(m.LABELS.values())), len(keys))
        for group, choices in m.GROUPS.items():
            for effort, alias in choices.items():
                worker = m.WORKERS[alias]
                self.assertEqual(m.FAMILY[alias], group)
                self.assertEqual(m.LABELS[alias].endswith("*"), alias in m.OPT_IN)
                if worker["instanceId"] == "antigravity":
                    self.assertTrue(worker["model"].endswith("-" + effort))
                elif effort != "default":
                    self.assertEqual(worker["options"][0]["value"], effort)

    def test_default_keys_and_exact_worker_ids(self):
        self.assertFalse(m.needs_opt_in(b.DEFAULT))
        self.assertEqual(m.WORKERS["astra"]["options"], [{"id":"reasoningEffort","value":"medium"}])
        self.assertEqual(m.WORKERS["opus"], dict(instanceId="claudeAgent",model="claude-opus-5-6"))
        self.assertEqual(m.WORKERS["sonnet-high"]["options"], [{"id":"effort","value":"high"}])
        self.assertEqual(m.WORKERS["helium-xhigh"]["model"], "gemini-helium-xhigh")
        self.assertIn("claude-haiku-4-5-20251001", m.reported_ids(m.WORKERS["haiku"]))
        self.assertNotIn("claude-sonnet-5-5", m.reported_ids(m.WORKERS["sonnet"]))

    def test_no_effort_only_separation_or_provider_overlap(self):
        for cfg in (dict(b.DEFAULT, audit="luna-high"),
                    dict(b.DEFAULT, check="helium", audit="helium-high"),
                    dict(b.DEFAULT, build="sol62", audit="haiku"),
                    dict(b.DEFAULT, build="grok")):
            with self.assertRaises(Hold):
                b.validate(cfg)

    def test_approval_and_isolated_model_lookup(self):
        cfg = dict(b.DEFAULT, build="astra", check="sonnet", audit="carbon-high")
        with patch.object(b, "agy") as probe:
            with self.assertRaisesRegex(Hold, "Opt-in"):
                b.preflight(cfg)
            probe.assert_not_called()
            b.preflight(cfg, premium=True)
            probe.assert_called_once_with(requested=["gemini-4-carbon-high"])

    def test_exact_gemini_ids_even_with_two_reviewers(self):
        cfg = dict(b.DEFAULT, check="helium", audit="carbon-high")
        probe = SimpleNamespace(returncode=0, stdout=b"gemini-helium-low\tHelium\ngemini-4-carbon-high2\tCarbon")
        with tempfile.TemporaryDirectory() as temp, patch.object(b,"gemini_home",return_value=Path(temp)), \
             patch.object(b.shutil,"which",return_value="agy"), patch.object(b.subprocess,"run",return_value=probe):
            with self.assertRaisesRegex(Hold,"carbon-high unavailable"):
                b.preflight(cfg, premium=True)
            probe.stdout += b"\ngemini-4-carbon-high\tCarbon"
            b.preflight(cfg, premium=True)

    def test_picker_changes_and_defaults(self):
        # Release Tk callback cycles on the UI thread before later tests start threads.
        self.addCleanup(gc.collect)
        root = tk.Tk()
        root.withdraw()
        try:
            saved = []
            picker = model_picker.Picker(root, b.DEFAULT, saved.append)
            group, level, _ = picker.fields["audit"]
            group.set(m.FAMILY["luna"])
            picker.change("audit")
            level.set("high")
            picker.update()
            self.assertTrue(picker.apply.instate(["disabled"]))
            picker.load(dict(b.DEFAULT,build="astra",check="haiku",audit="sonnet-medium"))
            self.assertTrue(picker.apply.instate(["!disabled"]))
            self.assertEqual(picker.selection()["build"],"astra")
            picker.load(b.DEFAULT)
            self.assertEqual(picker.selection(), {k:b.DEFAULT[k] for k in m.ROLES})
            self.assertFalse(saved)
        finally:
            root.destroy()

    def test_save_models_does_not_change_paths_or_dispatch(self):
        self.addCleanup(gc.collect)
        with tempfile.TemporaryDirectory() as temp, patch.object(b,"home",return_value=Path(temp)):
            before=dict(b.DEFAULT,repo="lab",list="test.csv")
            b.save(b.home()/"settings.json",before)
            root=tk.Tk()
            root.withdraw()
            try:
                app=desk_ui.Desk(root)
                with patch.object(app,"launch") as launch, patch.object(desk_ui,"Picker") as picker:
                    app.models()
                    picker.call_args.args[2](dict(build="sonnet", check="sol62", audit="luna"))
                    self.assertEqual(b.settings(),dict(before,build="sonnet",check="sol62",audit="luna"))
                    launch.assert_not_called()
            finally:
                root.destroy()


if __name__ == "__main__":
    unittest.main()
