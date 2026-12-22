"""Windows desktop controls. T3 runs in a separate process to keep Pause responsive."""
import os
from pathlib import Path
import subprocess as sp
import sys
import tkinter as tk
from tkinter import ttk, filedialog as files, messagebox
import backlog as b
import worker_models as models
from model_picker import Picker
from desk import connect, SRC


class Desk:
    def __init__(self,window):
        self.window=window
        window.title("KazT3   /   Local workspace")
        window.geometry("1050x735")
        window.minsize(900,660)
        style=ttk.Style()
        style.theme_use("clam")
        paper="#f3f6fa"
        ink="#12283e"
        accent="#126556"
        window.configure(bg=paper)
        style.configure(".",font=("Segoe UI",10),background=paper,foreground=ink)
        style.configure("TButton",padding=(11,6),background="#ffffff",bordercolor="#ced9e3")
        style.configure("Go.TButton",background=accent,foreground="white",font=("Segoe UI",10,"bold"))
        style.map("Go.TButton",background=[("active","#08483c"),("disabled","#879b9b")])
        style.configure("Treeview",rowheight=32,fieldbackground="white",background="white",borderwidth=0)
        style.configure("Treeview.Heading",font=("Segoe UI",9,"bold"),background="#dae5ed",padding=6)
        style.map("Treeview",background=[("selected","#19496c")],foreground=[("selected","white")])
        shell=ttk.Frame(window,padding=(24,18))
        shell.pack(fill="both",expand=True)
        top=ttk.Frame(shell)
        top.pack(fill="x")
        ttk.Label(top,text="KazT3",font=("Segoe UI",20,"bold")).pack(side="left")
        ttk.Label(top,text="  /  Local review queue",font=("Segoe UI",13)).pack(side="left")
        self.mode=ttk.Label(top,font=("Segoe UI",10,"bold"),foreground=accent)
        self.mode.pack(side="right")
        self.busy=False
        self.vars={}
        for key,title in (("repo","Project"),("list","Task list")):
            row=ttk.Frame(shell)
            row.pack(fill="x",pady=(8,0))
            ttk.Label(row,text=title,width=10).pack(side="left")
            self.vars[key]=tk.StringVar()
            ttk.Entry(row,textvariable=self.vars[key]).pack(side="left",fill="x",expand=True,padx=(0,8))
            ttk.Button(row,text="Browse",command=lambda k=key:self.browse(k)).pack(side="right")
        row=ttk.Frame(shell)
        row.pack(fill="x",pady=(14,5))
        ttk.Button(row,text="Models...",command=self.models).pack(side="left",padx=(0,10))
        self.selection=ttk.Label(row,wraplength=565)
        self.selection.pack(side="left",fill="x",expand=True)
        self.vars["budget"]=tk.StringVar()
        ttk.Label(row,text="Starts").pack(side="left",padx=5)
        ttk.Spinbox(row,textvariable=self.vars["budget"],from_=2,to=24,width=3).pack(side="left",padx=(0,12))
        ttk.Button(row,text="Save",command=self.save).pack(side="right")
        ttk.Label(shell,text="* Requires explicit opt-in at run time. Select Models to edit each role and effort.",
                  foreground="#4a6376",font=("Segoe UI",9)).pack(anchor="w")
        bar=ttk.Frame(shell)
        bar.pack(fill="x",pady=(16,8))
        self.go=ttk.Button(bar,text="Run until blocked",style="Go.TButton",command=self.start)
        self.go.pack(side="left",padx=(0,6))
        for label,fn in [("Pause",self.pause),("Resume",self.resume),("Refresh",self.refresh),
                         ("Edit list",self.edit),("Migrate…",self.migrate),("New clone…",self.clone)]:
            ttk.Button(bar,text=label,command=fn).pack(side="left",padx=3)
        frame=ttk.Frame(shell)
        frame.pack(fill="both",expand=True)
        columns={"ID":75,"Task":275,"Kind":75,"Order":60,"State":95,"Next action":300}
        tree=self.tree=ttk.Treeview(frame,columns=tuple(columns),show="headings",selectmode="browse")
        for name,width in columns.items():
            tree.heading(name,text=name,anchor="w")
            tree.column(name,width=width,stretch=name in ("Task","Next action"),minwidth=40)
        tree.tag_configure("review",foreground="#126556")
        tree.tag_configure("decision",foreground="#984908")
        tree.tag_configure("unresolved",foreground="#a42633")
        scroll=ttk.Scrollbar(frame,command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right",fill="y")
        tree.pack(fill="both",expand=True)
        tree.bind("<<TreeviewSelect>>",self.detail)
        tree.bind("<Double-1>",self.edit_task)
        self.info=ttk.Label(shell,wraplength=850,justify="left")
        self.info.pack(anchor="w",pady=7)
        self.log=tk.Text(shell,height=5,background=ink,foreground="#e3f1fc",padx=12,pady=8,
                         borderwidth=0,font=("Consolas",10),state="disabled",wrap="word")
        self.log.pack(fill="x")
        self.load()

    def note(self,text):
        self.log.configure(state="normal")
        self.log.insert("end",text.strip()+"\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def load(self):
        cfg=b.settings()
        self.roles={k:cfg[k] for k in models.ROLES}
        self.selection.config(text=models.summary(self.roles))
        for key,var in self.vars.items():
            var.set(cfg.get(key,""))
        self.refresh()

    def models(self):
        if self.busy:
            self.note("Wait for the current run to finish.")
            return
        def save_roles(roles):
            cfg=dict(b.settings(),**roles)
            b.validate(cfg)
            b.save(b.home()/"settings.json",cfg)
            self.roles=roles
            self.selection.config(text=models.summary(roles))
            self.note("Models saved. No workers started.")
        pop=tk.Toplevel(self.window)
        pop.transient(self.window)
        Picker(pop,dict(b.settings(),**self.roles),save_roles)
        pop.grab_set()

    def browse(self,key):
        value=files.askdirectory(title="Choose a lab clone") if key=="repo" else files.askopenfilename(
            title="Choose a working list",filetypes=[("CSV list","*.csv")])
        if value:
            self.vars[key].set(value)

    def save(self):
        try:
            cfg={k:v.get() for k,v in self.vars.items()}
            cfg.update(self.roles)
            cfg["budget"]=int(cfg["budget"])
            for k in ("repo","list"):
                cfg[k]=str(Path(cfg[k]).resolve())
            connect(cfg)
            self.refresh()
            return True
        except Exception as exc:
            self.note("Settings unchanged. "+str(exc))
            return False

    def refresh(self):
        self.mode.config(text="PAUSED" if (b.home()/"paused").exists() else "RUNNING" if self.busy else "LOCAL ONLY")
        self.tree.delete(*self.tree.get_children())
        self.info.config(text="Double-click a task to review, reorder or postpone it.")
        try:
            cfg=b.settings()
            if not cfg.get("repo"):
                self.note("Choose New clone to start.")
                return
            self.items={}
            for t,status,reason in b.rows(cfg):
                key=t["id"]
                self.items[key]=(t,reason)
                self.tree.insert("","end",iid=key,values=(key,t["title"],t["kind"],t["order"],status,
                                                          reason or t["criteria"]),tags=(status,))
        except Exception as exc:
            self.note(str(exc))

    def detail(self,event=None):
        if self.tree.selection():
            t,reason=self.items[self.tree.selection()[0]]
            self.info.config(text=f'{t["id"]}   ·   Value {t["value"]}   ·   Effort {t["effort"]}   ·   {t["impact"]}\n'
                             +(reason or t["criteria"]))

    def edit_task(self,event=None):
        if not self.tree.selection() or self.busy:
            return
        task,_=self.items[self.tree.selection()[0]]
        path=Path(b.settings()["list"])
        pop=tk.Toplevel(self.window)
        pop.title("Edit task  /  "+task["id"])
        pop.transient(self.window)
        pop.grab_set()
        panel=ttk.Frame(pop,padding=16)
        panel.pack(fill="both",expand=True)
        options={"kind":("fix","finish","new"),"state":("draft","ready","decision","postponed","done"),
                 "audit":("yes","no")}
        fields={}
        for i,key in enumerate(b.FIELDS):
            fields[key]=var=tk.StringVar(value=task[key])
            ttk.Label(panel,text=key.title()).grid(row=i,column=0,sticky="w",padx=6,pady=3)
            if key in options:
                widget=ttk.Combobox(panel,textvariable=var,values=options[key],state="readonly")
            else:
                widget=ttk.Entry(panel,textvariable=var,width=65,state="readonly" if key=="id" else "normal")
            widget.grid(row=i,column=1,sticky="ew",pady=2)
        def update():
            try:
                b.edit(path,task,{k:v.get() for k,v in fields.items()})
            except Exception as exc:
                messagebox.showerror("Cannot save",str(exc),parent=pop)
                return
            pop.destroy()
            self.refresh()
        ttk.Button(panel,text="Save task",style="Go.TButton",command=update).grid(row=len(fields),column=1,sticky="e",pady=8)

    def edit(self):
        path=Path(self.vars["list"].get()).resolve()
        if path.is_file() and path.suffix.lower()==".csv":
            sp.Popen([str(Path(os.environ["SystemRoot"])/"System32/notepad.exe"),str(path)])
        else:
            self.note("Select a CSV first.")

    def start(self):
        if not self.save():
            return
        premium=models.needs_opt_in(self.roles)
        if premium and not messagebox.askyesno("Confirm worker models",models.summary(self.roles)+"\n\nUse these models for this run?"):
            return
        self.launch(["run"]+(["--premium"] if premium else []))

    def pause(self):
        b.home().mkdir(parents=True,exist_ok=True)
        (b.home()/"paused").touch()
        self.note("Pause requested. Interrupted work needs reconciliation.")
        self.refresh()

    def resume(self):
        if self.busy:
            self.note("Wait for the run to finish stopping.")
            return
        (b.home()/"paused").unlink(missing_ok=True)
        self.note("Enabled. Run separately to dispatch.")
        self.refresh()

    def clone(self):
        source=files.askdirectory(title="Local Git project to clone")
        if source:
            target=files.asksaveasfilename(title="New lab folder name",confirmoverwrite=False)
            if target:
                self.launch(["init",target,"--source",source],lambda:self.load())

    def migrate(self):
        source=files.askopenfilename(title="Select original list",filetypes=[("Task lists","*.csv *.md *.txt")])
        if not source:
            return
        target=files.asksaveasfilename(title="Choose a NEW file",defaultextension=".csv",confirmoverwrite=False)
        if not target:
            return
        assist=messagebox.askyesnocancel("Import method",
            "Send task titles to Luna for kind, value and effort suggestions?\n\nYes uses one T3 agent step. No imports locally. All rows start as drafts.")
        if assist is None:
            return
        def imported():
            if messagebox.askyesno("Draft saved","Use this new draft list? You can reconnect the original list later."):
                self.vars["list"].set(target)
                self.save()
        self.launch(["migrate",source,target]+(["--assist"] if assist else []),imported)

    def launch(self,args,success=None):
        if self.busy:
            self.note("An operation is already running.")
            return
        import queue,threading
        events=queue.Queue()
        def work():
            try:
                with sp.Popen([sys.executable,"-X","utf8","-I","-B",str(SRC/"desk.py"),*args],cwd=SRC,
                              creationflags=sp.CREATE_NO_WINDOW,stdout=sp.PIPE,stderr=sp.STDOUT,encoding="utf8",
                              errors="replace") as proc:
                    for line in proc.stdout:
                        events.put(line)
                    events.put(proc.wait())
            except OSError as exc:
                events.put(str(exc))
                events.put(1)
        def pump():
            while not events.empty():
                event=events.get()
                if isinstance(event,int):
                    self.busy=False
                    self.go.state(["!disabled"])
                    self.refresh()
                    if event==0 and success:
                        success()
                    return
                self.note(event)
                self.refresh()
            self.window.after(300,pump)
        self.busy=True
        self.go.state(["disabled"])
        self.refresh()
        threading.Thread(target=work,daemon=True).start()
        pump()


def open_window():
    window=tk.Tk()
    app=Desk(window)
    def close():
        if app.busy:
            app.note("Pause and wait for cleanup before closing.")
        else:
            window.destroy()
    window.protocol("WM_DELETE_WINDOW",close)
    window.mainloop()
