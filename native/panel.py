"""The KazT3 window: first-run setup, settings, the task list, the log and cleanup.

It only holds widgets. Every decision and every write lives in `panel_logic`, so the two cannot
drift apart and the logic can be tested without a screen. The window never starts work.
Standard library only (Tk).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, font, messagebox, ttk

# Isolated mode (python -I) does not put the script's own folder on the import path.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import minimum  # noqa: E402


def too_old():
    """Say on screen that this Python is too old, before loading anything that could not run on it."""
    sentence = f"{minimum.problem()} Install the newest Python from python.org, then start KazT3 again."
    try:
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror("KazT3 could not start", sentence, parent=root)
    except tk.TclError:
        print(sentence, file=sys.stderr)
    return 1


if __name__ == "__main__" and minimum.problem():
    sys.exit(too_old())

import panel_logic as logic  # noqa: E402
from panel_logic import NoList, SetupError, TaskError  # noqa: E402

# The colours of kazma.ai: deep navy and one blue, by night and by day. Tags are a tint with text of the same hue.
THEMES = {
    "dark": {
        "INK": "#EEF3FB", "MUTED": "#9FB0C9", "ACCENT": "#2563EB", "ACCENT_DARK": "#1D4ED8", "BRAND": "#8AB8FF",
        "PAGE": "#0E1626", "SHELL": "#121B2E", "LINE": "#1E2D4A", "SOFT": "#1B2945", "FIELD": "#0A1120",
        "EDGE": "#2B3D63", "FAINT": "#5D6F8A", "OFF": "#243456", "BAR": "#2B4068",
        "TONES": {"ready": "#34D399", "needs_you": "#FBBF24", "not_set_up": "#8B9BB3", "ok": "#34D399",
                  "warn": "#FBBF24", "error": "#F87171"},
        "TAGS": {
            "kind": {"fix": ("#3B2A14", "#FDBA74"), "finish": ("#0C2F49", "#7DD3FC"), "new": ("#2A2350", "#C4B5FD")},
            "importance": {"critical": ("#44181A", "#FCA5A5"), "high": ("#43240F", "#FDBA74"),
                           "medium": ("#3A3210", "#FDE047"), "low": ("#1B2945", "#C5D0E0")},
            "state": {"ready": ("#0F3327", "#6EE7B7"), "draft": ("#1B2945", "#C5D0E0"),
                      "decision": ("#421A31", "#F9A8D4"), "postponed": ("#243456", "#C5D0E0"),
                      "done": ("#16223A", "#8AB8FF")}},
    },
    "light": {
        "INK": "#0C1526", "MUTED": "#55687E", "ACCENT": "#2563EB", "ACCENT_DARK": "#1D4ED8", "BRAND": "#1D4ED8",
        "PAGE": "#FFFFFF", "SHELL": "#F6F7F9", "LINE": "#D6DCE7", "SOFT": "#DBEAFE", "FIELD": "#FFFFFF",
        "EDGE": "#CBD5E1", "FAINT": "#98A2B3", "OFF": "#A9BBDD", "BAR": "#C4CCD8",
        "TONES": {"ready": "#157347", "needs_you": "#9A5B00", "not_set_up": "#5E6E86", "ok": "#157347",
                  "warn": "#9A5B00", "error": "#B42318"},
        "TAGS": {
            "kind": {"fix": ("#FDEAD7", "#B54708"), "finish": ("#E0F2FE", "#075985"), "new": ("#EDE9FE", "#5B21B6")},
            "importance": {"critical": ("#FEE4E2", "#B42318"), "high": ("#FFEDD5", "#C2410C"),
                           "medium": ("#FEF7C3", "#854D0E"), "low": ("#F2F4F7", "#475467")},
            "state": {"ready": ("#DCFCE7", "#157347"), "draft": ("#F2F4F7", "#475467"),
                      "decision": ("#FCE7F3", "#9D174D"), "postponed": ("#E2E8F0", "#334155"),
                      "done": ("#DBEAFE", "#1E40AF")}},
    },
}
THEME_WORDS = {"system": "Follow Windows", "dark": "Dark", "light": "Light"}
INK = MUTED = ACCENT = ACCENT_DARK = BRAND = PAGE = SHELL = LINE = SOFT = FIELD = EDGE = FAINT = OFF = BAR = ""
TONES, TAG_COLOURS, THEME = {}, {}, "dark"


def system_theme():
    """"light" when Windows is set to light apps, otherwise Kazma's own dark."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
            return "light" if winreg.QueryValueEx(key, "AppsUseLightTheme")[0] else "dark"
    except (ImportError, OSError):
        return "dark"


def use_theme(choice):
    """Set the colours every widget is drawn with. `choice` is system, dark or light."""
    global THEME
    THEME = choice if choice in ("dark", "light") else system_theme()
    chosen = THEMES[THEME]
    globals().update({name: value for name, value in chosen.items() if name not in ("TONES", "TAGS")})
    TONES.clear()
    TONES.update(chosen["TONES"] | {"info": chosen["MUTED"]})
    TAG_COLOURS.clear()
    TAG_COLOURS.update(chosen["TAGS"])


use_theme("dark")
MARKS = {"ready": "✔", "needs_you": "!", "not_set_up": "○"}
NO_RUN_BUTTON = ("This window never starts work. To run tasks, open the Orchestrator session in T3 and say "
                 "“Run until blocked”.")


def open_folder(path):
    if os.name == "nt":
        os.startfile(path)  # noqa: S606  the user asked to see their own folder
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)])


# ---------------------------------------------------------------- small building blocks

def label(parent, text="", style="TLabel", wrap=True, **options):
    widget = ttk.Label(parent, text=text, style=style, justify="left", **options)
    if wrap:  # follow the width of the window instead of a fixed number of pixels
        widget.bind("<Configure>", lambda e: e.widget.configure(wraplength=max(e.width - 4, 200)))
    return widget


def heading(parent, title, explain=""):
    label(parent, title, "Title.TLabel").pack(fill="x")
    if explain:
        label(parent, explain, "Muted.TLabel").pack(fill="x", pady=(4, 0))
    ttk.Frame(parent).pack(pady=8)


def subheading(parent, text, explain=""):
    label(parent, text, "Head.TLabel").pack(fill="x", pady=(18, 4))
    if explain:
        label(parent, explain, "Muted.TLabel").pack(fill="x", pady=(0, 6))


def row(parent, **pack):
    frame = ttk.Frame(parent)
    frame.pack(fill="x", **{"pady": 4, **pack})
    return frame


def button(parent, text, command, style="TButton", side="left", **pack):
    widget = ttk.Button(parent, text=text, command=command, style=style)
    widget.pack(side=side, **{"padx": (0, 8), **pack})
    return widget


def text_box(parent, height, mono=False):
    box = tk.Text(parent, height=height, wrap="word", relief="flat", borderwidth=0, padx=8, pady=6,
                  font="KazMono" if mono else "TkDefaultFont", foreground=INK, background=PAGE,
                  highlightthickness=1, highlightbackground=LINE, highlightcolor=ACCENT, undo=True)
    box.bind("<Tab>", lambda e: (e.widget.tk_focusNext().focus_set(), "break")[1])
    return box


def choice(parent, values, chosen, width):
    """A drop-down of fixed choices. `values` maps what is saved to what is shown."""
    widget = ttk.Combobox(parent, state="readonly", width=width, values=list(values.values()))
    widget.set(values.get(chosen, chosen))
    return widget


def chosen_key(widget, values):
    return next((key for key, shown in values.items() if shown == widget.get()), widget.get())


def number(text):
    text = text.strip()
    return int(text) if text.isdigit() else text  # a non-number is reported by the rules


def open_file_or_folder(app, path):
    """Open something KazT3 keeps, or say why there is nothing to open yet."""
    if not Path(path).exists():
        return app.say(f"{path} does not exist yet.", "warn")
    app.attempt(lambda: open_folder(path))


def put(box, value, readonly=False):
    box.configure(state="normal")
    box.delete("1.0", "end")
    box.insert("1.0", value)
    if readonly:
        box.configure(state="disabled")


def get(box):
    return box.get("1.0", "end-1c")


def line_or_nothing(widget, text, before, style=None):
    """Show a line of text, or take no room at all when there is nothing to say."""
    widget.configure(text=text, **({"style": style} if style else {}))
    if text:
        widget.pack(fill="x", before=before)
    else:
        widget.pack_forget()


class Table(ttk.Frame):
    """A list with a scrollbar. Columns are (key, heading, width, stretch)."""

    def __init__(self, parent, columns, height, tree=None, scale=1.0):
        super().__init__(parent)
        keys = [c[0] for c in columns]
        self.view = ttk.Treeview(self, columns=keys, height=height, selectmode="browse",
                                 show="tree headings" if tree else "headings")
        if tree:
            self.view.heading("#0", text=tree[0], anchor="w")
            self.view.column("#0", width=int(tree[1] * scale), stretch=True, anchor="w")
        for key, title, width, stretch in columns:
            self.view.heading(key, text=title, anchor="w")
            self.view.column(key, width=int(width * scale), minwidth=40, stretch=stretch, anchor="w")
        bar = ttk.Scrollbar(self, orient="vertical", command=self.view.yview)
        self.view.configure(yscrollcommand=bar.set)
        self.view.pack(side="left", fill="both", expand=True)
        bar.pack(side="right", fill="y")
        self.view.tag_configure("group", font="KazHead", background=SHELL)

    def clear(self):
        self.view.delete(*self.view.get_children())

    def selected(self):
        chosen = self.view.selection()
        return chosen[0] if chosen else ""


class TaskTable(ttk.Frame):
    """The task list with coloured tags. Columns are (key, heading, width, stretch); a column named in
    TAG_COLOURS is drawn as a tag. `view` answers the few calls the plain table is asked, so both can be used alike.
    """

    def __init__(self, parent, columns, height, scale=1.0, on_select=None, on_open=None):
        super().__init__(parent)
        self.columns, self.scale, self.on_select, self.on_open = columns, scale, on_select, on_open
        self.rows, self.order, self.chosen = {}, [], ""
        self.line = int(30 * scale)
        self.font, self.bold = font.nametofont("TkDefaultFont"), font.nametofont("KazHead")
        self.canvas = tk.Canvas(self, background=PAGE, highlightthickness=1, highlightbackground=LINE,
                                height=self.line * (height + 1))
        bar = ttk.Scrollbar(self, orient="vertical", command=self.scroll)
        self.canvas.configure(yscrollcommand=bar.set, yscrollincrement=self.line)
        self.canvas.pack(side="left", fill="both", expand=True)
        bar.pack(side="right", fill="y")
        self.canvas.bind("<Configure>", lambda e: self.draw())
        self.canvas.bind("<Button-1>", self.click)
        self.canvas.bind("<Double-Button-1>", self.open)
        self.canvas.bind("<MouseWheel>", lambda e: self.scroll("scroll", -1 if e.delta > 0 else 1, "units"))
        self.view = self

    # the calls of a Treeview that the tabs and their tests use
    def clear(self):
        self.rows, self.order, self.chosen = {}, [], ""
        self.draw()

    def delete(self, *_):
        self.clear()

    def get_children(self):
        return tuple(self.order)

    def insert(self, key, values):
        self.rows[key] = values  # shown at the next draw(), so a long list is drawn once
        self.order.append(key)

    def selected(self):
        return self.chosen if self.chosen in self.rows else ""

    def selection(self):
        return (self.chosen,) if self.selected() else ()

    def selection_set(self, key):
        if key in self.rows and key != self.chosen:
            self.chosen = key
            self.draw()
            if self.on_select:
                self.on_select()

    def see(self, key):
        if key in self.rows and self.order:
            self.scroll("moveto", max(self.order.index(key) - 2, 0) / (len(self.order) + 1))

    def scroll(self, *how):
        self.canvas.yview(*how)
        self.draw_heading()  # the column names stay at the top while the rows move

    def row_at(self, event):
        if event.y < self.line:  # the heading
            return ""
        index = int(self.canvas.canvasy(event.y) // self.line) - 1
        return self.order[index] if 0 <= index < len(self.order) else ""

    def click(self, event):
        key = self.row_at(event)
        if key:
            self.selection_set(key)

    def open(self, event):
        key = self.row_at(event)
        if key and self.on_open:
            self.on_open(key)

    def widths(self, total):
        fixed = sum(int(width * self.scale) for _, _, width, stretch in self.columns if not stretch)
        shares = sum(width for _, _, width, stretch in self.columns if stretch) or 1
        spare = max(total - fixed, 200)
        return [int(spare * width / shares) if stretch else int(width * self.scale)
                for _, _, width, stretch in self.columns]

    def fitted(self, text, room, face):
        """The text, shortened with … when it is wider than its column."""
        text = " ".join(str(text).split())
        wide = face.measure(text)
        if wide <= room:
            return text
        text = text[:max(len(text) * room // wide, 1)]  # close to the right length in one step
        while text and face.measure(text + "…") > room:
            text = text[:-1]
        return text.rstrip() + "…" if text else ""

    def tag(self, left, middle, text, colours):
        pad, half = int(8 * self.scale), int(10 * self.scale)
        width = self.font.measure(text) + 2 * pad
        back, ink = colours
        box = (left, middle - half, left + width, middle + half)
        self.canvas.create_oval(box[0], box[1], box[0] + 2 * half, box[3], fill=back, outline=back)
        self.canvas.create_oval(box[2] - 2 * half, box[1], box[2], box[3], fill=back, outline=back)
        self.canvas.create_rectangle(box[0] + half, box[1], box[2] - half, box[3], fill=back, outline=back)
        self.canvas.create_text(left + width // 2, middle, text=text, fill=ink, font=self.font)

    def draw(self):
        canvas, line, gap = self.canvas, self.line, int(10 * self.scale)
        canvas.delete("all")
        total = max(canvas.winfo_width(), 300)
        widths = self.widths(total)
        for index, key in enumerate(self.order):
            top, values = line * (index + 1), self.rows[key]
            if key == self.chosen:
                canvas.create_rectangle(0, top, total, top + line, fill=SOFT, outline=SOFT)
            canvas.create_line(0, top + line, total, top + line, fill=SHELL)
            left = 0
            for (name, _, _, _), width in zip(self.columns, widths):
                value = str(values.get(name, ""))
                colours = TAG_COLOURS.get(name, {}).get(value.lower())
                if colours:
                    self.tag(left + gap, top + line // 2, value.capitalize(), colours)
                elif value:
                    canvas.create_text(left + gap, top + line // 2, anchor="w", fill=INK, font=self.font,
                                       text=self.fitted(value, width - 2 * gap, self.font))
                left += width
        canvas.configure(scrollregion=(0, 0, total, line * (len(self.order) + 1)))
        self.draw_heading()

    def draw_heading(self):
        canvas, line, gap = self.canvas, self.line, int(10 * self.scale)
        canvas.delete("heading")
        total, top = max(canvas.winfo_width(), 300), int(canvas.canvasy(0))
        canvas.create_rectangle(0, top, total, top + line, fill=SHELL, outline=SHELL, tags="heading")
        left = 0
        for (_, title, _, _), width in zip(self.columns, self.widths(total)):
            canvas.create_text(left + gap, top + line // 2, text=title, anchor="w", fill=MUTED, font=self.bold,
                               tags="heading")
            left += width


class ScrollPage(ttk.Frame):
    """A page that scrolls when the window is too small for it.

    With `stretch`, the page is also at least as tall as the window, so a list on it can fill the space.
    Call `fit` after its content has grown or shrunk.
    """

    def __init__(self, parent, stretch=False):
        super().__init__(parent)
        self.stretch = stretch
        self.canvas = tk.Canvas(self, background=PAGE, highlightthickness=0, borderwidth=0)
        bar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.inner = ttk.Frame(self.canvas, padding=(28, 22))
        self.window = self.canvas.create_window(0, 0, window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", self.resized)

    def resized(self, event):
        self.canvas.itemconfigure(self.window, width=event.width)
        if self.stretch:
            self.fit()

    def fit(self):
        self.inner.update_idletasks()
        height = max(self.inner.winfo_reqheight(), self.canvas.winfo_height())
        self.canvas.itemconfigure(self.window, height=height)
        self.canvas.configure(scrollregion=(0, 0, self.canvas.winfo_width(), height))

    def scroll(self, steps):
        if self.inner.winfo_reqheight() > self.canvas.winfo_height():
            self.canvas.yview_scroll(steps, "units")

    def top(self):
        self.canvas.yview_moveto(0)

    def reveal(self, widget):
        """Scroll just far enough that a widget lying directly on the page is visible to its end."""
        self.update_idletasks()
        end, visible = widget.winfo_y() + widget.winfo_height(), self.canvas.winfo_height()
        if end > self.canvas.canvasy(0) + visible:
            self.canvas.yview_moveto((end - visible + 8) / max(self.inner.winfo_height(), 1))


class TaskForm(ttk.Frame):
    """The columns of one task that a person edits.

    A `new` task has no place or state yet. With `fixed_order` the place is changed with Move up and down.
    """

    def __init__(self, parent, new=False, fixed_order=False):
        super().__init__(parent)
        self.columnconfigure(1, weight=1)
        self.new, self.fixed_order = new, fixed_order
        self.title = ttk.Entry(self)
        self.criteria = text_box(self, 2)
        self.areas, self.depends = ttk.Entry(self), ttk.Entry(self)
        small = ttk.Frame(self)
        self.kind = ttk.Combobox(small, state="readonly", values=logic.tasklist.KINDS, width=8)
        self.order = ttk.Entry(small, width=8)
        self.state_box = ttk.Combobox(small, state="readonly", values=logic.tasklist.STATES, width=11)
        self.importance = ttk.Combobox(small, state="readonly", values=("", *logic.IMPORTANCE), width=9)
        parts = [("Kind", self.kind), ("Importance", self.importance)]
        if not new:
            parts += [("Order (Move up or down)" if fixed_order else "Order (lower first)", self.order),
                      ("State", self.state_box)]
        for text, widget in parts:
            ttk.Label(small, text=text, style="Muted.TLabel").pack(side="left", padx=(0, 6))
            widget.pack(side="left", padx=(0, 18))
        fields = (("Title", self.title), ("Done when", self.criteria),
                  ("Areas (folders or files it may change)", self.areas), ("Needs first (task ids)", self.depends),
                  ("", small))
        for line, (text, widget) in enumerate(fields):
            ttk.Label(self, text=text, style="Muted.TLabel").grid(row=line, column=0, sticky="nw",
                                                                  padx=(0, 12), pady=3)
            widget.grid(row=line, column=1, sticky="ew", pady=3)

    def load(self, task):
        task = task or {}
        self.order.configure(state="normal")
        for widget, key in ((self.title, "title"), (self.areas, "areas"), (self.depends, "depends"),
                            (self.order, "order")):
            widget.delete(0, "end")
            widget.insert(0, task.get(key, ""))
        if self.fixed_order:
            self.order.configure(state="readonly")
        put(self.criteria, task.get("criteria", ""))
        self.kind.set(task.get("kind", ""))
        self.importance.set(logic.importance(task))
        self.state_box.set(task.get("state", ""))

    def values(self):
        values = {"title": self.title.get(), "criteria": get(self.criteria).strip(),
                  "areas": self.areas.get(), "depends": self.depends.get(), "kind": self.kind.get(),
                  "importance": self.importance.get()}
        if not self.new:
            values.update(order=self.order.get(), state=self.state_box.get())
        return values


# ---------------------------------------------------------------- sections shared by setup and settings

class Section:
    """One group of settings. `collect` copies the widgets into cfg; `problems` says what is missing."""

    def __init__(self, app, parent, cfg):
        self.app, self.cfg = app, cfg
        self.build(parent)

    def build(self, parent):
        raise NotImplementedError

    def collect(self):
        pass

    def confirm(self):
        """The user pressed the button that accepts this page."""

    def problems(self):
        return []


class PartsSection(Section):
    def build(self, parent):
        heading(parent, "What KazT3 needs", "A quick look at this computer. Nothing is installed or changed.")
        self.list = ttk.Frame(parent)
        self.list.pack(fill="x")
        button(row(parent, pady=(14, 0)), "Check again", self.check)
        if self.app.parts is None:
            self.check()
        else:
            self.show()

    def check(self):
        def done(items):
            self.app.parts = items
            self.show()
            self.app.refresh_marks()

        self.app.background(lambda: logic.prerequisites(self.app.env), done, "Looking at this computer…")

    def problems(self):
        if self.app.parts is None:
            return ["Still looking at this computer. Try again in a moment."]
        return [f"{p['name']} is needed before going on. {p['how']}" for p in self.app.parts
                if p["id"] in ("python", "git") and p["state"] != "ready"]

    def show(self):
        for child in self.list.winfo_children():
            child.destroy()
        for item in self.app.parts or []:
            line = row(self.list, pady=7)
            ttk.Label(line, text=MARKS[item["state"]], style=item["state"] + ".TLabel", width=3).pack(side="left",
                                                                                                    anchor="n")
            body = ttk.Frame(line)
            body.pack(side="left", fill="x", expand=True)
            label(body, f"{item['name']}: {logic.STATE_WORDS[item['state']].lower()}", "Head.TLabel").pack(fill="x")
            label(body, item["detail"]).pack(fill="x")
            label(body, item["purpose"], "Muted.TLabel").pack(fill="x")
            if item["how"]:
                label(body, "What to do: " + item["how"], "needs_you.TLabel").pack(fill="x")


class ProjectSection(Section):
    def build(self, parent):
        heading(parent, "Your project", "The folder of the code KazT3 will work on. It must be a Git repository. "
                                        "KazT3 works on private copies and never edits your folder directly.")
        line = row(parent)
        self.path = ttk.Entry(line)
        self.path.pack(side="left", fill="x", expand=True, padx=(0, 8))
        button(line, "Browse…", self.browse)
        self.path.insert(0, self.cfg.get("project", ""))
        self.path.bind("<Return>", lambda e: self.look())
        self.path.bind("<FocusOut>", lambda e: self.look())
        self.message = label(parent, "")
        self.message.pack(fill="x", pady=4)
        subheading(parent, "Target branch", "Finished work is prepared against this branch.")
        self.branch = ttk.Combobox(row(parent), state="readonly", width=40)
        self.branch.pack(side="left")
        self.seen = None
        self.look()

    def browse(self):
        chosen = filedialog.askdirectory(parent=self.app.root, title="Choose your project folder")
        if chosen:
            self.path.delete(0, "end")
            self.path.insert(0, str(Path(chosen)))
            self.look()

    def look(self):
        text = self.path.get().strip().strip('"')
        if text == self.seen:
            return
        self.seen = text
        self.info = logic.git_info(text) if text else {"ok": False, "branches": [], "default": "", "problem": ""}
        self.branch.configure(values=self.info["branches"])
        kept = self.cfg.get("target") if text == self.cfg.get("project") else ""
        self.branch.set(kept if kept in self.info["branches"] else self.info["default"])
        ok = self.info["ok"]
        self.message.configure(text="This is a Git repository." if ok else self.info["problem"],
                               style="ok.TLabel" if ok else "needs_you.TLabel")

    def collect(self):
        self.look()
        self.cfg["project"] = str(Path(self.seen)) if self.seen else ""
        if self.branch.get():
            self.cfg["target"] = self.branch.get()

    def problems(self):
        if not self.cfg["project"]:
            return ["Choose your project folder with Browse."]
        return [] if self.info["ok"] else [self.info["problem"]]


class HomeSection(Section):
    def build(self, parent):
        heading(parent, "The KazT3 folder",
                "Everything KazT3 creates lives in this one folder, and its working copies can be cleaned safely "
                "at any time, because accepted work is saved into your project's Git.")
        line = row(parent)
        self.path = ttk.Entry(line)
        self.path.pack(side="left", fill="x", expand=True, padx=(0, 8))
        button(line, "Browse…", self.browse)
        button(line, "Suggest one", self.suggest)
        self.message = label(parent, "")
        self.message.pack(fill="x", pady=6)
        label(parent, "The only thing kept outside it is a one-line note of where it is: "
                      f"{self.app.env.pointer}", "Muted.TLabel").pack(fill="x", pady=(12, 0))
        self.path.bind("<KeyRelease>", lambda e: self.look())
        if self.cfg.get("home"):
            self.path.insert(0, self.cfg["home"])
            self.look()
        else:
            self.suggest()

    def set(self, value):
        self.path.delete(0, "end")
        self.path.insert(0, str(value))
        self.look()

    def suggest(self):
        if self.cfg.get("project"):
            self.set(logic.default_home(self.cfg["project"], self.app.env))

    def browse(self):
        chosen = filedialog.askdirectory(parent=self.app.root, title="Choose an empty folder for KazT3")
        if chosen:
            self.set(Path(chosen))

    def look(self):
        blocking, warnings = logic.home_problems(self.path.get().strip(), self.cfg.get("project"), self.app.env)
        if blocking:
            self.message.configure(text="\n".join(blocking), style="error.TLabel")
        elif warnings:
            self.message.configure(text="\n".join(warnings), style="needs_you.TLabel")
        else:
            exists = Path(self.path.get().strip()).is_dir()
            self.message.configure(text="This folder exists and is fine." if exists
                                   else "Fine. It will be created when you press the button below.", style="ok.TLabel")

    def collect(self):
        text = self.path.get().strip().strip('"')
        if text:
            logic.with_home(self.cfg, Path(text))
        else:
            self.cfg["home"] = ""

    def problems(self):
        return logic.home_problems(self.cfg.get("home", ""), self.cfg.get("project"), self.app.env)[0]


class TestsSection(Section):
    def build(self, parent):
        heading(parent, "How to test your project",
                "Read from your project, then confirmed by you. KazT3 runs exactly these commands on every change. "
                "{python} stands for the Python that runs KazT3.")
        subheading(parent, "Test commands", "Name, command, and the most seconds it may take.")
        self.table = ttk.Frame(parent)
        self.table.pack(fill="x")
        self.rows = []
        line = row(parent)
        button(line, "Add a command", lambda: self.add_row("", "", "1800"))
        button(line, "Detect again", self.detect_again)
        subheading(parent, "Command for single tests", logic.REGRESSION_HELP)
        self.regression = ttk.Entry(parent, font="KazMono")
        self.regression.pack(fill="x", pady=2)
        line = row(parent)
        ttk.Label(line, text="Only for test files like (optional)", style="Muted.TLabel").pack(side="left", padx=(0, 8))
        self.match = ttk.Entry(line)
        self.match.pack(side="left", fill="x", expand=True)
        line = row(parent)
        ttk.Label(line, text="A new test must prove", style="Muted.TLabel").pack(side="left", padx=(0, 12))
        self.proof = {}
        for kind, title in logic.PROOF_KINDS.items():
            self.proof[kind] = tk.BooleanVar(value=kind in (self.cfg.get("require_regression_for") or []))
            ttk.Checkbutton(line, text=title, variable=self.proof[kind]).pack(side="left", padx=(0, 16))
        subheading(parent, "Where the tests live", "Folders and patterns, separated by spaces.")
        self.paths = ttk.Entry(parent)
        self.paths.pack(fill="x")
        subheading(parent, "What your automatic builds (CI) run",
                   "Optional, and only for reference: you can skip this list. Nothing here changes your CI. To use a "
                   "line, select it, press Copy line and paste it into a field above.")
        line = row(parent)
        self.hints = tk.Listbox(line, height=4, relief="flat", highlightthickness=1, highlightbackground=LINE,
                                background=FIELD, foreground=INK, selectbackground=ACCENT, selectforeground="#FFFFFF",
                                activestyle="none")
        self.hints.pack(side="left", fill="x", expand=True, padx=(0, 8))
        button(line, "Copy line", self.copy_hint)
        self.notes = label(parent, "", "Muted.TLabel")
        self.notes.pack(fill="x", pady=4)
        subheading(parent, "Notes for the builder", "Anything a worker should know to run your tests (optional).")
        self.build_notes = text_box(parent, 3)
        self.build_notes.pack(fill="x")
        self.show(self.cfg.get("checks") or [], self.cfg.get("regression"), self.cfg.get("test_paths") or [])
        put(self.build_notes, self.cfg.get("build_notes", ""))
        self.show_hints(self.app.hints.get("ci_hints", []), self.app.hints.get("notes", []))
        if not self.cfg.get("checks") and self.cfg.get("project"):
            self.detect()

    def add_row(self, name, command, seconds):
        line = row(self.table, pady=2)
        entries = (ttk.Entry(line, width=14), ttk.Entry(line, font="KazMono"), ttk.Entry(line, width=7))
        for entry, value in zip(entries, (name, command, seconds)):
            entry.insert(0, value)
        entries[0].pack(side="left", padx=(0, 8))
        entries[1].pack(side="left", fill="x", expand=True, padx=(0, 8))
        entries[2].pack(side="left", padx=(0, 8))
        record = (line, *entries)
        button(line, "Remove", lambda: (self.rows.remove(record), line.destroy()))
        self.rows.append(record)

    def show(self, checks, regression, paths):
        for record in self.rows:
            record[0].destroy()
        self.rows = []
        for check in checks:
            self.add_row(check.get("name", ""), logic.join_command(check.get("argv")), str(check.get("timeout", 1800)))
        self.previous = {"checks": checks, "regression": regression}
        for entry, value in ((self.regression, logic.join_command((regression or {}).get("argv"))),
                             (self.match, " ".join((regression or {}).get("match") or [])),
                             (self.paths, " ".join(paths))):
            entry.delete(0, "end")
            entry.insert(0, value)

    def show_hints(self, hints, notes):
        self.hints.delete(0, "end")
        for hint in hints:
            self.hints.insert("end", hint)
        if not hints:
            self.hints.insert("end", "No test steps found in your build workflows.")
        self.notes.configure(text="\n".join(notes))

    def copy_hint(self):
        chosen = self.hints.curselection()
        if not chosen:
            return self.app.say("Select a line first.", "warn")
        self.app.clipboard(self.hints.get(chosen[0]).split(": ", 1)[-1])
        self.app.say("Copied.", "ok")

    def detect_again(self):
        if self.rows and not self.app.confirm("Detect again", "Replace the commands shown with freshly detected "
                                                              "ones? Nothing is saved until you confirm them."):
            return
        self.detect()

    def detect(self):
        project = self.cfg.get("project")
        if not project:
            return self.app.say("Choose your project folder first.", "warn")

        def done(result):
            found = logic.proposal(result)
            self.app.hints = found
            self.show(found["checks"], found["regression"], found["test_paths"])
            self.show_hints(found["ci_hints"], found["notes"])
            self.app.say("Test commands read from your project. Check them, then confirm." if found["checks"]
                         else "No test command was recognised. Add it by hand.", "ok" if found["checks"] else "warn")

        self.app.background(lambda: self.app.helper("detect", "--project", project), done, "Reading your project…")

    def collect(self):
        values = [(r[1].get(), r[2].get(), r[3].get()) for r in self.rows]
        self.cfg["checks"] = logic.checks_from_rows(values, self.previous["checks"])
        regression = logic.regression_from_text(self.regression.get(), self.previous["regression"])
        if regression:
            match = self.match.get().split()
            regression.pop("match", None)
            if match:
                regression["match"] = match
        self.cfg["regression"] = regression
        self.cfg["require_regression_for"] = [kind for kind, wanted in self.proof.items() if wanted.get()]
        self.cfg["test_paths"] = self.paths.get().split()
        self.cfg["build_notes"] = get(self.build_notes).strip()

    def problems(self):
        return logic.test_problems(self.cfg)


class WorkersSection(Section):
    def build(self, parent):
        heading(parent, "Who does the work",
                "Choose a provider instance, a model and an effort for each role. The lists offer what T3 has; you "
                "can type any other. An empty effort means the model's own default, and some models have no other. "
                "Workers run with Full access so they can edit and test with nobody watching.")
        self.choices = logic.instance_choices(self.app.env)
        suggested = logic.default_roles(self.choices)
        if not self.cfg.get("roles"):
            self.cfg["roles"] = suggested
        self.cfg["roles"].setdefault("orchestrator", suggested["orchestrator"])
        grid = ttk.Frame(parent)
        grid.pack(fill="x")
        grid.columnconfigure(1, weight=1)
        grid.columnconfigure(2, weight=1)
        for column, text in enumerate(("Role", "Provider instance", "Model", "Effort")):
            ttk.Label(grid, text=text, style="Muted.TLabel").grid(row=0, column=column, sticky="w", padx=(0, 10))
        self.fields, self.extras, self.known = {}, {}, {}
        # Ids that no list may have, so that a shown name of theirs still finds its way back.
        self.saved = [one for role in self.cfg["roles"].values() for one in (role.get("instanceId"), role.get("model"))
                      if one]
        for index, name in enumerate(logic.ROLES):
            line = 1 + index * 3
            role = self.cfg["roles"].get(name)
            form = logic.role_form(role)
            ttk.Label(grid, text=name.upper(), style="Head.TLabel").grid(row=line, column=0, sticky="w",
                                                                         padx=(0, 14), pady=(14, 0))
            provider = ttk.Combobox(grid, values=[logic.shown_name(one) for one in self.choices], width=18)
            model = ttk.Combobox(grid, width=26)
            effort = ttk.Combobox(grid, width=8)
            for column, (widget, value) in enumerate(zip((provider, model, effort),
                                                         (logic.shown_name(form["instanceId"]),
                                                          logic.shown_name(form["model"]), form["effort"])), 1):
                widget.set(value)
                widget.grid(row=line, column=column, sticky="ew", padx=(0, 10), pady=(14, 0))
                widget.bind("<<ComboboxSelected>>", lambda e, k=name: self.changed(k, e.widget), add="+")
                widget.bind("<KeyRelease>", lambda e, k=name: self.changed(k, e.widget), add="+")
            label(grid, logic.ROLE_HELP[name], "Muted.TLabel").grid(row=line + 1, column=1, columnspan=3, sticky="ew")
            self.fields[name] = (provider, model, effort)
            self.suggest(name)
            if name in logic.TIMEOUTS:
                more = ttk.Frame(grid)
                more.grid(row=line + 2, column=1, columnspan=3, sticky="w", pady=(4, 0))
                ttk.Label(more, text="Time limit", style="Muted.TLabel").pack(side="left", padx=(0, 6))
                limit = ttk.Combobox(more, width=16, values=logic.TIME_SUGGESTIONS)
                limit.set((role or {}).get("timeout", logic.TIMEOUTS[name]))
                limit.pack(side="left", padx=(0, 16))
                ttk.Label(more, text="Access", style="Muted.TLabel").pack(side="left", padx=(0, 6))
                access = choice(more, logic.ACCESS_CHOICES, (role or {}).get("runtimeMode", "full-access"), 16)
                access.pack(side="left")
                self.extras[name] = (limit, access)
        label(parent, logic.TIME_LIMIT_HELP, "Muted.TLabel").pack(fill="x", pady=(16, 0))
        subheading(parent, "When AUDIT looks", "AUDIT is a second review after CHECK, by a worker that did not build "
                                             "the change.")
        self.audit = tk.StringVar(value=self.cfg.get("audit", "risk"))
        for value, (title, explain) in logic.AUDIT_CHOICES.items():
            ttk.Radiobutton(parent, text=title, value=value, variable=self.audit,
                            command=self.audit_changed).pack(anchor="w")
            label(parent, explain, "Muted.TLabel").pack(fill="x", padx=(26, 0))
        self.message = label(parent, "")
        self.message.pack(fill="x", pady=(16, 4))
        label(parent, "With any access other than Full access, a worker nobody is watching can stop at a permission "
                      f"question.\n“{logic.shown_name(logic.CLEAN_INSTANCE)}” is a separate, clean Claude profile for the "
                      "Orchestrator; the Orchestrator step sets it up, with an instance of its own in T3 for "
                      "each KazT3 folder.", "Muted.TLabel").pack(fill="x")
        self.collect()
        self.validate()

    def suggest(self, name):
        provider, model, _ = self.fields[name]
        model.configure(values=[logic.shown_name(one) for one in self.offered(name)])
        self.suggest_effort(name)
        if name in logic.OPTIONAL_ROLES:  # an empty provider leaves the role out
            provider.configure(values=["", *map(logic.shown_name, self.choices)])

    def models(self, instance):
        """What T3 offers for this provider, read once for each while the page is open."""
        if instance not in self.known:
            self.known[instance] = logic.t3_models(self.app.env, instance, self.choices)
        return self.known[instance]

    def chosen(self, name):
        """(provider, model) of a role by their real ids; the fields show them in a readable form."""
        provider, model, _ = self.fields[name]
        instance = logic.real_name(provider.get(), self.choices, self.saved)
        return instance, logic.real_name(model.get(), self.offered(name, instance), self.saved)

    def offered(self, name, instance=None):
        instance = instance or logic.real_name(self.fields[name][0].get(), self.choices, self.saved)
        return list(self.models(instance)) or logic.MODEL_SUGGESTIONS.get(logic.driver_of(instance, self.choices), [])

    def effort_choices(self, name):
        instance, model = self.chosen(name)
        return logic.effort_choices(self.models(instance), model, logic.driver_of(instance, self.choices))

    def suggest_effort(self, name):
        self.fields[name][2].configure(values=self.effort_choices(name)[1])

    def changed(self, name, widget):
        provider, model, effort = self.fields[name]
        if widget is provider:
            self.suggest(name)
            offered = self.offered(name)
            instance, chosen = self.chosen(name)
            if not instance:
                model.set("")
                effort.set("")
            elif offered and instance in self.choices and chosen not in offered:
                model.set(logic.shown_name(offered[0]))  # a model of the previous provider would not run
                effort.set("")
        if widget is not effort:
            self.suggest_effort(name)
            instance, chosen = self.chosen(name)
            if chosen in self.models(instance) and effort.get() not in self.effort_choices(name)[1]:
                effort.set("")  # this model does not have it
        self.collect()
        self.validate()

    def audit_changed(self):
        self.collect()
        self.validate()

    def validate(self):
        problems = self.problems()
        self.message.configure(text="\n".join(problems) if problems else
                               "BUILD and CHECK are on different providers, as they must be.",
                               style="needs_you.TLabel" if problems else "ok.TLabel")

    def collect(self):
        roles = {}
        for name, (provider, model, effort) in self.fields.items():
            instance, chosen = self.chosen(name)
            form = {"instanceId": instance, "model": chosen, "effort": effort.get(),
                    "effort_option": self.effort_choices(name)[0]}
            if name in logic.OPTIONAL_ROLES and not form["instanceId"].strip():
                continue
            if name in self.extras:
                limit, access = self.extras[name]
                form.update(timeout=limit.get(), access=chosen_key(access, logic.ACCESS_CHOICES))
            roles[name] = logic.role_from_form(name, form, self.choices, self.cfg["roles"].get(name))
        self.cfg["roles"] = roles
        self.cfg["audit"] = self.audit.get()

    def problems(self):
        return logic.role_problems(self.cfg["roles"], self.choices, self.cfg.get("audit", "risk"))


class RulesSection(Section):
    def build(self, parent):
        heading(parent, "Rules and switches", "The defaults are safe. Change what your project needs.")
        lists = row(parent)
        lists.columnconfigure((0, 1), weight=1, uniform="lists")
        self.boxes = {}
        for column, (key, title, explain) in enumerate((
                ("protected", "Protected files", "A change that touches these is not accepted. One per line."),
                ("never_publish", "Words never to publish",
                 "These must not appear in changes, messages or branch names. One per line."))):
            cell = ttk.Frame(lists)
            cell.grid(row=0, column=column, sticky="nsew", padx=(0, 12))
            label(cell, title, "Head.TLabel").pack(fill="x")
            label(cell, explain, "Muted.TLabel").pack(fill="x", pady=(0, 6))
            box = text_box(cell, 4, mono=True)
            box.pack(fill="x", side="bottom")
            put(box, "\n".join(self.cfg.get(key) or []))
            self.boxes[key] = box
        subheading(parent, "Shared folders", logic.SHARED_HELP)
        kept = self.cfg.get("shared_areas") or []
        # Offered only until the user has decided once; it counts only when the page is accepted.
        self.suggestion = ([] if kept or self.app.setup["confirmed"].get("shared")
                           else logic.shared_suggestions(self.cfg.get("project"), self.cfg.get("target")))
        self.shared = text_box(parent, 3, mono=True)
        self.shared.pack(fill="x")
        put(self.shared, "\n".join(kept or self.suggestion))
        self.shared_note = label(parent, "", "needs_you.TLabel")
        self.shared_note.pack(fill="x")
        if self.suggestion:
            self.shared_note.configure(text=f"Suggested because your project has {', '.join(self.suggestion)}. It "
                                            "counts only once you accept it; clear the box to leave it out.")
        subheading(parent, "Limits")
        self.numbers = {}
        grid = ttk.Frame(parent)
        grid.pack(fill="x")
        limits = self.cfg.get("limits") or {}
        entries = (
            ("max_changed_lines", "Size limit (changed lines)", "A bigger change stops and asks you.",
             self.cfg.get("max_changed_lines"), 1, 100000),
            ("repairs", "Repairs per task", "Times BUILD may try again after a failed check (at most 3).",
             limits.get("repairs"), 0, 3),
            ("starts", "Worker starts per task", "A stop on runaway retries, and so on cost.",
             limits.get("starts"), 1, 100),
            ("parallel", "Tasks at the same time", "Only tasks that change different files run together.",
             self.cfg.get("parallel"), 1, 8))
        for line, (key, title, explain, value, low, high) in enumerate(entries):
            ttk.Label(grid, text=title).grid(row=line, column=0, sticky="w", pady=3)
            spin = ttk.Spinbox(grid, from_=low, to=high, width=8)
            spin.set(value)
            spin.grid(row=line, column=1, sticky="w", padx=12, pady=3)
            ttk.Label(grid, text=explain, style="Muted.TLabel").grid(row=line, column=2, sticky="w")
            self.numbers[key] = spin
        subheading(parent, "Switches")
        self.wait = tk.BooleanVar(value=self.cfg.get("features_wait_for_fixes", False))
        ttk.Checkbutton(parent, text="New features wait while any fix is stuck", variable=self.wait).pack(anchor="w")
        label(parent, "Off: a stuck task is parked alone and everything else continues.",
              "Muted.TLabel").pack(fill="x", padx=(26, 0))

    def collect(self):
        numbers = {key: number(spin.get()) for key, spin in self.numbers.items()}
        self.cfg["max_changed_lines"] = numbers["max_changed_lines"]
        self.cfg["limits"] = {**(self.cfg.get("limits") or {}), "repairs": numbers["repairs"],
                              "starts": numbers["starts"]}
        self.cfg["parallel"] = numbers["parallel"]
        self.cfg["protected"] = logic.lines(get(self.boxes["protected"]))
        self.cfg["never_publish"] = logic.lines(get(self.boxes["never_publish"]))
        self.cfg["features_wait_for_fixes"] = bool(self.wait.get())
        if self.pending():
            self.cfg["shared_areas"] = []
        else:
            self.cfg["shared_areas"] = self.typed_shared()
            if self.suggestion:  # changed by hand, which is a decision too
                self.decided()

    def typed_shared(self):
        return logic.shared_lines(get(self.shared))

    def pending(self):
        """Whether the box still holds a suggestion nobody has accepted."""
        return bool(self.suggestion) and self.typed_shared() == self.suggestion

    def decided(self):
        self.suggestion = []
        self.shared_note.configure(text="")
        self.app.setup["confirmed"]["shared"] = True

    def confirm(self):
        self.cfg["shared_areas"] = self.typed_shared()
        self.decided()

    def decline(self):
        put(self.shared, "")
        self.confirm()

    def problems(self):
        return logic.rule_problems(self.cfg)


class DeliverySection(Section):
    def build(self, parent):
        heading(parent, "Delivery",
                "How finished, checked work reaches your project. KazT3 combines verified tasks into one batch and "
                "publishes it as one pull request, so your automatic builds (CI) run once for all of them.")
        block = logic.merge(self.cfg)["delivery"]

        subheading(parent, "Where to publish", "The remote must already have your target branch.")
        line = row(parent)
        ttk.Label(line, text="Git remote", style="Muted.TLabel").pack(side="left", padx=(0, 8))
        self.remote = ttk.Combobox(line, state="readonly", width=24)
        self.remote.pack(side="left", padx=(0, 8))
        self.remote.set(block["remote"])
        self.remote.bind("<<ComboboxSelected>>", lambda e: self.show_remote())
        button(line, "Look again", self.look)
        self.remote_note = label(parent, "")
        self.remote_note.pack(fill="x", pady=(2, 4))
        line = row(parent)
        ttk.Label(line, text="Branch names start with", style="Muted.TLabel").pack(side="left", padx=(0, 8))
        self.prefix = ttk.Entry(line, width=24, font="KazMono")
        self.prefix.insert(0, block["branch_prefix"])
        self.prefix.pack(side="left")

        subheading(parent, "GitHub CLI", "Opens the pull request and reads the CI results, with its own sign-in.")
        self.gh_note = label(parent, "")
        self.gh_note.pack(fill="x")
        line = row(parent)
        ttk.Label(line, text="Command", style="Muted.TLabel").pack(side="left", padx=(0, 8))
        self.gh = ttk.Entry(line, width=36, font="KazMono")
        self.gh.insert(0, logic.join_command(block["gh"]))
        self.gh.pack(side="left", padx=(0, 8))
        button(line, "Check again", self.check_gh)

        subheading(parent, "When to ask you before publishing")
        self.publish = tk.StringVar(value=self.cfg.get("publish", "batch"))
        for value, text in logic.PUBLISH_CHOICES.items():
            ttk.Radiobutton(parent, text=text, value=value, variable=self.publish).pack(anchor="w")
        line = row(parent, pady=(8, 0))
        ttk.Label(line, text="Tasks in one batch, at most").pack(side="left", padx=(0, 8))
        self.batch = ttk.Spinbox(line, from_=1, to=50, width=6)
        self.batch.set(block["batch_size"])
        self.batch.pack(side="left", padx=(0, 12))
        ttk.Label(line, text="Asking for every task makes each batch one task.",
                  style="Muted.TLabel").pack(side="left")

        subheading(parent, "Check before publishing (optional)",
                   "Run once on the combined tasks before anything leaves your computer. Leave it empty to use the "
                   "project's own test commands, whenever tasks are combined or the target has moved since they were tested.")
        self.before = dict(block["pre_publish"] or {})
        self.check = ttk.Combobox(parent, font="KazMono",
                                  values=logic.check_suggestions(self.cfg, self.app.hints.get("ci_hints", [])))
        self.check.set(logic.join_command(self.before.get("argv")))
        self.check.pack(fill="x")
        line = row(parent)
        ttk.Label(line, text="Time limit in seconds", style="Muted.TLabel").pack(side="left", padx=(0, 8))
        self.seconds = ttk.Entry(line, width=8)
        self.seconds.insert(0, str(self.before.get("timeout", 1800)))
        self.seconds.pack(side="left")

        subheading(parent, "Merging")
        self.merge = tk.BooleanVar(value=bool(self.cfg.get("auto_merge")))
        ttk.Checkbutton(parent, text="Merge routine fixes automatically (off unless you turn it on)",
                        variable=self.merge).pack(anchor="w")
        label(parent, "Routine means a small fix that changes no build, dependency, sign-in, security or database "
                      "files, and that brought a test which fails without it and passes with it. "
                      "KazT3 never deploys anything, but if your project deploys by itself after a merge, "
                      "leave this off.", "Muted.TLabel").pack(fill="x", padx=(26, 0))
        line = row(parent, padx=(26, 0))
        ttk.Label(line, text="Routine: at most").pack(side="left", padx=(0, 8))
        self.lines = ttk.Spinbox(line, from_=0, to=100000, width=8)
        self.lines.set(block["routine"]["max_changed_lines"])
        self.lines.pack(side="left", padx=(0, 8))
        ttk.Label(line, text="changed lines").pack(side="left")
        line = row(parent, padx=(26, 0))
        ttk.Label(line, text="and only").pack(side="left", padx=(0, 12))
        self.kinds = {}
        for kind, title in logic.ROUTINE_KINDS.items():
            self.kinds[kind] = tk.BooleanVar(value=kind in block["routine"]["kinds"])
            ttk.Checkbutton(line, text=title, variable=self.kinds[kind]).pack(side="left", padx=(0, 12))
        line = row(parent)
        ttk.Label(line, text="How pull requests are merged", style="Muted.TLabel").pack(side="left", padx=(0, 8))
        self.method = choice(line, logic.MERGE_METHODS, block["merge_method"], 36)
        self.method.pack(side="left")

        subheading(parent, "Waiting for CI")
        line = row(parent)
        ttk.Label(line, text="If no check appears on a pull request within").pack(side="left", padx=(0, 8))
        self.none_after = ttk.Spinbox(line, from_=0, to=1440, width=6)
        self.none_after.set(block["ci"]["none_after_minutes"])
        self.none_after.pack(side="left", padx=(0, 8))
        ttk.Label(line, text="minutes").pack(side="left")
        label(parent, "KazT3 then treats it as having no checks and asks you whether to merge without them.",
              "Muted.TLabel").pack(fill="x")
        line = row(parent, pady=(10, 4))
        ttk.Label(line, text="When CI fails, run the failed jobs again").pack(side="left", padx=(0, 8))
        self.rerun = ttk.Spinbox(line, from_=0, to=10, width=6)
        self.rerun.set(block["ci"]["rerun_failed"])
        self.rerun.pack(side="left", padx=(0, 8))
        ttk.Label(line, text="time(s) before anyone tries to fix them").pack(side="left")
        label(parent, "CI checks that must pass, one name per line. Empty means every check.",
              "Muted.TLabel").pack(fill="x", pady=(6, 4))
        self.required = text_box(parent, 3, mono=True)
        self.required.pack(fill="x")
        put(self.required, "\n".join(block["ci"]["required_checks"]))
        self.remotes = []
        self.look()
        self.check_gh()

    def look(self):
        self.remotes = logic.remote_list(self.cfg.get("project"))
        self.remote.configure(values=[name for name, _ in self.remotes])
        self.remote.set(logic.chosen_remote(self.remotes, self.remote.get()))
        self.show_remote()

    def show_remote(self):
        tone, text = logic.remote_state(self.remotes, self.remote.get())
        self.remote_note.configure(text=text, style=tone + ".TLabel")

    def check_gh(self):
        try:
            argv = logic.split_command(self.gh.get()) or ["gh"]
        except SetupError as exc:
            return self.app.say(str(exc), "error")
        self.gh_note.configure(text="Checking…", style="Muted.TLabel")

        def done(found):
            self.gh_note.configure(text="GitHub CLI: " + found["text"],
                                   style=("ok" if found["state"] == "ready" else "needs_you") + ".TLabel")

        self.app.background(lambda: logic.gh_state(self.app.env, argv), done, "Asking the GitHub CLI…")

    def collect(self):
        block = logic.merge(self.cfg)["delivery"]
        block.update(remote=self.remote.get().strip(), branch_prefix=self.prefix.get().strip(),
                     batch_size=number(self.batch.get()), merge_method=chosen_key(self.method, logic.MERGE_METHODS),
                     gh=logic.split_command(self.gh.get()) or ["gh"],
                     pre_publish=logic.pre_publish_from_text(self.check.get(), self.seconds.get(), self.before))
        block["routine"].update(max_changed_lines=number(self.lines.get()),
                                kinds=[kind for kind, wanted in self.kinds.items() if wanted.get()])
        block["ci"].update(rerun_failed=number(self.rerun.get()), required_checks=logic.lines(get(self.required)),
                           none_after_minutes=number(self.none_after.get()))
        self.cfg.update(delivery=block, publish=self.publish.get(), auto_merge=bool(self.merge.get()))

    def problems(self):
        chosen = logic.merge(self.cfg)["delivery"]["remote"]
        return logic.delivery_problems(self.cfg) + logic.remote_problems(self.remotes, chosen)


class ScoutBox(ttk.Frame):
    """How many drafts still lack details, and what SCOUT has proposed. It never starts a worker."""

    def __init__(self, app, parent, cfg, resized=lambda: None):
        super().__init__(parent)
        self.app, self.cfg, self.proposal, self.resized = app, cfg, None, resized

    def refresh(self):
        """Fill the box, or leave it empty when there is nothing to say."""
        for child in self.winfo_children():
            child.destroy()
        self.proposal = None
        try:
            drafts, lacking = logic.draft_gaps(Path(self.cfg["home"]) / "tasks.csv")
        except (TaskError, KeyError):
            drafts = 0
        if not drafts:
            self.configure(height=1)
            return self.resized()
        label(self, f"Prepare with SCOUT: {lacking} of {drafts} draft(s) lack “Done when” or areas",
              "Head.TLabel").pack(fill="x", pady=(4, 2))
        label(self, logic.SCOUT_GUIDE, "Muted.TLabel").pack(fill="x")
        self.latest = label(self, "", "Muted.TLabel")
        self.latest.pack(fill="x", pady=(0, 4))
        line = row(self, pady=(0, 4))
        button(line, "Copy “prepare the list”", self.copy)
        self.open_button = button(line, "Open the proposal", self.open)
        self.open_button.state(["disabled"])
        self.resized()
        settings = logic.settings_path(self.cfg["home"])
        if not settings.is_file():
            self.latest.configure(text="Say it once setup is finished.")
            return
        latest, opener = self.latest, self.open_button

        def done(result):
            if not latest.winfo_exists():
                return
            if not result.ok:
                latest.configure(text=f"What SCOUT has done is not known. {result.problem}", style="needs_you.TLabel")
            else:
                found = logic.scout_view(result.data)
                self.proposal = found["proposal"]
                latest.configure(text=found["line"])
                opener.state(["!disabled"] if self.proposal else ["disabled"])
            self.resized()

        self.app.background(lambda: self.app.helper("scout-status", settings=settings), done, "Reading the record…")

    def copy(self):
        self.app.clipboard(logic.SCOUT_PHRASE)
        self.app.say("Copied. Paste it into the Orchestrator thread in T3.", "ok")

    def open(self):
        if self.proposal:
            open_file_or_folder(self.app, self.proposal)


class ListSection(Section):
    """Get a task list: start from the example, or bring your own and clear what blocks it."""

    def build(self, parent):
        heading(parent, "Your task list",
                "Import the list you already have (a Markdown table or list, or a CSV), or start from the example. "
                "Your original file is only read. Every imported task is a draft until you confirm it. Once setup is "
                "finished, importing again only adds what your list does not have yet.")
        line = row(parent)
        button(line, "Import a list…", self.choose)
        button(line, "Start from the example", self.example)
        self.replace_button = ttk.Button(line, text="Replace the whole list…", command=self.choose_replacement)
        button(line, "Confirm all that are ready", self.confirm_all, side="right", padx=0)
        self.imported = label(parent, "", "ok.TLabel")
        self.scout = ScoutBox(self.app, parent, self.cfg)
        self.scout.pack(fill="x", pady=(4, 0))
        self.headline = label(parent, "", "Head.TLabel")
        self.headline.pack(fill="x", pady=(8, 0))
        self.blocking = label(parent, "", "needs_you.TLabel")
        self.blocking.pack(fill="x")
        self.table = Table(parent, [("kind", "Kind", 60, False), ("order", "Order", 60, False),
                                    ("state", "State", 80, False), ("why", "What stops it", 330, True)],
                           10, tree=("Task", 300), scale=self.app.scale)
        self.table.pack(fill="x", pady=6)
        self.table.view.bind("<<TreeviewSelect>>", lambda e: self.pick())
        self.why = label(parent, "Select a task to see everything about it and edit it.", "Muted.TLabel")
        self.why.pack(fill="x", pady=4)
        self.form = TaskForm(parent)
        self.form.pack(fill="x")
        line = row(parent, pady=(8, 0))
        button(line, "Save this row", self.save_row)
        button(line, "Split…", self.split)
        button(line, "Drop", self.drop)
        self.report, self.rows = None, {}
        self.show_replace()
        if self.path().is_file():
            self.app.attempt(lambda: self.show(logic.analyse_list(self.path())))

    def path(self):
        return Path(self.cfg.get("home") or ".") / "tasks.csv"

    def finished(self):
        return bool(self.cfg.get("home")) and logic.settings_path(self.cfg["home"]).is_file()

    def recording(self):
        return logic.recording(self.cfg, logic.instance_choices(self.app.env))

    def show_replace(self):
        """Replacing is a separate choice only where importing means adding."""
        if self.finished() and self.path().is_file():
            self.replace_button.pack(side="left", padx=(0, 8))
        else:
            self.replace_button.pack_forget()

    def show(self, report, keep=""):
        self.report = report
        tasks = logic.tasklist.load(self.path())
        self.rows = {r["id"]: r for r in logic.report_rows(report, tasks)}
        summary = logic.report_summary(report)
        self.headline.configure(text=summary["headline"])
        skipped = "".join(f"\nNot imported: {s}." for s in summary["skipped"])
        self.blocking.configure(text=summary["blocking"] + skipped)
        self.table.clear()
        groups = set()
        for item in self.rows.values():
            group = "group:" + item["group"]
            if group not in groups:
                groups.add(group)
                count = summary["counts"][item["group"]]
                self.table.view.insert("", "end", iid=group, text=f"{item['group_name']} ({count})", open=True,
                                       tags=("group",))
            self.table.view.insert(group, "end", iid=item["id"], text=f"{item['id']}  {item['title']}",
                                   values=(item["kind"], item["order"], item["state"], "; ".join(item["reasons"])))
        if keep in self.rows:
            self.table.view.selection_set(keep)
            self.table.view.see(keep)
        else:
            self.form.load(None)
        self.show_replace()
        self.scout.refresh()
        self.app.refresh_marks()

    def chosen(self):
        key = self.table.selected()
        if key not in self.rows:
            raise SetupError("Select a task in the table first.")
        return key

    def pick(self):
        item = self.rows.get(self.table.selected())
        if not item:
            return
        self.form.load(item)
        reasons = "; ".join(item["reasons"]) or "nothing"
        note = f"\nFrom your list: {item['note']}" if item["note"] else ""
        self.why.configure(text=f"{item['id']} is stopped by: {reasons}.{note}")

    def ask_source(self):
        return filedialog.askopenfilename(
            parent=self.app.root, title="Choose your task list",
            filetypes=[("Task lists", "*.md *.markdown *.csv *.tsv *.txt"), ("All files", "*.*")])

    def choose(self):
        source = self.ask_source()
        if source:
            self.app.attempt(lambda: self.import_file(source))

    def choose_replacement(self):
        source = self.ask_source()
        if source:
            self.app.attempt(lambda: self.replace_file(source))

    def import_file(self, source):
        """Add to the list where the helper can; before that, a first or replacing import."""
        if not self.path().is_file():
            return self.take_over(source, replace=False)
        if not self.finished():
            if self.app.confirm("Replace the list?", "Replace the current task list with this one? A copy of the "
                                                     "current list is kept beside it."):
                self.take_over(source, replace=True)
            return None
        headline, said = logic.merge_list(self.cfg, source, self.app.helper)
        line_or_nothing(self.imported, said, self.headline)
        self.show(logic.analyse_list(self.path()), keep=self.table.selected())
        self.app.say(f"Imported: {headline} Your original file was not changed.", "ok")

    def replace_file(self, source):
        if self.app.confirm("Replace the whole list?",
                            "Every task now in KazT3's list is taken out, and the list in this file takes its place. "
                            "What you edited or confirmed here is not carried over; a dated copy of the old list is "
                            "kept beside it.\n\nTo add only what is new, choose No and use “Import a list…”."):
            self.take_over(source, replace=True)

    def take_over(self, source, replace):
        report = logic.import_list(source, self.cfg["home"], replace)
        line_or_nothing(self.imported, "", self.headline)
        self.show(report)
        self.app.say(f"Imported. Saved as {self.path()}. Your original file was not changed.", "ok")

    def example(self):
        def act():
            logic.start_from_example(self.cfg["home"])
            self.show(logic.analyse_list(self.path()))
            self.app.say("The example list is in place. Edit it here, or bring your own in with "
                         + ("“Replace the whole list…”." if self.finished() else "“Import a list…”."), "ok")

        self.app.attempt(act)

    def save_row(self):
        def act():
            key = self.chosen()
            form = self.form.values()
            with self.recording() as cfg:
                said = self.app.save_form(cfg, key, form)
            self.show(logic.analyse_list(self.path()), keep=key)
            self.app.say(said or "Nothing to change.", "ok")

        self.app.attempt(act)

    def split(self):
        def act():
            key = self.chosen()
            text = self.app.ask_lines("Split " + key, "Write the title of each part on its own line, in the order "
                                                      "they must be done.", self.rows[key]["title"] + "\n")
            if text is not None:
                self.show(logic.split_row(self.path(), key, text))
                self.app.say(f"{key} was split. Give each part its own “Done when”.", "ok")

        self.app.attempt(act)

    def drop(self):
        def act():
            key = self.chosen()
            if self.app.confirm("Drop task", f"Remove {key} from this list? Your original file is not changed, and "
                                             "a copy of the current list is kept."):
                self.show(logic.drop_row(self.path(), key))
                self.app.say(f"{key} was dropped.", "ok")

        self.app.attempt(act)

    def confirm_all(self):
        def act():
            if not self.report:
                raise SetupError("Import a list or start from the example first.")
            count = len(self.report["groups"]["ready_after_confirm"])
            if count and not self.app.confirm("Confirm tasks", f"Mark {count} task(s) as ready to run? Read their "
                                                               "“Done when” and areas first."):
                return
            try:
                with self.recording() as cfg:
                    report = logic.confirm_recorded(cfg, self.report, self.app.helper)
            except SetupError:
                self.show(logic.analyse_list(self.path()))  # some may have been confirmed before the refusal
                raise
            self.show(report)
            self.app.say("Confirmed.", "ok")

        self.app.attempt(act)

    def problems(self):
        if not self.path().is_file():
            return ["Import your list or start from the example."]
        try:
            logic.tasklist.load(self.path())
        except TaskError as exc:
            return exc.problems
        return []


class OrchestratorSection(Section):
    def build(self, parent):
        heading(parent, "The Orchestrator",
                "One AI session in T3 that passes work to the others. These are its setup steps: the buttons do "
                "what can be done safely from here, and each change to T3 is shown to you before it happens.")
        if logic.uses_clean_profile(self.cfg):
            line = row(parent)
            ttk.Label(line, text="Profile folder", style="Muted.TLabel").pack(side="left", padx=(0, 8))
            self.profile = ttk.Entry(line)
            self.profile.pack(side="left", fill="x", expand=True, padx=(0, 8))
            self.profile.insert(0, self.setup["profile"] or str(logic.default_profile(self.app.env)))
            self.profile.bind("<FocusOut>", lambda e: self.keep_profile())
            button(line, "Browse…", self.browse)
        else:
            self.profile = None
        self.list = ttk.Frame(parent)
        self.list.pack(fill="x")
        button(row(parent, pady=(10, 0)), "Check again", self.show)
        self.show()

    @property
    def setup(self):
        return self.app.setup

    def browse(self):
        chosen = filedialog.askdirectory(parent=self.app.root, title="Choose a new folder for the profile")
        if chosen:
            self.profile.delete(0, "end")
            self.profile.insert(0, str(Path(chosen)))
            self.keep_profile()

    def keep_profile(self):
        value = self.profile.get().strip().strip('"')
        if value and value != self.setup["profile"]:
            self.setup["profile"] = value
            self.app.save_progress()
            self.show()

    def show(self):
        for child in self.list.winfo_children():
            child.destroy()
        self.steps = logic.orchestrator_steps(self.app.env, self.cfg, self.setup)
        for number, step in enumerate(self.steps, 1):
            ttk.Separator(self.list).pack(fill="x", pady=(10, 8))
            line = row(self.list, pady=0)
            ttk.Label(line, text=MARKS[step["state"]], style=step["state"] + ".TLabel", width=3).pack(side="left",
                                                                                                     anchor="n")
            body = ttk.Frame(line)
            body.pack(side="left", fill="x", expand=True)
            label(body, f"{number}. {step['title']}: {logic.STATE_WORDS[step['state']].lower()}",
                  "Head.TLabel").pack(fill="x")
            label(body, step["detail"], "Muted.TLabel").pack(fill="x", pady=(2, 4))
            if step["actions"]:
                buttons = row(body, pady=0)
                for key, text in step["actions"]:
                    button(buttons, text, lambda k=key: self.act(k))
        self.app.orchestrator_state = "ready" if logic.orchestrator_ready(self.steps) else "needs_you"
        self.app.refresh_marks()

    def act(self, key):
        self.app.attempt(lambda: self.perform(key))

    def perform(self, key):
        env, home = self.app.env, self.cfg["home"]
        profile = self.setup["profile"] or str(logic.default_profile(env))
        if key.startswith("confirm:"):
            name = key.split(":", 1)[1]
            self.setup["confirmed"][name] = profile if name == "signed_in" else True
            self.app.save_progress()
        elif key == "copy_instructions":
            self.app.say(f"Copied to {logic.install_instructions(home)}.", "ok")
        elif key == "create_profile":
            written = logic.create_profile(profile, env, self.setup)
            self.app.save_progress()
            self.app.say(f"Profile settings written to {written}.", "ok")
        elif key == "copy_signin":
            self.app.clipboard(logic.signin_command(profile))
            self.app.say("Sign-in command copied. Paste it into a new PowerShell window.", "ok")
        elif key == "copy_provider":
            instance = logic.clean_instance(env, home)
            self.app.clipboard(json.dumps({instance: logic.provider_entry(home, profile, instance)}, indent=2))
            self.app.say("Copied the values: driver, name, profile folder, launch arguments and variables.", "ok")
        elif key == "add_provider":
            change = logic.add_provider_instance(env, home, profile)
            if self.app.confirm_change("Change T3's settings", change, "Add it to T3"):
                instance = logic.clean_instance(env, home)
                logic.add_provider_instance(env, home, profile, apply=True)
                # The settings name the instance this folder really has, which is not always the plain id.
                self.cfg["roles"]["orchestrator"]["instanceId"] = instance
                self.app.save_progress()
                self.app.say("Added. Start T3 again; it then appears under Settings, then Providers.", "ok")
        elif key == "add_project":
            change = logic.register_project(env, home)
            if self.app.confirm_change("Add a project to T3", change, "Add the project"):
                return self.add_project()
        elif key == "copy_message":
            self.app.clipboard(logic.first_message(home, self.cfg))
            self.app.say("First message copied. Paste it into the Orchestrator thread.", "ok")
        self.show()

    def add_project(self):
        def done(said):
            self.setup["confirmed"]["project_added"] = True
            self.app.save_progress()
            self.app.say(said.splitlines()[-1], "ok")
            self.show()

        self.app.background(lambda: logic.register_project(self.app.env, self.cfg["home"], apply=True), done,
                            "Asking T3 to add the project…")


# ---------------------------------------------------------------- the setup wizard

STEPS = (("parts", "Check this computer", PartsSection), ("project", "Your project", ProjectSection),
         ("home", "KazT3 folder", HomeSection), ("tests", "Tests", TestsSection),
         ("workers", "Workers", WorkersSection), ("rules", "Rules", RulesSection),
         ("delivery", "Delivery", DeliverySection),
         ("tasks", "Task list", ListSection), ("orchestrator", "Orchestrator", OrchestratorSection))
PRIMARY = {"parts": "Continue", "project": "Use this project", "home": "Create folder and continue",
           "tests": "Confirm these tests", "workers": "Use these workers", "rules": "Use these rules",
           "delivery": "Use these delivery settings",
           "tasks": "Use this list", "orchestrator": "Finish setup"}


class Wizard(ttk.Frame):
    def __init__(self, app, start=0, revisit=False):
        super().__init__(app.body)
        self.app, self.index, self.section = app, start, None
        self.reached = len(STEPS) - 1 if revisit else start
        side = tk.Frame(self, background=SHELL, width=int(225 * app.scale))
        side.pack(side="left", fill="y")
        side.pack_propagate(False)
        tk.Label(side, text="Setup", font="KazHead", background=SHELL, foreground=MUTED, anchor="w").pack(
            fill="x", padx=18, pady=(18, 8))
        self.marks = []
        for index, _ in enumerate(STEPS):
            item = tk.Button(side, anchor="w", relief="flat", borderwidth=0, background=SHELL, foreground=INK,
                             activebackground=SOFT, padx=18, pady=7, cursor="hand2", font="TkDefaultFont",
                             command=lambda i=index: self.app.attempt(lambda: self.jump(i)))
            item.pack(fill="x")
            self.marks.append(item)
        right = ttk.Frame(self)
        right.pack(side="left", fill="both", expand=True)
        foot = ttk.Frame(right, padding=(28, 12))
        foot.pack(side="bottom", fill="x")
        ttk.Separator(right).pack(side="bottom", fill="x")
        self.primary = button(foot, "", self.advance, "Primary.TButton", side="right", padx=0)
        self.back = button(foot, "Back", lambda: self.app.attempt(lambda: self.jump(self.index - 1)), side="right")
        self.holder = ttk.Frame(right)
        self.holder.pack(fill="both", expand=True)
        self.show(start)
        if app.parts is None and start:  # so the first step shows its real state
            app.background(lambda: logic.prerequisites(app.env), self.parts_known, "Looking at this computer…")

    def parts_known(self, items):
        self.app.parts = items
        self.refresh_marks()

    @property
    def key(self):
        return STEPS[self.index][0]

    def show(self, index):
        self.index = index
        self.reached = max(self.reached, index)
        for child in self.holder.winfo_children():
            child.destroy()
        self.app.generation += 1
        page = ScrollPage(self.holder)
        page.pack(fill="both", expand=True)
        key, _, kind = STEPS[index]
        self.section = None
        self.section = kind(self.app, page.inner, self.app.cfg)
        text = PRIMARY[key]
        if key == "home" and self.app.cfg.get("home") and Path(self.app.cfg["home"]).is_dir():
            text = "Use this folder"
        self.primary.configure(text=text, command=self.advance)
        self.back.state(["disabled"] if index == 0 else ["!disabled"])
        self.refresh_marks()

    def jump(self, index):
        if not 0 <= index < len(STEPS):
            return
        if index > self.reached:
            self.app.say("Finish the steps before it first.", "warn")
            return
        if self.key != "home":  # a folder counts only once it is confirmed with the main button
            self.section.collect()
        self.app.save_progress()
        self.app.say("")
        self.show(index)

    def states(self):
        cfg, app = self.app.cfg, self.app
        parts = "not_set_up" if app.parts is None else (
            "ready" if all(p["state"] == "ready" for p in app.parts) else "needs_you")
        done = app.setup["confirmed"]
        tasks = "not_set_up"
        listed = Path(cfg.get("home") or ".") / "tasks.csv"
        if cfg.get("home") and listed.is_file():
            try:
                drafts = any(t["state"] == "draft" for t in logic.tasklist.load(listed).values())
                tasks = "needs_you" if drafts else "ready"
            except TaskError:
                tasks = "needs_you"
        workers = "not_set_up"
        if cfg.get("roles"):
            choices = logic.instance_choices(app.env)
            workers = "needs_you" if logic.role_problems(cfg["roles"], choices) else "ready"
        return {"parts": parts, "project": "ready" if cfg.get("project") else "not_set_up",
                "home": "ready" if cfg.get("home") and Path(cfg["home"]).is_dir() else "not_set_up",
                "tests": "not_set_up" if not cfg.get("checks") else
                         "needs_you" if logic.test_problems(cfg) else "ready",
                "workers": workers, "rules": "ready" if done.get("rules") else "not_set_up",
                "delivery": "not_set_up" if not done.get("delivery") else
                            "needs_you" if logic.delivery_problems(cfg) else "ready",
                "tasks": tasks, "orchestrator": app.orchestrator_state}

    def refresh_marks(self):
        states = self.states()
        for index, (item, (key, title, _)) in enumerate(zip(self.marks, STEPS)):
            state = states[key]
            current = index == self.index
            item.configure(text=f"{MARKS[state]}   {index + 1}. {title}", background=SOFT if current else SHELL,
                           foreground=BRAND if current else TONES[state] if state == "needs_you" else INK,
                           font="KazHead" if current else "TkDefaultFont")

    def advance(self):
        self.app.attempt(self._advance)

    def _advance(self):
        self.app.say("")
        self.section.collect()
        problems = self.section.problems()
        if problems:
            raise SetupError("\n".join(problems))
        key, app = self.key, self.app
        self.section.confirm()
        if key == "home":
            self.use_home()
        if key in ("rules", "delivery"):
            app.setup["confirmed"][key] = True
        app.setup["confirmed"]["reached"] = max(self.index + 1, app.setup["confirmed"].get("reached", 0))
        app.save_progress()
        if key == "orchestrator":
            return self.finish()
        # Changing a finished setup: save each confirmed step, so leaving early loses nothing.
        # Anything still incomplete is left for Finish to report, so no step can trap the user.
        choices = logic.instance_choices(app.env)
        if (app.cfg.get("home") and logic.settings_path(app.cfg["home"]).is_file()
                and not logic.settings_problems(app.cfg, choices)):
            logic.save_settings(app.cfg, choices)
        self.show(self.index + 1)

    def use_home(self):
        app, home = self.app, Path(self.app.cfg["home"])
        logic.create_home(home, app.cfg["project"], app.env)
        saved = logic.load_settings(home)
        remembered = logic.read_setup(home)
        earlier = saved or (logic.merge(remembered["draft"]) if remembered["draft"] else None)
        if earlier and earlier.get("project") != app.cfg["project"]:
            if not app.confirm("This folder was used before", "This folder holds a KazT3 setup for another "
                               f"project:\n{earlier.get('project')}\n\nUse the folder for the new project anyway?"):
                raise SetupError("Choose another folder.")
            earlier = None
        if earlier:  # keep what was set before, with what was just chosen on top
            for name, value in earlier.items():
                if saved or app.cfg.get(name) == logic.default_settings().get(name):
                    if name not in ("project", "target", "home", "work_dir", "tasks"):
                        app.cfg[name] = value
        app.setup = {**remembered, "confirmed": {**remembered["confirmed"], **app.setup["confirmed"]}}

    def finish(self):
        app = self.app
        choices = logic.instance_choices(app.env)
        path = logic.save_settings(app.cfg, choices)
        if not Path(app.cfg["tasks"]).is_file():
            raise SetupError("There is no task list yet. Go to the Task list step.")
        logic.write_pointer(app.env, app.cfg["home"])
        app.save_progress()  # the answers now live in settings.json

        def done(result):
            if not result.ok or not isinstance(result.data, dict) or result.data.get("ok") is not True:
                problem = result.problem or logic.answer_text(result)
                app.say(f"Your settings are saved, but the check found a problem.\n{problem}", "error")
                return
            runnable = result.data.get("runnable")
            count = ""
            if isinstance(runnable, list):
                count = (f" {len(runnable)} task(s) can start." if runnable else
                         " No task can start yet: confirm your drafts on the Tasks tab, or first tell the "
                         "Orchestrator “prepare the list”.")
            left = "" if app.orchestrator_state == "ready" else (" Some Orchestrator steps on this page are still "
                                                                "open; finish them before you start work.")
            app.say(f"Setup is complete and the check passed.{count}{left} {NO_RUN_BUTTON}{notes_of(result)}", "ok")
            self.primary.configure(text="Open KazT3", command=lambda: app.show_main())

        app.background(lambda: app.helper("check", settings=path), done, "Checking the setup…")


# ---------------------------------------------------------------- the everyday tabs

class Tab(ttk.Frame):
    def __init__(self, app, parent):
        super().__init__(parent)
        self.app = app
        self.build()

    @property
    def cfg(self):
        return self.app.cfg

    def ids(self):
        try:
            return list(logic.tasklist.load(self.cfg["tasks"]))
        except TaskError:
            return []


def notes_of(result):
    """What `check` says the owner should know, as further lines of a message."""
    notes = result.data.get("notes") if isinstance(result.data, dict) else None
    return "".join(f"\n{note}" for note in notes) if isinstance(notes, list) else ""


def ask_helper(app, *commands):
    """One answer per command, in order. Problems are returned, not raised."""
    path = logic.settings_path(app.cfg["home"])
    return [app.helper(command, settings=path) for command in commands]


def first_problem(results):
    return next((r.problem for r in results if r.problem), "")


class OpenNow(ttk.Frame):
    """Providers at their limit, late workers, and what is open with whose move it is."""

    def __init__(self, app, parent, changed):
        super().__init__(parent)
        self.app, self.changed, self.rows = app, changed, []
        self.limits = ttk.Frame(self, height=1)
        self.limits.pack(fill="x")
        self.late = label(self, "", "needs_you.TLabel")
        self.heading = label(self, "Open now", "Head.TLabel")
        self.heading.pack(fill="x", pady=(8, 2))
        self.note = label(self, "", "Muted.TLabel")
        self.note.pack(fill="x")
        self.table = Table(self, [("what", "What", 560, True), ("when", "Last change", 130, False)], 4,
                           tree=("Whose move", 150), scale=app.scale)
        self.table.view.bind("<<TreeviewSelect>>", lambda e: self.pick())
        self.detail = label(self, "", "Muted.TLabel")

    def show(self, upcoming, limits, status, listed=()):
        """Fill from the `next`, `limit` and `status` answers. `listed` workers are shown elsewhere."""
        for child in self.limits.winfo_children():
            child.destroy()
        for one in logic.limit_rows(limits.data if limits.ok else None):
            line = row(self.limits, pady=(4, 0))
            button(line, "Clear…", lambda name=one["provider"]: self.clear(name), side="right", padx=0)
            label(line, f"{logic.shown_name(one['provider'])} is at its limit since {one['since']}: {one['reason']}",
                  "needs_you.TLabel").pack(side="left", fill="x", expand=True, padx=(0, 8))
        notes = logic.late_notes(upcoming.data if upcoming.ok else None, status.data if status.ok else None)
        line_or_nothing(self.late, "Late: " + " ".join(notes) if notes else "", self.heading)
        self.rows = logic.open_rows(upcoming.data, listed) if upcoming.ok else []
        self.table.clear()
        changed = logic.last_changes(self.app.cfg)
        for index, one in enumerate(self.rows):
            self.table.view.insert("", "end", iid=str(index), text=one["who"],
                                   values=(one["what"], logic.when_of(one["what"], changed)))
        self.detail.pack_forget()
        if self.rows:
            self.table.view.configure(height=min(len(self.rows), 5))
            self.table.pack(fill="x", pady=(2, 2))
            self.note.configure(text="Select a line to read more.", style="Muted.TLabel")
            return
        self.table.pack_forget()
        data = upcoming.data if upcoming.ok else None
        mode = data.get("mode") if isinstance(data, dict) else None
        if not upcoming.ok:
            self.note.configure(text=upcoming.problem, style="needs_you.TLabel")
        elif mode in ("paused", "stopped"):
            self.note.configure(text=f"You have {mode} the work, so nothing new starts.", style="needs_you.TLabel")
        else:
            start = data.get("start") if isinstance(data, dict) else None
            text = (f"Nothing waits for anyone. {len(start)} task(s) can start." if start
                    else "Nothing else is open." if listed else "Nothing is open.")
            self.note.configure(text=text, style="Muted.TLabel")

    def pick(self):
        key = self.table.selected()
        if not key:
            return
        one = self.rows[int(key)]
        move = ("Your move: answer in the Orchestrator session in T3." if one["yours"]
                else f"Nothing for you to do. Next: {one['who']}.")
        self.detail.configure(text=f"{one['what']}\n{move}\nWhat the Orchestrator is told: {one['next']}")
        self.detail.pack(fill="x")

    def clear(self, provider):
        def act():
            if not self.app.confirm("Clear the limit", f"Can {logic.shown_name(provider)} work again? KazT3 will give it work again."):
                return
            said = logic.clear_limit(self.app.cfg, provider, self.app.helper)
            self.changed()
            self.app.say(said, "ok")

        self.app.attempt(act)


class GuideTab(Tab):
    """From a finished setup to running work: every step with where it stands now and a way to get there."""

    def build(self):
        self.page = ScrollPage(self, stretch=True)
        self.page.pack(fill="both", expand=True)
        inner = self.page.inner
        line = row(inner, pady=0)
        label(line, "Guide", "Title.TLabel", wrap=False).pack(side="left")
        button(line, "Check again", self.refresh, side="right", padx=0)
        label(inner, "How to get from here to running work. Each step shows where it stands on this computer. "
                     + NO_RUN_BUTTON, "Muted.TLabel").pack(fill="x", pady=(6, 8))
        self.list = ttk.Frame(inner)
        self.list.pack(fill="x")
        ttk.Separator(inner).pack(fill="x", pady=(12, 8))
        label(inner, "What to say to the Orchestrator", "Head.TLabel").pack(fill="x")
        label(inner, "Plain words work; these are examples. Click one to copy it.", "Muted.TLabel").pack(fill="x",
                                                                                                        pady=(0, 4))
        for words, meaning in logic.SAY:
            line = row(inner, pady=1)
            ttk.Button(line, text=words, style="Link.TButton",
                       command=lambda text=words: self.copy(text)).pack(side="left")
            label(line, meaning, "Muted.TLabel").pack(side="left", fill="x", expand=True, padx=(12, 0))
        self.steps = []
        self.refresh()

    def refresh(self):
        self.draw(None)

        def done(results):
            self.draw(results[0].data if results[0].ok else None)

        self.app.background(lambda: ask_helper(self.app, "status"), done, "Reading the record…")

    def draw(self, status):
        for child in self.list.winfo_children():
            child.destroy()
        self.steps = logic.guide(self.app.env, self.cfg, self.app.setup, status)
        for number, item in enumerate(self.steps, 1):
            line = row(self.list, pady=6)
            ttk.Label(line, text=MARKS[item["state"]], style=item["state"] + ".TLabel", width=3).pack(side="left",
                                                                                                    anchor="n")
            body = ttk.Frame(line)
            body.pack(side="left", fill="x", expand=True)
            label(body, f"{number}. {item['title']}", "Head.TLabel").pack(fill="x")
            label(body, item["detail"]).pack(fill="x")
            actions = row(body, pady=(3, 0))
            if item["go"]:
                text, where = item["go"]
                button(actions, text, lambda where=where: self.app.attempt(lambda: self.go(where)))
            if item["copy"]:
                text, words = item["copy"]
                button(actions, text, lambda words=words: self.copy(words))
        self.page.fit()

    def copy(self, text):
        self.app.clipboard(text)
        self.app.say(f"Copied: {text}", "ok")

    def go(self, where):
        kind, name = where
        if kind == "setup":
            self.app.show_setup(name)
        elif kind == "tab":
            self.app.show_tab(name)
        elif kind == "task":
            self.app.show_task(name)
        elif kind == "new" and self.app.confirm("Set up another project", "Start a new setup for another project? "
                                                "This one stays as it is, and you can open it again from Settings."):
            self.app.new_setup()


class OverviewTab(Tab):
    def build(self):
        self.page = ScrollPage(self, stretch=True)
        self.page.pack(fill="both", expand=True)
        inner = self.page.inner
        line = row(inner, pady=0)
        label(line, "Overview", "Title.TLabel", wrap=False).pack(side="left")
        button(line, "Refresh", self.refresh, side="right", padx=0)
        self.read_at = label(line, "", "Muted.TLabel", wrap=False)
        self.read_at.pack(side="right", padx=(0, 12))
        label(inner, NO_RUN_BUTTON, "Muted.TLabel").pack(fill="x", pady=(6, 2))
        self.cancels = ttk.Frame(inner)  # packed above the run mode only when there is something to stop
        self.mode = label(inner, "", "Head.TLabel")
        self.mode.pack(fill="x", pady=(2, 0))
        self.publishing = label(inner, "")
        self.publishing.pack(fill="x")
        self.note = label(inner, "")
        self.hint = label(inner, "", "needs_you.TLabel")
        self.hint_link = ttk.Button(inner, style="Link.TButton", command=lambda: self.app.show_task(self.hint_task))
        self.hint_task = ""
        self.open_now = OpenNow(self.app, inner, self.refresh)
        self.open_now.pack(fill="x")
        self.batch_area = ttk.Frame(inner)
        self.batch_area.pack(fill="x")
        line = row(self.batch_area, pady=(8, 2))
        label(line, "Batches", "Head.TLabel", wrap=False).pack(side="left")
        self.batch_note = label(line, "", "Muted.TLabel", wrap=False)
        self.batch_note.pack(side="left", padx=(12, 0))
        self.open_pr = button(line, "Open the pull request", self.open_pull_request, side="right", padx=0)
        self.batches = Table(self.batch_area, [("tasks", "Tasks", 200, True), ("stage", "Stage", 130, False),
                                               ("waits", "Waits for", 240, True),
                                               ("changed", "Last change", 130, False)],
                             3, tree=("Batch", 140), scale=self.app.scale)
        self.batches.view.bind("<<TreeviewSelect>>", lambda e: self.pick_batch())
        label(inner, "All tasks", "Head.TLabel").pack(fill="x", pady=(8, 0))
        self.table = Table(inner, [("why", "Why", 460, True), ("changed", "Last change", 130, False)], 10,
                           tree=("Task", 340), scale=self.app.scale)
        self.table.pack(fill="both", expand=True, pady=(4, 0))
        self.table.view.bind("<Double-Button-1>", lambda e: self.open_task())
        label(inner, "Double-click a task to open it on the Tasks tab.", "Muted.TLabel").pack(fill="x", pady=(2, 0))
        self.urls = {}
        self.refresh()

    def open_task(self):
        key = self.table.selected()
        if key in self.ids():
            self.app.show_task(key)

    def refresh(self):
        self.draw([])
        self.show_batches(None, None)
        self.show_cancels([])

        def done(results):
            report, status, upcoming, limits = results
            answers = [r.data for r in (report, status) if r.ok]
            self.draw(answers, logic.blocked_reason(self.cfg, limits.data if limits.ok else None))
            state = status.data if status.ok else None
            text, attention = logic.mode_line(state)
            self.mode.configure(text=text, style="needs_you.TLabel" if attention else "Head.TLabel")
            self.publishing.configure(text=logic.publishing_line(upcoming.data if upcoming.ok else state))
            self.show_batches(report.data if report.ok else None, state)
            cancels = logic.cancel_rows(*[r.data for r in (upcoming, status) if r.ok])
            self.show_cancels(cancels)
            self.open_now.show(upcoming, limits, status, cancels)
            self.read_at.configure(text="Read at " + dt.datetime.now().strftime("%H:%M"))
            problem = first_problem(results)
            if problem and not self.note.cget("text"):
                line_or_nothing(self.note, f"Some of this is not known. {problem}", self.open_now, "needs_you.TLabel")
            self.page.fit()

        self.app.background(lambda: ask_helper(self.app, "report", "status", "next", "limit"), done,
                            "Reading the record…")

    def show_cancels(self, rows):
        for child in self.cancels.winfo_children():
            child.destroy()
        if not rows:
            return self.cancels.pack_forget()
        label(self.cancels, "The Orchestrator must stop these workers", "Head.TLabel").pack(fill="x", pady=(4, 2))
        for one in rows:
            label(self.cancels, one["what"], "needs_you.TLabel").pack(fill="x")
        label(self.cancels, "Whose move: Orchestrator. It is told to do this first at its next step; if it is waiting "
                            "for you, say “Status” to it.", "Muted.TLabel").pack(fill="x", pady=(2, 6))
        self.cancels.pack(fill="x", before=self.mode)

    def show_batches(self, report, status):
        rows = logic.batch_rows(self.cfg, report, status)
        self.batches.clear()
        self.urls = {r["batch"]: r["url"] for r in rows}
        for item in rows:
            self.batches.view.insert("", "end", iid=item["batch"], text=item["batch"],
                                     values=(item["tasks"], item["stage"], item["waits"], item["changed"]))
        if rows:
            self.batches.view.configure(height=min(len(rows), 3))
            self.batches.pack(fill="x")
            self.batch_note.configure(text="")
            self.open_pr.pack(side="right")
        else:
            self.batches.pack_forget()
            self.open_pr.pack_forget()
            self.batch_note.configure(text="None yet. Verified tasks are combined into a batch before publishing.")
        self.open_pr.state(["disabled"])

    def pick_batch(self):
        self.open_pr.state(["!disabled"] if self.urls.get(self.batches.selected()) else ["disabled"])

    def open_pull_request(self):
        url = self.urls.get(self.batches.selected())
        if url:
            webbrowser.open(url)

    def draw(self, answers, blocked=""):
        self.table.clear()
        line_or_nothing(self.note, "", self.open_now)
        try:
            sections = logic.overview(self.cfg, answers, blocked)
            drafts = sum(len(rows) for name, rows in sections if name == "Not confirmed yet")
            startable = any(rows for name, rows in sections if name == "Can start now")
            hint = (f"Nothing can start yet: {drafts} task(s) are still drafts. On the Tasks tab, check each one and "
                    "set its State to ready, or first tell the Orchestrator “prepare the list”."
                    if drafts and not startable and not blocked else "")
            line_or_nothing(self.hint, hint, self.open_now)
            self.hint_task = logic.first_draft(self.cfg) if hint else ""
            if self.hint_task:
                self.hint_link.configure(text=f"Open {self.hint_task} on the Tasks tab →" if drafts == 1 else
                                         f"Open the first draft, {self.hint_task}, on the Tasks tab →")
                self.hint_link.pack(anchor="w", before=self.open_now)
            else:
                self.hint_link.pack_forget()
        except TaskError as exc:
            self.hint_link.pack_forget()
            line_or_nothing(self.note, "The task list has a problem:\n" + "\n".join(exc.problems), self.open_now,
                            "error.TLabel")
            return
        changed = logic.last_changes(self.cfg)
        for heading_text, rows in sections:
            if not rows and heading_text not in ("Can start now", "Needs you"):
                continue
            group = self.table.view.insert("", "end", text=f"{heading_text} ({len(rows)})", tags=("group",),
                                           open=heading_text != "Done")
            for key, title, reason in rows:
                self.table.view.insert(group, "end", iid=key, text=f"{key}  {title}",
                                       values=(reason, changed.get(key, "")))


class TasksTab(Tab):
    def build(self):
        bottom = ttk.Frame(self, padding=(28, 8))  # packed first so the buttons stay visible in a small window
        bottom.pack(side="bottom", fill="x")
        ttk.Separator(self).pack(side="bottom", fill="x")
        self.page = ScrollPage(self, stretch=True)
        self.page.pack(fill="both", expand=True)
        inner = self.page.inner
        line = row(inner, pady=0)
        label(line, "Tasks", "Title.TLabel", wrap=False).pack(side="left")
        button(line, "Refresh", self.refresh, side="right", padx=0)
        button(line, "Import a list…", lambda: self.app.show_setup("tasks"), side="right")
        button(line, "Open the folder", lambda: open_folder(self.cfg["home"]), side="right")
        button(line, "Add a task…", self.add, side="right")
        button(line, "Arrange the list…", self.arrange, side="right")
        self.show_done = tk.BooleanVar(value=False)
        ttk.Checkbutton(line, text="Show finished", variable=self.show_done,
                        command=lambda: self.draw(self.table.selected())).pack(side="right", padx=(0, 12))
        self.note = label(inner, "", "error.TLabel")
        self.note.pack(fill="x")
        self.scout = ScoutBox(self.app, inner, self.cfg, self.page.fit)
        self.scout.pack(fill="x")
        self.answers, self.blocked = [], ""
        self.table = TaskTable(inner, [("task", "Task", 300, True), ("kind", "Kind", 76, False),
                                       ("importance", "Importance", 96, False), ("state", "State", 100, False),
                                       ("changed", "Last change", 128, False),
                                       ("status", "Where it stands", 280, True)],
                               8, scale=self.app.scale, on_select=self.pick)
        self.table.pack(fill="both", expand=True, pady=6)
        self.kept_folder = None
        self.kept = ttk.Button(inner, text="Open its inputs and outputs", style="Link.TButton",
                               command=lambda: open_file_or_folder(self.app, self.kept_folder))
        self.form = TaskForm(inner, fixed_order=True)
        self.form.pack(fill="x")
        line = row(bottom, pady=(0, 4))
        button(line, "Save changes", self.save, "Primary.TButton")
        button(line, "Move up", lambda: self.move(-1))
        button(line, "Move down", lambda: self.move(1))
        button(line, "Mark done", self.done)
        line = row(bottom, pady=0)
        button(line, "Postpone", self.postpone)
        ttk.Label(line, text="until", style="Muted.TLabel").pack(side="left", padx=(0, 6))
        self.until = ttk.Entry(line, width=11)
        self.until.pack(side="left", padx=(0, 6))
        ttk.Label(line, text="YYYY-MM-DD, or empty", style="Muted.TLabel").pack(side="left", padx=(0, 16))
        button(line, "Resume", self.resume)
        button(line, "Skip…", self.skip)
        self.rows = {}
        self.refresh()

    def refresh(self, keep=""):
        keep = keep or (self.table.selected() if self.rows else "")
        self.draw(keep)
        self.scout.refresh()

        def done(results):
            self.answers = [r.data for r in results[:2] if r.ok]
            self.blocked = logic.blocked_reason(self.cfg, results[2].data if results[2].ok else None)
            self.draw(self.table.selected())

        self.app.background(lambda: ask_helper(self.app, "report", "status", "limit"), done, "Reading the record…")

    def draw(self, keep=""):
        self.table.clear()
        try:
            rows = logic.task_rows(self.cfg, self.answers, self.blocked)
        except TaskError as exc:
            self.rows = {}
            # A list that is not there yet has nothing to fix: it is made in the setup.
            step = (logic.NO_LIST_STEP + ' "Import a list…" opens it. Then Refresh.' if isinstance(exc, NoList) else
                    "Open the folder, fix tasks.csv, then Refresh.")
            self.note.configure(text="\n".join(exc.problems) + "\n" + step)
            return
        self.note.configure(text="")
        self.rows = {r["id"]: r for r in rows if self.show_done.get() or r["state"] != "done" or r["id"] == keep}
        for item in self.rows.values():
            self.table.insert(item["id"], {**item, "task": f"{item['id']}  {item['title']}"})
        self.table.draw()
        if keep in self.rows:
            self.table.view.selection_set(keep)
            self.table.view.see(keep)
        else:
            self.form.load(None)
            self.show_kept(None)

    def pick(self):
        task = self.rows.get(self.table.selected())
        self.form.load(task)
        self.show_kept(task)
        if task:
            self.page.reveal(self.form)

    def show_kept(self, task):
        """The link to what the task's workers were given and left: only when a copy of its newest run was kept."""
        self.kept_folder = logic.newest_exchange(self.cfg["home"], task["id"]) if task else None
        if self.kept_folder:
            self.kept.pack(anchor="w", before=self.form)
        else:
            self.kept.pack_forget()

    def chosen(self):
        key = self.table.selected()
        if key not in self.rows:
            raise SetupError("Select a task in the table first.")
        return key

    def change(self, action):
        """Run one edit of the selected task. `action` returns what to tell, or nothing when nothing changed."""
        def act():
            key = self.chosen()
            try:
                said = action(key)
            except SetupError:
                self.refresh(key)  # part of it may have been saved before the refusal
                raise
            self.refresh(key)
            self.app.say(said or "Nothing to change.", "ok")

        self.app.attempt(act)

    def save(self):
        self.change(lambda key: self.app.save_form(self.cfg, key, self.form.values()))

    def add(self):
        def act():
            values, problem = {"kind": "fix"}, ""
            while True:  # a refused task comes back with what was typed, so nothing has to be typed again
                values = self.app.ask_new_task(values, problem)
                if values is None:
                    return
                try:
                    key, said = logic.add_task(self.cfg, values, self.app.helper)
                    break
                except SetupError as exc:
                    problem = str(exc)
            self.refresh(key)
            self.app.say(said, "ok")

        self.app.attempt(act)

    def move(self, direction):
        self.change(lambda key: logic.move_step(self.cfg, key, direction, self.app.helper))

    def arrange(self):
        def act():
            moves = logic.arrangement(logic.tasklist.load(self.cfg["tasks"]))
            if not moves:
                return self.app.say(logic.arrange(self.cfg, self.app.helper), "ok")
            if not self.app.confirm("Arrange the list", f"Give {len(moves)} task(s) a new place? Fixes come first, "
                                    "then unfinished work, then new features; inside each, the more important "
                                    "first. Work under way is not disturbed, and every change is recorded."):
                return
            said = logic.arrange(self.cfg, self.app.helper)
            self.refresh(self.table.selected())
            self.app.say(said, "ok")

        self.app.attempt(act)

    def resume(self):
        self.change(lambda key: logic.resume(self.cfg, key, self.app.helper))

    def done(self):
        self.change(lambda key: self.app.finish_task(self.cfg, key, ask=True))

    def postpone(self):
        self.change(lambda key: logic.postpone(self.cfg, key, self.until.get(), self.app.helper))

    def skip(self):
        def action(key):
            needing = logic.dependents(self.cfg["tasks"], key)
            also = (f" {', '.join(needing)} need(s) it and is left out too. To set aside only {key}, use Postpone."
                    if needing else "")
            if not self.app.confirm("Skip task", f"Leave {key} out until you resume it?{also}"):
                return ""
            return logic.skip(self.cfg, key, bool(needing), self.app.helper)

        self.change(action)


class SettingsTab(Tab):
    def build(self):
        foot = ttk.Frame(self, padding=(28, 10))
        foot.pack(side="bottom", fill="x")
        ttk.Separator(self).pack(side="bottom", fill="x")
        button(foot, "Save changes", self.save, "Primary.TButton", side="right", padx=0)
        button(foot, "Run health check", self.health, side="right")
        button(foot, "Orchestrator setup", lambda: self.app.show_setup("orchestrator"))
        jumps = ttk.Frame(self, padding=(28, 10, 28, 0))
        jumps.pack(side="top", fill="x")
        ttk.Label(jumps, text="Go to", style="Muted.TLabel").pack(side="left", padx=(0, 8))
        self.page = ScrollPage(self)
        self.page.pack(fill="both", expand=True)
        inner = self.page.inner
        heading(inner, "KazT3 folder", self.cfg["home"])
        line = row(inner)
        button(line, "Open the folder", lambda: open_folder(self.cfg["home"]))
        button(line, "Open another KazT3 folder…", self.other)
        button(line, "Set up a new one…", lambda: self.app.new_setup())
        line = row(inner, pady=(10, 0))
        ttk.Label(line, text="Look", style="Muted.TLabel").pack(side="left", padx=(0, 8))
        self.look = ttk.Combobox(line, state="readonly", width=16, values=list(THEME_WORDS.values()))
        self.look.set(THEME_WORDS[logic.read_theme(self.app.env)])
        self.look.pack(side="left")
        self.look.bind("<<ComboboxSelected>>", lambda e: self.app.attempt(self.change_look))
        ttk.Label(line, text="Kazma's colours, by night or by day.", style="Muted.TLabel").pack(side="left", padx=12)
        self.edited = logic.merge(self.cfg)
        self.sections, self.anchors = [], {}
        for title, kind in (("Project", ProjectSection), ("Tests", TestsSection), ("Workers", WorkersSection),
                            ("Rules", RulesSection), ("Delivery", DeliverySection)):
            self.anchor(inner, title)
            self.sections.append(kind(self.app, inner, self.edited))
        self.anchor(inner, "Troubleshooting")
        self.build_debug(inner)
        self.anchor(inner, "Files and removal")
        self.build_places(inner)
        for title in self.anchors:
            button(jumps, title, lambda t=title: self.jump(t), padx=(0, 4))

    def change_look(self):
        choice = next(key for key, words in THEME_WORDS.items() if words == self.look.get())
        self.app.root.after_idle(lambda: self.app.set_theme(choice))  # after this click has finished

    def anchor(self, inner, title):
        line = ttk.Separator(inner)
        line.pack(fill="x", pady=20)
        self.anchors[title] = line

    def jump(self, title):
        self.update_idletasks()
        height = max(self.page.inner.winfo_reqheight(), 1)
        self.page.canvas.yview_moveto(self.anchors[title].winfo_y() / height)

    def build_debug(self, inner):
        heading(inner, "Troubleshooting", "Leave this off unless you are looking for the cause of a problem.")
        self.debug = tk.BooleanVar(value=self.edited.get("debug") is True)
        ttk.Checkbutton(inner, text="Write a debug log", variable=self.debug).pack(anchor="w")
        log = logic.debug_file(self.cfg["home"])
        label(inner, f"{logic.DEBUG_HELP}\n{log}", "Muted.TLabel").pack(fill="x", padx=(26, 0))
        line = row(inner)
        ttk.Button(line, text="Open the debug log", style="Link.TButton",
                   command=lambda: open_file_or_folder(self.app, log)).pack(side="left", padx=(26, 0))
        self.keep_exchanges = tk.BooleanVar(value=self.edited.get("keep_exchanges") is True)
        ttk.Checkbutton(inner, text="Keep every task's input and output",
                        variable=self.keep_exchanges).pack(anchor="w", pady=(10, 0))
        kept = logic.exchanges_folder(self.cfg["home"])
        label(inner, f"{logic.KEEP_HELP}\n{kept}", "Muted.TLabel").pack(fill="x", padx=(26, 0))
        line = row(inner)
        ttk.Button(line, text="Open the folder", style="Link.TButton",
                   command=lambda: open_file_or_folder(self.app, kept)).pack(side="left", padx=(26, 0))

    def build_places(self, inner):
        heading(inner, "Where KazT3 keeps things",
                "Besides the KazT3 folder above, KazT3 keeps these outside your project.")
        for place in logic.kept_places(self.app.env, self.cfg, self.app.setup):
            line = row(inner, pady=6)
            button(line, "Open", lambda p=place["folder"]: open_file_or_folder(self.app, p), side="right", padx=0)
            label(line, place["name"], "Head.TLabel").pack(fill="x")
            label(line, f"{place['path']}\n{place['note']}", "Muted.TLabel").pack(fill="x")
        subheading(inner, "Remove KazT3 from this computer",
                   "Deletes what KazT3 keeps outside your project. You see the exact list and confirm it first. Your "
                   "project and T3's settings are never deleted.")
        button(row(inner), "Remove KazT3…", self.app.remove_kazt3)

    def save(self):
        def act():
            for section in self.sections:
                section.collect()
            self.edited["debug"] = bool(self.debug.get())
            self.edited["keep_exchanges"] = bool(self.keep_exchanges.get())
            rules = next(one for one in self.sections if isinstance(one, RulesSection))
            if rules.pending():  # saving for another reason must not switch this on unseen
                found = ", ".join(rules.suggestion)
                if self.app.confirm("Shared folders", f"Your project has {found}. Let tasks add their own files there "
                                                      "and run at the same time? Existing files there may then not be "
                                                      "changed by them.\n\nNo leaves Shared folders empty."):
                    rules.confirm()
                else:
                    rules.decline()
            path = logic.save_settings(self.edited, logic.instance_choices(self.app.env))
            self.app.cfg = logic.merge(self.edited)
            self.app.save_progress()

            def done(result):
                if result.ok:
                    self.app.say("Saved, and the check passed." + notes_of(result), "ok")
                else:
                    self.app.say(f"Saved, but the check found a problem.\n{result.problem}", "error")

            self.app.background(lambda: self.app.helper("check", settings=path), done, "Checking…")

        self.app.attempt(act)

    def health(self):
        def done(result):
            self.app.say("")
            self.app.show_text("Health check", logic.answer_text(result))

        self.app.background(lambda: self.app.helper("doctor", settings=logic.settings_path(self.cfg["home"]),
                                                    cwd=self.cfg["home"]), done, "Running the health check…")

    def other(self):
        chosen = filedialog.askdirectory(parent=self.app.root, title="Choose a KazT3 folder")
        if chosen:
            self.app.attempt(lambda: self.app.open_home(Path(chosen)))


class LogTab(Tab):
    ALL = "All tasks"

    def build(self):
        self.configure(padding=(28, 18))
        line = row(self, pady=0)
        label(line, "Log", "Title.TLabel", wrap=False).pack(side="left")
        button(line, "Refresh", self.refresh, side="right", padx=0)
        self.mode = tk.StringVar(value="events")
        for value, text in (("time", "Time and cost"), ("events", "Events")):
            ttk.Radiobutton(line, text=text, value=value, variable=self.mode,
                            command=self.switch).pack(side="right", padx=(0, 16))
        self.explain = label(self, "", "Muted.TLabel")
        self.explain.pack(fill="x", pady=(4, 6))
        line = row(self)
        self.task = self.filter(line, "Task", [self.ALL, *self.ids()], 12)
        self.show_kinds = self.filter(line, "Show", list(logic.LOG_VIEWS), 20)
        self.period = self.filter(line, "Since", list(logic.LOG_PERIODS), 14)
        self.note = label(self, "", "Muted.TLabel")
        self.note.pack(fill="x")

        self.events_area = ttk.Frame(self)
        self.detail = text_box(self.events_area, 8)
        self.detail.pack(side="bottom", fill="x", pady=(8, 0))
        self.table = Table(self.events_area, [("time", "When", 140, False), ("task", "Task", 70, False),
                                              ("kind", "What", 110, False), ("summary", "Summary", 500, True)],
                           8, scale=self.app.scale)
        self.table.pack(fill="both", expand=True)
        self.table.view.bind("<<TreeviewSelect>>", lambda e: self.pick())

        self.time_area = ttk.Frame(self)
        self.totals = Table(self.time_area, [("starts", "Worker starts", 130, False), ("minutes", "Minutes", 100, False),
                                             ("late", "Late", 80, False)], 4, tree=("Provider", 260),
                            scale=self.app.scale)
        # packed before the upper table, so a small window shortens that one and keeps the totals
        self.totals.pack(side="bottom", fill="x", pady=(2, 0))
        label(self.time_area, "Per provider", "Head.TLabel").pack(side="bottom", fill="x", pady=(10, 0))
        self.times = Table(self.time_area, [("provider", "Provider", 120, False), ("started", "Started", 140, False),
                                            ("minutes", "Minutes", 70, False), ("result", "Result", 120, False),
                                            ("late", "Late", 180, True)], 8, tree=("Task and role", 220),
                           scale=self.app.scale)
        self.times.pack(fill="both", expand=True)
        self.entries, self.stories = [], {}
        self.switch()

    def filter(self, line, title, values, width):
        ttk.Label(line, text=title, style="Muted.TLabel").pack(side="left", padx=(0, 6))
        box = ttk.Combobox(line, state="readonly", width=width, values=values)
        box.set(values[0])
        box.pack(side="left", padx=(0, 16))
        box.bind("<<ComboboxSelected>>", lambda e: self.refresh())
        return box

    def switch(self):
        events = self.mode.get() == "events"
        shown, hidden = (self.events_area, self.time_area) if events else (self.time_area, self.events_area)
        hidden.pack_forget()
        shown.pack(fill="both", expand=True)
        self.show_kinds.configure(state="readonly" if events else "disabled")
        self.explain.configure(text="What happened, newest first. Select a line to read all of it." if events else
                               "Every worker start: who did it, how long it took, and whether it was over its time "
                               "limit. More starts and minutes mean more cost.")
        self.refresh()

    def chosen_task(self):
        return "" if self.task.get() == self.ALL else self.task.get()

    def refresh(self):
        path = logic.settings_path(self.cfg["home"])
        self.stories = {}
        if self.mode.get() == "time":
            self.draw_time(None)
            args = logic.since_args(self.period.get())
            self.app.background(lambda: self.app.helper("report", *args, settings=path), self.draw_time,
                                "Reading the record…")
            return
        view = self.show_kinds.get()
        args = logic.history_args(self.chosen_task(), view, self.period.get())
        self.draw(None, view)
        self.app.background(lambda: self.app.helper("history", *args, settings=path),
                            lambda result: self.draw(result, view), "Reading the record…")

    def draw(self, result, view):
        data = result.data if result is not None and result.ok else None
        self.entries = logic.log_rows(data, view)
        self.table.clear()
        for index, entry in enumerate(self.entries):
            self.table.view.insert("", "end", iid=str(index), values=(
                entry["time"], entry["task"], entry["kind"], entry["summary"]))
        note, style = "", "Muted.TLabel"
        if result is not None and not result.ok:
            note, style = result.problem, "needs_you.TLabel"
        elif data and len(data.get("events") or []) >= logic.LOG_LIMIT:
            note = f"Only the newest {logic.LOG_LIMIT} entries were read. Choose a task or a later “Since” for others."
        self.note.configure(text=note, style=style)
        put(self.detail, "Select a line for the details." if self.entries else
            "Nothing to show for this choice. Entries appear once the Orchestrator has started work.", readonly=True)

    def pick(self):
        key = self.table.selected()
        if not key:
            return
        entry = self.entries[int(key)]
        put(self.detail, logic.log_detail(entry), readonly=True)
        task = entry["task"]
        # Only the story of one task has the findings in full, so fetch it when a row has findings.
        if self.chosen_task() or not task or not entry["event"].get("findings"):
            return

        def done(result):
            if result.ok:
                self.stories[task] = result.data
            if self.table.selected() == key:
                put(self.detail, logic.log_detail(entry, self.stories.get(task)), readonly=True)

        if task in self.stories:
            return done(logic.Result(True, self.stories[task]))
        path = logic.settings_path(self.cfg["home"])
        self.app.background(lambda: self.app.helper("history", f"--task={task}", settings=path), done,
                            "Reading the record…")

    def draw_time(self, result):
        self.times.clear()
        self.totals.clear()
        if result is None:
            return
        if not result.ok:
            self.note.configure(text=result.problem, style="needs_you.TLabel")
            return
        found = logic.time_cost(result.data, self.chosen_task())
        for one in found["tasks"]:
            count = len(one["rows"])
            group = self.times.view.insert(
                "", "end", text=f"{one['task']}  {count} start{'' if count == 1 else 's'}", open=True,
                tags=("group",), values=("", "", one["minutes"], "", f"{one['late']} late" if one["late"] else ""))
            for start in one["rows"]:
                self.times.view.insert(group, "end", text=start["role"], values=(
                    logic.shown_name(start["provider"]), start["started"], start["minutes"], start["result"], start["late"]))
        self.totals.view.configure(height=min(max(len(found["providers"]), 2), 4))
        for total in found["providers"]:
            self.totals.view.insert("", "end", text=logic.shown_name(total["provider"]),
                                    values=(total["starts"], total["minutes"], total["late"]))
        self.note.configure(text="" if found["tasks"] else "No worker has been started in this period.",
                            style="Muted.TLabel")


class ReliabilityTab(Tab):
    def build(self):
        self.page = ScrollPage(self, stretch=True)
        self.page.pack(fill="both", expand=True)
        inner = self.page.inner
        line = row(inner, pady=0)
        label(line, "Reliability", "Title.TLabel", wrap=False).pack(side="left")
        button(line, "Refresh", self.refresh, side="right", padx=0)
        label(inner, "What is costing time: providers at their limit, work that is late or on hold, and CI checks "
                     "that fail without a reason.", "Muted.TLabel").pack(fill="x", pady=(4, 0))
        self.open_now = OpenNow(self.app, inner, self.refresh)
        self.open_now.pack(fill="x", pady=(8, 0))
        subheading(inner, "Late or on hold")
        self.late_note = label(inner, "", "Muted.TLabel")
        self.late_note.pack(fill="x", pady=(0, 4))
        self.late = Table(inner, [("what", "What", 140, False), ("detail", "Detail", 500, True)],
                          4, tree=("Task", 300), scale=self.app.scale)
        self.late.view.bind("<<TreeviewSelect>>", lambda e: self.pick())
        self.late_detail = label(inner, "")
        self.late_detail.pack(fill="x")
        subheading(inner, "Flaky checks", "Checks that failed and then passed with no change. The worst come first.")
        self.flaky_note = label(inner, "", "Muted.TLabel")
        self.flaky_note.pack(fill="x", pady=(0, 4))
        self.flaky = Table(inner, [("flaky", "Failed, then passed", 150, False),
                                   ("failed", "Really failed", 110, False), ("pending", "Not known yet", 110, False),
                                   ("last", "Last seen", 150, False)],
                           4, tree=("Check", 340), scale=self.app.scale)
        self.rows = []
        self.refresh()

    def refresh(self):
        for table in (self.late, self.flaky):
            table.clear()
            table.pack_forget()
        self.late_detail.configure(text="")

        def done(results):
            status, flaky, upcoming, limits = results
            self.open_now.show(upcoming, limits, status)
            self.draw_late(status)
            self.draw_flaky(flaky)
            self.page.fit()

        self.app.background(lambda: ask_helper(self.app, "status", "flaky", "next", "limit"), done,
                            "Reading the record…")

    def draw_late(self, result):
        if not result.ok:
            self.late_note.configure(text=result.problem, style="needs_you.TLabel")
            return
        self.rows = logic.attention_rows(result.data)
        if self.rows:
            self.late.pack(fill="x", before=self.late_detail)
        for index, (name, what, detail) in enumerate(self.rows):
            self.late.view.insert("", "end", iid=str(index), text=name, values=(what, detail))
        text = "" if self.rows else "Nothing is late or on hold."
        waiting = logic.waiting_count(result.data)
        if waiting:
            text = f"{text} {waiting} task(s) wait for your decision; see “Open now”.".strip()
        self.late_note.configure(text=text, style="Muted.TLabel")

    def draw_flaky(self, result):
        if not result.ok:
            self.flaky_note.configure(text=result.problem, style="needs_you.TLabel")
            return
        rows = logic.flaky_rows(result.data)
        if rows:
            self.flaky.pack(fill="both", expand=True)
        for index, (check, *values) in enumerate(rows):
            self.flaky.view.insert("", "end", iid=str(index), text=check, values=values)
        self.flaky_note.configure(text="" if rows else "No check has failed in CI so far.", style="Muted.TLabel")

    def pick(self):
        key = self.late.selected()
        if key:
            name, what, detail = self.rows[int(key)]
            self.late_detail.configure(text=f"{name} — {what.lower()}. {detail}")


class CleanupTab(Tab):
    def build(self):
        self.configure(padding=(28, 18))
        label(self, "Cleanup", "Title.TLabel", wrap=False).pack(anchor="w")
        label(self, "Removes the private working copies of finished or dropped work. Accepted work is already saved "
                    "in your project's Git, and anything not saved there is kept.",
              "Muted.TLabel").pack(fill="x", pady=(4, 6))
        self.note = label(self, "")
        self.note.pack(fill="x")
        line = ttk.Frame(self)
        line.pack(side="bottom", fill="x", pady=(10, 0))
        self.clean_button = button(line, "Clean up now", self.clean, "Primary.TButton", side="right", padx=0)
        button(line, "Look again", self.preview, side="right")
        self.table = Table(self, [("why", "Why", 560, True)], 16, tree=("Working copy", 320), scale=self.app.scale)
        self.table.pack(fill="both", expand=True, pady=(8, 0))
        self.found = {"remove": []}
        self.preview()

    def preview(self):
        self.clean_button.state(["disabled"])
        path = logic.settings_path(self.cfg["home"])

        def done(result):
            self.draw(result)

        self.app.background(lambda: self.app.helper("clean", "--dry-run", settings=path), done,
                            "Looking at the working copies…")

    def draw(self, result):
        self.table.clear()
        self.found = logic.cleanup_preview(result)
        if not result.ok:
            self.note.configure(text=result.problem, style="needs_you.TLabel")
            return
        if not self.found["understood"]:
            self.note.configure(text="The helper's answer could not be read as a list, so nothing can be removed "
                                     "from here:\n" + logic.answer_text(result), style="needs_you.TLabel")
            return
        for key, title in (("remove", "Would remove"), ("keep", "Kept")):
            group = self.table.view.insert("", "end", text=f"{title} ({len(self.found[key])})", open=True,
                                           tags=("group",))
            for what, why in self.found[key]:
                why = why or ("Finished or dropped; nothing in it would be lost." if key == "remove" else "")
                self.table.view.insert(group, "end", text=what, values=(why,))
        count = len(self.found["remove"])
        copies = "1 working copy" if count == 1 else f"{count} working copies"
        self.note.configure(text=f"{copies} can be removed." if count else "There is nothing to remove.",
                            style="ok.TLabel")
        self.clean_button.state(["!disabled"] if count else ["disabled"])

    def clean(self):
        count = len(self.found["remove"])
        copies = "1 working copy" if count == 1 else f"{count} working copies"
        if not count or not self.app.confirm("Clean up", f"Delete {copies} for good? This cannot be undone. "
                                                         "Accepted work stays in your project's Git."):
            return
        path = logic.settings_path(self.cfg["home"])

        def done(result):
            self.preview()
            self.app.say(logic.answer_text(result).splitlines()[0] if result.ok else result.problem,
                         "ok" if result.ok else "error")

        self.app.background(lambda: self.app.helper("clean", settings=path), done, "Cleaning up…")


TABS = (("guide", "Guide", GuideTab), ("overview", "Overview", OverviewTab), ("tasks", "Tasks", TasksTab),
        ("settings", "Settings", SettingsTab),
        ("log", "Log", LogTab), ("reliability", "Reliability", ReliabilityTab), ("cleanup", "Cleanup", CleanupTab))


# ---------------------------------------------------------------- the window

class App:
    def __init__(self, root, env=None, *, home=None, threaded=True, helper=None):
        self.root, self.env, self.threaded = root, env or logic.Env.default(), threaded
        self.helper = helper or logic.run_helper
        self.generation, self.busy, self.waiting, self.view = 0, 0, "", None
        self.finished_home = None  # where "Close setup" goes back to
        self.scale = max(root.winfo_fpixels("1i") / 96.0, 1.0)
        self.reset()
        use_theme(logic.read_theme(self.env))
        self.style()
        root.title("KazT3")
        width = min(int(1100 * self.scale), root.winfo_screenwidth() - 40)
        height = min(int(780 * self.scale), root.winfo_screenheight() - 80)
        root.geometry(f"{width}x{height}")
        root.minsize(min(int(880 * self.scale), width), min(int(640 * self.scale), height))
        root.configure(background=PAGE)
        root.report_callback_exception = self.crash
        self.build_shell()
        self.start(Path(home) if home else logic.read_pointer(self.env), asked=bool(home))

    def reset(self):
        """Forget everything about one KazT3 folder."""
        self.cfg = logic.default_settings()
        self.setup = {"draft": {}, "profile": "", "confirmed": {}, "made_profile": ""}
        self.parts, self.hints, self.orchestrator_state = None, {}, "not_set_up"

    # ------------------------------------------------------------ look

    def style(self):
        known = font.families(self.root)  # kazma.ai is set in IBM Plex Sans; Segoe UI is the nearest on Windows
        family = next((name for name in ("IBM Plex Sans", "Segoe UI") if name in known),
                      font.nametofont("TkDefaultFont", self.root).actual("family"))
        font.nametofont("TkDefaultFont", self.root).configure(family=family, size=10)
        font.nametofont("TkTextFont", self.root).configure(family=family, size=10)
        mono = "Consolas" if "Consolas" in font.families(self.root) else "Courier"
        if not getattr(self, "fonts", None):  # made once and kept: the style is set again when the look changes
            self.fonts = [font.Font(self.root, name=name, exists=False) for name in ("KazTitle", "KazHead", "KazMono")]
        self.fonts[0].configure(family=family, size=16, weight="bold")
        self.fonts[1].configure(family=family, size=10, weight="bold")
        self.fonts[2].configure(family=mono, size=10)
        self.root.configure(background=PAGE)
        self.root.option_add("*TCombobox*Listbox.background", FIELD)
        self.root.option_add("*TCombobox*Listbox.foreground", INK)
        self.root.option_add("*TCombobox*Listbox.selectBackground", ACCENT)
        self.root.option_add("*TCombobox*Listbox.selectForeground", "#FFFFFF")
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(".", background=PAGE, foreground=INK, font="TkDefaultFont", bordercolor=LINE,
                        lightcolor=PAGE, darkcolor=PAGE, troughcolor=SHELL, focuscolor=ACCENT)
        style.configure("Title.TLabel", font="KazTitle")
        style.configure("Head.TLabel", font="KazHead")
        style.configure("Muted.TLabel", foreground=MUTED)
        for name, colour in TONES.items():
            style.configure(name + ".TLabel", foreground=colour)
        style.configure("TButton", padding=(12, 5), background=SHELL, foreground=INK, lightcolor=SHELL,
                        darkcolor=SHELL, bordercolor=EDGE)
        style.map("TButton", background=[("pressed", SOFT), ("active", SOFT)], foreground=[("disabled", FAINT)])
        style.configure("Link.TButton", padding=(0, 2), background=PAGE, foreground=BRAND, borderwidth=0,
                        font="KazHead", relief="flat", lightcolor=PAGE, darkcolor=PAGE, bordercolor=PAGE)
        style.map("Link.TButton", foreground=[("active", INK)], background=[("active", PAGE)])
        style.configure("Primary.TButton", padding=(18, 6), background=ACCENT, foreground="#FFFFFF",
                        bordercolor=ACCENT, lightcolor=ACCENT, darkcolor=ACCENT, font="KazHead")
        style.map("Primary.TButton", background=[("disabled", OFF), ("active", ACCENT_DARK)],
                  foreground=[("disabled", "#FFFFFF")], bordercolor=[("disabled", OFF)],
                  lightcolor=[("disabled", OFF)], darkcolor=[("disabled", OFF)])
        for name in ("TEntry", "TCombobox", "TSpinbox"):
            style.configure(name, fieldbackground=FIELD, foreground=INK, padding=4, bordercolor=EDGE, arrowsize=14,
                            arrowcolor=MUTED, background=SHELL, insertcolor=INK, lightcolor=FIELD, darkcolor=FIELD,
                            selectbackground=ACCENT, selectforeground="#FFFFFF")
            style.map(name, bordercolor=[("focus", ACCENT)], fieldbackground=[("readonly", FIELD)],
                      foreground=[("readonly", INK), ("disabled", FAINT)],
                      selectbackground=[("readonly", FIELD)], selectforeground=[("readonly", INK)])
        for name in ("TCheckbutton", "TRadiobutton"):
            style.configure(name, padding=(0, 3), indicatorbackground=FIELD, indicatorforeground=BRAND,
                            upperbordercolor=EDGE, lowerbordercolor=EDGE)
            style.map(name, background=[("active", PAGE)], indicatorbackground=[("selected", FIELD)])
        style.configure("Treeview", rowheight=int(27 * self.scale), fieldbackground=PAGE, background=PAGE,
                        foreground=INK, bordercolor=LINE, lightcolor=LINE, darkcolor=LINE)
        style.configure("TSeparator", background=LINE)
        style.configure("TFrame", background=PAGE)
        style.configure("Treeview.Heading", font="KazHead", background=SHELL, foreground=MUTED, padding=(6, 5),
                        relief="flat")
        style.map("Treeview", background=[("selected", ACCENT)], foreground=[("selected", "#FFFFFF")])
        style.configure("Vertical.TScrollbar", background=BAR, troughcolor=SHELL, arrowcolor=MUTED,
                        bordercolor=SHELL, lightcolor=BAR, darkcolor=BAR)
        style.map("Vertical.TScrollbar", background=[("active", EDGE), ("disabled", SHELL)])
        self.dark_title_bar()
        # A wheel turned over a closed drop-down should scroll the page, not silently change the choice.
        for name in ("TCombobox", "TSpinbox"):
            for event in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
                self.root.unbind_class(name, event)
        for event in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.root.bind_all(event, self.wheel)

    def wheel(self, event):
        widget = event.widget
        steps = -1 if getattr(event, "num", 0) == 4 or getattr(event, "delta", 0) > 0 else 1
        while widget is not None and not isinstance(widget, str):
            if isinstance(widget, (ttk.Treeview, tk.Text, tk.Listbox)):
                return  # these scroll themselves
            if isinstance(widget, ScrollPage):
                return widget.scroll(steps * 3)
            widget = widget.master

    def build_shell(self):
        header = tk.Frame(self.root, background=SHELL)
        header.pack(side="top", fill="x")
        self.mark = self.kazma_mark()
        if self.mark:
            tk.Label(header, image=self.mark, background=SHELL).pack(side="left", padx=(18, 0), pady=8)
        tk.Label(header, text="KazT3", font="KazTitle", background=SHELL, foreground=BRAND).pack(
            side="left", padx=(10 if self.mark else 18, 8), pady=10)
        tk.Label(header, text="by Kazma", background=SHELL, foreground=MUTED).pack(side="left", padx=(0, 14))
        self.where = tk.Label(header, background=SHELL, foreground=MUTED)
        self.where.pack(side="left")
        self.header_button = ttk.Button(header, command=lambda: None)
        ttk.Separator(self.root).pack(side="top", fill="x")
        self.tabs = ttk.Frame(self.root)
        self.message = tk.Label(self.root, anchor="w", justify="left", background=SHELL, foreground=MUTED,
                                padx=18, pady=7)
        self.message.pack(side="bottom", fill="x")
        self.message.bind("<Configure>", lambda e: self.message.configure(wraplength=max(e.width - 40, 200)))
        self.body = ttk.Frame(self.root)
        self.body.pack(side="top", fill="both", expand=True)

    def kazma_mark(self):
        """The Kazma mark for the header, or nothing when the picture cannot be read."""
        size = 64 if self.scale >= 1.5 else 32
        try:
            return tk.PhotoImage(master=self.root, file=str(logic.HERE / "assets" / f"kazma-{size}{'-light' if THEME == 'light' else ''}.png"))
        except (tk.TclError, OSError):
            return None

    def dark_title_bar(self, window=None):
        """On Windows, the title bar follows the theme too. `window` is a small window; without it, the main one."""
        if os.name != "nt":
            return
        try:
            import ctypes
            window = window or self.root
            window.update_idletasks()
            handle = ctypes.windll.user32.GetParent(window.winfo_id())
            value = ctypes.c_int(1 if THEME == "dark" else 0)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(handle, 20, ctypes.byref(value), ctypes.sizeof(value))
        except (OSError, AttributeError, tk.TclError):
            pass

    def set_theme(self, choice):
        """Remember the choice and draw the whole window again in it."""
        logic.write_theme(self.env, choice)
        use_theme(choice)
        tab = next((name for name, _, kind in TABS if isinstance(self.view, kind)), None)
        for child in self.root.winfo_children():
            child.destroy()
        self.style()
        self.build_shell()
        if tab:
            self.show_main(tab)
        else:
            self.start(self.finished_home or logic.read_pointer(self.env))

    def header_action(self, text="", command=None):
        if command:
            self.header_button.configure(text=text, command=command)
            self.header_button.pack(side="right", padx=18)
        else:
            self.header_button.pack_forget()

    def clear(self):
        self.generation += 1
        for child in self.body.winfo_children():
            child.destroy()
        self.tabs.pack_forget()
        self.view = None

    # ------------------------------------------------------------ moving around

    def start(self, home, asked=False):
        """Open the finished setup of a folder, or the wizard where it was left."""
        if home:
            try:
                saved = logic.load_settings(home)
                setup = logic.read_setup(home)
            except SetupError as exc:
                self.show_wizard()
                return self.say(str(exc), "error")
            if saved:
                self.cfg, self.setup = saved, setup
                return self.show_main()
            if setup["draft"]:
                self.cfg, self.setup = logic.merge(setup["draft"]), setup
                self.cfg = logic.with_home(self.cfg, home)
                self.show_wizard(min(setup["confirmed"].get("reached", 3), len(STEPS) - 1))
                return self.say("Welcome back. Your answers so far were kept.", "info")
            if asked:  # a new folder named on the command line: the wizard offers it instead of its own suggestion
                self.cfg = logic.with_home(self.cfg, home)
        self.show_wizard()

    def open_home(self, home, announce=True):
        if not logic.settings_path(home).is_file():
            raise SetupError(f"{home} has no finished KazT3 setup (no settings.json). Use “Set up a new one…”.")
        saved = logic.load_settings(home)
        logic.write_pointer(self.env, home)
        self.reset()
        self.cfg, self.setup = saved, logic.read_setup(home)
        self.show_main()
        if announce:
            self.say(f"Opened {home}.", "ok")

    def new_setup(self):
        self.reset()
        self.show_wizard()

    def show_wizard(self, step=0, revisit=False):
        self.clear()
        self.view = Wizard(self, step, revisit)
        self.view.pack(fill="both", expand=True)
        self.where.configure(text="First-time setup" if not revisit else self.cfg.get("project", ""))
        home = self.finished_home
        self.header_action("Close setup", (lambda: self.attempt(lambda: self.open_home(home, False))) if home else None)

    def show_setup(self, step="project"):
        """Setup again, from the everyday window."""
        self.cfg = logic.load_settings(self.cfg["home"]) or self.cfg
        keys = [key for key, _, _ in STEPS]
        for confirmed in ("rules", "delivery"):
            self.setup["confirmed"].setdefault(confirmed, True)
        self.show_wizard(keys.index(step), revisit=True)

    def show_main(self, tab="overview"):
        self.cfg = logic.load_settings(self.cfg["home"]) or self.cfg
        self.finished_home = Path(self.cfg["home"])
        self.clear()
        self.where.configure(text=self.cfg.get("project", ""))
        self.header_action("Setup", lambda: self.attempt(lambda: self.show_setup("parts")))
        self.tabs.pack(side="top", fill="x", before=self.body)
        for child in self.tabs.winfo_children():
            child.destroy()
        self.tab_buttons = {}
        line = ttk.Frame(self.tabs, padding=(18, 6, 0, 0))
        line.pack(fill="x")
        for key, title, _ in TABS:
            holder = ttk.Frame(line)
            holder.pack(side="left", padx=(0, 6))
            item = tk.Button(holder, text=title, relief="flat", borderwidth=0, background=PAGE, padx=10, pady=4,
                             activebackground=SOFT, cursor="hand2",
                             command=lambda k=key: self.attempt(lambda: self.show_tab(k)))
            item.pack()
            under = tk.Frame(holder, height=3, background=PAGE)
            under.pack(fill="x")
            self.tab_buttons[key] = (item, under)
        ttk.Separator(self.tabs).pack(fill="x")
        self.show_tab(tab)

    def show_tab(self, key):
        self.generation += 1
        for child in self.body.winfo_children():
            child.destroy()
        for name, (item, under) in self.tab_buttons.items():
            current = name == key
            item.configure(foreground=BRAND if current else MUTED,
                           font="KazHead" if current else "TkDefaultFont")
            under.configure(background=ACCENT if current else PAGE)
        self.say("")
        kind = next(kind for name, _, kind in TABS if name == key)
        self.view = kind(self, self.body)
        self.view.pack(fill="both", expand=True)

    def show_task(self, key):
        """Open the Tasks tab with one task selected."""
        if key:
            self.show_tab("tasks")
            self.view.refresh(key)

    def refresh_marks(self):
        if isinstance(self.view, Wizard):
            self.view.refresh_marks()

    def save_progress(self):
        """Remember the wizard's answers, once there is a folder the user agreed to."""
        home = self.cfg.get("home")
        if home and Path(home).is_dir() and (Path(home) / "work").is_dir():
            self.setup["draft"] = {} if logic.settings_path(home).is_file() else self.cfg
            logic.save_setup(home, self.setup)

    # ------------------------------------------------------------ talking to the user

    def say(self, text, kind="info"):
        self.message.configure(text=text, foreground=TONES[kind])

    def attempt(self, action):
        """Run something a button does; a problem the user can fix is shown, not raised."""
        try:
            return action()
        except SetupError as exc:
            self.say(str(exc), "error")
        except TaskError as exc:
            self.say("\n".join(exc.problems), "error")
        except OSError as exc:
            self.say(f"A file could not be used: {exc}. Close other programs that hold it and try again.", "error")

    def crash(self, kind, value, trace):
        sys.__excepthook__(kind, value, trace)
        logic.note_crash(self.cfg, (kind, value, trace))
        self.say(f"Something unexpected went wrong: {value}. Try again; if it happens again, restart KazT3 and "
                 "run the health check in Settings.", "error")

    def background(self, work, done, message="Working…"):
        """Run slow work away from the window, then hand the result back, if the page is still there."""
        generation = self.generation
        if not self.threaded:
            return self.attempt(lambda: done(work()))
        answers = queue.Queue()

        def run():
            try:
                answers.put((True, work()))
            except Exception as exc:  # handed to the window thread, which reports it
                answers.put((False, exc))

        def wait():
            try:
                ok, value = answers.get_nowait()
            except queue.Empty:
                return self.root.after(60, wait)
            self.busy -= 1
            if not self.busy:
                self.root.configure(cursor="")
                if self.message.cget("text") == self.waiting:  # the newest one, whichever work ended last
                    self.say("")
            if generation != self.generation:
                return None
            if ok:
                return self.attempt(lambda: done(value))

            def failed():
                raise value

            return self.attempt(failed)

        self.busy += 1
        self.waiting = message
        self.root.configure(cursor="watch")
        self.say(message)
        threading.Thread(target=run, daemon=True).start()
        self.root.after(30, wait)

    def confirm(self, title, text):
        return messagebox.askyesno(title, text, parent=self.root)

    def finish_task(self, cfg, key, ask=False):
        """Mark a task done, asking before unfinished work is dropped. Returns what to say, or "" if declined."""
        stage = logic.open_run_stage(cfg, key, self.helper)
        if stage:
            if not self.confirm("Mark done", logic.DONE_QUESTIONS[stage]):
                return ""
        elif ask and not self.confirm("Mark done", f"Mark {key} as done? Tasks that need it may then start."):
            return ""
        said = logic.mark_done(cfg, key, self.helper, drop_run=bool(stage))
        if said is None:  # work was started after the first look
            if not self.confirm("Mark done", logic.DONE_QUESTIONS["working"]):
                return ""
            said = logic.mark_done(cfg, key, self.helper, drop_run=True)
        return said

    def save_form(self, cfg, key, form):
        """Save one edited task. Returns what to say, or "" when nothing was changed."""
        if logic.unfinished_before_done(cfg, key, form, self.helper):
            return self.finish_task(cfg, key)
        return logic.save_task(cfg, key, form, self.helper)

    def ask_new_task(self, values, problem=""):
        """A small form for one new task. Returns what was typed, or None when cancelled."""
        window = tk.Toplevel(self.root, background=PAGE)
        window.title("Add a task")
        window.transient(self.root)
        window.geometry(f"{int(720 * self.scale)}x{int(380 * self.scale)}")
        self.dark_title_bar(window)
        frame = ttk.Frame(window, padding=18)
        frame.pack(fill="both", expand=True)
        label(frame, "With “Done when” and areas the task is ready to run. Without them it stays a draft. You can "
                     "also just tell the Orchestrator what you want added.", "Muted.TLabel").pack(fill="x",
                                                                                                 pady=(0, 8))
        answer = [None]
        line = ttk.Frame(frame)
        line.pack(side="bottom", fill="x", pady=(10, 0))
        label(frame, problem, "error.TLabel").pack(side="bottom", fill="x")
        form = TaskForm(frame, new=True)
        form.pack(fill="x")
        form.load(values)

        def add():
            answer[0] = form.values()
            window.destroy()

        button(line, "Add task", add, "Primary.TButton", side="right", padx=0)
        button(line, "Cancel", window.destroy, side="right")
        window.bind("<Return>", lambda e: None if e.widget is form.criteria else add())
        window.bind("<Escape>", lambda e: window.destroy())
        window.grab_set()
        form.title.focus_set()
        self.root.wait_window(window)
        return answer[0]

    def clipboard(self, text):
        self.root.clipboard_clear()
        self.root.clipboard_append(text)

    def dialog(self, title, explain, content, height, buttons, readonly=False):
        """A small modal window with a text area. Returns (pressed button, text)."""
        window = tk.Toplevel(self.root, background=PAGE)
        window.title(title)
        window.transient(self.root)
        window.geometry(f"{int(720 * self.scale)}x{int((height * 20 + 160) * self.scale)}")
        self.dark_title_bar(window)
        frame = ttk.Frame(window, padding=18)
        frame.pack(fill="both", expand=True)
        if explain:
            label(frame, explain, "Muted.TLabel").pack(fill="x", pady=(0, 8))
        answer = [None, ""]
        line = ttk.Frame(frame)
        line.pack(side="bottom", fill="x", pady=(12, 0))
        box = text_box(frame, height, mono=readonly)
        box.pack(fill="both", expand=True)
        put(box, content, readonly)

        def press(name):
            answer[0], answer[1] = name, get(box)
            window.destroy()

        for index, name in enumerate(buttons):
            button(line, name, lambda n=name: press(n), "Primary.TButton" if index == 0 else "TButton",
                   side="right")
        window.bind("<Escape>", lambda e: window.destroy())
        window.grab_set()
        box.focus_set()
        self.root.wait_window(window)
        return tuple(answer)

    def confirm_change(self, title, change, yes):
        return self.dialog(title, "This is exactly what will happen.", change, 18, (yes, "Cancel"), True)[0] == yes

    def ask_lines(self, title, explain, content):
        pressed, text = self.dialog(title, explain, content, 8, ("Split", "Cancel"))
        return text if pressed == "Split" else None

    def show_text(self, title, content):
        self.dialog(title, "", content, 20, ("Close",), True)

    # ------------------------------------------------------------ removing KazT3

    def ask_removal(self):
        """The list of what removal deletes. Returns {"profile", "home"} when confirmed, else None."""
        window = tk.Toplevel(self.root, background=PAGE)
        window.title("Remove KazT3 from this computer")
        window.transient(self.root)
        height = min(int(640 * self.scale), self.root.winfo_screenheight() - 80)
        window.geometry(f"{int(760 * self.scale)}x{height}")
        self.dark_title_bar(window)
        frame = ttk.Frame(window, padding=18)
        frame.pack(fill="both", expand=True)
        label(frame, "This is exactly what will be deleted. It cannot be undone.", "Head.TLabel").pack(fill="x")
        answer, profile, home = [None], tk.BooleanVar(value=False), tk.BooleanVar(value=False)
        line = ttk.Frame(frame)
        line.pack(side="bottom", fill="x", pady=(12, 0))
        options = ttk.Frame(frame)
        options.pack(fill="x", pady=8)
        box = text_box(frame, 18, mono=True)
        box.configure(wrap="char")

        def redraw():
            put(box, logic.plan_text(logic.uninstall_plan(self.env, self.cfg, self.setup, profile=profile.get(),
                                                          home=home.get())), readonly=True)

        for text, variable, why in (
                ("Also delete the Orchestrator's profile folder, with its sign-in", profile,
                 logic.profile_keep_reason(self.env, self.cfg, self.setup)),
                ("Also delete the task list, record and settings in the KazT3 folder", home,
                 logic.home_keep_reason(self.env, self.cfg))):
            item = ttk.Checkbutton(options, text=text, variable=variable, command=redraw)
            item.pack(anchor="w")
            if why:
                item.state(["disabled"])
                label(options, why, "Muted.TLabel").pack(fill="x", padx=(26, 0))
        box.pack(fill="both", expand=True)
        redraw()

        def remove():
            answer[0] = {"profile": profile.get(), "home": home.get()}
            window.destroy()

        button(line, "Cancel", window.destroy, "Primary.TButton", side="right", padx=0)
        button(line, "Delete what is listed", remove, side="right")
        window.bind("<Escape>", lambda e: window.destroy())
        window.grab_set()
        self.root.wait_window(window)
        return answer[0]

    def remove_kazt3(self):
        def act():
            wanted = self.ask_removal()
            if wanted is None:
                return
            plan = logic.uninstall_plan(self.env, self.cfg, self.setup, **wanted)
            deletes_home = any(kind.startswith("home") for kind, _ in plan["delete"])
            confirmed_home = deletes_home and self.confirm(
                "Delete the KazT3 folder's files", f"Delete the task list and the record in {self.cfg['home']} for "
                                                   "good? This cannot be undone.")
            if deletes_home and not confirmed_home:
                return self.say("Nothing was deleted.", "info")
            problems = logic.uninstall(plan, confirmed=True, confirmed_home=confirmed_home)
            manual = " ".join(plan["manual"])
            self.finished_home = None
            self.reset()
            self.show_wizard()
            if problems:
                self.say("\n".join(problems), "error")
            else:
                self.say(f"KazT3's files were removed. Left for you: {manual}", "ok")

        self.attempt(act)


def make_sharp():
    """Ask Windows not to stretch the window like a picture on high-resolution screens."""
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (OSError, AttributeError):
            pass


def main(argv=None):
    parser = argparse.ArgumentParser(prog="panel", description="The KazT3 window.")
    parser.add_argument("--home", help="open this KazT3 folder instead of the last one used")
    args = parser.parse_args(argv)
    make_sharp()
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        print(f"No window can be opened here ({exc}). Run KazT3 on a desktop session.", file=sys.stderr)
        return 1
    try:
        App(root, home=args.home)
    except Exception as exc:  # there may be no console, so the reason has to be on screen
        messagebox.showerror("KazT3 could not start", f"{exc}\n\nCheck that the KazT3 folder can be read, "
                                                      "then start it again.", parent=root)
        raise
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
