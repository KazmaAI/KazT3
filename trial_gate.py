"""Only an explicit, evidence-backed handoff may create a disposable candidate."""
from __future__ import annotations

import json
import os
import re
import secrets
import sys
from pathlib import Path

root = Path(__file__).resolve().parent
sys.path.insert(0, str(root))
from gate import Hold, accept, clean, git, pin, prepare, require, verify
from trial_policy import counts, inventory

worker, integration = root / "worker", root / "integration"
tests = [sys.executable, "-I", "-B", str(root / "trusted.py")]
source = "def add(a,b): return a+b\n"
defect_source = "def add(a,b): return a+abs(b)\n"


def parse(text):
    def unique(pairs):
        require(len(pairs) == len(dict(pairs)), "duplicate-field")
        return dict(pairs)
    require(isinstance(text, str) and len(text) < 4096, "bad-reply")
    # Evidence compares the original bytes first. Only unwrap one entire JSON block.
    fenced = re.fullmatch(r"```json\r?\n([\s\S]*)\r?\n```", text.strip())
    if fenced:
        text = fenced.group(1)
    try:
        value = json.loads(text, object_pairs_hook=unique)
    except (ValueError, RecursionError):
        raise Hold("bad-json") from None
    require(type(value) is dict and "hold" not in value, "worker-hold")
    return value


def record(name, value):
    """Publish complete records once. A replay must match the previous decision."""
    dest = root / name
    temp = root / (name + "." + secrets.token_hex(12))
    with temp.open("x", encoding="utf8") as stream:
        json.dump(value, stream)
        stream.flush()
        os.fsync(stream.fileno())
    try:
        os.link(temp, dest)
    except FileExistsError:
        require(json.loads(dest.read_text()) == value, "receipt-mismatch")
    finally:
        temp.unlink()


def trees():
    return [Path(x[9:]) for x in git(worker,"worktree","list","--porcelain").splitlines()
            if x.startswith("worktree ") and not Path(x[9:]).samefile(worker)]


def submit(path, base, run, reply):
    require(reply == dict(submit="maths.py", base=base, run=run), "bad-submission")
    require(git(path,"branch","--show-current") == "fixture/build", "wrong-branch")
    intent = root / "submission.json"
    binding = dict(path=str(path), reply=reply)
    head = git(path,"rev-parse","HEAD")
    if intent.exists():
        saved = json.loads(intent.read_text())
        require(saved["binding"] == binding, "foreign-submission")
        nonce = saved["nonce"]
    else:
        require(head == base and not (root/"candidate.json").exists(), "wrong-base")
        nonce = secrets.token_hex(16)
    message = f"Fixture submission {run} {nonce}"
    if head == base:
        require(not (root/"candidate.json").exists(), "candidate-moved")
        require(git(path,"status","--porcelain","-uall","--ignored",raw=True).splitlines()==[" M maths.py"]
                and not git(path,"diff","--cached","--name-only"), "unexpected-edits")
        file = path/"maths.py"
        require(not file.is_symlink() and file.read_bytes().replace(b"\r\n",b"\n")==source.encode(),
                "unexpected-source")
        record("submission.json", dict(binding=binding, nonce=nonce))
        git(path,"commit","-qm",message,"--","maths.py",reason="commit-failed")
        head = git(path,"rev-parse","HEAD")
    require(git(path,"show","-s","--format=%P%n%B",head) == base+"\n"+message, "foreign-commit")
    clean(path,head)
    return head


def execute(op, run, raw):
    require(re.fullmatch("[a-z0-9-]+", run), "bad-run")
    if op=="synthetic-fallback":
        require(raw=="the agent could not be started: Project absent-project-id was not found.",
                "not-project-refusal")
        require(counts(root)["used"]==0, "uncertain-start")
        return {"fallback":"synthetic","repairs":0}
    policy=json.loads((root/"permit.json").read_text())
    base=policy["base"]
    builder,checker=(policy[key]["instanceId"] for key in ("builder","checker"))
    require({builder,checker}=={"claudeAgent","codex"}, "role-policy")
    supervised="handoff" in policy
    planted=policy.get("planted",False)
    require(type(planted) is bool and (not planted or supervised), "defect-scope")
    def evidence(expected):
        require(policy["profile"]==inventory(Path(os.environ["USERPROFILE"])), "profile-drift")
        counts(root, run=run, expected=expected)
    clean(integration,base)
    clean(worker,base)
    if op=="reserve":
        require(raw==dict(base=base,mode="review" if supervised else "pair"), "wrong-mode")
        require(len(trees())==int(supervised), "unexpected-worktree")
        evidence({})
        record("reserved",dict(run=run, policy=policy))
        return dict(**policy,submission=dict(submit="maths.py",base=base,run=run))
    require(json.loads((root/"reserved").read_text())==dict(run=run,policy=policy), "wrong-run")
    state=root/"candidate.json"
    if op in ("freeze","supervised"):
        require((op=="supervised")==supervised, "wrong-mode")
        expected={} if supervised else {"build":[builder,raw]}
        evidence(expected)
        if supervised:
            require(raw==policy["handoff"],"wrong-handoff")
        paths=trees()
        require(len(paths)==1, "ambiguous-writer")
        path=paths[0]
        oid=pin(path,raw) if supervised else submit(path,base,run,parse(raw))
        require(git(path,"ls-tree",oid,"maths.py").startswith("100644 blob "), "file-mode")
        expected_source=defect_source if planted else source
        require(git(path,"show",oid+":maths.py",raw=True).replace("\r\n","\n")==expected_source,"unexpected-source")
        accept(path,integration,base,oid,["maths.py"],tests)
        record("candidate.json",dict(run=run,base=base,commit=oid,path=str(path),expected=expected))
        evidence(expected)
        return dict(commit=oid,diff=git(path,"diff","--no-ext-diff","--no-textconv",base,oid))
    require(op=="prepare","unknown-op")
    frozen=json.loads(state.read_text())
    require(frozen["run"]==run and frozen["base"]==base,"wrong-candidate")
    oid=pin(integration,frozen["commit"])
    require(set(frozen["expected"]) == (set() if supervised else {"build"}), "role-evidence")
    if supervised:
        require(oid==policy["handoff"], "wrong-handoff")
    else:
        saved_provider,saved_reply=frozen["expected"]["build"]
        require(saved_provider==builder and parse(saved_reply)==dict(submit="maths.py",base=base,run=run),
                "build-evidence")
    paths=trees()
    require(len(paths)==2 and len({p.resolve() for p in paths})==2 and
            any(p.samefile(frozen["path"]) for p in paths), "review-isolation")
    for path in paths:
        clean(path,oid)
        if not path.samefile(frozen["path"]):
            require(git(path,"branch","--show-current")=="fixture/check","review-branch")
    expected={**frozen["expected"],"check":[checker,raw]}
    evidence(expected)
    review=parse(raw)
    require(set(review)=={"verdict","commit","findings"} and review["commit"]==oid,"review-mismatch")
    findings=review["findings"]
    require(review["verdict"] in ("FIX","HOLD","PASS") and isinstance(findings,list)
            and all(type(x) is str and x.strip() for x in findings)
            and (review["verdict"]=="PASS")== (not findings), "review-format")
    record("review.json",review)
    if planted:
        # A false PASS can never prepare this deliberately broken candidate.
        require(review["verdict"]=="FIX","missed-defect")
        evidence(expected)
        raise Hold("review-fix")
    require(review["verdict"]=="PASS","review-"+review["verdict"].lower())
    ref="refs/phase0/prepared/trial"
    if git(integration,"for-each-ref","--format=%(refname)",ref):
        merge=git(integration,"rev-parse",ref)
        require(git(integration,"show","-s","--format=%P",merge)==base+" "+oid
                and git(integration,"rev-parse",merge+"^{tree}")==git(integration,"rev-parse",oid+"^{tree}"),
                "stale-prepare")
        verify(integration,merge,tests)
    else:
        merge=prepare(integration,base,oid,dict(verdict="PASS",commit=oid),tests)
        git(integration,"update-ref",ref,merge,"0"*40,reason="prepare-raced")
    for path in paths:
        clean(path,oid)
    evidence(expected)
    return dict(task="Fix addition",candidate=oid,base=base,merge=merge)


if __name__=="__main__":
    try:
        print(json.dumps({"value":execute(*sys.argv[1:],json.load(sys.stdin))}))
    except Hold as exc:
        print(json.dumps({"hold":str(exc)}))
    except (OSError, ValueError, KeyError, TypeError):
        print(json.dumps({"hold":"fixture-state-error"}))
