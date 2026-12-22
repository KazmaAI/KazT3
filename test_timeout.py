"""Offline B6 probe. Only retired test homes with a confirmed interrupted builder qualify."""
from contextlib import closing
import json
import re
from pathlib import Path
import sqlite3
import sys
import tempfile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from trial_policy import counts
from gate import Hold, clean, git, require, verify, pin
from trial_gate import source


def run(root):
    state=json.loads((root/"trial.json").read_text())
    policy=json.loads((root/"permit.json").read_text())
    require(state["unchanged"] and state["remainingChildren"]==0 and len(state["servers"])==1
            and state["servers"][0].get("killed"),"unresolved-server")
    require(state["counts"]==state["beforeStop"]==counts(root)==dict(attempts=1,turns=1,auxiliary=0,used=1),
            "unexpected-usage")
    run=state["runs"][-1]
    require(run["status"]=="stopped" and run["steps"]==[["reserve","completed"],["build","failed"]],
            "unexpected-steps")
    db=root/"userdata/statev2.sqlite"
    with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as c:
        result=c.execute("""SELECT s.attempts,s.detail,a.provider,a.status,t.status
            FROM workflow_steps s JOIN orchestration_v2_projection_run_attempts a
              ON s.thread_id=a.thread_id AND s.turn_id=a.run_id
            JOIN orchestration_v2_projection_provider_turns t ON t.run_attempt_id=a.attempt_id
            WHERE s.name='build' AND s.run_id=? AND s.status='failed'""",(run["id"],)).fetchall()
        require(len(result)==1 and result[0][0]==1 and result[0][1].startswith(
            "the agent's turn was stopped: it was not done after ") and
            result[0][2:]==(policy["builder"]["instanceId"],"interrupted","interrupted"),"timeout-unconfirmed")
        require(not c.execute("SELECT 1 FROM orchestration_v2_projection_runtime_requests WHERE status='pending'").fetchone(),
                "unresolved-request")
    require(not any((root/x).exists() for x in ("submission.json","candidate.json","review.json")),"prior-submission")
    paths=list((root/"worktrees/worker").iterdir())
    require(len(paths)==1,"writer-count")
    repo=root/"integration"
    base=pin(repo,policy["base"])
    require(git(repo,"ls-tree",base,"maths.py").startswith("100644 blob ") and
            git(repo,"show",base+":maths.py")=="def add(a,b): return a-b","unknown-fixture")
    for tree in [repo,root/"worker",*paths]:
        clean(tree,base)
    # A synthetic replacement works on a separate repository with no shared refs.
    with tempfile.TemporaryDirectory(prefix="kazt3-b6-") as tmp:
        dest=Path(tmp)/"replacement"
        git(repo,"clone","-q","--no-local","--no-checkout",str(repo),str(dest))
        git(dest,"remote","remove","origin")
        git(dest,"checkout","-q","--detach",base)
        (dest/"maths.py").write_text(source)
        git(dest,"-c","user.name=Fixture","-c","user.email=fixture@example.invalid",
            "commit","-qm","Synthetic fallback","--","maths.py")
        oid=git(dest,"rev-parse","HEAD")
        require(git(dest,"show","-s","--format=%P",oid)==base,"wrong-base")
        (Path(tmp)/"trusted.py").write_text("import runpy\nadd=runpy.run_path('maths.py')['add']\nvalues=[add(3,0),add(2,3)]\n")
        verify(dest,oid,[sys.executable,"-I","-B",str(Path(tmp)/"trusted.py")])
        for tree in [repo,root/"worker",*paths]:
            clean(tree,base)
        print(json.dumps(dict(provider=result[0][2],timeout=result[0][1],base=base,synthetic=oid)))


if __name__=="__main__":
    try:
        require(len(sys.argv)==2 and re.fullmatch("[a-z0-9_]{8}",sys.argv[1]),"fixture-id")
        run(Path(tempfile.gettempdir())/("kazt3-0a-"+sys.argv[1]))
    except Hold as exc:
        raise SystemExit("HOLD: "+str(exc)) from None
