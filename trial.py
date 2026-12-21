"""Disposable Windows T3 trial. Live modes require an unspent test allocation."""
from __future__ import annotations
import hashlib
import ctypes
import struct
import json
import os
import shutil
import sqlite3
import subprocess as sp
import sys
import time
from pathlib import Path

src=Path(__file__).resolve().parent
sys.path.insert(0,str(src))
review=len(sys.argv)==4 and sys.argv[1]=="--review"
live=review or sys.argv[1:]==["--pair"]
if not live and len(sys.argv)!=1:
    raise SystemExit("Unsupported arguments")
# This evidence checkpoint is closed. Starting a fresh fixture must not reset spend.
if live:
    receipt=json.loads((src/"evidence/phase0b1.json").read_text())
    used=sum(max(len(r["attempts"]),len(r["turns"]))+len(r["auxiliary"]) for r in receipt["runs"])
    required=2 if review else 4
    if used+required>min(4,receipt["limit"]):
        raise SystemExit("HOLD: Phase 0B1 allocation consumed. No provider started.")
import phase0 as f

root=f.root
check=f.check
report={"live":live,"limit":(2 if review else 4) if live else 0,"runs":[]}


def guard():
    # Verify the retry implementation used in the offline probes.
    with (f.exe/"resources/server.asar").open("rb") as archive:
        _,offset,_,length=struct.unpack("<4I",archive.read(16))
        entry=json.loads(archive.read(length))
        for name in "apps/server/dist/workflowAgent-Clc14HLG.mjs".split("/"):
            entry=entry["files"][name]
        archive.seek(8+offset+int(entry["offset"]))
        digest=hashlib.sha256(archive.read(entry["size"])).hexdigest()
        check(digest=="11a3488be1f4b324b611a9e2b1c48f10b0bcdfb0e8eeb202fc9d073187ba3ef3","unknown retry policy")
    # Job applies to this short-lived Python process and its descendants only.
    k=ctypes.WinDLL("kernel32",use_last_error=True)
    k.CreateJobObjectW.restype=ctypes.c_void_p
    job=ctypes.c_void_p(k.CreateJobObjectW(None,None))
    limits=ctypes.create_string_buffer(144)
    struct.pack_into("<I",limits,16,0x2000)  # KILL_ON_JOB_CLOSE
    check(job.value and k.SetInformationJobObject(job,9,limits,144) and
          k.AssignProcessToJobObject(job,ctypes.c_void_p(-1)), "fixture job unavailable")
    f.env["T3CODE_AUTO_BOOTSTRAP_PROJECT_FROM_CWD"]="false"


def db_counts():
    db=root/"userdata/statev2.sqlite"
    with sqlite3.connect(db.as_uri()+"?mode=ro",uri=True) as conn:
        counts={name:conn.execute("select count(*) from "+name).fetchone()[0] for name in (
            "orchestration_v2_projection_run_attempts","orchestration_v2_projection_provider_turns",
            "projection_threads")}
        counts["user_messages"]=conn.execute("select count(*) from projection_thread_messages where role='user'").fetchone()[0]
    conn.close()
    return counts


def configure(base):
    config=root/"userdata/settings.json"
    settings=json.loads(config.read_text())
    settings.update(continueThreadsAfterServerUpdate=False,autoResumeLimitedThreads=False,
                    autoUpdateProviders=False,agentFeedbackMode="off")
    if live:
        check("0.1.17" in f.report["version"],"recheck T3 version")
        f.env["USERPROFILE"]=os.environ["USERPROFILE"]
        f.env["PATH"]+=";"+str(Path(shutil.which("sonar")).parent)
        check(sp.run(["sonar","hook","claude-prompt-submit"],**f.kw,capture_output=True,
            input=json.dumps(dict(prompt="Fix addition in disposable maths fixture",cwd=str(root))).encode(),
            timeout=15).returncode==0,"Sonar prompt hook unavailable")
        for key in ("HTTPS_PROXY","HTTP_PROXY"):
            f.env.pop(key,None)
        for instance,binary,home in [("claudeAgent","claude",".claude"),("codex","codex",".codex")]:
            exe=shutil.which(binary)
            check(exe,"missing provider")
            profile=str(Path.home()/home)
            f.env[{"codex":"CODEX_HOME","claude":"CLAUDE_CONFIG_DIR"}[binary]]=profile
            f.env["PATH"]+=";"+str(Path(exe).parent)
            settings["providerInstances"][instance]=dict(driver=instance,enabled=True,
                config=dict(binaryPath=exe,homePath=profile))
        f.env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"]="1"
        f.env["DISABLE_AUTOUPDATER"]="1"
        result=sp.run([shutil.which("claude"),"auth","status","--json"],**f.kw,capture_output=True,timeout=15)
        auth=json.loads(result.stdout)
        check(result.returncode==0 and auth["loggedIn"] and auth["authMethod"]=="claude.ai" and auth["subscriptionType"]=="max","Claude sign-in")
        result=sp.run([shutil.which("codex"),"login","status"],**f.kw,capture_output=True,timeout=15)
        check(result.returncode==0 and b"ChatGPT" in result.stdout+result.stderr,"Codex sign-in")
        report["subscriptionStatus"]="signed-in"
    config.write_text(json.dumps(settings))
    shutil.copyfile(src/"trial_gate.py",root/"trial_gate.py")
    code=(src/"trial.ts").read_text().replace("PYTHON_PATH",Path(sys.executable).as_posix()).replace(
        "TRIAL_PATH",(root/"trial_gate.py").as_posix()).replace("WORKER_PATH",str(root/"worker").replace("\\","\\\\"))
    (root/"workflows/trial.ts").write_text(code)


def launch(mode,base):
    row=f.cli("start","trial","--key",mode+"/1","--input",json.dumps(dict(mode=mode,base=base)))["run"]
    rid=row["runId"]
    print("Started",mode,rid,flush=True)
    last=None
    deadline=time.monotonic()+(30 if mode=="refusal" else 400)
    while time.monotonic()<deadline:
        data=f.cli("show",rid)
        row=data["run"]
        status=row["status"]
        summary=(status,[(s["name"],s["status"]) for s in data["steps"]])
        if summary!=last:
            print(summary,db_counts(),flush=True)
            last=summary
        if status in ("stopped","completed","failed","paused") or (status=="waiting" and row["detail"]=="decision"):
            report["runs"].append(dict(id=rid,status=status,steps=summary[1],updatedAt=row["updatedAt"]))
            return row
        time.sleep(1)
    raise TimeoutError("fixture deadline")


def main():
    initial=f.snapshot()
    guard()
    try:
        base=f.setup()
        configure(base)
        f.start()
        result=launch("refusal",base)
        check(result["status"]=="completed" and result["result"]==dict(fallback="synthetic",repairs=0),
              "refusal not classified")
        check(not any(db_counts().values()),"unexpected worker attempt")
        print("C1 synthetic fallback PASS",flush=True)
        if live:
            sp.run([*f.cmd,"project","add",root/"worker","--base-dir",root,"--title","Fixture"],
                   **f.kw,capture_output=True,check=True,timeout=25)
            check(not any(db_counts().values()), "unexpected project activity")
            policy=dict(base=base,builder=dict(instanceId="claudeAgent",model="claude-opus-5-5"),
                        checker=dict(instanceId="codex",model="gpt-6.3-astra",
                                     options=[dict(id="reasoningEffort",value="medium")]))
            if review:
                # Explicit operator handoff in a fresh fixture. Never commit in the original.
                path=Path(sys.argv[2]).resolve()
                data=path.read_bytes()
                check(path.name=="maths.py" and hashlib.sha256(data).hexdigest()==sys.argv[3]
                      and data.replace(b"\r\n",b"\n")==b"def add(a,b): return a+b\n","unverified handoff")
                copy=root/"operator"
                f.git("worktree","add","--detach",str(copy),base,repo=root/"worker")
                (copy/"maths.py").write_bytes(data)
                f.git("commit","-qm","Supervised fixture handoff","--","maths.py",repo=copy)
                policy["handoff"]=f.git("rev-parse","HEAD",repo=copy)
                report["supervisedSourceSha256"]=sys.argv[3]
            (root/"permit.json").write_text(json.dumps(policy))
            result=launch("review" if review else "pair",base)
            if result["status"]!="waiting" or result["detail"]!="decision":
                raise SystemExit("HOLD: trial did not reach the decision. Inspect the local receipt.")
            check((1 if review else 2)<=db_counts()["orchestration_v2_projection_provider_turns"]<=(2 if review else 3),"turn count")
            candidate=json.loads((root/"candidate.json").read_text())["commit"]
            merge=f.git("rev-parse","refs/phase0/prepared/trial")
            check(f.git("show","-s","--format=%P",merge)==base+" "+candidate,"wrong parents")
            check(f.git("rev-parse","HEAD")==base,"target moved")
            report["verified"]=dict(candidate=candidate,merge=merge,base=base)
    finally:
        try:
            if f.server and f.server.poll() is None:
                for row in f.cli("list"):
                    if row["status"] in ("waiting","running","paused"):
                        f.cli("cancel",row["runId"])
                report["counts"]=db_counts()
        finally:
            f.kill()
            report.update(servers=f.report.get("servers"),unchanged=initial==f.snapshot())
            (root/"trial.json").write_text(json.dumps(report,indent=2))
            print(report,flush=True)
    check(report["unchanged"],"P5 changed")


if __name__=="__main__":
    main()
