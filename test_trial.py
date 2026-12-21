"""Offline regression for the two observed live holds. Run with py -3.14 -I -B test_trial.py."""
import json
from pathlib import Path
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parent))
import trial as t
from trial_gate import Hold, parse, submit

f, root, check=t.f,t.root,t.check


def reject(reason, fn, *args):
    try:
        fn(*args)
    except Hold as e:
        check(str(e)==reason, str(e))
        return
    raise AssertionError("accepted "+reason)


def negatives(base):
    work=root/"negative"
    f.git("worktree","add","-b","fixture/build",str(work),base,repo=root/"worker")
    args=work,base,"abc"
    grant=dict(submit="maths.py",run="abc",base=base)
    reject("bad-json",parse,"Child task completed without an assistant result.")
    reject("duplicate-field",parse,'{"verdict":"FIX","verdict":"PASS"}')
    reject("worker-hold",parse,'{"hold":"no permission"}')
    reject("unexpected-edits",submit,*args,grant)
    (work/"maths.py").write_text("def add(a,b): return a*b\n")
    reject("unexpected-source",submit,*args,grant)
    (work/"maths.py").write_text("def add(a,b): return a+b\n")
    for wrong in ({},{"run":"other"},{"base":"other"},{"submit":"base.txt"},{"extra":1}):
        reject("bad-submission",submit,*args,{**grant,**wrong} if wrong else {})
    (work/"extra").touch()
    reject("unexpected-edits",submit,*args,grant)
    (work/"extra").unlink()
    f.git("add","maths.py",repo=work)
    reject("unexpected-edits",submit,*args,grant)
    check(f.git("rev-parse","HEAD",repo=work)==base,"negative case committed")
    f.git("worktree","remove","--force",str(work),repo=root/"worker")
    f.git("branch","-D","fixture/build",repo=root/"worker")


def simulate(base):
    # Inject only in this disposable copy. Providers stay disabled throughout.
    workflow=root/"workflows/trial.ts"
    code=workflow.read_text()
    for role in ("build","check"):
        code=code.replace('agent.try("'+role+'",', 'fake("'+role+'",')
    mock="""
  const fake=(role,args)=>Effect.gen(function*(){
    const value=yield* gate(role,args.workspace)
    return {outcome:"done",value:JSON.stringify(value)}
  })
"""
    code=code.replace("  let frozen",mock+"  let frozen")
    code=code.replace('Effect.sync(() => {','Effect.gen(function* () {').replace(
        'return JSON.parse(data)','if(op==="prepare" && JSON.parse(data).value && process.getBuiltinModule("node:fs").existsSync("BARRIER")) yield* Effect.sleep("30 seconds"); return JSON.parse(data)')
    workflow.write_text(code.replace("BARRIER",(root/"block").as_posix()))
    gate=root/"trial_gate.py"
    mock_py="""
    if op in ("build","check"):
        require(raw["branch"]=="fixture/"+op,"missing-explicit-branch")
        work=root/op
        git(worker,"worktree","add","-b",raw["branch"],str(work),raw["baseRef"])
        if op=="build":
            (work/"maths.py").write_text("def add(a,b): return a+b"+chr(10))
            return dict(submit="maths.py",base=base,run=run)
        return dict(verdict="PASS",commit=git(work,"rev-parse","HEAD"))
"""
    gate.write_text(gate.read_text().replace('    state=root/',mock_py+'    state=root/').replace(
        'rows==([] if op=="supervised" else [("completed",)])','rows==[]'))
    (root/"permit.json").write_text(json.dumps(dict(base=base)))
    (root/"block").touch()
    f.start()
    rid=f.cli("start","trial","--key","offline/1","--input",json.dumps(dict(mode="pair",base=base)))["run"]["runId"]
    ref=root/"integration/.git/refs/phase0/prepared/trial"
    for _ in range(180):
        if ref.exists():
            break
        time.sleep(.1)
    before=f.cli("show",rid)
    check(ref.exists() and before["steps"][-1]["name"]=="prepare" and before["steps"][-1]["status"]=="running",
          str([(s["name"],s["status"]) for s in before["steps"]]))
    original=ref.read_text().strip()
    f.kill()
    (root/"block").unlink()
    f.start()
    for _ in range(25):
        after=f.cli("show",rid)
        if after["run"]["detail"]=="decision":
            break
        time.sleep(.25)
    check(after["run"]["status"]=="waiting" and after["run"]["detail"]=="decision","no question")
    check(ref.read_text().strip()==original and f.git("rev-parse","HEAD")==base,"moved")
    attempts={s["name"]:s["attempts"] for s in after["steps"]}
    check(attempts["build"]==attempts["check"]==1 and attempts["prepare"]==2,"repeated worker")
    check(not any(t.db_counts().values()),"unexpected provider")
    print(rid,original,attempts)
    f.cli("cancel",rid)


if __name__=="__main__":
    t.guard()
    initial=f.snapshot()
    try:
        base=f.setup()
        t.configure(base)
        negatives(base)
        simulate(base)
    finally:
        f.kill()
    check(initial==f.snapshot(),"P5 changed")
    print("PASS offline submissions and interrupted prepare. Zero workers.")
