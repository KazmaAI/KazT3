"""KazT3 Lab entry. No worker calls unless run or migration assistance is explicit."""
from pathlib import Path
import argparse
import csv
from contextlib import contextmanager
import json
import os
import shutil
import subprocess as sp
import sys
import uuid

SRC=Path(__file__).resolve().parent
sys.path.insert(0,str(SRC))
import backlog as b
from gate import git,clean,require,Hold
from trial_policy import inventory,control_dir
from lab_gate import check_content,current


def init(folder,source=None):
    folder=folder.resolve()
    require(not folder.exists(),"Choose a new lab folder")
    folder.mkdir(parents=True)
    if not source:
        source=folder/"seed"
        shutil.copytree(SRC/"examples/shop",source,ignore=shutil.ignore_patterns("__pycache__"))
        git(source,"init","-q","-b","main")
        git(source,"add","--",".")
        git(source,"-c","user.name=Lab","-c","user.email=lab@example.invalid","commit","-qm","Pocket Cart starter")
    else:
        source=source.resolve(strict=True)
        require((source/".git").is_dir(),"Select a local Git repository")
    repo=folder/"project"
    git(folder,"clone","--no-local","--no-checkout",str(source),str(repo))
    git(repo,"remote","remove","origin")
    git(repo,"config","core.hooksPath","NUL")
    git(repo,"checkout","-q","HEAD")
    (repo/".git/kazt3-lab").write_text("Private local review branches only")
    dest=folder/"tasks.csv"
    if source==folder/"seed":
        shutil.copyfile(SRC/"examples/list.csv",dest)
    else:
        sample=b.load(SRC/"examples/list.csv")[0]
        sample.update(state="draft",file="",criteria="",expect="",depends="",title="Replace this draft")
        dest.write_text(b.csv_text([sample]),encoding="utf8")
    cfg=dict(b.settings(),repo=str(repo),list=str(dest))
    connect(cfg)
    print("Created local clone",repo)


def connect(cfg):
    b.project(cfg)
    b.load(cfg["list"])
    b.save(b.home()/"settings.json",cfg)


@contextmanager
def exclusive():
    import msvcrt
    b.home().mkdir(parents=True,exist_ok=True)
    with (b.home()/"active.lock").open("a+b") as file:
        file.seek(0)
        try:
            msvcrt.locking(file.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:
            raise Hold("A dispatcher is already running") from None
        yield


def session(cfg,key,limit,**payload):
    b.validate(cfg)
    require(not (b.home()/"paused").exists(),"Paused")
    require(2<=limit<=24,"Insufficient start allowance")
    directory=b.home()/"runs"/key
    directory.mkdir(parents=True,exist_ok=False)
    profile=control_dir()/"profile"
    roles={r:b.WORKERS[cfg[r]] for r in ("build","check","audit")}
    roles["migrate"]=b.WORKERS["luna"]
    grant=dict(home=str(b.home()),key=key,limit=limit,profile=str(profile),inventory=inventory(profile),
               roles=roles,**payload)
    b.save(directory/"permit.json",grant)
    sp.run([sys.executable,"-I","-B",str(SRC/"lab_session.py"),str(directory)],cwd=SRC,check=True,timeout=1650)
    result=b.read(directory/"result.json")
    require(result["ok"],result["reason"])
    return result


def suggest(titles):
    require(len(titles)<=25 and len(json.dumps(titles))<3500,"Use at most 25 short titles for assisted import")
    with exclusive():
        return session(b.settings(),"import-"+uuid.uuid4().hex,2,migration=titles)["suggestions"]


def show(cfg):
    print("Paused" if (b.home()/"paused").exists() else "Enabled")
    if not cfg.get("repo") and not cfg.get("list"):
        print("No project connected. Choose New clone in the GUI or run kazt3.cmd init <new-folder>.")
        return
    for task,state,reason in b.rows(cfg):
        print(task["id"],task["title"],"|",state,"|",reason)


def refname(t):
    return "refs/heads/kazt3/"+t["id"]+"-r"+t["rev"]


def finalize(cfg,t,info):
    """Finish a verified receipt even if the dispatcher died after the T3 server exited."""
    from trial_policy import counts
    from trial_gate import parse
    from lab_gate import verdict
    import re
    repo=b.project(cfg)
    key=info["key"]
    require(re.fullmatch(t["id"]+"-[0-9a-f]{32}",key),"Invalid receipt key")
    folder=b.home()/"runs"/key
    require((folder/"result.json").exists(),"Unresolved worker. Check the session before a new revision.")
    result=b.read(folder/"result.json")
    grant=b.read(folder/"permit.json")
    require(result["ok"] and result["children"]==0 and grant["key"]==key
            and grant["repo"]==str(repo) and grant["list"]==cfg["list"]
            and info["signature"]==b.signature(t)==b.signature(grant["task"]),"Unconfirmed or stale result")
    root=Path(result["home"])
    require((folder/"claimed").read_text()==str(root),"Session mismatch")
    state=b.read(root/"session.json")
    oid=result["finish"]
    base=grant["base"]
    require(result["run"]==state["run"] and state["key"]==key and state["oid"]==oid
            and info["base"]==base and state["finish"]=={"finish":oid},"Receipt mismatch")
    expected=state["expected"]
    require(counts(root,run=state["run"],expected=expected)==result["usage"],"Worker usage mismatch")
    suffix="-"+str(result["repairs"])
    for name in (["check","audit"] if grant["need_audit"] else ["check"]):
        provider,raw=expected[name+suffix]
        require(provider==grant["roles"][name]["instanceId"] and verdict(parse(raw),oid)[0]=="PASS",
                "Review mismatch")
    require(git(repo,"show","-s","--format=%P",oid)==base and
            git(repo,"diff","--name-only",base,oid)==t["file"],"Unexpected candidate")
    content=git(repo,"show",oid+":"+t["file"],raw=True)
    require(content==state["text"] and not check_content(grant["old"],content,t["expect"]),"Check failed")
    current(grant)
    branch=refname(t)
    prior=git(repo,"for-each-ref","--format=%(objectname)",branch)
    require(not prior or prior==oid,"Review branch diverged")
    if not prior:
        git(repo,"update-ref",branch,oid,"0"*len(base))
    info.update(state="review",reason="Review "+branch+" before any merge",branch=branch,
                candidate=oid,repairs=result["repairs"],events=result["events"])
    b.save(b.receipt(cfg,t),info)


def dispatch(cfg,premium=False):
    with exclusive():
        repo=b.project(cfg)
        base=git(repo,"rev-parse","HEAD")
        clean(repo,base)
        require(not git(repo,"remote"),"Remove remotes from the lab clone first")
        snapshot={x["id"]:b.signature(x) for x in b.load(cfg["list"]) if x["state"]=="ready"}
        left=cfg["budget"]
        checked=False
        while True:
            require(not (b.home()/"paused").exists(),"Paused")
            tasks=b.rows(cfg)
            for old,state,reason in tasks:
                if state=="running":
                    finalize(cfg,old,b.read(b.receipt(cfg,old)))
                    print("Recovered",old["id"],"without dispatch")
                    break
                if state in ("unresolved","stale"):
                    raise Hold(old["id"]+" "+reason)
            if any(state=="running" for _,state,_ in tasks):
                continue
            selected=next((t for t,state,_ in tasks if state=="ready"),None)
            if not selected:
                print("BLOCKED" if any(r[1] not in ("postponed","done","draft") for r in tasks) else "Idle")
                show(cfg)
                return
            t=selected
            if not checked:
                b.preflight(cfg,premium)
                checked=True
            require(snapshot.get(t["id"])==b.signature(t),"Scope changed. Review the list and start again.")
            clean(repo,base)
            need_audit=t["audit"]=="yes" or t["file"].endswith(".json")
            require(left>=3+int(need_audit),"Not enough worker starts left for "+t["id"])
            path=b.receipt(cfg,t)
            branch=refname(t)
            require(not git(repo,"for-each-ref","--format=%(refname)",branch),"Branch already exists. Reconcile it.")
            require(git(repo,"ls-tree",base,"--",t["file"]).startswith("100644 blob "),"Missing or unsupported file "+t["file"])
            original=git(repo,"show",base+":"+t["file"],raw=True)
            require(0<len(original.encode())<=2500 and "\0" not in original,"Choose a small non-sensitive text file")
            require(check_content(original,original,t["expect"]),"Expected result already present. Review "+t["id"])
            key=t["id"]+"-"+uuid.uuid4().hex
            info=dict(state="running",signature=b.signature(t),base=base,key=key,file=t["file"],
                      reason="Inspect the previous run. Never resend an uncertain outcome.")
            b.save(path,info)
            print("START",t["id"],t["title"],flush=True)
            try:
                params=dict(repo=str(repo),list=cfg["list"],base=base,task=t,old=original,need_audit=need_audit)
                result=session(cfg,key,left,**params)
                left-=result["usage"]["used"]
                finalize(cfg,t,info)
                print("REVIEW",t["id"],info["candidate"],"starts left",left,flush=True)
            except Exception as exc:
                reason=str(exc) if isinstance(exc,Hold) else type(exc).__name__
                info.update(state="unresolved",reason=reason+". Inspect "+key+" before rescoping.")
                b.save(path,info)
                raise Hold(info["reason"]) from None


def main():
    p=argparse.ArgumentParser(prog="kazt3")
    commands=p.add_subparsers(dest="cmd",required=True)
    initcmd=commands.add_parser("init")
    initcmd.add_argument("folder",type=Path)
    initcmd.add_argument("--source",type=Path)
    commands.add_parser("run").add_argument("--premium",action="store_true")
    for cmd in ("status","pause","resume","gui","login-gemini","models"):
        commands.add_parser(cmd)
    conf=commands.add_parser("use")
    conf.add_argument("--project",type=Path)
    conf.add_argument("--list",type=Path)
    conf.add_argument("--budget",type=int)
    for name in ("build","check","audit"):
        conf.add_argument("--"+name,choices=b.WORKERS)
    imp=commands.add_parser("migrate")
    imp.add_argument("source",type=Path)
    imp.add_argument("dest",type=Path)
    imp.add_argument("--assist",action="store_true")
    args=p.parse_args()
    cfg=b.settings()
    flag=b.home()/"paused"
    if args.cmd=="init":
        init(args.folder,args.source)
    elif args.cmd=="use":
        for k,v in vars(args).items():
            if v is not None and k!="cmd":
                cfg["repo" if k=="project" else k]=str(v.resolve()) if isinstance(v,Path) else v
        connect(cfg)
        show(cfg)
    elif args.cmd=="models":
        import worker_models
        worker_models.show(cfg)
    elif args.cmd=="status":
        show(cfg)
    elif args.cmd=="run":
        dispatch(cfg,args.premium)
    elif args.cmd=="login-gemini":
        b.agy(login=True)
    elif args.cmd=="pause":
        flag.parent.mkdir(parents=True,exist_ok=True)
        flag.touch()
        print("Pause requested")
    elif args.cmd=="resume":
        flag.unlink(missing_ok=True)
        print("Enabled. Run separately to dispatch.")
    elif args.cmd=="migrate":
        print(b.migrate(args.source,args.dest,suggest if args.assist else None),"drafts created")
    elif args.cmd=="gui":
        import desk_ui
        desk_ui.open_window()


if __name__=="__main__":
    try:
        main()
    except (OSError,ValueError,Hold,sp.SubprocessError,csv.Error) as exc:
        raise SystemExit("HOLD / "+str(exc)) from None
