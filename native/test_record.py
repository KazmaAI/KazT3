"""Offline tests for the record: one transaction per step, append-only, safe for several processes."""
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import record

STATE = {"run": "aaaa1111", "task": {"id": "T001", "rev": "1"}, "stage": "build"}
WRITER = """
import sys
sys.path.insert(0, sys.argv[1])
import record
name, count = sys.argv[3], int(sys.argv[4])
for number in range(count):
    with record.Record(sys.argv[2]) as book:
        state = {"run": name, "task": {"id": name, "rev": "1"}, "stage": "build", "number": number}
        book.write([record.event("sent", "helper", f"{name} {number}", task=name, run=name)], state)
"""


class RecordTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="kaz-record-")
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "home" / "record.db"  # the folder does not exist yet

    def test_events_come_back_in_order_with_their_full_data(self):
        brief = "Line one\nخط ثانٍ — ✓" * 2000
        with record.Record(self.path) as book:
            book.write([record.event("start", "helper", "Started", task="T001", rev="1", run="aaaa1111"),
                        record.event("sent", "helper", "To BUILD", task="T001", run="aaaa1111", data={"brief": brief})], STATE)
            book.write([record.event("note", "owner", "Unrelated")])
        with record.Record(self.path) as book:
            events = book.events(task="T001")
            self.assertEqual([e["kind"] for e in events], ["start", "sent"])
            self.assertEqual(events[1]["data"]["brief"], brief)
            self.assertEqual([e["kind"] for e in book.events(kinds=("note", "start"))], ["start", "note"])
            self.assertEqual(book.run("aaaa1111"), STATE)
            self.assertIsNone(book.run("missing"))

    def test_state_is_replaced_and_runs_keep_their_order(self):
        with record.Record(self.path) as book:
            book.write([], STATE)
            book.write([], STATE | {"run": "bbbb2222"})
            book.write([], STATE | {"stage": "verified"})
            self.assertEqual([(r["run"], r["stage"]) for r in book.runs("T001")],
                             [("aaaa1111", "verified"), ("bbbb2222", "build")])
            self.assertEqual(book.runs("T002"), [])

    def test_batches_and_failed_checks(self):
        batch = {"batch": "b1", "stage": "proposed"}
        flake = {"name": "tests", "batch": "b1", "head": "c1", "outcome": "pending"}
        with record.Record(self.path) as book:
            book.write([record.event("batch", "helper", "Combined")], batch=batch)
            book.write([], batch={"batch": "b2", "stage": "closed"}, flakes=[flake])
            book.write([], batch=batch | {"stage": "published"}, flakes=[flake | {"outcome": "flaky"}])
            self.assertEqual([b["batch"] for b in book.batches()], ["b1", "b2"])
            self.assertEqual([b["batch"] for b in book.batches("published", "merged")], ["b1"])
            self.assertEqual(book.batch("b1")["stage"], "published")
            self.assertIsNone(book.batch("missing"))
            self.assertEqual([(f["name"], f["outcome"]) for f in book.flakes(batch="b1")], [("tests", "flaky")])
            self.assertEqual(book.flakes(batch="b2"), [])
            self.assertEqual(book.flakes(since=record.day_start("2999-01-01")), [])

    def test_a_record_of_the_first_version_is_extended(self):
        with record.Record(self.path) as book:
            book.write([record.event("start", "helper", "Started")], STATE)
            book.db.executescript("DROP TABLE batches; DROP TABLE flakes; PRAGMA user_version=1;")
        with record.Record(self.path) as book:
            self.assertEqual((book.batches(), book.flakes(), book.run("aaaa1111"), len(book.events())), ([], [], STATE, 1))

    def test_newest_events(self):
        with record.Record(self.path) as book:
            for number in range(5):
                book.write([record.event("note", "owner", str(number))])
            self.assertEqual([e["summary"] for e in book.events(newest=2)], ["3", "4"])

    def test_a_failed_write_leaves_nothing_behind(self):
        with record.Record(self.path) as book:
            with self.assertRaises(KeyError):
                book.write([record.event("start", "helper", "Started")], {"run": "x"})
            with self.assertRaises(sqlite3.IntegrityError):
                book.write([record.event("start", "helper", "Started"), record.event("start", "helper", None)], STATE)
            self.assertEqual(book.events(), [])
            self.assertEqual(book.runs(), [])

    def test_events_cannot_be_changed_or_deleted(self):
        with record.Record(self.path) as book:
            book.write([record.event("start", "helper", "Started")])
            for statement in ("UPDATE events SET summary = 'other'", "DELETE FROM events"):
                with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
                    book.db.execute(statement)

    def test_unknown_kind_is_refused(self):
        with self.assertRaises(ValueError):
            record.event("guess", "helper", "text")

    def test_since_uses_the_start_of_the_local_day(self):
        with record.Record(self.path) as book:
            book.write([record.event("start", "helper", "Started")])
            today = record.local_time(record.now())[:10]
            self.assertEqual(len(book.events(since=record.day_start(today))), 1)
            self.assertEqual(book.events(since=record.day_start("2999-01-01")), [])
        with self.assertRaises(ValueError):
            record.day_start("yesterday")

    def test_a_record_from_a_newer_version_is_not_touched(self):
        with record.Record(self.path) as book:
            book.db.execute(f"PRAGMA user_version={record.SCHEMA_VERSION + 1}")
        with self.assertRaisesRegex(sqlite3.DatabaseError, "newer version"):
            record.Record(self.path)

    def test_several_processes_write_at_once(self):
        # They also race to create the file.
        writers = [subprocess.Popen([sys.executable, "-I", "-B", "-c", WRITER, str(HERE), str(self.path), name, "25"],
                                    stderr=subprocess.PIPE, text=True) for name in ("W1", "W2", "W3")]
        for writer in writers:
            _, errors = writer.communicate(timeout=120)
            self.assertEqual(writer.returncode, 0, errors)
        with record.Record(self.path) as book:
            for name in ("W1", "W2", "W3"):
                self.assertEqual([e["summary"] for e in book.events(task=name)], [f"{name} {n}" for n in range(25)])
                self.assertEqual(book.run(name)["number"], 24)
            self.assertEqual(book.db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(len(book.events()), 75)


if __name__ == "__main__":
    unittest.main(verbosity=1)
