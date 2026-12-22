"""Offline-only adapter. Real T3 state is never edited. Simulated rows live in another directory."""
import json
import os
from pathlib import Path
import sqlite3
import sys
from contextlib import closing

sys.path.insert(0,str(Path(__file__).resolve().parent))
import trial_gate as tg
from trial_policy import counts, inventory


def init(home):
    (home/"userdata/logs").mkdir(parents=True)
    (home/"userdata/logs/server.trace.ndjson").write_text('{"name":"fixture"}\n')
    with closing(sqlite3.connect(home/"userdata/statev2.sqlite")) as db:
        db.executescript("""
        CREATE TABLE workflow_steps(run_id,name,kind,status,thread_id,turn_id,result_json);
        CREATE TABLE orchestration_v2_projection_run_attempts(
            attempt_id,thread_id,run_id,provider,provider_instance_id,status);
        CREATE TABLE orchestration_v2_projection_provider_turns(run_attempt_id,thread_id,status);
        """)


def emit(home,run,role,reply,status="completed",thread=None,instance=None):
    instance=instance or ("claudeAgent" if role=="build" else "codex")
    thread=thread or role+"-thread"
    with closing(sqlite3.connect(home/"userdata/statev2.sqlite")) as db, db:
        db.execute("INSERT INTO workflow_steps VALUES(?,?,?,?,?,?,?)",
                   (run,role,"agent",status,thread,role,json.dumps(reply)))
        db.execute("INSERT INTO orchestration_v2_projection_run_attempts VALUES(?,?,?,?,?,?)",
                   (role,thread,role,instance,instance,status))
        db.execute("INSERT INTO orchestration_v2_projection_provider_turns VALUES(?,?,?)",
                   (role,thread,status))


def policy(base,profile):
    return dict(base=base,profile=inventory(profile),builder=dict(instanceId="claudeAgent"),
                checker=dict(instanceId="codex"))


def simulate(op,run,raw):
    home=tg.root/"synthetic"
    if op not in ("build","check"):
        tg.counts=lambda _,**kw: counts(home,**kw)
        return tg.execute(op,run,raw)
    tg.require(raw["branch"]=="fixture/"+op,"missing-explicit-branch")
    work=tg.root/op
    tg.git(tg.worker,"worktree","add","-b",raw["branch"],str(work),raw["baseRef"])
    if op=="build":
        (work/"maths.py").write_text(tg.source)
        if json.loads((tg.root/"permit.json").read_text()).get("interruptWriter"):
            import time
            time.sleep(2)
        reply=dict(submit="maths.py",base=raw["baseRef"],run=run)
    else:
        reply=dict(verdict="PASS",commit=tg.git(work,"rev-parse","HEAD"),findings=[])
    emit(home,run,op,json.dumps(reply,separators=(",",":")))
    return reply


if __name__=="__main__":
    try:
        print(json.dumps(dict(value=simulate(*sys.argv[1:],json.load(sys.stdin)))))
    except tg.Hold as exc:
        print(json.dumps(dict(hold=str(exc))))
