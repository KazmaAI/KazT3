"""Offline regression for the two observed live holds. Run with py -3.14 -I -B test_trial.py."""
import json
from pathlib import Path
import sys
import os
import shutil

sys.path.insert(0,str(Path(__file__).resolve().parent))
import test_support as synthetic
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


def simulate(base,job,op):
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
    workflow.write_text(code.replace("/trial_gate.py","/test_support.py"))
    shutil.copyfile(Path(__file__).with_name("test_support.py"),root/"test_support.py")
    synthetic.init(root/"synthetic")
    for name in (".codex",".claude"):
        (root/"profile"/name).mkdir()
    policy=synthetic.policy(base,root/"profile")
    if op=="dirty":
        policy["interruptWriter"]=True
    (root/"permit.json").write_text(json.dumps(policy))
    f.start()
    row=t.launch("pair",base,job,op)
    if op=="dirty":
        check(row["status"]=="interrupted" and t.report["preserved"]["hold"]=="unresolved-writer"
              and not any(t.db_counts().values()),"unsafe dirty recovery")
        return
    check(row["status"]=="waiting" and row["detail"]=="decision","no question")
    check(f.git("rev-parse","HEAD")==base and not any(t.db_counts().values()),"unexpected effect")
    print(row["runId"],t.report["interruptions"],t.report["attempts"])
    f.cli("cancel",row["runId"])


if __name__=="__main__":
    job=t.guard()
    op=os.environ.get("KAZT3_OFFLINE_BARRIER","both")
    initial=f.snapshot()
    try:
        base=f.setup()
        t.configure(base,"" if op=="dirty" else op)
        negatives(base)
        simulate(base,job,op)
    finally:
        f.kill()
    check(initial==f.snapshot(),"P5 changed")
    print("PASS offline submissions and interrupted",op,"| Zero workers.")
