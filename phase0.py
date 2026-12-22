"""Windows-only offline T3 acceptance runner. No agent calls or real repositories."""
from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import socket
import subprocess as sp
import sys
import tempfile
import time
from pathlib import Path

src = Path(__file__).resolve().parent
sys.path.insert(0,str(src))
root = Path(tempfile.mkdtemp(prefix="kazt3-0a-")).resolve()
print("Disposable folder", root, flush=True)
exe = Path(os.environ["LOCALAPPDATA"]) / "Programs/t3code"
cmd = [exe / "T3 Code (Beta).exe", exe / "resources/server.asar/apps/server/dist/bin.mjs"]
env = {k: os.environ[k] for k in ("SystemRoot","WINDIR","COMSPEC","PATHEXT","SystemDrive")}
env.update(PATH=str(Path(shutil.which("git")).parent)+";"+env["SystemRoot"]+r"\System32",
           T3CODE_HOME=str(root), T3CODE_WORKFLOWS=str(root/"workflows"),
           T3CODE_TELEMETRY_ENABLED="false", ELECTRON_RUN_AS_NODE="1",
           T3CODE_DESKTOP_CLI_LAUNCHER="1", CI="true", GIT_CONFIG_NOSYSTEM="1",
           GIT_CONFIG_GLOBAL="NUL", GIT_ALLOW_PROTOCOL="file", GIT_TERMINAL_PROMPT="0",
           HTTP_PROXY="http://127.0.0.1:1", HTTPS_PROXY="http://127.0.0.1:1", NO_PROXY="localhost,127.0.0.1")
for kind in ("AUTHOR","COMMITTER"):
    env["GIT_"+kind+"_NAME"]="Fixture"
    env["GIT_"+kind+"_EMAIL"]="fixture@example.invalid"
for k in ("HOME","USERPROFILE","LOCALAPPDATA","APPDATA","CODEX_HOME","CLAUDE_CONFIG_DIR","TMP","TEMP"):
    env[k]=str(root/"profile")
kw = dict(env=env, cwd=root, creationflags=sp.CREATE_NO_WINDOW)
server = None
ids = {}
report = {"runs":{}, "windows":platform.platform(), "restartContinuation":True}
def check(cond, why):
    if not cond:
        raise RuntimeError(why)

def snapshot():
    folder = Path(os.environ.get("T3CODE_WORKFLOWS",Path.home()/".t3/workflows"))
    return (folder.exists(), {str(p):hashlib.sha256(p.read_bytes()).digest()
            for p in folder.rglob("*") if p.is_file()},
            sp.check_output(["git","--no-optional-locks","status","--porcelain","-uall"],cwd=src))

def cli(*args):
    expect_json = args[0] not in ("signal","cancel")
    output = sp.run([*cmd,"workflow",*args,"--base-dir",root,*(["--json"] if expect_json else [])],
                    **kw,capture_output=True,timeout=20)
    check(output.returncode == 0, f"T3 {args[0]} failed, inspect local server.log")
    return json.loads(output.stdout) if expect_json else None

def start():
    global server
    with socket.socket() as s:
        s.bind(("127.0.0.1",0))
        port=s.getsockname()[1]
    with (root/"server.log").open("ab") as log:
        server=sp.Popen([*cmd,"--base-dir",root,"--host","127.0.0.1","--port",str(port),"--no-browser"],
                        **kw,stdout=log,stderr=log)
    report.setdefault("servers",[]).append(dict(pid=server.pid, started=time.time_ns()))
    for _ in range(50):
        check(server.poll() is None,"server stopped")
        time.sleep(.4)
        try:
            cli("list")
            return
        except RuntimeError:
            pass
    raise TimeoutError("T3 did not become ready")

def kill():
    if server and server.poll() is None:
        # Popen retains the original Windows process handle even if a PID is reused.
        server.kill()
        server.wait(10)
        report["servers"][-1]["killed"]=time.time_ns()

def git(*args,repo=None):
    return sp.check_output(["git",*args],**{**kw,"cwd":repo or root/"integration"},text=True).strip()

def setup():
    for name in ("profile","workflows","userdata"):
        (root/name).mkdir()
    for name in ("gate.py","fixture.py","checks.py","trial_policy.py"):
        shutil.copyfile(src/name,root/name)
    (root/"trusted.py").write_text(
        "from pathlib import Path\nimport runpy\nadd=runpy.run_path(str(Path.cwd()/'maths.py'))['add']\n"
        "for name, args, expected in [('zero',(3,0),3),('sum',(2,3),5)]:\n"
        "    value=add(*args)\n"
        "    if type(value) is not int or value != expected: raise SystemExit(1)\n"
        "    print(f'{name}={value}')\n"
        "print('completed=2')\n")
    report["version"]=sp.check_output([*cmd,"--version"],**kw,text=True).strip()
    (root/"userdata/settings.json").write_text(json.dumps(dict(
        workflowsEnabled=True, continueThreadsAfterServerUpdate=True,
        providerInstances={k:dict(driver=k,enabled=False,config={})
                           for k in "codex claudeAgent antigravity opencode grok".split()})))
    (root/"workflows/phase0.ts").write_text((src/"phase0.ts").read_text().replace(
        "PYTHON_PATH",Path(sys.executable).as_posix()).replace("FIXTURE_PATH",(root/"fixture.py").as_posix()))
    return sp.check_output([sys.executable,"-I","-B",root/"fixture.py"],**kw,text=True).strip()

def change(task,**values):
    f=root/(task+".json")
    if f.exists():
        state=json.loads(f.read_text())
    else:
        state=dict(task=task,rev=1,base=base,criteria="add correctly",action="merge",control="run")
        git("update-ref","refs/heads/phase0/"+task,base)
    state.update(values)
    f.write_text(json.dumps(state))
    return state

def launch(task):
    snapshot=change(task)
    key=task+"/"+str(snapshot["rev"])
    if task in ids and key!=ids[task][0]:
        active=cli("show",ids[task][1])["run"]["status"]
        if active in ("running","waiting","paused"):
            return "busy"
    run=cli("start","phase0","--key",key,"--input",json.dumps(dict(task=task,snapshot=snapshot)))["run"]
    ids[task]=key,run["runId"]
    return run["runId"]

def wait(task,status,detail):
    for _ in range(35):
        data=cli("show",ids[task][1])
        run=data["run"]
        actual=run["status"]
        value=run["result"] if actual=="completed" else run["detail"]
        if actual==status and value==detail:
            report["runs"].setdefault(task,[]).append(dict(id=run["runId"],state=actual,
                value=value,at=run["updatedAt"],steps=len(data["steps"])))
            return
        check(actual not in ("stopped","completed","failed","paused"),f"{task}: {actual} {str(value)[:120]}")
        time.sleep(.25)
    raise TimeoutError(task)

def answer(task,name,choice):
    cli("signal",json.dumps(dict(choice=choice)),"--run",ids[task][1],"--wait",name,"--id",task+"-"+name)

def expect(task, reason):
    launch(task)
    wait(task,"stopped",reason)
    check(git("rev-parse","phase0/"+task)==base,"target changed")
    check(all(q["runId"]!=ids[task][1] for q in cli("questions")),"unexpected question")

def events():
    p=root/"events.jsonl"
    return [json.loads(l) for l in p.read_text().splitlines()] if p.exists() else []

def run():
    start()
    original=launch("preflight")
    wait("preflight","completed","ready")
    check(launch("preflight")==original,"lost key")
    print("P1-P3 ready",flush=True)
    launch("positive")
    wait("positive","waiting","merge")
    answer("positive","merge","Hold")
    wait("positive","stopped","declined")
    for t,why in [("fail","tests-failed"),("dirty","dirty"),("wrong","wrong-base")]:
        expect(t,why)
    print("A1 passed",flush=True)
    for t,why in [("empty","no-commit"),("badreview","review-mismatch"),("moved","moved")]:
        expect(t,why)
    print("A2 passed",flush=True)
    fix=launch("fix")
    wait("fix","waiting","limit")
    check(len([e for e in events() if e["task"]=="fix" and e["event"]=="commit"])==4,"repair limit")
    check(len(cli("questions"))==1,"question count")
    print("A3 passed",flush=True)
    check(launch("fix")==fix,"duplicate run")
    for task in ("rescope","stop","pause"):
        launch(task)
        wait(task,"waiting","barrier")
        if task=="rescope":
            change(task,criteria="changed",rev=2)
            check(launch(task)=="busy","concurrent revision")
        else:
            change(task,control=task)
        answer(task,"barrier","Continue")
        wait(task,"stopped","rescoped" if task=="rescope" else "stopped")
    check(not any(e["event"]=="launch" for e in events()),"late launch")
    answer("fix","limit","Hold")
    wait("fix","stopped","repair-limit")
    print("A4 passed",flush=True)
    for task in ("crash1","crash2"):
        launch(task)
        wait(task,"waiting","merge")
        merge=git("rev-parse","refs/phase0/prepared/"+task)
        answer(task,"merge","Approve")
        for _ in range(80):
            if any(e["task"]==task and e["event"]=="end" and e["attempt"]=="apply" for e in events()):
                break
            time.sleep(.1)
        check(git("rev-parse","phase0/"+task)==merge,"merge did not land")
        kill()
        change(task, **({"control":"pause"} if task=="crash1" else {"criteria":"changed"}))
        start()
        wait(task,"completed","already-integrated")
        verify_merge(task,merge)
    stale("target")
    print("A5 passed",flush=True)
    for task in ("candidate","criteria","action","revision"):
        stale(task)
    launch("valid")
    wait("valid","waiting","merge")
    answer("valid","merge","Approve")
    wait("valid","completed","integrated")
    verify_merge("valid",git("rev-parse","refs/phase0/prepared/valid"))
    check(len(cli("list"))==len(ids),"unexpected run count")
    print("A6 passed",flush=True)

def verify_merge(task,merge):
    actual=git("rev-list","--merges","phase0/"+task)
    check(actual==merge,"unexpected merge history")
    report.setdefault("merges",{})[task]=git("rev-list","--parents","-1",merge)

def stale(task):
    run=launch(task)
    wait(task,"waiting","merge")
    before=base
    if task=="target":
        before=git("commit-tree",base+"^{tree}","-p",base,"-m","Independent target change")
        git("update-ref","refs/heads/phase0/target",before,base)
    elif task=="candidate":
        git("commit","--allow-empty","-qm","New candidate",repo=root/(run+"-build0"))
    else:
        change(task,**{"revision":{"rev":2},"action":{"action":"deploy"},
                       "criteria":{"criteria":"changed"}}[task])
    answer(task,"merge","Approve")
    wait(task,"stopped","stale-target" if task=="target" else "stale-approval")
    check(git("rev-parse","phase0/"+task)==before,"stale promotion")

if __name__=="__main__":
    baseline=snapshot()
    try:
        base=setup()
        run()
    finally:
        try:
            if server and server.poll() is None:
                for row in cli("list"):
                    if row["status"] in ("waiting","running","paused"):
                        cli("cancel",row["runId"])
        finally:
            kill()
            from trial_policy import counts
            report["usage"]=counts(root)
            report["agentCalls"]=report["usage"]["used"]
            report["events"]=events()
            report["unchanged"]=snapshot()==baseline
            (root/"report.json").write_text(json.dumps(report,indent=2))
    check(report["unchanged"],"P5 changed")
    check(report["agentCalls"]==0,"unexpected provider usage")
    time.sleep(1.1)
    check(events()==report["events"],"lingering activity")
    print("P5 unchanged. Offline cases passed.")
