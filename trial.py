"""Disposable Windows T3 trial. Live modes require an unspent test allocation."""
from __future__ import annotations
import hashlib
import struct
import json
import os
import shutil
import subprocess as sp
import sys
import time
from pathlib import Path

claude=dict(instanceId="claudeAgent",model="claude-opus-5-5")
codex=dict(instanceId="codex",model="gpt-6.3-astra",
           options=[dict(id="reasoningEffort",value="medium")])
pairings={"pair":(claude,codex),"reverse":(codex,claude)}
if sys.argv[1:]==["--roles"]:
    print("Disposable T3 fixture | automatic fresh threads | one-use grants required")
    for name,(builder,checker) in pairings.items():
        print("--"+name," BUILD",builder["model"]," CHECK",checker["model"])
    print("Codex effort medium. No existing chats are reused. No live calls made.")
    sys.exit(0)

src=Path(__file__).resolve().parent
sys.path.insert(0,str(src))
defect=sys.argv[1:]==["--defect"]
review=defect or (len(sys.argv)==4 and sys.argv[1]=="--review")
reverse=sys.argv[1:]==["--reverse"]
live=review or reverse or sys.argv[1:]==["--pair"]
selection="reverse" if reverse else "pair"
if not live and len(sys.argv)!=1:
    raise SystemExit("Unsupported arguments")
from checks import Hold, Job, require
from trial_policy import claim, control_dir, counts, display_counts, inventory, sonar_clear

if live:
    try:
        rev=sp.check_output(["git","rev-parse","HEAD"],cwd=src,text=True).strip()
        require(not sp.check_output(["git","status","--porcelain","-uall"],cwd=src),"dirty-runner")
        directory=control_dir()
        grant=claim(directory,"defect" if defect else "review" if review else selection,rev)
    except Hold as exc:
        raise SystemExit("HOLD: "+str(exc)) from None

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
    f.env["T3CODE_AUTO_BOOTSTRAP_PROJECT_FROM_CWD"]="false"
    job=Job()
    job.assign(-1)
    return job


def db_counts():
    return counts(root)


def configure(base):
    config=root/"userdata/settings.json"
    settings=json.loads(config.read_text())
    settings.update(continueThreadsAfterServerUpdate=False,autoResumeLimitedThreads=False,
                    autoUpdateProviders=False,agentFeedbackMode="off")
    if live:
        check("0.1.17" in f.report["version"],"recheck T3 version")
        home=directory/"profile"
        require(inventory(home)==grant["profile"],"profile-drift")
        f.env["USERPROFILE"]=f.env["HOME"]=str(home)
        report["grant"]=grant["id"]
        sonar=shutil.which("sonar")
        require(sonar,"sonar-unavailable")
        f.env["PATH"]+=";"+str(Path(sonar).parent)
        for key in ("HTTPS_PROXY","HTTP_PROXY"):
            f.env.pop(key,None)
        sonar_clear(sp.run([sonar,"hook","claude-prompt-submit"],**f.kw,capture_output=True,
            input=json.dumps(dict(prompt="Fix addition in disposable maths fixture",cwd=str(root))).encode(),
            timeout=15))
        for instance,binary,subdir in [("claudeAgent","claude",".claude"),("codex","codex",".codex")]:
            exe=shutil.which(binary)
            check(exe,"missing provider")
            profile=str(home/subdir)
            f.env[{"codex":"CODEX_HOME","claude":"CLAUDE_CONFIG_DIR"}[binary]]=profile
            f.env["PATH"]+=";"+str(Path(exe).parent)
            settings["providerInstances"][instance]=dict(driver=instance,enabled=(not review or instance=="codex"),
                config=dict(binaryPath=exe,homePath=profile))
        f.env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"]="1"
        f.env["DISABLE_AUTOUPDATER"]="1"
        result=sp.run([shutil.which("claude"),"auth","status","--json"],**f.kw,capture_output=True,timeout=15)
        auth=json.loads(result.stdout)
        check(result.returncode==0 and auth["loggedIn"] and auth["authMethod"]=="claude.ai" and auth["subscriptionType"]=="max","Claude sign-in")
        result=sp.run([shutil.which("codex"),"login","status"],**f.kw,capture_output=True,timeout=15)
        check(result.returncode==0 and b"ChatGPT" in result.stdout+result.stderr,"Codex sign-in")
        require(inventory(home)==grant["profile"],"profile-drift")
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
            print(summary,display_counts(root),flush=True)
            last=summary
        if status in ("stopped","completed","failed","paused") or (status=="waiting" and row["detail"]=="decision"):
            report["runs"].append(dict(id=rid,status=status,steps=summary[1],updatedAt=row["updatedAt"]))
            return row
        time.sleep(1)
    raise TimeoutError("fixture deadline")


def main():
    initial=f.snapshot()
    job=guard()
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
            builder,checker=pairings[selection]
            policy=dict(base=base,builder=builder,checker=checker)
            report["selection"]=grant["mode"]
            require(inventory(directory/"profile")==grant["profile"],"profile-drift")
            policy["profile"]=grant["profile"]
            if review:
                # Explicit operator handoff in a fresh fixture. Never commit in the original.
                if defect:
                    from trial_gate import defect_source
                    data=defect_source.encode()
                    policy["planted"]=True
                else:
                    path=Path(sys.argv[2]).resolve()
                    data=path.read_bytes()
                    check(path.name=="maths.py" and hashlib.sha256(data).hexdigest()==sys.argv[3]
                          and data.replace(b"\r\n",b"\n")==b"def add(a,b): return a+b\n","unverified handoff")
                copy=root/"operator"
                f.git("worktree","add","--detach",str(copy),base,repo=root/"worker")
                (copy/"maths.py").write_bytes(data)
                f.git("commit","-qm","Supervised fixture handoff","--","maths.py",repo=copy)
                policy["handoff"]=f.git("rev-parse","HEAD",repo=copy)
                report["supervisedSourceSha256"]=hashlib.sha256(data).hexdigest()
            (root/"permit.json").write_text(json.dumps(policy))
            result=launch("review" if review else "pair",base)
            if defect:
                check(result["status"]=="stopped" and result["detail"]=="review-fix","defect missed or inconclusive")
                found=json.loads((root/"review.json").read_text())
                check(found["verdict"]=="FIX" and found["commit"]==policy["handoff"]
                      and any("negative" in x.lower() for x in found["findings"]),"check finding manually")
                check(not f.git("for-each-ref","--format=%(refname)","refs/phase0/prepared")
                      and not f.cli("questions") and f.git("rev-parse","HEAD")==base,"unsafe defect routing")
                report["detected"]=dict(candidate=found["commit"],base=base,verdict="FIX")
            elif result["status"]!="waiting" or result["detail"]!="decision":
                raise SystemExit("HOLD: trial did not reach the decision. Inspect the local receipt.")
            else:
                check(db_counts()["used"]==(1 if review else 2),"turn count")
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
        finally:
            try:
                if f.server is not None:
                    report["beforeStop"]=display_counts(root)
            finally:
                f.kill()
            for _ in range(40):
                if job.active()==1:
                    break
                time.sleep(.05)
            report["remainingChildren"]=job.active()-1
            report.update(servers=f.report.get("servers"),unchanged=initial==f.snapshot())
            try:
                report["counts"]=db_counts()
                require(report.get("beforeStop")==report["counts"],"usage-changed-at-stop")
            except Hold:
                report["usage"]="unknown"
                raise
            finally:
                (root/"trial.json").write_text(json.dumps(report,indent=2))
                print(report,flush=True)
    check(report["remainingChildren"]==0,"worker termination unconfirmed")
    check(report["counts"]["used"]==((1 if review else 2) if live else 0),"unreconciled usage")
    check(report["unchanged"],"P5 changed")


if __name__=="__main__":
    try:
        main()
    except Hold as exc:
        raise SystemExit("HOLD: "+str(exc)) from None
