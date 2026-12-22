"""Reusable local model picker. Saving never starts a worker."""
import tkinter as tk
from tkinter import ttk

import backlog as b
import worker_models as models
from checks import Hold


class Picker:
    def __init__(self, window, initial, save, title="KazT3"):
        self.window = window
        self.save = save
        self.initial = initial
        self.fields = {}
        window.title(title + "  /  Worker models")
        window.resizable(False, False)
        panel = ttk.Frame(window, padding=22)
        panel.pack(fill="both", expand=True)
        ttk.Label(panel, text="Worker models", font=("Segoe UI", 16, "bold")).grid(
            row=0, column=0, columnspan=3, sticky="w")
        ttk.Button(panel, text="Restore defaults", command=lambda: self.load(b.DEFAULT)).grid(
            row=0, column=3, sticky="e")
        for col, text in enumerate(("Role", "Provider and model", "Effort", "Run approval")):
            ttk.Label(panel, text=text, foreground="#506376").grid(row=1, column=col, sticky="w", pady=(16,4))
        for i, role in enumerate(models.ROLES, 2):
            ttk.Label(panel, text=role.upper(), width=10, font=("Segoe UI", 10, "bold")).grid(
                row=i, column=0, sticky="w")
            group = ttk.Combobox(panel, state="readonly", width=27, values=list(models.GROUPS), height=14)
            level = ttk.Combobox(panel, state="readonly", width=11)
            consent = ttk.Label(panel, width=14)
            for col, item in enumerate((group, level, consent), 1):
                item.grid(row=i, column=col, sticky="w", padx=(0,12), pady=5)
            self.fields[role] = group, level, consent
            group.bind("<<ComboboxSelected>>", lambda event, k=role: self.change(k))
            level.bind("<<ComboboxSelected>>", lambda event: self.update())
        ttk.Separator(panel).grid(row=5, column=0, columnspan=4, sticky="ew", pady=12)
        self.message = ttk.Label(panel, wraplength=575, justify="left")
        self.message.grid(row=6, column=0, columnspan=4, sticky="w")
        note = ("BUILD needs a different provider from both reviewers. Each role needs a distinct model.\n"
                "Gemini needs an isolated login. New choices are untested until a worker returns a receipt.\n"
                + models.GROK_STATUS)
        ttk.Label(panel, text=note, wraplength=585, justify="left", foreground="#506376").grid(
            row=7, column=0, columnspan=4, sticky="w", pady=(8,18))
        ttk.Button(panel, text="Cancel", command=window.destroy).grid(row=8, column=2, sticky="e", padx=8)
        self.apply = ttk.Button(panel, text="Save models", command=self.submit)
        self.apply.grid(row=8, column=3, sticky="e")
        window.bind("<Escape>", lambda event: window.destroy())
        self.load(initial)

    def load(self, cfg):
        for role, (group, level, _) in self.fields.items():
            name = cfg[role]
            group.set(models.FAMILY[name])
            choices = models.GROUPS[group.get()]
            level.configure(values=list(choices))
            level.set(next(k for k,v in choices.items() if v == name))
        self.update()

    def change(self, role):
        group, level, _ = self.fields[role]
        choices = models.GROUPS[group.get()]
        level.configure(values=list(choices))
        level.set(next(iter(choices)))
        self.update()

    def selection(self):
        return {k:models.GROUPS[group.get()][level.get()] for k,(group,level,_) in self.fields.items()}

    def update(self):
        values = self.selection()
        for role, (_, _, label) in self.fields.items():
            label.configure(text="Opt-in *" if values[role] in models.OPT_IN else "Standard")
        try:
            b.validate(dict(self.initial, **values))
        except Hold as exc:
            self.message.configure(text=str(exc), foreground="#a42633")
            self.apply.state(["disabled"])
            return
        self.message.configure(text="Valid selection. Saving starts no workers. * Confirm separately at run time.",
                               foreground="#126556")
        self.apply.state(["!disabled"])

    def submit(self):
        try:
            selected = self.selection()
            b.validate(dict(self.initial, **selected))
            self.save(selected)
        except (Hold, OSError, ValueError) as exc:
            self.message.configure(text=str(exc), foreground="#a42633")
            return
        self.window.destroy()


def standalone(cfg, save, title):
    window = tk.Tk()
    ttk.Style(window).theme_use("clam")
    Picker(window, cfg, save, title)
    window.mainloop()
