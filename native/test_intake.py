"""Offline tests for intake.py, on invented lists for a fictional shop project."""
import datetime as dt
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import intake  # noqa: E402
import tasks  # noqa: E402

TABLES = """# Pocket Cart work list

Notes for people. - not a task

## Open

| ID | Queue | Task | Value | Impact for shoppers | Effort | State / next step | Source |
|---|---|---|---|---|---|---|---|
| PC-01 | Fix 70 | **Cart total** ignores a [coupon](docs/coupon.md) | High | Wrong charge | S | Reproduce with `10OFF` \\| `FREE` | ticket |
| PC-02 | Finish 5 | Order history page | Medium | Past orders visible | M | Anna · Done 3 May. Merged | ticket |
| PC-03 | New 120 | Saved carts | Medium | Fewer lost sales | XS | Start after PC-01 | idea |

```
| ID | Task |
|---|---|
| PC-999 | Inside a code block |
```

## Later

| ID | Queue | Task | Effort | State / next step |
|---|---|---|---|---|
| PC-04 | Finish 30 | Verify the backup restore | S | Run it once |
| PC-05 | Finish 40 | Choose the default currency | XS | Owner decision needed |
| PC-06 | Fix 50 | Deploy the new checkout | S | Ready when asked |
| PC-07 | Fix 60 | ترجمة صفحة السلة | S | |
| PC-08 | Fix 70 | Broken | row | with | too many | cells |
| PC-09 | Fix 80 |  | S | no name |

## Done last month

| Work | Change | Date |
|---|---|---|
| Faster search | #12 | 1 May |
| Dark mode | #13 | 2 May |

- A remark kept next to the tables
"""

BULLETS = """# Things to do

## Shop
- [ ] Fix: cart total ignores coupons
  seen on the mobile page
  - also on tablets
- [x] Add a size guide
1. T7: Finish the wishlist
* New payment method, refunds and receipts, and gift cards

## Done
- Old banner removed
"""


class Case(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.draft = self.folder / "draft.csv"

    def source(self, text, name="list.md"):
        path = self.folder / name
        path.write_bytes(text.encode("utf-8"))
        return path

    def convert(self, text, name="list.md"):
        path = self.source(text, name)
        before = path.read_bytes()
        report = intake.convert(path, self.draft)
        self.assertEqual(path.read_bytes(), before, "the source list must not change")
        return report, tasks.load(self.draft)

    def codes(self, report, key):
        for group, entries in report["groups"].items():
            for entry in entries:
                if entry["id"] == key:
                    return group, {problem["code"] for problem in entry["problems"]}
        self.fail(f"{key} is not in the report")


class Tables(Case):
    def test_rows_from_several_tables(self):
        report, found = self.convert(TABLES)
        self.assertEqual(list(found), ["PC-01", "PC-02", "PC-03", "PC-04", "PC-05", "PC-06", "PC-07"])
        self.assertEqual({row["state"] for row in found.values()}, {"draft"})
        self.assertEqual((report["format"], report["tables"]), ("tables", 2))

    def test_queue_cells_give_kind_and_order(self):
        _, found = self.convert(TABLES)
        self.assertEqual([(found[k]["kind"], found[k]["order"]) for k in ("PC-01", "PC-02", "PC-03")],
                         [("fix", "70"), ("finish", "5"), ("new", "120")])

    def test_columns_and_markup(self):
        _, found = self.convert(TABLES)
        first = found["PC-01"]
        self.assertEqual(first["title"], "Cart total ignores a coupon")
        self.assertEqual((first["value"], first["impact"], first["effort"]), ("High", "Wrong charge", "S"))
        self.assertIn("Section: Open", first["note"])
        self.assertIn("Status: Reproduce with 10OFF / FREE", first["note"])
        self.assertIn("Source: ticket", first["note"])
        self.assertEqual(found["PC-07"]["title"], "ترجمة صفحة السلة")

    def test_what_was_not_imported_is_reported(self):
        report, _ = self.convert(TABLES)
        skipped = {(entry["rows"], entry["reason"].split()[0]) for entry in report["skipped"]}
        self.assertEqual(skipped, {(1, "has"), (1, "the"), (2, "finished"), (1, "list")})

    def test_report_groups(self):
        report, _ = self.convert(TABLES)
        self.assertEqual(self.codes(report, "PC-01"), ("needs_input", {"no_criteria", "no_areas"}))
        self.assertEqual(self.codes(report, "PC-02"), ("not_for_pipeline", {"done"}))
        self.assertEqual(self.codes(report, "PC-03"),
                         ("needs_input", {"no_criteria", "no_areas", "possible_dependency"}))
        for key, code, group in (("PC-04", "verification", "not_for_pipeline"),
                                 ("PC-05", "owner_decision", "needs_input"),
                                 ("PC-06", "deployment", "not_for_pipeline")):
            found_group, codes = self.codes(report, key)
            self.assertEqual(found_group, group, key)
            self.assertIn(code, codes, key)

    def test_guesses_are_labelled_in_the_text(self):
        report, _ = self.convert(TABLES)
        text = intake.report_text(report)
        for expected in ("Ready after you confirm (0):", "Needs your input", "Not for the pipeline",
                         "(guess) looks like checking", "no acceptance criteria", "Not imported:"):
            self.assertIn(expected, text)

    def test_table_without_outer_pipes_and_with_extra_columns(self):
        report, found = self.convert(
            "Task | Priority | Depends on | Acceptance criteria | Files | Type | Owner\n"
            "--- | --- | --- | --- | --- | --- | ---\n"
            "Coupon field | P2 | none | A valid code lowers the total | shop/ web/cart.ts | feature | Sam\n"
            "Coupon errors | High | T001 | A bad code shows why | the checkout page | bug | Sam\n")
        self.assertEqual(found["T001"]["order"], "2")
        self.assertEqual(found["T001"]["areas"], "shop/ web/cart.ts")
        self.assertEqual(found["T001"]["kind"], "new")
        self.assertEqual((found["T002"]["depends"], found["T002"]["kind"]), ("T001", "fix"))
        self.assertEqual(found["T002"]["areas"], "")
        self.assertIn("Areas as written: the checkout page", found["T002"]["note"])
        self.assertIn("Owner: Sam", found["T002"]["note"])
        self.assertEqual(self.codes(report, "T001"), ("ready_after_confirm", set()))
        self.assertIn("order_guessed", self.codes(report, "T002")[1])

    def test_dependency_missing_from_the_list(self):
        report, found = self.convert("| ID | Task | Depends |\n|---|---|---|\n"
                                     "| A1 | Coupons | A9 |\n| A2 | Refunds | the bank contract |\n")
        self.assertEqual(found["A1"]["depends"], "A9")
        self.assertIn("missing_dependency", self.codes(report, "A1")[1])
        self.assertIn("missing_dependency", self.codes(report, "A2")[1])
        self.assertIn("the bank contract", intake.report_text(report))

    def test_dependency_cycle_is_reported_not_hidden(self):
        report, _ = self.convert("| ID | Task | Depends |\n|---|---|---|\n| A1 | One | A2 |\n| A2 | Two | A1 |\n")
        self.assertIn("cycle", self.codes(report, "A1")[1])

    def test_large_or_bundled_work(self):
        report, _ = self.convert("| ID | Task | Effort |\n|---|---|---|\n| A1 | Rebuild checkout | XL |\n"
                                 "| A2 | Tidy search | 3 days |\n| A3 | Coupons, refunds, gifts and tax | S |\n"
                                 "| A4 | Coupon field | XS |\n")
        for key in ("A1", "A2", "A3"):
            self.assertIn("too_large", self.codes(report, key)[1], key)
        self.assertNotIn("too_large", self.codes(report, "A4")[1])

    def test_unusable_and_repeated_ids(self):
        report, found = self.convert("| ID | Task | Depends |\n|---|---|---|\n| 7 | One | |\n"
                                     "| A1 | Two | 7 |\n| A1 | Three | |\n| the last | Four | |\n")
        self.assertEqual(list(found), ["T7", "A1", "T001", "T002"])
        self.assertEqual(found["A1"]["depends"], "T7")
        self.assertIn("id_generated", self.codes(report, "T001")[1])


class OtherShapes(Case):
    def test_blank_lines_and_empty_ids(self):
        report, found = self.convert("- First thing\n\n  more about it\n\n- Second thing\n")
        self.assertIn("Detail: more about it", found["T001"]["note"])
        report = intake.read_source(self.folder / "list.md")
        self.assertEqual((report["format"], len(report["items"])), ("list", 2))
        self.draft.unlink()
        _, found = self.convert("| ID | Task | Depends |\n|---|---|---|\n| | One | |\n| A2 | Two | (A1). |\n")
        self.assertEqual(found["A2"]["depends"], "A1")

    def test_bullet_numbered_and_checkbox_list(self):
        report, found = self.convert(BULLETS)
        self.assertEqual((report["format"], len(found)), ("list", 5))
        self.assertEqual(found["T001"]["title"], "cart total ignores coupons")
        self.assertEqual(found["T001"]["kind"], "fix")
        self.assertIn("Detail: seen on the mobile page", found["T001"]["note"])
        self.assertIn("Detail: also on tablets", found["T001"]["note"])
        self.assertEqual(found["T7"]["title"], "Finish the wishlist")
        self.assertEqual(found["T7"]["kind"], "finish")
        self.assertEqual(self.codes(report, "T002"), ("not_for_pipeline", {"done", "kind_guessed"}))
        self.assertIn("done", self.codes(report, "T004")[1])  # listed under "Done"
        self.assertIn("too_large", self.codes(report, "T003")[1])

    def test_csv_with_its_own_headings(self):
        report, found = self.convert(
            'Ticket,Summary,Status,Size,Category,Reporter\n'
            'SH-1,"Coupons, ignored at checkout",open,S,bug,Ali\n'
            'SH-2,Gift wrap,closed,S,feature,Mona\n', "export.csv")
        self.assertEqual(report["format"], "csv")
        self.assertEqual(found["SH-1"]["title"], "Coupons, ignored at checkout")
        self.assertEqual(found["SH-1"]["kind"], "fix")
        self.assertIn("Reporter: Ali", found["SH-1"]["note"])
        self.assertEqual(self.codes(report, "SH-2")[0], "not_for_pipeline")

    def test_csv_with_unfamiliar_headings_and_semicolons(self):
        report, found = self.convert("Ref;Who;What we want\n1;Ali;Show delivery cost before checkout\n",
                                     "export.csv")
        self.assertEqual(found["T1"]["title"], "Show delivery cost before checkout")
        self.assertIn("title_guessed", self.codes(report, "T1")[1])

    def test_formulas_are_stored_as_text(self):
        _, found = self.convert('task,value\n"=cmd|calc",+5\n@SUM(A1),-1\n', "x.csv")
        self.assertEqual([row["title"] for row in found.values()], ["'=cmd|calc", "'@SUM(A1)"])
        self.assertEqual(found["T001"]["value"], "'+5")

    def test_long_text_is_kept_within_limits(self):
        _, found = self.convert(f"| Task | State |\n|---|---|\n| {'very ' * 100}long | {'x' * 5000} |\n")
        row = found["T001"]
        self.assertLessEqual(len(row["title"]), intake.MAX_TITLE)
        self.assertLessEqual(len(row["note"]), intake.MAX_NOTE)


class Safety(Case):
    def test_same_source_gives_the_same_draft(self):
        self.convert(TABLES)
        second = self.folder / "second.csv"
        intake.convert(self.folder / "list.md", second)
        self.assertEqual(self.draft.read_bytes(), second.read_bytes())

    def test_never_writes_over_anything(self):
        source = self.source("- one task\n")
        self.draft.write_text("mine")
        with self.assertRaisesRegex(tasks.TaskError, "already exists"):
            intake.convert(source, self.draft)
        self.assertEqual(self.draft.read_text(), "mine")
        with self.assertRaisesRegex(tasks.TaskError, "different name"):
            intake.convert(source, source)

    def test_refuses_what_it_cannot_read(self):
        for text, expected in (("just a paragraph\n", "No tasks were found"),
                               ("- x\n" * (intake.MAX_SOURCE_BYTES // 4 + 1), "larger than 2 MB"),
                               ("- x\n" * (tasks.MAX_TASKS + 1), "More than")):
            with self.assertRaisesRegex(tasks.TaskError, expected):
                intake.convert(self.source(text), self.draft)
        self.assertFalse(self.draft.exists())


class Corrections(Case):
    ROWS = ("| ID | Queue | Task | Depends | Effort |\n|---|---|---|---|---|\n"
            "| PC-01 | Fix 10 | Cart total | | S |\n| PC-19 | Finish 20 | Whole checkout | PC-01 | L |\n"
            "| PC-20 | New 30 | Receipts | PC-19 | S |\n| PC-21 | New 40 | Old idea | | S |\n")
    DONE = {"criteria": "Totals include the coupon.", "areas": ["shop/"], "state": "ready"}

    def setUp(self):
        super().setUp()
        self.convert(self.ROWS)

    def apply(self, corrections, **options):
        return intake.apply_corrections(self.draft, corrections, **options)

    def test_confirmed_task_can_start(self):
        report = self.apply({"PC-01": self.DONE})
        self.assertEqual(self.codes(report, "PC-01"), ("confirmed", set()))
        picked = tasks.eligible(tasks.load(self.draft), today=dt.date(2027, 1, 1))
        self.assertEqual(picked.start, ["PC-01"])
        self.assertEqual(len(list(self.folder.glob("draft.csv.*.bak"))), 1)

    def test_split_and_drop(self):
        report = self.apply({"PC-19": {"split": [{"title": "Address step", "areas": "web/"},
                                                {"title": "Payment step", "criteria": "Pays."}]},
                             "PC-21": {"drop": True}})
        found = tasks.load(self.draft)
        self.assertEqual(list(found), ["PC-01", "PC-19a", "PC-19b", "PC-20"])
        self.assertEqual(found["PC-19a"]["depends"], "PC-01")
        self.assertEqual(found["PC-19b"]["depends"], "PC-19a")
        self.assertEqual(found["PC-20"]["depends"], "PC-19b")
        self.assertEqual((found["PC-19a"]["kind"], found["PC-19a"]["order"], found["PC-19a"]["state"]),
                         ("finish", "20", "draft"))
        self.assertEqual((found["PC-19a"]["areas"], found["PC-19b"]["areas"]), ("web/", ""))
        self.assertEqual(found["PC-19a"]["effort"], "")
        self.assertNotIn("too_large", self.codes(report, "PC-19a")[1])
        self.assertEqual([t["id"] for t in tasks.ordered(found)], ["PC-01", "PC-19a", "PC-19b", "PC-20"])

    def test_refusals_change_nothing(self):
        before = self.draft.read_bytes()
        for bad, expected in (
                ({"PC-999": {"drop": True}}, "no task PC-999"),
                ({"PC-19": {"drop": True}}, "PC-20 depends on PC-19"),
                ({"PC-19": {"split": [{"title": "Only one"}]}}, "2 to 26"),
                ({"PC-19": {"split": [{"title": "A"}, {}]}}, "needs a title"),
                ({"PC-19": {"split": [{"title": "A"}, {"title": "B"}], "state": "ready"}}, "inside the parts"),
                ({"PC-20": {"colour": "red"}}, "cannot set colour"),
                ({"PC-20": {"id": "PC-30"}}, "cannot set id"),
                ({"PC-20": {"state": "ready"}}, "needs acceptance criteria"),
                ({"PC-20": {"kind": "chore"}}, "Write fix, finish or new"),
                ({"PC-20": {**self.DONE, "depends": "PC-20"}}, "wait for each other")):
            with self.assertRaisesRegex(tasks.TaskError, expected):
                self.apply({"PC-01": self.DONE, **bad})  # the good correction must not slip through
            self.assertEqual(self.draft.read_bytes(), before, expected)

    def test_dropping_is_allowed_when_dependents_are_repointed(self):
        self.apply({"PC-19": {"drop": True}, "PC-20": {"depends": ""}})
        self.assertEqual(tasks.load(self.draft)["PC-20"]["depends"], "")

    def test_out_path_leaves_the_draft_alone(self):
        before = self.draft.read_bytes()
        target = self.folder / "tasks.csv"
        report = self.apply({"PC-01": self.DONE}, out_path=target)
        self.assertEqual(self.draft.read_bytes(), before)
        self.assertEqual(tasks.load(target)["PC-01"]["state"], "ready")
        self.assertEqual(self.codes(report, "PC-01")[0], "confirmed")
        with self.assertRaisesRegex(tasks.TaskError, "already exists"):
            self.apply({"PC-01": self.DONE}, out_path=target)


class Merging(Case):
    ROWS = ("| ID | Task | Criteria | Files |\n|---|---|---|---|\n"
            "| PC-01 | Cart total | Coupons count | shop/ |\n| PC-02 | Receipts | | |\n")

    def setUp(self):
        super().setUp()
        self.list = self.folder / "tasks.csv"
        intake.merge_into(self.list, self.source(self.ROWS))

    def merge(self, text, name="more.md"):
        source = self.source(text, name)
        before = source.read_bytes()
        report = intake.merge_into(self.list, source)
        self.assertEqual(source.read_bytes(), before, "the source list must not change")
        return report

    def ids(self, rows):
        return [row["id"] for row in rows]

    def backups(self):
        return list(self.folder.glob("tasks.csv.*.bak"))

    def test_the_first_import_adds_everything(self):
        self.assertEqual(list(tasks.load(self.list)), ["PC-01", "PC-02"])
        self.assertEqual(self.backups(), [])

    def test_new_rows_are_appended_and_old_ones_stay_as_they_are(self):
        intake.apply_corrections(self.list, {"PC-01": {"state": "ready", "criteria": "The owner's own words"}})
        before = self.list.read_bytes()
        report = self.merge("| ID | Task | Criteria | Depends |\n|---|---|---|---|\n| pc-01 | Cart total, again | Other | |\n"
                            "| PC-02 | Receipts | | |\n| PC-07 | Refunds | | PC-01 |\n| | Gift wrap | | PC-07 |\n")
        self.assertEqual(self.ids(report["added"]), ["PC-07", "PC-03"])  # without an id: the next free one in the list's pattern
        self.assertEqual([(row["id"], row["differs"]) for row in report["already"]],
                         [("PC-01", ["title", "criteria"]), ("PC-02", [])])
        self.assertTrue(self.list.read_bytes().startswith(before))  # every old row keeps its exact text
        found = tasks.load(self.list)
        self.assertEqual((found["PC-01"]["title"], found["PC-01"]["state"]), ("Cart total", "ready"))
        self.assertEqual([(found[k]["state"], found[k]["depends"]) for k in ("PC-07", "PC-03")],
                         [("draft", "PC-01"), ("draft", "PC-07")])
        self.assertGreater(int(found["PC-07"]["order"]), int(found["PC-02"]["order"]))
        self.assertEqual(len(self.backups()), 2)  # before the correction and before the merge
        self.assertEqual(report["need_details"], ["PC-07", "PC-03"])

    def test_importing_the_same_list_again_adds_nothing(self):
        bullets = "- Fix: coupons are ignored\n- A size guide\n- A size guide\n- =cmd\n"
        first = self.merge(bullets)
        self.assertEqual(self.ids(first["added"]), ["PC-03", "PC-04", "PC-05", "PC-06"])
        before = self.list.read_bytes()
        again = self.merge(bullets)
        self.assertEqual((again["added"], self.ids(again["already"])), ([], ["PC-03", "PC-04", "PC-05", "PC-06"]))
        self.assertEqual([row["differs"] for row in again["already"]], [[], [], [], []])
        self.assertEqual(self.list.read_bytes(), before)
        # A row written in front of the others must not take over the id that another one got.
        report = self.merge("- New search\n" + bullets)
        self.assertEqual([(row["id"], row["title"]) for row in report["added"]], [("PC-07", "New search")])

    def test_ids_that_were_used_before_are_not_given_out_again(self):
        report = intake.merge_into(self.list, self.source("- Something\n", "more.md"), taken={"PC-03"})
        self.assertEqual(self.ids(report["added"]), ["PC-04"])

    def test_finished_rows_are_named(self):
        report = self.merge("## Done\n- Old banner removed\n## Open\n- New banner\n")
        self.assertEqual((len(report["added"]), report["finished_in_source"]), (2, ["PC-03"]))
        self.assertEqual(report["need_details"], ["PC-04"])

    def test_refusals_change_nothing(self):
        before = self.list.read_bytes()
        for source, expected in ((self.folder / "missing.md", "cannot be read"), (self.list, "already in use"),
                                 (self.source("just a paragraph\n", "more.md"), "No tasks were found")):
            with self.assertRaisesRegex(tasks.TaskError, expected):
                intake.merge_into(self.list, source)
            self.assertEqual(self.list.read_bytes(), before)


class CommandLine(Case):
    def run_tool(self, *arguments):
        return subprocess.run([sys.executable, "-I", "-B", str(HERE / "intake.py"), *arguments],
                              capture_output=True, encoding="utf-8", cwd=self.folder)

    def test_convert_apply_report(self):
        self.source(TABLES)
        done = self.run_tool("convert", "list.md", "draft.csv")
        self.assertIn("Needs your input", done.stdout, done.stderr)
        (self.folder / "answers.json").write_text(json.dumps(
            {"PC-01": {"criteria": "Coupon is applied.", "areas": "shop/", "state": "ready"}}))
        applied = self.run_tool("apply", "draft.csv", "answers.json", "--json")
        self.assertEqual([t["id"] for t in json.loads(applied.stdout)["groups"]["confirmed"]], ["PC-01"])
        self.assertIn("Already confirmed (1):", self.run_tool("report", "draft.csv").stdout)

    def test_errors_are_one_plain_message(self):
        done = self.run_tool("convert", "missing.md", "draft.csv")
        self.assertEqual(done.returncode, 2)
        self.assertNotIn("Traceback", done.stderr)


if __name__ == "__main__":
    unittest.main()
