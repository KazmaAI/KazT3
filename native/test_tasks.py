"""Offline tests for tasks.py, on real files in temporary folders and a fictional shop project."""
import datetime as dt
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import tasks  # noqa: E402

TODAY = dt.date(2027, 1, 15)
HEADER = ",".join(tasks.FIELDS)


def task(key, **values):
    """A runnable task in its own folder, unless told otherwise."""
    row = dict(id=key, title=f"Task {key}", kind="fix", order="10", rev="1", state="ready",
               areas=f"{key.lower()}/", criteria="It works.", depends="", risk="normal", value="", impact="",
               effort="S", until="", note="")
    row.update(values)
    return row


def listing(*rows):
    return {row["id"]: row for row in rows}


def pick(*rows, activity=None, **settings):
    return tasks.eligible(listing(*rows), activity, settings, TODAY)


class Importance(unittest.TestCase):
    def test_it_is_the_word_the_value_starts_with(self):
        for value, level in (("High · predictable replies", "high"), ("critical", "critical"), ("Low: later", "low"),
                             ("Highly wanted", ""), ("", ""), ("Worth it · high", "")):
            self.assertEqual(tasks.importance({"value": value}), level, value)

    def test_changing_it_keeps_the_rest(self):
        self.assertEqual(tasks.with_importance("High · predictable replies", "low"), "Low · predictable replies")
        self.assertEqual(tasks.with_importance("predictable replies", "medium"), "Medium · predictable replies")
        self.assertEqual(tasks.with_importance("High · predictable replies", "none"), "predictable replies")
        self.assertEqual(tasks.with_importance("", "critical"), "Critical")
        self.assertEqual(tasks.with_importance("High", ""), "")
        with self.assertRaises(tasks.TaskError):
            tasks.with_importance("", "urgent")


class NextId(unittest.TestCase):
    def test_it_looks_like_the_others(self):
        for ids, expected in (([], "T001"), (["T001", "T002"], "T003"), (["KX-9", "KX-10", "T1"], "KX-11"), (["B07", "B08a"], "B08"),
                              (["alpha"], "T001"), (["T099"], "T100")):
            self.assertEqual(tasks.next_id(dict.fromkeys(ids)), expected, ids)
        self.assertEqual(tasks.next_id({"T001": {}}, taken=["t002", "T003"]), "T004")


class FileCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.path = self.folder / "tasks.csv"

    def write(self, *rows):
        tasks.write_new(self.path, rows)

    def raw(self, *lines, end="\n", header=HEADER):
        self.path.write_bytes(end.join([header, *lines, ""]).encode())

    def backups(self):
        return sorted(self.folder.glob("tasks.csv.*.bak"))


class Adding(FileCase):
    def queue(self):
        return [(t["id"], t["order"]) for t in tasks.ordered(tasks.load(self.path))]

    def add(self, key, kind="fix", **place):
        return tasks.TaskFile(self.path).add({"id": key, "title": "New", "kind": kind}, **place)

    def test_a_row_is_appended_and_the_others_keep_their_text(self):
        self.raw('A,"Title, one",fix,10,1,ready,a/,Works,,,,,,,', "B,Two,new,10,1,ready,b/,Works,,,,,,,", end="\r\n")
        before = self.path.read_bytes()
        self.assertEqual(self.add("C"), ["C"])
        self.assertTrue(self.path.read_bytes().startswith(before))
        self.assertEqual(tasks.load(self.path)["C"], dict.fromkeys(tasks.FIELDS, "") | {
            "id": "C", "title": "New", "kind": "fix", "order": "20", "rev": "1", "state": "draft"})
        self.assertEqual(self.backups()[0].read_bytes(), before)

    def test_a_list_without_a_last_line_end_or_the_later_columns(self):
        self.path.write_text(",".join(tasks.REQUIRED_FIELDS) + "\nA,Title,fix,10,1,ready,a/,Works,,,,,", encoding="utf-8")
        self.add("C")
        self.assertEqual(self.queue(), [("A", "10"), ("C", "20")])

    def test_places(self):
        self.write(task("A", order="10"), task("B", order="11"), task("D", order="30"), task("N", kind="new", order="5"))
        self.assertEqual(self.add("C", after="B"), ["C"])
        self.assertEqual(self.add("E", after="A"), ["E", "B"])  # no number is free, so B moves
        self.assertEqual(self.add("F", before="A"), ["F"])
        self.assertEqual(self.add("M", "new", after="D"), ["M"])  # every new feature comes after every fix
        self.assertEqual([key for key, _ in self.queue()], ["F", "A", "E", "B", "C", "D", "M", "N"])
        with self.assertRaisesRegex(tasks.TaskError, "always come before"):
            self.add("X", after="N")

    def test_an_edit_raises_the_revision_only_when_the_scope_changes(self):
        self.write(task("A"), task("D", state="draft"))
        book = tasks.TaskFile(self.path)
        book.edit("A", {"note": "Soon"})
        self.assertEqual(book.tasks["A"]["rev"], "1")
        self.assertEqual(book.edit("A", {"title": "Other"}), ["A"])
        self.assertEqual(book.tasks["A"]["rev"], "2")
        self.assertEqual(book.edit("A", {"title": "Other"}), [])
        book.edit("D", {"title": "Other"})
        self.assertEqual(book.tasks["D"]["rev"], "1")


class Reading(FileCase):
    def refused(self, *expected):
        with self.assertRaises(tasks.TaskError) as caught:
            tasks.load(self.path)
        for text in expected:
            self.assertIn(text, str(caught.exception))

    def test_round_trip_keeps_commas_quotes_and_other_scripts(self):
        self.write(task("T1", title='Cart says "empty", wrongly', note="ملاحظة\nsecond line"))
        loaded = tasks.load(self.path)["T1"]
        self.assertEqual(loaded["title"], 'Cart says "empty", wrongly')
        self.assertEqual(loaded["note"], "ملاحظة\nsecond line")

    def test_older_list_without_until_and_note_still_loads(self):
        self.raw("T1,Title,fix,10,1,ready,shop/,Works,,normal,,,", header=",".join(tasks.REQUIRED_FIELDS))
        self.assertEqual(tasks.load(self.path)["T1"]["until"], "")

    def test_wrong_columns_are_explained(self):
        self.raw("T1,Title", header="id,title")
        self.refused("must name these columns")

    def test_each_mistake_names_its_row_and_the_remedy(self):
        self.raw("T1,Fine,fix,10,1,ready,shop/,Works,,normal,,,,,",
                 "T2,,bug,soon,0,later,../secrets,Works,,normal,,,,15/01/2027,")
        self.refused("Row 3 (T2): the title is empty", "Write fix, finish or new", "such as 10",
                     "raise it by one", "Write one of: ready", "inside the project", "2027-01-15")

    def test_duplicate_ids_are_refused_even_when_case_differs(self):
        self.raw("T1,One,fix,10,1,ready,a/,x,,normal,,,,,", "t1,Two,fix,20,1,ready,b/,x,,normal,,,,,")
        self.refused("Row 3: the id t1 is already used on row 2")

    def test_wrong_number_of_values_suggests_quoting(self):
        self.raw("T1,One, two,fix,10,1,ready,a/,x,,normal,,,,,")
        self.refused("Row 2", "double quotes")

    def test_text_that_is_not_utf8(self):
        self.path.write_bytes(HEADER.encode() + b"\nT1,caf\xe9,fix,10,1,ready,a,x,,n,,,,,\n")
        self.refused("CSV UTF-8")

    def test_blank_rows_from_a_spreadsheet_are_ignored(self):
        self.raw("T1,One,fix,10,1,ready,a/,x,,normal,,,,,", ",,,,,,,,,,,,,,", "")
        self.assertEqual(list(tasks.load(self.path)), ["T1"])

    def test_unknown_dependency_is_an_error_once_confirmed(self):
        self.raw("T1,One,fix,10,1,ready,a/,x,T9,normal,,,,,")
        self.refused("T1 depends on T9, which is not in the list")
        self.raw("T1,One,fix,10,1,draft,a/,x,T9,normal,,,,,")
        self.assertIn("T1", tasks.load(self.path))

    def test_cycles_are_errors(self):
        for rows in ([task("A", depends="A")], [task("A", depends="B"), task("B", depends="A")],
                     [task("A", depends="B"), task("B", depends="C"), task("C", depends="A")],
                     [task("A", state="draft", depends="B"), task("B", depends="A")]):
            with self.assertRaisesRegex(tasks.TaskError, "wait for each other"):
                tasks.validate(listing(*rows))

    def test_cycle_among_drafts_loads_so_it_can_be_corrected(self):
        rows = listing(task("A", state="draft", depends="B"), task("B", state="draft", depends="A"))
        tasks.validate(rows)

    def test_areas_may_not_leave_the_project(self):
        for area in ("/etc", "C:/Windows", "a/../../b", ".git/config", "./"):
            self.assertTrue(tasks.unsafe_area(area), area)
        for area in ("shop/", "cart.py", "web/**/*.ts", ".github/", "*"):
            self.assertFalse(tasks.unsafe_area(area), area)

    def test_signature_follows_scope_only(self):
        base = task("T1")
        same = dict(base, order="99", value="High", impact="x", effort="L", state="postponed",
                    until="2027-02-01", note="later")
        self.assertEqual(tasks.signature(base), tasks.signature(same))
        for field in ("title", "criteria", "areas", "depends", "rev", "kind", "risk"):
            self.assertNotEqual(tasks.signature(base), tasks.signature(dict(base, **{field: "other"})), field)


class Selecting(unittest.TestCase):
    def status(self, selection, key):
        return selection.status[key]["status"]

    def reason(self, selection, key):
        return selection.status[key]["reason"]

    def test_fix_and_finish_before_new_then_order_then_id(self):
        rows = (task("N1", kind="new", order="1"), task("F2", kind="finish", order="20"),
                task("B", order="30"), task("A", order="30"))
        self.assertEqual(list(pick(*rows).status), ["F2", "A", "B", "N1"])
        self.assertEqual(pick(*rows, parallel=4).start, ["F2", "A", "B", "N1"])
        self.assertEqual(pick(*rows).start, ["F2", "A"])

    def test_dependency_must_be_merged_or_done(self):
        rows = (task("A"), task("B", depends="A"))
        for stage in ("running", "verified", "published"):
            selection = pick(*rows, activity={"A": {"stage": stage}})
            self.assertEqual(self.status(selection, "B"), "waiting", stage)
            self.assertIn("A (", self.reason(selection, "B"))
        self.assertEqual(pick(*rows, activity={"A": {"stage": "merged"}}).start, ["B"])
        self.assertEqual(pick(task("A", state="done"), task("B", depends="A")).start, ["B"])

    def test_missing_details_say_exactly_what_is_missing(self):
        selection = pick(task("A", criteria=""), task("B", areas=""), task("C", criteria="", areas=""))
        self.assertIn("no acceptance criteria", self.reason(selection, "A"))
        self.assertNotIn("areas", self.reason(selection, "A"))
        self.assertIn("no areas", self.reason(selection, "B"))
        self.assertIn("no acceptance criteria and no areas", self.reason(selection, "C"))
        self.assertEqual(selection.start, [])

    def test_draft_decision_postponed_and_done_never_start(self):
        selection = pick(task("A", state="draft"), task("B", state="decision"),
                         task("C", state="postponed"), task("D", state="done"))
        self.assertEqual([self.status(selection, k) for k in "ABCD"], ["draft", "owner", "postponed", "done"])
        self.assertEqual(selection.start, [])

    def test_decision_without_files_blocks_nothing_else(self):
        # Earlier defect: a decision task with no file blocked every later task.
        rows = (task("A", order="1", state="decision", areas="", criteria=""), task("B"),
                task("C", kind="new"))
        self.assertEqual(pick(*rows).start, ["B", "C"])

    def test_fix_awaiting_review_does_not_block_features(self):
        # Earlier defect: a fix merely awaiting review blocked all features.
        rows = (task("A"), task("N", kind="new"))
        for wait in (False, True):
            selection = pick(*rows, activity={"A": {"stage": "verified"}}, features_wait_for_fixes=wait)
            self.assertEqual(selection.start, ["N"])

    def test_dispatch_continues_past_an_unresolved_task(self):
        # Earlier defect: the dispatcher stopped at the first unresolved task.
        rows = (task("A", order="1"), task("B", order="2", depends="A"), task("C", order="3"),
                task("D", order="4"))
        selection = pick(*rows, activity={"A": {"stage": "parked", "reason": "Which colour?"}})
        self.assertEqual(selection.start, ["C", "D"])
        self.assertIn("Which colour?", self.reason(selection, "A"))
        self.assertIn("A (needs you)", self.reason(selection, "B"))

    def test_work_outside_the_main_line_holds_its_areas(self):
        rows = (task("A", areas="shop/cart.py"), task("B", areas="shop/"), task("C"))
        for stage in ("running", "parked", "verified", "published"):
            selection = pick(*rows, activity={"A": {"stage": stage}})
            self.assertIn("same files as A", self.reason(selection, "B"), stage)
            self.assertEqual(selection.start, ["C"], stage)

    def test_parked_without_work_holds_nothing(self):
        rows = (task("A", areas="shop/"), task("B", areas="shop/"))
        selection = pick(*rows, activity={"A": {"stage": "parked", "work": False}})
        self.assertEqual(selection.start, ["B"])

    def test_tasks_that_meet_only_in_a_shared_area_run_together(self):
        rows = (task("A", areas="shop/ changelog.d/"), task("B", areas="web/ changelog.d/"))
        self.assertEqual(pick(*rows).start, ["A"])  # without the setting nothing changes
        self.assertEqual(pick(*rows, shared_areas=["changelog.d/"]).start, ["A", "B"])
        # Also against work that is already out.
        selection = pick(*rows, activity={"A": {"stage": "published"}}, shared_areas=["changelog.d"])
        self.assertEqual(selection.start, ["B"])

    def test_what_counts_as_meeting_only_in_a_shared_area(self):
        shared = ["changelog.d/", "packages/*/changes"]
        for first, second, clash in (
                ("changelog.d/", "changelog.d/", False), ("changelog.d", "Changelog.d/", False), ("docs/", "docs/", True),
                ("changelog.d/*.md", "changelog.d/", False), ("packages/a/changes/", "packages/a/changes/", False),
                ("packages/a/", "packages/a/", True), ("packages/a/", "packages/a/changes/", False),
                ("changelog.d/index.md", "changelog.d/", False),  # the other may only add
                ("changelog.d/index.md", "changelog.d/index.md", True),  # both name it, so both may change it
                ("changelog.d/next/", "changelog.d/next/", False), ("./", "changelog.d/", False),  # everything, which meets the shared folder only inside it
                ("change*", "changelog.d/", False),
                ("change*", "change*", True)):
            with self.subTest(first=first, second=second):
                self.assertEqual(tasks.areas_overlap([first], [second], shared), clash)
        self.assertTrue(tasks.areas_overlap(["changelog.d/", "shop/"], ["changelog.d/", "shop/cart.py"], shared))
        for wrong in ("changelog.d/", [""], ["../x"], [3]):
            with self.subTest(wrong=wrong), self.assertRaisesRegex(tasks.TaskError, "shared_areas"):
                pick(task("A"), shared_areas=wrong)

    def test_a_run_may_hold_more_than_the_task_names(self):
        rows = (task("A", areas="shop/"), task("B", areas="web/"))
        selection = pick(*rows, activity={"A": {"stage": "parked", "areas": ["shop/", "web/"]}})
        self.assertEqual(selection.start, [])

    def test_a_run_whose_row_was_removed_still_holds_its_areas(self):
        selection = pick(task("B", areas="shop/"), activity={"GONE": {"stage": "verified", "areas": ["shop/"]}})
        self.assertIn("GONE", self.reason(selection, "B"))

    def test_marking_done_releases_a_parked_task(self):
        rows = (task("A", state="done", areas="shop/"), task("B", areas="shop/"))
        self.assertEqual(pick(*rows, activity={"A": {"stage": "parked"}}).start, ["B"])

    def test_postponing_a_parked_task_releases_its_areas(self):
        rows = (task("A", state="postponed", areas="shop/"), task("B", areas="shop/"))
        selection = pick(*rows, activity={"A": {"stage": "parked"}})
        self.assertEqual(self.status(selection, "A"), "postponed")
        self.assertEqual(selection.start, ["B"])

    def test_parallel_tasks_never_share_areas(self):
        rows = (task("A", order="1", areas="shop/"), task("B", order="2", areas="shop/cart.py"),
                task("C", order="3", areas="web/"), task("D", order="4", areas="docs/"))
        selection = pick(*rows)
        self.assertEqual(selection.start, ["A", "C"])
        self.assertIn("A, which starts first", self.reason(selection, "B"))
        self.assertIn("free worker", self.reason(selection, "D"))
        self.assertEqual(pick(*rows, parallel=3).start, ["A", "C", "D"])
        self.assertEqual(pick(*rows, parallel=1).start, ["A"])

    def test_running_tasks_use_up_workers(self):
        rows = (task("A"), task("B"), task("C"))
        self.assertEqual(pick(*rows, activity={"A": {"stage": "running"}}).start, ["B"])
        self.assertEqual(pick(*rows, activity={"A": {"stage": "running"}, "B": {"stage": "running"}}).start, [])

    def test_area_overlap(self):
        overlapping = [("shop/", "shop/cart.py"), ("Shop", "shop/x"), ("shop\\cart.py", "shop/"),
                       ("./shop", "shop"), ("*.py", "docs/"), ("shop/*.py", "shop/"),
                       ("shop/*.py", "shop/sub/a.txt"), ("web/**", "web/a/*.ts"), ("*", "anything"),
                       ("app/[id]/", "app/[id]/page.js"), ("app/[id]/*.js", "app/[id]/")]
        apart = [("shop/", "shopping/"), ("shop/cart.py", "shop/cart.pyc"), ("shop/*.py", "web/"),
                 ("web/*.ts", "docs/*.md"),
                 # Brackets are part of a name, as in kaz.matches, not a choice of letters.
                 ("app/[id]/", "app/i/page.js"), ("app/[id]/", "app/[slug]/"), ("app/[id]/*.js", "app/i/")]
        for a, b in overlapping:
            self.assertTrue(tasks.areas_overlap([a], [b]), (a, b))
            self.assertTrue(tasks.areas_overlap([b], [a]), (b, a))
        for a, b in apart:
            self.assertFalse(tasks.areas_overlap([a], [b]), (a, b))
            self.assertFalse(tasks.areas_overlap([b], [a]), (b, a))
        self.assertFalse(tasks.areas_overlap([], ["shop/"]))

    def test_features_wait_setting(self):
        rows = (task("A", state="decision"), task("B"), task("N", kind="new"))
        self.assertEqual(pick(*rows).start, ["B", "N"])
        selection = pick(*rows, features_wait_for_fixes=True)
        self.assertEqual(selection.start, ["B"])
        self.assertIn("while A is stuck", self.reason(selection, "N"))
        for stuck in (task("A", state="postponed"), task("A", state="draft"), task("A", state="done")):
            self.assertEqual(pick(stuck, task("N", kind="new"), features_wait_for_fixes=True).start, ["N"])

    def test_features_wait_never_holds_what_a_fix_needs(self):
        rows = (task("A", depends="N"), task("N", kind="new"), task("M", kind="new"))
        selection = pick(*rows, features_wait_for_fixes=True)
        self.assertEqual(selection.start, ["N"])
        self.assertEqual(self.status(selection, "M"), "waiting")

    def test_postpone_date_brings_a_task_back(self):
        rows = [task("A", state="postponed", until="2027-01-14"),
                task("B", state="postponed", until="2027-01-15"),
                task("C", state="postponed", until="2027-01-16")]
        selection = pick(*rows)
        self.assertEqual(selection.resumed, ["A", "B"])
        self.assertEqual(selection.start, ["A", "B"])
        self.assertIn("2027-01-14", self.reason(selection, "A"))
        self.assertIn("until 2027-01-16", self.reason(selection, "C"))
        self.assertEqual(rows[0]["state"], "postponed")
        self.assertEqual(tasks.effective_state(rows[0], TODAY), "ready")

    def test_bad_settings_and_activity_are_refused(self):
        for bad in ({"parallel": 0}, {"parallel": "2"}, {"features_wait_for_fixes": "yes"}):
            with self.assertRaises(tasks.TaskError):
                pick(task("A"), **bad)
        with self.assertRaisesRegex(tasks.TaskError, "needs a stage"):
            pick(task("A"), activity={"A": {"stage": "sleeping"}})
        with self.assertRaisesRegex(tasks.TaskError, "must be a list"):
            pick(task("A"), activity={"A": {"stage": "parked", "areas": "shop/"}})

    def test_overview_reads_plainly(self):
        rows = listing(task("A", title="Fix the cart total"), task("B", state="decision"),
                       task("C", depends="B"), task("D", state="draft"), task("E", state="done"))
        text = tasks.overview(rows, {}, {}, TODAY)
        for expected in ("Tasks: 5 (2 ready, 1 decision, 1 done, 1 draft)", "Can start now (1):",
                         "A Fix the cart total", "Needs you (1):", "Waiting (1):", "B (needs you)",
                         "Not confirmed yet (1):"):
            self.assertIn(expected, text)

    def test_overview_shortens_long_sections(self):
        rows = listing(*(task(f"T{n}", state="draft") for n in range(30)))
        self.assertIn("and 10 more", tasks.overview(rows, today=TODAY))


class Editing(FileCase):
    def book(self, *rows):
        self.write(*rows)
        return tasks.TaskFile(self.path)

    def orders(self):
        return {key: row["order"] for key, row in tasks.load(self.path).items()}

    def test_postpone_and_resume(self):
        book = self.book(task("A"))
        self.assertEqual(book.postpone("A", "2027-02-01", today=TODAY), ["A"])
        self.assertEqual((book.tasks["A"]["state"], book.tasks["A"]["until"]), ("postponed", "2027-02-01"))
        self.assertEqual(book.resume("A"), ["A"])
        self.assertEqual((book.tasks["A"]["state"], book.tasks["A"]["until"]), ("ready", ""))

    def test_postpone_refusals(self):
        book = self.book(task("A"), task("D", state="draft"), task("E", state="done"),
                         task("F", state="decision"))
        for arguments in (("A", "2027-01-15"), ("A", "soon"), ("D",), ("E",), ("F", "2027-03-01"), ("Z",)):
            with self.assertRaises(tasks.TaskError):
                book.postpone(*arguments, today=TODAY)
        with self.assertRaisesRegex(tasks.TaskError, "not postponed"):
            book.resume("A")

    def test_skip_alone_leaves_dependents_waiting(self):
        book = self.book(task("A"), task("B", depends="A"))
        self.assertEqual(book.skip("A"), ["A"])
        self.assertEqual(book.tasks["B"]["state"], "ready")
        self.assertIn("A (postponed)", tasks.eligible(book.tasks, today=TODAY).status["B"]["reason"])

    def test_skip_cascade_takes_every_dependent(self):
        book = self.book(task("A"), task("B", depends="A"), task("C", depends="B"), task("D"),
                         task("E", depends="A", state="done"))
        self.assertEqual(book.skip("A", cascade=True), ["A", "B", "C"])
        self.assertEqual([book.tasks[k]["state"] for k in "ABCDE"],
                         ["postponed", "postponed", "postponed", "ready", "done"])

    def test_set_state_and_done(self):
        book = self.book(task("A", state="postponed", until="2027-02-01"), task("B", state="draft"))
        book.set_state("A", "decision")
        self.assertEqual(book.tasks["A"]["until"], "")
        book.mark_done("B")
        self.assertEqual(book.tasks["B"]["state"], "done")
        with self.assertRaisesRegex(tasks.TaskError, "not a state"):
            book.set_state("A", "paused")

    def test_move_uses_a_free_number(self):
        book = self.book(task("A", order="10"), task("B", order="20"), task("C", order="30"))
        self.assertEqual(book.move("C", "B"), ["C"])
        self.assertEqual(self.orders(), {"A": "10", "B": "20", "C": "15"})
        self.assertEqual(book.move("C", "A"), ["C"])
        self.assertEqual([t["id"] for t in tasks.ordered(book.tasks)], ["C", "A", "B"])

    def test_move_renumbers_only_what_it_must(self):
        book = self.book(task("A", order="1"), task("B", order="2"), task("C", order="3"),
                         task("D", order="9"), task("E", order="4"))
        self.assertEqual(sorted(book.move("D", "B")), ["B", "C", "D", "E"])
        self.assertEqual([t["id"] for t in tasks.ordered(book.tasks)], ["A", "D", "B", "C", "E"])
        self.assertEqual(self.orders()["A"], "1")

    def test_move_to_the_front_when_no_number_is_free(self):
        book = self.book(task("A", order="0"), task("B", order="0"), task("C", order="7"))
        book.move("C", "A")
        self.assertEqual([t["id"] for t in tasks.ordered(book.tasks)], ["C", "A", "B"])

    def test_move_that_changes_nothing_writes_nothing(self):
        book = self.book(task("A", order="10"), task("B", order="20"))
        self.assertEqual(book.move("A", "B"), [])
        self.assertEqual(self.backups(), [])

    def test_move_keeps_the_tiers(self):
        book = self.book(task("A"), task("N", kind="new"), task("D", state="done"))
        for arguments in (("N", "A"), ("A", "N"), ("A", "A"), ("A", "D")):
            with self.assertRaises(tasks.TaskError):
                book.move(*arguments)

    def test_only_the_edited_row_changes_and_rows_stay_in_place(self):
        lines = ['B,"Quoted, title",fix,20,1,ready,b/,"two\r\nlines",,normal,,,,,"keep ""this"""',
                 "A,Plain ,fix, 10 ,1,ready,a/,x,,normal,,,,,",
                 "C,Last,new,30,1,ready,c/,x,,normal,,,,,"]
        data = ("\ufeff" + "\r\n".join([HEADER, lines[0], "", lines[1], lines[2]])).encode()
        self.path.write_bytes(data)
        tasks.TaskFile(self.path).postpone("A", today=TODAY)
        expected = data.replace(b"A,Plain ,fix, 10 ,1,ready", b"A,Plain ,fix, 10 ,1,postponed")
        self.assertEqual(self.path.read_bytes(), expected)

    def test_older_list_gains_columns_only_when_needed(self):
        old = ",".join(tasks.REQUIRED_FIELDS)
        self.raw("A,One,fix,10,1,ready,a/,x,,normal,,,", "B,Two,fix,20,1,ready,b/,x,,normal,,,", header=old)
        book = tasks.TaskFile(self.path)
        book.mark_done("B")
        self.assertEqual(self.path.read_text().splitlines()[0], old)
        book.postpone("A", "2027-02-01", today=TODAY)
        self.assertEqual(self.path.read_text().splitlines()[0], HEADER)
        self.assertEqual(tasks.load(self.path)["A"]["until"], "2027-02-01")
        self.assertEqual(tasks.load(self.path)["B"]["state"], "done")

    def test_backup_holds_the_previous_list_and_is_bounded(self):
        book = self.book(task("A"))
        first = self.path.read_bytes()
        book.mark_done("A")
        self.assertEqual([p.read_bytes() for p in self.backups()], [first])
        unrelated = self.folder / "tasks.csv.old.bak"
        unrelated.write_text("mine")
        for number in range(14):
            book.set_state("A", "ready" if number % 2 == 0 else "done")
        ours = [p for p in self.backups() if p != unrelated]
        self.assertEqual(len(ours), tasks.BACKUPS_KEPT)
        self.assertTrue(unrelated.exists())

    def test_change_made_elsewhere_is_not_overwritten(self):
        book = self.book(task("A"))
        edited = self.path.read_bytes().replace(b"Task A", b"Edited by hand")
        self.path.write_bytes(edited)
        with self.assertRaisesRegex(tasks.TaskError, "changed after it was read"):
            book.mark_done("A")
        self.assertEqual(self.path.read_bytes(), edited)
        self.assertEqual(self.backups(), [])

    def test_an_invalid_result_is_never_written(self):
        book = self.book(task("A", state="draft", depends="Z"))
        before = self.path.read_bytes()
        with self.assertRaisesRegex(tasks.TaskError, "not in the list"):
            book.set_state("A", "ready")
        with self.assertRaisesRegex(tasks.TaskError, "not the id"):
            book.rewrite({"A": {"id": "B"}})
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.backups(), [])

    def test_two_saves_cannot_collide_and_a_leftover_lock_file_does_not_block(self):
        book = self.book(task("A"))
        lock = self.folder / "tasks.csv.lock"
        before = self.path.read_bytes()
        with tasks._lock(self.path):
            with self.assertRaisesRegex(tasks.TaskError, "being saved"):
                book.mark_done("A")
        self.assertEqual(self.path.read_bytes(), before)
        lock.write_bytes(b"")  # left by a helper that crashed: nobody holds it
        old = time.time() - 120
        os.utime(lock, (old, old))
        book.mark_done("A")
        self.assertEqual(tasks.load(self.path)["A"]["state"], "done")
        self.assertEqual(list(self.folder.glob("*.tmp")), [])

    def test_a_slow_save_keeps_its_lock_however_old_it_is(self):
        first = self.book(task("A"), task("B"))
        second = tasks.TaskFile(self.path)
        lock = self.folder / "tasks.csv.lock"
        backup, refused = tasks._backup, []

        def stalled(path, data):
            """The first saver stands still inside the save while the second one tries."""
            old = time.time() - 120
            os.utime(lock, (old, old))
            with self.assertRaisesRegex(tasks.TaskError, "being saved"):
                second.edit("B", {"note": "from the second"})
            refused.append(self.path.read_bytes())
            backup(path, data)

        tasks._backup = stalled
        try:
            first.edit("A", {"note": "from the first"})
        finally:
            tasks._backup = backup
        self.assertEqual(refused, [second._data])  # nothing was written while the first one held the lock
        saved = tasks.load(self.path)
        self.assertEqual((saved["A"]["note"], saved["B"]["note"]), ("from the first", ""))
        self.assertEqual(len(self.backups()), 1)
        with self.assertRaisesRegex(tasks.TaskError, "changed after it was read"):  # and afterwards it is told to read again
            second.edit("B", {"note": "from the second"})

    def test_cells_that_look_like_formulas_are_made_plain_text(self):
        self.write(task("A", title="=HYPERLINK(1)", note="@cmd", value="+1", impact="-2"))
        loaded = tasks.load(self.path)["A"]
        self.assertEqual([loaded[k] for k in ("title", "note", "value", "impact")],
                         ["'=HYPERLINK(1)", "'@cmd", "'+1", "'-2"])

    def test_write_new_never_overwrites(self):
        self.write(task("A"))
        with self.assertRaisesRegex(tasks.TaskError, "already exists"):
            self.write(task("B"))
        self.assertEqual(list(tasks.load(self.path)), ["A"])


class CommandLine(FileCase):
    def run_tool(self, *arguments):
        return subprocess.run([sys.executable, "-I", "-B", str(HERE / "tasks.py"), *arguments],
                              capture_output=True, encoding="utf-8", cwd=self.folder)

    def test_commands(self):
        self.write(task("A", order="10", title="Arabic ترتيب"), task("B", order="20"))
        activity = self.folder / "activity.json"
        activity.write_text(json.dumps({"A": {"stage": "running"}}))
        picked = json.loads(self.run_tool("next", "tasks.csv", "--activity", "activity.json").stdout)
        self.assertEqual(picked["start"], ["B"])
        self.assertIn("ترتيب", self.run_tool("overview", "tasks.csv").stdout)
        self.assertIn("Changed: B", self.run_tool("move", "tasks.csv", "B", "--before", "A").stdout)
        self.assertIn("Changed: A", self.run_tool("postpone", "tasks.csv", "A").stdout)
        self.assertIn("Changed: A", self.run_tool("resume", "tasks.csv", "A").stdout)
        self.assertIn("Changed: A", self.run_tool("skip", "tasks.csv", "A", "--cascade").stdout)
        self.assertIn("Changed: A", self.run_tool("state", "tasks.csv", "A", "ready").stdout)
        self.assertIn("Changed: A", self.run_tool("done", "tasks.csv", "A").stdout)
        self.assertIn("OK: 2 tasks", self.run_tool("check", "tasks.csv").stdout)

    def test_errors_are_one_plain_message(self):
        done = self.run_tool("check", "missing.csv")
        self.assertEqual(done.returncode, 2)
        self.assertIn("There is no file at missing.csv.", done.stderr)  # named by hand: no advice about making a list
        self.assertNotIn("Traceback", done.stderr)

    def test_example_list_is_valid(self):
        self.assertIn("OK: 4 tasks", self.run_tool("check", str(HERE / "tasks.example.csv")).stdout)


if __name__ == "__main__":
    unittest.main()
