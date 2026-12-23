"""Turn an existing task list into one KazT3 can run, and say what still stops each task.

The source may be a Markdown file with tables, a CSV with any headings, or a bullet, numbered or
checkbox list. It is only read. Every converted task is a draft: nothing here decides for the owner.
Standard library only.

Public API
  read_source(path)                      what was found in a list, before any conversion
  convert(source_path, draft_path)       write a new draft task list and return its report
  merge_into(list_path, source_path)     append what another list adds to a task list already in use
  analyse(tasks)                         report for a task list already loaded
  report_text(report)                    the report as plain text
  apply_corrections(draft_path, corrections, out_path=None)
                                         apply what the owner said and return the new report

Corrections, one entry per task id:
  {"T001": {"criteria": "...", "areas": "shop/", "state": "ready"},   # set columns
   "T002": {"split": [{"title": "..."}, {"title": "..."}]},           # T002a, then T002b
   "T003": {"drop": True}}
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import re
import string
import sys
from pathlib import Path

# Isolated mode (python -I) does not put the script's own folder on the import path.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import tasks as tasklist  # noqa: E402
from tasks import TaskError  # noqa: E402

MAX_SOURCE_BYTES = 2_000_000
MAX_TITLE = 200
MAX_STATUS = 500
MAX_NOTE = 800
MAX_SHORT = 300

# Column headings understood for each field, preferred first. "impact on users" matches "impact".
HEADINGS = {
    "id": ("id", "task id", "key", "ticket", "ref", "#", "no"),
    "title": ("task", "title", "name", "summary", "work", "item", "description"),
    "order": ("queue", "priority", "order", "rank", "position"),
    "kind": ("kind", "type", "category"),
    "state": ("state", "status", "next action", "next step"),
    "effort": ("effort", "size", "estimate"),
    "value": ("value", "benefit"),
    "impact": ("impact",),
    "depends": ("depends", "dependencies", "dependency", "prerequisites", "prerequisite", "blocked by",
                "requires"),
    "criteria": ("criteria", "acceptance", "done when", "definition of done"),
    "areas": ("areas", "area", "files", "paths", "folders"),
    "risk": ("risk",),
    "note": ("note", "notes", "comments", "comment"),
}
KIND_WORDS = {"fix": "fix", "bug": "fix", "defect": "fix", "hotfix": "fix", "finish": "finish",
              "wip": "finish", "unfinished": "finish", "follow up": "finish", "new": "new",
              "feature": "new", "enhancement": "new", "idea": "new"}
FINISHED_SECTION = re.compile(r"^(done|completed|closed|shipped|archived?|dropped|cancell?ed)\b", re.I)
FINISHED_STATUS = re.compile(r"^(done|completed|merged|shipped|finished|closed)\b|^✅", re.I)
LIST_ITEM = re.compile(r"^(\s*)(?:(?:[-*+]|\d{1,4}[.)])\s+(?:\[([ xX])\]\s*)?|\[([ xX])\]\s*)(\S.*)$")
LEADING_ID = re.compile(r"^([A-Z]{1,6}-?\d{1,5}[a-z]?)(?:\s*[:.)–—]\s*|\s+-\s+)(?=\S)")
LEADING_KIND = re.compile(r"^(?:\[(fix|finish|new|bug|feature)\]|(fix|finish|new|bug|feature):)\s*", re.I)
MENTIONED_NEED = re.compile(
    r"\b(?:after|once|needs|requires|waits? for|depends on|blocked by)\s+([A-Z]{1,6}-?\d+[a-z]?)\b")

# (code, message, words in the title, in the section heading, in the status text). All are guesses.
GUESSES = (
    ("owner_decision", "looks like it waits for a decision or a go-ahead from you",
     r"\b(decide|decision|choose|approval|discussion)\b",
     r"\b(approval|decisions?|on hold|parked|deferred|blocked)\b",
     r"\b(owner (to \w+|decision|choice|review|approval|access|research|certificate|request|"
     r"priorit\w+|discussion|deferred|only|scope|hosting)|approve|approval|decision|certificate|budget|"
     r"paused|on hold|parked|deferred|dormant|wait for|await\w*)\b"),
    ("verification", "looks like checking or measuring something rather than changing code",
     r"^(verify|check|audit|measure|confirm|inspect|investigate|replay)\b|^independent\b|"
     r"\b(verification|acceptance evidence|soak|live trial|audit)\b",
     r"\bverif\w+", None),
    ("deployment", "looks like a release or deployment step",
     r"^(deploy|release|ship|publish|merge)\b|\b(deploy|deployment|go live|rollout|and merge)\b",
     None, None),
    ("review", "looks like a review rather than a code change", r"^review\b|\breview$", None, None),
)
NOT_FOR_PIPELINE = {"done", "dropped", "verification", "deployment", "review"}
ADVICE_ONLY = {"kind_guessed", "order_guessed", "id_generated", "title_guessed"}
GROUPS = (("ready_after_confirm", "Ready after you confirm"), ("needs_input", "Needs your input"),
          ("not_for_pipeline", "Not for the pipeline"), ("confirmed", "Already confirmed"))


def _require(ok, problem):
    if not ok:
        raise TaskError(problem)


def _clean(text):
    """A cell as plain text: links keep their words, emphasis and code marks go."""
    text = re.sub(r"<!--.*?-->", " ", text)
    text = re.sub(r"<br\s*/?>", " ", text, flags=re.I)
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = text.replace("**", "").replace("`", "").replace("\\|", "|")
    return " ".join(text.split())


def _shorten(text, limit):
    return text if len(text) <= limit else text[:limit - 3].rstrip() + "..."


# ---------------------------------------------------------------- finding the tasks in a source

def _map_columns(headers):
    """{column number: field}. Exact headings win over headings that merely start with a word."""
    names = [" ".join(re.sub(r"[^a-z0-9#]+", " ", header.casefold()).split()) for header in headers]
    mapping = {}
    for exact in (True, False):
        for field, aliases in HEADINGS.items():
            for alias in aliases:
                if field in mapping.values():
                    break
                for column, name in enumerate(names):
                    if column not in mapping and (name == alias if exact else name.startswith(alias + " ")):
                        mapping[column] = field
                        break
    return mapping


def _guess_title_column(mapping, rows, width):
    """For unfamiliar headings, the unused column with the most text is most likely the task."""
    unused = [column for column in range(width) if column not in mapping]
    if not unused:
        return None
    return max(unused, key=lambda column: sum(len(cells[column]) for _, cells in rows if column < len(cells)))


def _table_items(headers, rows, section, mapping, found, guessed_title):
    width = len(headers)
    for line, cells in rows:
        if not any(cell.strip() for cell in cells):
            continue
        if len(cells) > width and any(cell.strip() for cell in cells[width:]):
            found["skipped"].append({"where": f"line {line}", "rows": 1,
                                     "reason": "has more cells than there are columns (perhaps a | inside the text)"})
            continue
        cells = [*cells, *[""] * (width - len(cells))][:width]
        item = {"cells": {}, "extra": [], "section": section, "line": line, "title_guessed": guessed_title}
        for column, text in enumerate(cells):
            if column in mapping:
                item["cells"][mapping[column]] = text
            elif text.strip():
                item["extra"].append((_clean(headers[column]), _clean(text)))
        if _clean(item["cells"].get("title", "")):
            found["items"].append(item)
        else:
            found["skipped"].append({"where": f"line {line}", "rows": 1, "reason": "the task name is empty"})


def _split_cells(line):
    text = line.strip()
    if text.startswith("|"):
        text = text[1:]
    if text.endswith("|") and not text.endswith("\\|"):
        text = text[:-1]
    return [cell.strip() for cell in re.split(r"(?<!\\)\|", text)]


def _is_divider(line):
    return "|" in line and bool(re.fullmatch(r"\s*\|?(\s*:?-+:?\s*\|)*(\s*:?-+:?\s*)?\|?\s*", line)) and "-" in line


def _scan_markdown(text):
    """(tables, other lines), each tagged with the heading it sits under. Code blocks are ignored."""
    lines = text.splitlines()
    tables, others, section, fenced, index = [], [], "", False, 0
    while index < len(lines):
        line = lines[index]
        index += 1
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
            continue
        if fenced:
            continue
        heading = re.match(r"\s{0,3}#{1,6}\s+(.*?)[\s#]*$", line)
        if heading:
            section = _clean(heading[1])
            others.append((index, section, ""))
        elif "|" in line and index < len(lines) and _is_divider(lines[index]):
            headers, rows = _split_cells(line), []
            index += 1
            while index < len(lines) and "|" in lines[index]:
                rows.append((index + 1, _split_cells(lines[index])))
                index += 1
            tables.append((section, headers, rows))
        else:
            others.append((index, section, line))
    return tables, others


def _read_tables(tables, found):
    for section, headers, rows in tables:
        mapping = _map_columns(headers)
        guessed = False
        if "title" not in mapping.values() and "id" in mapping.values():
            column = _guess_title_column(mapping, rows, len(headers))
            if column is not None:
                mapping[column], guessed = "title", True
        history = FINISHED_SECTION.match(section) and "id" not in mapping.values()
        if "title" not in mapping.values() or history:
            why = ("finished or dropped history without task ids" if history
                   else "no column that names the task")
            found["skipped"].append({"where": f"table under '{section or 'the top'}'", "rows": len(rows),
                                     "reason": why})
            continue
        found["tables"] += 1
        _table_items(headers, rows, section, mapping, found, guessed)


def _read_list(others, found):
    matches = [LIST_ITEM.match(line) for _, _, line in others]
    indents = [len(match[1].expandtabs(4)) for match in matches if match]
    if not indents:
        return
    top, current = min(indents), None
    for (number, section, line), match in zip(others, matches):
        if not line.strip() and section == (current or {}).get("section"):
            continue  # a blank line inside a section does not end an item
        if match and len(match[1].expandtabs(4)) == top:
            box = match[2] or match[3] or ""
            current = {"cells": {"title": match[4]}, "extra": [], "section": section, "line": number,
                       "title_guessed": False}
            if box in ("x", "X"):
                current["cells"]["state"] = "Done"
            found["items"].append(current)
        elif current and line.strip() and line[:1].isspace():
            current["extra"].append(("Detail", _clean(match[4] if match else line)))
        else:
            current = None


def _read_csv(text, found):
    first = text.split("\n", 1)[0]
    delimiter = max(",;\t", key=first.count)
    try:
        reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
        headers = next(reader, [])
        rows = [(reader.line_num, cells) for cells in reader]
    except csv.Error as exc:
        raise TaskError(f"The CSV file cannot be read: {exc}") from None
    mapping = _map_columns(headers)
    guessed = False
    if "title" not in mapping.values():
        column = _guess_title_column(mapping, rows, len(headers))
        _require(column is not None, "The CSV file has no column that could name the tasks. "
                                     "Add a column called task or title.")
        mapping[column], guessed = "title", True
    found["tables"] = 1
    _table_items(headers, rows, "", mapping, found, guessed)


def _parse_source(data, suffix):
    _require(len(data) <= MAX_SOURCE_BYTES, "The source list is larger than 2 MB. Convert it in parts.")
    try:
        text = data.decode("utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig")
    except UnicodeDecodeError:
        raise TaskError("The source list is not UTF-8 text. Save it as UTF-8 and try again.") from None
    found = {"format": "", "tables": 0, "items": [], "skipped": []}
    if suffix.lower() in (".csv", ".tsv"):
        found["format"] = "csv"
        _read_csv(text, found)
    else:
        tables, others = _scan_markdown(text)
        _read_tables(tables, found)
        if found["tables"]:
            found["format"] = "tables"
            outside = sum(1 for _, _, line in others if LIST_ITEM.match(line))
            if outside:
                found["skipped"].append({"where": "outside the tables", "rows": outside,
                                         "reason": "list lines next to the tables are treated as commentary"})
        else:
            found["format"] = "list"
            _read_list(others, found)
    _require(found["items"], "No tasks were found. Use a table with a 'task' or 'title' column, or a "
                             "list with one task per bullet or number.")
    _require(len(found["items"]) <= tasklist.MAX_TASKS,
             f"More than {tasklist.MAX_TASKS} tasks were found. Convert the list in parts.")
    return found


def _read_bytes(path):
    try:
        return Path(path).read_bytes()
    except OSError as exc:
        raise TaskError(f"The source list cannot be read: {exc}") from None


def read_source(path):
    """{"format", "tables", "items", "skipped"} for a list, without converting it."""
    return _parse_source(_read_bytes(path), Path(path).suffix)


# ---------------------------------------------------------------- building draft tasks

def _original_id(item):
    text = _clean(item["cells"].get("id", ""))
    if not text:
        match = LEADING_ID.match(_clean(item["cells"].get("title", "")))
        return match[1] if match else ""
    return "T" + text.lstrip("#") if text.lstrip("#").isdigit() else text


def _assign_ids(items):
    """Keep the list's own ids where they are usable and unique; number the rest."""
    originals = [_original_id(item) for item in items]
    reserved = {text.casefold() for text in originals}
    taken, ids, renamed, number = set(), [], {}, 0
    for item, original in zip(items, originals):
        key = original
        if not tasklist.ID_PATTERN.fullmatch(key) or key.casefold() in taken:
            number += 1
            while f"t{number:03}" in reserved:
                number += 1
            key = f"T{number:03}"
        taken.add(key.casefold())
        ids.append(key)
        _remember_names(renamed, item, key)
    return ids, originals, renamed


def _remember_names(renamed, item, key):
    """The names by which other rows of the same source may mean this one: "A7", or "7" for T7."""
    for name in (_original_id(item), _clean(item["cells"].get("id", ""))):
        if name:
            renamed.setdefault(name.casefold(), key)


def _kind_word(text):
    return KIND_WORDS.get(" ".join(re.sub(r"[^a-z]+", " ", text.casefold()).split()), "")


def _guess_kind(title):
    if re.search(r"\b(fix|bug|broken|crash\w*|error|fails?|failing|wrong|regression)\b", title, re.I):
        return "fix"
    if re.search(r"\b(finish|complete|remaining|follow[- ]?up|leftover)\b", title, re.I):
        return "finish"
    return "new"


def _kind_and_order(cells, title, prefix_kind):
    """(kind or "", order or None) from cells such as "Fix 12", "P2" or "Feature"."""
    queue = _clean(cells.get("order", ""))
    combined = re.fullmatch(r"(fix|finish|new)\b\W*(\d*)", queue, re.I)
    number = re.search(r"\d{1,8}", queue)
    kind = _kind_word(_clean(cells.get("kind", ""))) or prefix_kind
    if combined:
        kind = kind or combined[1].lower()
    else:
        kind = kind or _kind_word(queue)
    return kind, int(number[0]) if number else None


def _dependencies(cell, renamed):
    """(ids, leftover words). Ids not in the list are kept so the report can name them."""
    text = _clean(cell)
    if text.casefold().strip(".") in ("", "-", "none", "no", "n/a", "na", "nothing", "—", "–"):
        return [], ""
    found, words = [], []
    for token in re.split(r"[\s,;/&+]+", text):
        token = token.strip("#.:()[]")
        if token.casefold() in renamed:
            found.append(renamed[token.casefold()])
        elif re.fullmatch(r"[A-Za-z]{1,6}-?\d{1,6}[a-z]?", token):
            found.append(token)
        elif token and token.casefold() not in ("and", "then"):
            words.append(token)
    return list(dict.fromkeys(found)), text if words and not found else ""


def _areas(cell):
    """Only text that reads like folders or files is accepted; anything else stays a note."""
    tokens = [token for token in re.split(r"[\s,;]+", _clean(cell)) if token]
    paths = all(not tasklist.unsafe_area(token)
                and (len(tokens) == 1 or "/" in token or "*" in token or "." in token.strip("."))
                for token in tokens)
    return " ".join(tokens) if paths else ""


def _note(parts):
    """Labelled parts. analyse() reads "Section", "Status" and "Depends" back."""
    return _shorten(" | ".join(f"{label}: {text.replace('|', '/')}" for label, text in parts if text), MAX_NOTE)


def _title_and_kind(item, original):
    """(title without the id and kind written in front of it, the kind named there or "")."""
    title = _clean(item["cells"]["title"])
    leading = LEADING_ID.match(title)
    if leading and leading[1].casefold() == original.casefold():
        title = title[leading.end():]
    prefix = LEADING_KIND.match(title)
    if not prefix:
        return title, ""
    return title[prefix.end():] or title, _kind_word(prefix[1] or prefix[2])


def _build_task(item, place, key, original, renamed):
    """A draft row and the guesses made for it. `place` is its order when the source gives none."""
    cells, guesses = item["cells"], []
    title, prefix_kind = _title_and_kind(item, original)

    kind, order = _kind_and_order(cells, title, prefix_kind)
    if not kind:
        kind = _guess_kind(title)
        guesses.append(_problem("kind_guessed", f"kind '{kind}' was guessed from the title", guess=True))
    if order is None:
        order = place
        if _clean(cells.get("order", "")):
            guesses.append(_problem("order_guessed", "its priority had no number, so its place in the file "
                                                     "gives the order", guess=True))
    if original and key != original:
        guesses.append(_problem("id_generated", f"its id '{original}' could not be used (repeated or not a "
                                                f"valid id), so it is now {key}"))
    if item["title_guessed"]:
        guesses.append(_problem("title_guessed", "no column is headed task or title, so the column with the "
                                                 "most text was taken as the title", guess=True))

    depends, unmatched = _dependencies(cells.get("depends", ""), renamed)
    areas = _areas(cells.get("areas", ""))
    note = _note([
        ("Section", item["section"]),
        ("Status", _shorten(_clean(cells.get("state", "")), MAX_STATUS)),
        ("Depends", unmatched),
        ("Full title", title if len(title) > MAX_TITLE else ""),
        ("Areas as written", "" if areas else _clean(cells.get("areas", ""))),
        ("Note", _clean(cells.get("note", ""))),
        *item["extra"],
    ])
    task = {
        "id": key, "title": _shorten(title, MAX_TITLE), "kind": kind, "order": str(min(order, 99_999_999)),
        "rev": "1", "state": "draft", "areas": _shorten(areas, MAX_SHORT),
        "criteria": _shorten(_clean(cells.get("criteria", "")), tasklist.MAX_CELL - 1),
        "depends": " ".join(depends), "risk": _shorten(_clean(cells.get("risk", "")), MAX_SHORT) or "normal",
        "value": _shorten(_clean(cells.get("value", "")), MAX_SHORT),
        "impact": _shorten(_clean(cells.get("impact", "")), MAX_SHORT),
        "effort": _shorten(_clean(cells.get("effort", "")), MAX_SHORT), "until": "", "note": note,
    }
    return task, guesses


def convert(source_path, draft_path):
    """Write the draft list to a new file and report on it. The source is never changed."""
    source, draft = Path(source_path), Path(draft_path)
    _require(source.resolve() != draft.resolve(), "Give the draft a different name from the source list.")
    _require(not draft.exists(), f"{draft} already exists. Choose a new file name; nothing was overwritten.")
    original_bytes = _read_bytes(source)
    found = _parse_source(original_bytes, source.suffix)
    ids, originals, renamed = _assign_ids(found["items"])
    built, guesses = [], {}
    for position, (item, key, original) in enumerate(zip(found["items"], ids, originals), start=1):
        task, guesses[key] = _build_task(item, position * 10, key, original, renamed)
        built.append(task)
    tasklist.write_new(draft, built)
    _require(_read_bytes(source) == original_bytes,
             f"The source list changed while it was being converted. Delete {draft} and convert again.")
    report = analyse(tasklist.load(draft), guesses)
    report.update(format=found["format"], tables=found["tables"], skipped=found["skipped"])
    return report


# ---------------------------------------------------------------- adding another list to the one in use

def _own_ids(items):
    """The id each source row gives itself, or "" when it has none that can be used. The first of a repeated id keeps it."""
    seen, ids = set(), []
    for item in items:
        text = _original_id(item)
        usable = tasklist.ID_PATTERN.fullmatch(text) and text.casefold() not in seen
        seen.add(text.casefold())
        ids.append(text if usable else "")
    return ids


def _as_stored(text):
    """A value as the list keeps it, for comparing a source with a list."""
    return " ".join(tasklist.safe_cell(text).split())


def _matching_rows(items, own, tasks):
    """For each source row the id it already has in the list, or "".

    A row with an id is matched by that id only. A row without one is matched by its title, so that
    importing the same list again does not add everything twice.
    """
    by_id = {key.casefold(): key for key in tasks}
    found = [by_id.get(key.casefold(), "") if key else "" for key in own]
    titles = {}
    for key, task in tasks.items():
        if key not in found:
            titles.setdefault(_as_stored(task["title"]).casefold(), []).append(key)
    for number, (item, key) in enumerate(zip(items, own)):
        if not key:
            title = _shorten(_title_and_kind(item, _original_id(item))[0], MAX_TITLE)
            same = titles.get(_as_stored(title).casefold())
            found[number] = same.pop(0) if same else ""
    return found


def _ids_for(own, matches, tasks, taken):
    """The id each source row has in the merged list: the one it matched, its own, or the next free one."""
    used, ids = {*taken, *filter(None, own)}, []
    for key, match in zip(own, matches):
        key = match or key or tasklist.next_id(tasks, used)
        used.add(key)
        ids.append(key)
    return ids


def _differences(fresh, known):
    """What the source says differently about a task the list has. Only what the source states counts."""
    found = [name for name in ("title", "criteria", "areas") if fresh[name] and _as_stored(fresh[name]) != _as_stored(known[name])]
    # The list's note may have grown since, so only parts of the source that it lacks count.
    if any(part and _as_stored(part) not in _as_stored(known["note"]) for part in fresh["note"].split(" | ")):
        found.append("details")
    return found


def _append_new(book, found, taken):
    """Append the source rows the list lacks. Returns (ids added, rows it already had)."""
    items = found["items"]
    own = _own_ids(items)
    matches = _matching_rows(items, own, book.tasks)
    ids = _ids_for(own, matches, book.tasks, taken)
    renamed = {}
    for item, key in zip(items, ids):
        _remember_names(renamed, item, key)
    renamed = {key.casefold(): key for key in book.tasks} | renamed
    order = max((int(task["order"]) for task in book.tasks.values()), default=0)
    new, already = [], []
    for item, match, key in zip(items, matches, ids):
        order += 0 if match else 10
        task, _ = _build_task(item, order, key, _original_id(item), renamed)
        if match:
            known = book.tasks[match]
            already.append({"id": match, "title": known["title"], "differs": _differences(task, known)})
        else:
            new.append(task)
    return book.append(new), already


def _what_new_rows_lack(tasks, added):
    """(ids the source shows as finished, ids that need acceptance criteria or areas)."""
    codes = {entry["id"]: {problem["code"] for problem in entry["problems"]}
             for entries in analyse(tasks)["groups"].values() for entry in entries}
    finished = [key for key in added if codes[key] & {"done", "dropped"}]
    lacking = [key for key in added if key not in finished and not (tasks[key]["criteria"] and tasks[key]["areas"])]
    return finished, lacking


def merge_into(list_path, source_path, taken=()):
    """Add to a task list what another list has and this one lacks. The source is only read.

    Rows already in the list are not changed, whatever the source says. The others are appended as
    drafts, behind everything else unless the source gives them an order. A dated copy of the list is
    kept. Without a list yet this is the first import. `taken` are ids that must not be given out again.

    Returns {"added": [{"id", "title"}], "already": [{"id", "title", "differs": [...]}],
    "finished_in_source": [ids], "need_details": [ids], "skipped": [...]}.
    """
    target, source = Path(list_path), Path(source_path)
    _require(source.resolve() != target.resolve(), "That is the list already in use. Pick the other list.")
    if target.exists():
        book = tasklist.TaskFile(target)
        found = _parse_source(_read_bytes(source), source.suffix)
        added, already = _append_new(book, found, taken)
        skipped = found["skipped"]
    else:
        skipped = convert(source, target)["skipped"]
        added, already = list(tasklist.load(target)), []
    tasks = tasklist.load(target)
    finished, lacking = _what_new_rows_lack(tasks, added)
    return {"added": [{"id": key, "title": tasks[key]["title"]} for key in added], "already": already,
            "finished_in_source": finished, "need_details": lacking, "skipped": skipped}


# ---------------------------------------------------------------- the blockers report

def _problem(code, message, guess=False):
    return {"code": code, "message": message, "guess": guess}


def _note_part(note, label):
    match = re.search(rf"(?:^|\| ){label}: (.*?)(?= \| |$)", note)
    return match[1] if match else ""


def _finished(task):
    section = _note_part(task["note"], "Section")
    ended = FINISHED_SECTION.match(section)
    if ended:
        dropped = ended[1].lower().startswith(("drop", "cancel"))
        return _problem("dropped" if dropped else "done", f"it is listed under '{section}'", guess=True)
    # Lists often write "Name · Done 3 May": look at the first few parts of the status.
    parts = _note_part(task["note"], "Status").split("·")[:3]
    if any(FINISHED_STATUS.match(part.strip()) for part in parts):
        return _problem("done", "its status says it is already done", guess=True)
    return None


def _size_problem(task):
    effort = task["effort"].casefold()
    if (re.match(r"(m|l|x+l|medium|large|huge|big)\b", effort)
            or re.search(r"\b([2-9]|\d{2,}) ?days?\b|\bweeks?\b|\bmonths?\b", effort)):
        return _problem("too_large", f"size '{task['effort']}' is too big for one piece of work; split it "
                                     "into smaller tasks")
    title = task["title"]
    if (";" in title or len(re.findall(r",| and | \+ ", title)) >= 3
            or re.search(r"\b(stages|phases|several|multiple|all remaining)\b", title, re.I)):
        return _problem("too_large", "the title seems to name several deliverables; consider splitting it",
                        guess=True)
    return None


def _guessed_nature(task):
    title = re.sub(r"\([^)]*\)", "", task["title"]).strip()  # asides in brackets are not the task itself
    texts = (title, _note_part(task["note"], "Section"), _note_part(task["note"], "Status"))
    for code, message, *patterns in GUESSES:
        if any(pattern and re.search(pattern, text, re.I) for pattern, text in zip(patterns, texts)):
            yield _problem(code, message, guess=True)


def _draft_problems(task, tasks):
    finished = _finished(task)
    if finished:
        return [finished]  # nothing else matters for work that is over
    key, problems = task["id"], []
    if not task["criteria"]:
        problems.append(_problem("no_criteria", "no acceptance criteria: say what must be true when it is done"))
    if not task["areas"]:
        problems.append(_problem("no_areas", "no areas: name the folders or files it may change"))
    size = _size_problem(task)
    if size:
        problems.append(size)
    depends = task["depends"].split()
    unknown = [dep for dep in depends if dep not in tasks]
    if not depends and _note_part(task["note"], "Depends"):
        unknown.append(f"'{_note_part(task['note'], 'Depends')}'")
    if unknown:
        problems.append(_problem("missing_dependency",
                                 f"depends on something not in the list: {', '.join(unknown)}"))
    cycle = tasklist.find_cycle(tasks, key)
    if cycle:
        problems.append(_problem("cycle", f"waits for itself: {' needs '.join(cycle)}"))
    mentioned = {other for other in MENTIONED_NEED.findall(f"{task['title']} {_note_part(task['note'], 'Status')}")
                 if other in tasks and other != key and other not in depends
                 and tasks[other]["state"] != "done" and not _finished(tasks[other])}
    if mentioned:
        problems.append(_problem("possible_dependency", f"its text suggests it comes after "
                                 f"{', '.join(sorted(mentioned))}, which depends does not list", guess=True))
    return problems + list(_guessed_nature(task))


def _problems(task, tasks):
    if task["state"] == "done":
        return [_problem("done", "it is already done")]
    if task["state"] == "draft":
        return _draft_problems(task, tasks)
    problems = []
    if task["state"] == "decision":
        problems.append(_problem("owner_decision", "it is marked as waiting for your decision"))
    if not task["criteria"]:
        problems.append(_problem("no_criteria", "no acceptance criteria: say what must be true when it is done"))
    if not task["areas"]:
        problems.append(_problem("no_areas", "no areas: name the folders or files it may change"))
    return problems


def _group(task, problems):
    codes = {problem["code"] for problem in problems}
    if codes & NOT_FOR_PIPELINE:
        return "not_for_pipeline"
    if codes - ADVICE_ONLY:
        return "needs_input"
    return "ready_after_confirm" if task["state"] == "draft" else "confirmed"


def analyse(tasks, guesses=None):
    """Sort every task into a group and say what stops it. `guesses` adds notes from conversion."""
    groups = {name: [] for name, _ in GROUPS}
    for key, task in tasks.items():
        problems = _problems(task, tasks) + (guesses or {}).get(key, [])
        groups[_group(task, problems)].append({"id": key, "title": task["title"], "problems": problems})
    return {"total": len(tasks), "groups": groups, "format": "", "tables": 0, "skipped": []}


def report_text(report):
    lines = [f"{report['total']} tasks."]
    for name, heading in GROUPS:
        entries = report["groups"][name]
        if not entries and name == "confirmed":
            continue
        lines += ["", f"{heading} ({len(entries)}):"]
        for entry in entries:
            reasons = "; ".join(("(guess) " if p["guess"] else "") + p["message"] for p in entry["problems"])
            lines.append(f"- {entry['id']} {entry['title']}" + (f": {reasons}." if reasons else ""))
        if not entries:
            lines.append("- nothing")
    if report["skipped"]:
        lines += ["", "Not imported:"]
        lines += [f"- {s['where']} (rows: {s['rows']}): {s['reason']}." for s in report["skipped"]]
    return "\n".join(lines)


# ---------------------------------------------------------------- the owner's corrections

def _fields(key, change):
    unknown = sorted(set(change) - set(tasklist.FIELDS) | ({"id"} & set(change)))
    _require(not unknown, f"{key}: cannot set {', '.join(unknown)}. "
                          f"Use: {', '.join(f for f in tasklist.FIELDS if f != 'id')}.")
    return {name: " ".join(map(str, value)) if isinstance(value, list) else
            "" if value is None else str(value).strip() for name, value in change.items()}


def _split(parent, parts, taken):
    """Sub-tasks T019a, T019b, ... that must be done in that order."""
    _require(isinstance(parts, list) and 2 <= len(parts) <= 26,
             f"{parent['id']}: split it into 2 to 26 parts.")
    built, previous = [], parent["depends"].split()
    for letter, part in zip(string.ascii_lowercase, parts):
        key = parent["id"] + letter
        _require(isinstance(part, dict) and part.get("title"), f"{key}: every part needs a title.")
        _require(key.casefold() not in taken, f"{key} is already used, so {parent['id']} cannot be split.")
        fields = _fields(key, part)
        task = {**parent, "criteria": "", "effort": "", "note": f"Part of {parent['id']}: {parent['title']}",
                **fields, "id": key}
        task["depends"] = " ".join(dict.fromkeys(previous + fields.get("depends", "").split()))
        built.append(task)
        previous = [key]
    return built


def _read_corrections(tasks, corrections):
    _require(isinstance(corrections, dict) and corrections, "Corrections must list at least one task id.")
    taken = {key.casefold() for key in tasks}
    updates, replace = {}, {}
    for key, change in corrections.items():
        _require(key in tasks, f"There is no task {key} in the list.")
        _require(isinstance(change, dict) and change, f"{key}: say what to change.")
        if "drop" in change:
            _require(change == {"drop": True}, f"{key}: to drop a task give only \"drop\": true.")
            replace[key] = []
        elif "split" in change:
            _require(set(change) == {"split"}, f"{key}: when splitting, put every setting inside the parts.")
            replace[key] = _split(tasks[key], change["split"], taken)
        else:
            updates[key] = _fields(key, change)
            if updates[key].get("state", "postponed") != "postponed":
                updates[key].setdefault("until", "")
    return updates, replace


def _repoint_dependencies(tasks, updates, replace):
    """Whatever needed a split task now needs its last part. Nothing may need a dropped task."""
    last = {key: rows[-1]["id"] for key, rows in replace.items() if rows}
    dropped = {key for key, rows in replace.items() if not rows}

    def repointed(owner, depends):
        lost = sorted(dropped & set(depends.split()))
        _require(not lost, f"{owner} depends on {', '.join(lost)}, which you are dropping. "
                           f"Give {owner} a new depends value (it may be empty) or drop it too.")
        return " ".join(last.get(dep, dep) for dep in depends.split())

    for rows in replace.values():
        for task in rows:
            task["depends"] = repointed(task["id"], task["depends"])
    for key, task in tasks.items():
        if key not in replace:
            current = updates.get(key, {}).get("depends", task["depends"])
            wanted = repointed(key, current)
            if wanted != current or "depends" in updates.get(key, {}):
                updates.setdefault(key, {})["depends"] = wanted


def apply_corrections(draft_path, corrections, out_path=None):
    """Apply the owner's answers. All of them take effect, or none.

    Without `out_path` the draft itself is updated (a dated copy of the old one is kept).
    """
    book = tasklist.TaskFile(draft_path)
    updates, replace = _read_corrections(book.tasks, corrections)
    _repoint_dependencies(book.tasks, updates, replace)
    changed = [{**book.tasks[key], **fields} for key, fields in updates.items() if "state" in fields]
    changed += [task for rows in replace.values() for task in rows]
    for task in changed:
        if task["state"] == "ready":
            _require(task["criteria"] and task["areas"],
                     f"{task['id']} cannot be ready yet: it needs acceptance criteria and areas.")
    book.rewrite(updates, replace, out_path)
    return analyse(tasklist.load(out_path or draft_path))


# ---------------------------------------------------------------- command line

def _arguments(argv):
    parser = argparse.ArgumentParser(prog="intake", description="Convert a task list and report blockers.")
    commands = parser.add_subparsers(dest="command", required=True)
    sub = commands.add_parser("convert", help="write a draft task list from an existing list")
    sub.add_argument("source")
    sub.add_argument("draft", help="new file to create")
    sub = commands.add_parser("report", help="what stops each task in a task list")
    sub.add_argument("list")
    sub = commands.add_parser("apply", help="apply corrections to a draft")
    sub.add_argument("draft")
    sub.add_argument("corrections", help="JSON file")
    sub.add_argument("--out", help="write to this new file instead of updating the draft")
    for sub in commands.choices.values():
        sub.add_argument("--json", action="store_true", help="print the report as JSON")
    return parser.parse_args(argv)


def _run(args):
    if args.command == "convert":
        return convert(args.source, args.draft)
    if args.command == "report":
        return analyse(tasklist.load(args.list))
    try:
        corrections = json.loads(Path(args.corrections).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise TaskError(f"The corrections file cannot be read: {exc}") from None
    return apply_corrections(args.draft, corrections, args.out)


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    args = _arguments(argv)
    try:
        report = _run(args)
    except TaskError as exc:
        print(exc, file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=1) if args.json else report_text(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
