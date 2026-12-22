"""One T3 server lifetime per task or explicitly requested import. No resume."""
from pathlib import Path
import sys
import json
import time
import shutil
import subprocess as sp
sys.path.insert(0,str(Path(__file__).resolve().parent))

import trial as t
import backlog as b
from checks import Hold,require
from trial_policy import counts, control_dir, inventory

f=t.f
root=f.root


def session(folder):
    s=b.read(folder/"permit.json")
    with (folder/"claimed").open("x") as lock:
        lock.write(str(root))
    job=t.guard()
    initial=f.snapshot()
    result=dict(home=str(root),ok=False,reason="No confirmed completion")
    try:
        f.setup(shell_only=True)
        home=control_dir()
        require(s["profile"]==str(home/"profile") and inventory(home/"profile")==s["inventory"],"Profile changed")
        t.configure_providers(True,home,dict(profile=s["inventory"],id=s["key"]),"migration" in s,
                              "Review a small offline lab task and reply in JSON.")
        if "migration" not in s:
            ids={s["roles"][k]["instanceId"] for k in ("build","check","audit")}
            cfg=root/"userdata/settings.json"
            settings=b.read(cfg)
            providers=settings["providerInstances"]
            for k in ("codex","claudeAgent"):
                providers[k]["enabled"]=k in ids
            if "antigravity" in ids:
                b.agy(requested=[s["roles"][k]["model"] for k in b.ROLES
                                 if s["roles"][k]["instanceId"]=="antigravity"])
                f.env["HOME"]=f.env["USERPROFILE"]=str(b.gemini_home())
                providers["antigravity"]=dict(driver="antigravity",enabled=True,
                                              config=dict(binaryPath=shutil.which("agy")))
            b.save(cfg,settings)
        worker=root/"worker"
        worker.mkdir()
        f.git("init","-q","-b","main",repo=worker)
        (worker/"README.txt").write_text("Empty worker workspace. Use the provided data only.")
        f.git("add","README.txt",repo=worker)
        f.git("commit","-qm","Empty workspace",repo=worker)
        s.update(root=str(root),seed=f.git("rev-parse","HEAD",repo=worker),slot=0,events=[],expected={},
                 seen=[],repairs=0)
        b.save(root/"session.json",s)
        code=(f.src/"lab.ts").read_text(encoding="utf8")
        for key,path in dict(PYTHON_PATH=Path(sys.executable),LAB_ROOT=root,
                             ENGINE_PATH=f.src/"lab_gate.py",WORKER_PATH=worker).items():
            code=code.replace(key,path.as_posix() if key!="WORKER_PATH" else str(path).replace("\\","\\\\"))
        (root/"workflows/lab.ts").write_text(code,encoding="utf8")
        f.start()
        sp.run([*f.cmd,"project","add",worker,"--base-dir",root,"--title","Lab"],**f.kw,
               check=True,capture_output=True,timeout=25)
        require(not counts(root)["used"],"Unexpected startup usage")
        row=f.cli("start","lab","--key",s["key"],"--input",json.dumps(dict(key=s["key"])))["run"]
        rid=row["runId"]
        result["run"]=rid
        deadline=time.monotonic()+min(1500,130*s["limit"])
        previous=None
        while time.monotonic()<deadline:
            data=f.cli("show",rid)
            run=data["run"]
            status=run["status"]
            steps=data["steps"]
            current=tuple((x["name"],x["status"]) for x in steps)
            if current!=previous and current:
                print(s["key"],*current[-1],flush=True)
                previous=current
            if (Path(s["home"])/"paused").exists():
                f.cli("cancel",rid)
                raise Hold("Paused during work. Check the last worker before rescoping.")
            if status in ("stopped","failed","paused","completed"):
                break
            time.sleep(1)
        else:
            f.cli("cancel",rid)
            raise Hold("Timed out. Inspect the interrupted assignment.")
        state=b.read(root/"session.json")
        result.update(events=state["events"],repairs=state["repairs"],fixes=state.get("fixes",[]))
        if status!="completed":
            reason=run.get("detail") if status=="stopped" else None
            raise Hold(reason or "Workflow failed. Inspect the local receipt.")
        require(run["result"]==state["finish"]["finish"],"Missing completion receipt")
        counts(root,run=rid,expected=state["expected"])
        for line in f.git("worktree","list","--porcelain",repo=worker).splitlines():
            if line.startswith("worktree "):
                where=Path(line[9:])
                require(f.git("rev-parse","HEAD",repo=where)==s["seed"] and
                        not f.git("status","--porcelain","-uall","--ignored",repo=where),"Worker changed its workspace")
        require(inventory(home/"profile")==s["inventory"],"Profile drift after review")
        result.update(ok=True,reason="Completed",**state["finish"])
    except Exception as exc:
        result["reason"]=str(exc) if isinstance(exc,Hold) else type(exc).__name__+" in local session"
    finally:
        f.kill()
        for _ in range(100):
            if job.active()==1:
                break
            time.sleep(.1)
        result["children"]=job.active()-1
        try:
            result["usage"]=counts(root)
        except Hold:
            result.update(ok=False,reason="Usage unknown. Reconcile local records.")
        if result["children"] or f.snapshot()!=initial:
            result.update(ok=False,reason="Check cleanup or concurrent modifications")
        if result["ok"] and (result["usage"]["used"]!=len(result["events"]) or result["usage"]["auxiliary"]):
            result.update(ok=False,reason="Usage changed during shutdown")
        b.save(folder/"result.json",result)


if __name__=="__main__":
    session(Path(sys.argv[1]))
