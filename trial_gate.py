"""Fixture only. A reply cannot select a path, test, command or release."""
from __future__ import annotations
import json
import re
import sqlite3
import sys
from pathlib import Path

root = Path(__file__).resolve().parent
sys.path.insert(0, str(root))
from gate import Hold, accept, clean, git, pin, prepare, require, verify

worker, integration = root/"worker", root/"integration"
tests = [sys.executable, "-I", "-B", str(root/"trusted.py")]


def parse(text):
    def unique(pairs):
        require(len(pairs) == len(dict(pairs)), "duplicate-field")
        return dict(pairs)
    require(isinstance(text, str) and len(text) < 1024, "bad-reply")
    try:
        value = json.loads(text, object_pairs_hook=unique)
    except ValueError:
        raise Hold("bad-json") from None
    require(type(value) is dict and "hold" not in value, "worker-hold")
    return value


def trees():
    return [Path(x[9:]) for x in git(worker,"worktree","list","--porcelain").splitlines()
            if x.startswith("worktree ") and not Path(x[9:]).samefile(worker)]


def submit(path, base, run, reply):
    require(reply==dict(submit="maths.py",base=base,run=run), "bad-submission")
    require(git(path,"branch","--show-current")=="fixture/build", "wrong-branch")
    require(git(path,"rev-parse","HEAD")==base, "wrong-base")
    require(git(path,"status","--porcelain","-uall","--ignored")=="M maths.py"
            and not git(path,"diff","--cached","--name-only"), "unexpected-edits")
    file=path/"maths.py"
    require(not file.is_symlink() and file.read_bytes().replace(b"\r\n",b"\n")==
            b"def add(a,b): return a+b\n", "unexpected-source")
    git(path,"commit","-qm","Fixture submission "+run,"--","maths.py")
    return git(path,"rev-parse","HEAD")


def execute(op, run, raw):
    require(re.fullmatch("[a-z0-9-]+", run), "bad-run")
    if op=="synthetic-fallback":
        require(isinstance(raw,str) and "project" in raw.lower(), "not-project-refusal")
        return {"fallback":"synthetic","repairs":0}
    policy=json.loads((root/"permit.json").read_text())
    base=policy["base"]
    clean(integration,base)
    clean(worker,base)
    if op=="reserve":
        require(raw==base and len(trees())==int("handoff" in policy), "unexpected-worktree")
        # Exclusive, single-use grant. An interrupted reservation is never auto-reissued.
        with (root/"reserved").open("x") as f:
            f.write(run)
        return dict(**policy,submission=dict(submit="maths.py",base=base,run=run))
    require((root/"reserved").read_text()==run, "wrong-run")
    state=root/"candidate.json"
    if op in ("freeze","supervised"):
        require((op=="supervised")==("handoff" in policy), "wrong-mode")
        if op=="supervised":
            require(raw==policy["handoff"],"wrong-handoff")
        paths=trees()
        require(len(paths)==1, "ambiguous-writer")
        path=paths[0]
        oid=pin(path,raw) if op=="supervised" else submit(path,base,run,parse(raw))
        require(git(path,"ls-tree",oid,"maths.py").startswith("100644 blob "), "file-mode")
        require(git(path,"show",oid+":maths.py")=="def add(a,b): return a+b", "unexpected-source")
        accept(path,integration,base,oid,["maths.py"],tests)
        with state.open("x") as f:
            json.dump(dict(commit=oid,path=str(path)),f)
        # Count the earlier blocked worker too. CHECK needs room for a native retry.
        db=root/"userdata/statev2.sqlite"
        conn=sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)
        try:
            for kind in ("run_attempts","provider_turns"):
                rows=conn.execute("SELECT status FROM orchestration_v2_projection_"+kind).fetchall()
                require(rows==([] if op=="supervised" else [("completed",)]), "build-turn-budget")
        finally:
            conn.close()
        return dict(commit=oid,diff=git(path,"diff",base,oid))
    require(op=="prepare","unknown-op")
    frozen=json.loads(state.read_text())
    oid=frozen["commit"]
    paths=trees()
    require(len(paths)==2 and len({p.resolve() for p in paths})==2 and
            any(p.samefile(frozen["path"]) for p in paths), "review-isolation")
    for path in paths:
        clean(path,oid)
    review=parse(raw)
    require(review==dict(verdict="PASS",commit=oid),"review-mismatch")
    ref="refs/phase0/prepared/trial"
    if git(integration,"for-each-ref","--format=%(refname)",ref):
        merge=git(integration,"rev-parse",ref)
        require(git(integration,"show","-s","--format=%P",merge)==base+" "+oid
                and git(integration,"rev-parse",merge+"^{tree}")==git(integration,"rev-parse",oid+"^{tree}"),
                "stale-prepare")
        verify(integration,merge,tests)
    else:
        merge=prepare(integration,base,oid,review,tests)
        git(integration,"update-ref",ref,merge,"0"*40)
    for path in paths:
        clean(path,oid)
    return dict(task="Fix addition",candidate=oid,base=base,merge=merge)


if __name__=="__main__":
    try:
        print(json.dumps({"value":execute(*sys.argv[1:],json.load(sys.stdin))}))
    except Hold as exc:
        print(json.dumps({"hold":str(exc)}))
